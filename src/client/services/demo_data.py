from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Protocol


@dataclass(frozen=True)
class ObjectRow:
    object_id: int
    name: str
    short_name: str
    control_state: str
    data_ok: bool
    queue_m: float | None
    decision_status: str

@dataclass(frozen=True)
class NetworkNode:
    node_id: int
    name: str
    x: float
    y: float
    load_pct: int

@dataclass(frozen=True)
class NetworkLink:
    from_id: int
    to_id: int
    load_pct: int


@dataclass(frozen=True)
class NetworkSnapshot:
    nodes: tuple[NetworkNode, ...]
    links: tuple[NetworkLink, ...]

@dataclass(frozen=True)
class NotificationRow:
    occurred_at: datetime
    severity: str
    event: str
    object_name: str
    is_read: bool

@dataclass(frozen=True)
class WaitSeries:
    name: str
    values: tuple[float, ...]

@dataclass(frozen=True)
class OverviewSnapshot:
    updated_at: datetime
    objects: tuple[ObjectRow, ...]
    network: NetworkSnapshot
    notifications: tuple[NotificationRow, ...]
    wait_labels: tuple[str, ...]
    wait_series: tuple[WaitSeries, ...]
    unread_count: int

class OverviewProvider(Protocol):
    def snapshot(self) -> OverviewSnapshot: ...

# id, название, короткое имя, режим, данные достоверны, очередь, статус решения, x, y, загрузка
_OBJECTS = (
    (1, "Центральная ул. — Садовая ул.", "Центр.–Садовая", "AUTOMATED", True, 38.0, "Передано контроллеру", 0.10, 0.10, 46),
    (2, "Центральная ул. — Заводская ул.", "Центр.–Заводская", "DECISION_SUPPORT", True, 72.0, "Ожидает подтверждения", 0.50, 0.10, 71),
    (3, "Центральная ул. — Парковая ул.", "Центр.–Парковая", "DECISION_SUPPORT", True, 24.0, "Подтверждено оператором", 0.90, 0.10, 28),
    (4, "Речная ул. — Садовая ул.", "Речн.–Садовая", "CLASSIC", False, None, "—", 0.10, 0.90, 17),
    (5, "Речная ул. — Заводская ул.", "Речн.–Заводская", "MANUAL", True, 95.0, "Ручное управление", 0.50, 0.90, 84),
    (6, "Речная ул. — Парковая ул.", "Речн.–Парковая", "AUTOMATED", True, 51.0, "Передано контроллеру", 0.90, 0.90, 58),
)

_LINKS = ((1, 2), (2, 3), (4, 5), (5, 6), (1, 4), (2, 5), (3, 6))

# минут назад, важность, событие, номер объекта, не прочитано
_NOTIFICATIONS = (
    (3, "critical", "Переход на классический режим", 4, True),
    (9, "warning", "Недостоверные данные наблюдения", 4, True),
    (18, "warning", "Подозрение на происшествие", 5, True),
    (27, "warning", "Решение отклонено", 2, True),
    (41, "info", "Применено решение в автоматизированном режиме", 1, False),
    (58, "info", "Смена состояния объекта", 5, False),
)

_WAIT_OBJECT_IDS = (1, 2, 3, 5)
_WAIT_POINTS = 12
_WAIT_STEP_MIN = 30

_DEMO_USER_ID = 1
_PENDING = "AWAITING_CONFIRMATION"
_PROPOSAL_DELAY_S = 30
_EXTRA_ID_BASE = 10_000
_VALIDATION_CODES = ("TIMING", "TOPOLOGY", "APPLICABILITY")

def _clamp(value: float, low: int, high: int) -> int:
    return int(max(low, min(high, round(value))))

@dataclass(frozen=True)
class ValidationItem:
    validation_check: str
    passed: bool
    is_blocking: bool = True
    details: str | None = None

@dataclass(frozen=True)
class ValidationReport:
    items: tuple[ValidationItem, ...] = ()
    control_decision_id: int | None = None

    @property
    def is_admissible(self) -> bool:
        return all(item.passed or not item.is_blocking for item in self.items)

    @property
    def has_warnings(self) -> bool:
        return any(not item.passed and not item.is_blocking for item in self.items)

@dataclass(frozen=True)
class ActionResult:
    ok: bool
    message: str

@dataclass(frozen=True)
class DecisionPhaseInput:
    sequence_no: int
    phase_id: int
    green_s: int

    def to_payload(self) -> dict[str, int]:
        return {
            "sequence_no": self.sequence_no,
            "phase_id": self.phase_id,
            "green_s": self.green_s,
        }

@dataclass(frozen=True)
class ManualCommandRequest:
    traffic_object_id: int
    phases: tuple[DecisionPhaseInput, ...]
    offset_s: int | None = None
    note: str | None = None
    confirm_warnings: bool = False

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "traffic_object_id": self.traffic_object_id,
            "phases": [phase.to_payload() for phase in self.phases],
            "confirm_warnings": self.confirm_warnings,
        }
        if self.offset_s is not None:
            payload["offset_s"] = self.offset_s
        if self.note:
            payload["note"] = self.note
        return payload

class MockDataProvider:
    def __init__(self, seed: int | None = None) -> None:
        self._seed = seed
        self._state_override: dict[int, tuple[str, datetime]] = {}
        self._patches: dict[int, dict[str, Any]] = {}
        self._extra: dict[int, list[ControlDecisionRead]] = {}
        self._extra_owner: dict[int, int] = {}
        self._overview_text: dict[int, str] = {}
        self._next_proposal: dict[int, datetime] = {}
        self._events: list[NotificationRow] = []
        self._serial = 0

    # Обзор сети
    def snapshot(self) -> OverviewSnapshot:
        now = datetime.now().replace(microsecond=0)
        seed = self._seed if self._seed is not None else int(time.time() // 5)
        rng = random.Random(seed)

        objects: list[ObjectRow] = []
        nodes: list[NetworkNode] = []
        loads: dict[int, int] = {}
        short_names: dict[int, str] = {}
        for oid, name, short, state, data_ok, queue, decision, x, y, load in _OBJECTS:
            state = self._state_override.get(oid, (state, now))[0]
            decision = self._overview_text.get(oid, decision)
            queue_m = None if queue is None else float(round(queue * rng.uniform(0.85, 1.15)))
            pct = _clamp(load + rng.randint(-6, 6), 5, 98)
            loads[oid] = pct
            short_names[oid] = short
            objects.append(ObjectRow(oid, name, short, state, data_ok, queue_m, decision))
            nodes.append(NetworkNode(oid, short, x, y, pct))

        links = tuple(
            NetworkLink(a, b, _clamp((loads[a] + loads[b]) / 2 + rng.randint(-4, 4), 5, 98))
            for a, b in _LINKS
        )

        base_notifications = tuple(
            NotificationRow(
                occurred_at=now - timedelta(minutes=minutes),
                severity=severity,
                event=event,
                object_name=short_names[object_id],
                is_read=not unread,
            )
            for minutes, severity, event, object_id, unread in _NOTIFICATIONS
        )
        notifications = (*self._events, *base_notifications)[:8]

        moments = [
            now - timedelta(minutes=_WAIT_STEP_MIN * (_WAIT_POINTS - 1 - i))
            for i in range(_WAIT_POINTS)
        ]
        wait_labels = tuple(f"{moment:%H:%M}" for moment in moments)
        base_wait = {1: 28.0, 2: 44.0, 3: 22.0, 5: 58.0}
        wait_series = tuple(
            WaitSeries(
                name=short_names[oid],
                values=tuple(
                    round(
                        max(5.0, base_wait[oid] + 9 * math.sin(i / 1.8 + oid) + rng.uniform(-3, 3)),
                        1,
                    )
                    for i in range(_WAIT_POINTS)
                ),
            )
            for oid in _WAIT_OBJECT_IDS
        )

        return OverviewSnapshot(
            updated_at=now,
            objects=tuple(objects),
            network=NetworkSnapshot(tuple(nodes), links),
            notifications=notifications,
            wait_labels=wait_labels,
            wait_series=wait_series,
            unread_count=sum(1 for item in notifications if not item.is_read),
        )

    # Объект
    def object_detail(self, object_id: int) -> TrafficObjectDetail | None:
        detail = _build_object_detail(object_id, self._seed)
        if detail is None:
            return None
        return self._overlay(detail)

    # Действия оператора
    def confirm_decision(self, decision_id: int, note: str | None = None) -> ActionResult:
        found = self._find_decision(decision_id)
        if found is None:
            return ActionResult(False, "Решение не найдено.")
        detail, decision = found
        if decision.decision_status_code != _PENDING:
            return ActionResult(False, "Решение уже обработано и не ожидает подтверждения.")
        if not decision.validation_report().is_admissible:
            return ActionResult(False, "Решение не прошло проверку допустимости и не может быть подтверждено.")
        self._patches[decision_id] = {
            "decision_status_code": "SENT",
            "decided_by": _DEMO_USER_ID,
            "decided_at": _now(),
        }
        self._after_decision(detail.traffic_object_id, "Подтверждено оператором",
                             "info", "Решение подтверждено оператором")
        return ActionResult(True, "Решение подтверждено и передано контроллеру.")

    def reject_decision(self, decision_id: int, reason: str) -> ActionResult:
        found = self._find_decision(decision_id)
        if found is None:
            return ActionResult(False, "Решение не найдено.")
        detail, decision = found
        if decision.decision_status_code != _PENDING:
            return ActionResult(False, "Решение уже обработано и не ожидает подтверждения.")
        self._patches[decision_id] = {
            "decision_status_code": "REJECTED_BY_OPERATOR",
            "reject_reason": reason[:300],
            "decided_by": _DEMO_USER_ID,
            "decided_at": _now(),
        }
        self._after_decision(detail.traffic_object_id, "Отклонено оператором",
                             "warning", "Решение отклонено")
        return ActionResult(True, "Решение отклонено. Объект продолжает работу по действующей программе.")

    def take_over(self, object_id: int, note: str | None = None) -> ActionResult:
        detail = self.object_detail(object_id)
        if detail is None:
            return ActionResult(False, "Объект не найден.")
        if detail.control_state_code == "MANUAL":
            return ActionResult(True, "Объект уже находится на ручном управлении.")
        if not detail.is_controllable:
            return ActionResult(
                False,
                "Объект вне зоны покрытия системы: ручное управление недоступно.",
            )
        now = _now()
        self._state_override[object_id] = ("MANUAL", now)
        for decision in detail.decisions:
            if decision.decision_status_code == _PENDING:
                self._patches[decision.control_decision_id] = {"decision_status_code": "CANCELLED"}
        self._overview_text[object_id] = "Ручное управление"
        self._next_proposal.pop(object_id, None)
        self._push_event(object_id, "info", "Перехват управления оператором")
        return ActionResult(True, "Управление перехвачено. Автоматика для объекта остановлена.")

    def release_manual(self, object_id: int, note: str | None = None) -> ActionResult:
        detail = self.object_detail(object_id)
        if detail is None:
            return ActionResult(False, "Объект не найден.")
        if detail.control_state_code != "MANUAL":
            return ActionResult(False, "Объект не находится на ручном управлении.")
        now = _now()
        self._state_override[object_id] = ("DECISION_SUPPORT", now)
        self._overview_text[object_id] = "—"
        self._next_proposal[object_id] = now + timedelta(seconds=_PROPOSAL_DELAY_S)
        self._push_event(object_id, "info", "Возврат в режим поддержки принятия решений")
        return ActionResult(True, "Объект возвращён в режим поддержки принятия решений.")

    def preview_manual(self, request: ManualCommandRequest) -> ValidationReport:
        detail = self.object_detail(request.traffic_object_id)
        if detail is None:
            return ValidationReport(items=(
                ValidationItem("APPLICABILITY", False, True, "Объект не найден"),
            ))
        return _validate_manual(detail, request)

    def send_manual(self, request: ManualCommandRequest) -> ActionResult:
        detail = self.object_detail(request.traffic_object_id)
        if detail is None:
            return ActionResult(False, "Объект не найден.")
        report = _validate_manual(detail, request)
        if not report.is_admissible:
            return ActionResult(False, "Команда не прошла проверку допустимости и не передана контроллеру.")
        if report.has_warnings and not request.confirm_warnings:
            return ActionResult(
                False,
                "Команда содержит предупреждения: подтвердите передачу команды с предупреждениями.",
            )
        oid = detail.traffic_object_id
        now = _now()
        decision_id = self._new_decision_id(oid)
        decision = ControlDecisionRead(
            control_decision_id=decision_id,
            traffic_object_id=oid,
            observed_at=None,
            created_at=now,
            control_method_code="MANUAL",
            arbitration_rule_code="OPERATOR_COMMAND",
            decision_status_code="SENT",
            offset_s=request.offset_s,
            decided_by=_DEMO_USER_ID,
            decided_at=now,
            reject_reason=None,
            phases=tuple(
                DecisionPhaseRead(p.sequence_no, p.phase_id, p.green_s, decision_id)
                for p in request.phases
            ),
            validations=tuple(
                DecisionValidationRead(
                    i.validation_check, i.passed, i.is_blocking, i.details, decision_id
                )
                for i in report.items
            ),
        )
        self._extra.setdefault(oid, []).insert(0, decision)
        self._push_event(oid, "info", "Команда оператора передана контроллеру")
        if report.has_warnings:
            return ActionResult(True, "Команда передана контроллеру (с предупреждениями).")
        return ActionResult(True, "Команда передана контроллеру.")

    # Внутренние методы
    def _overlay(self, detail: TrafficObjectDetail) -> TrafficObjectDetail:
        oid = detail.traffic_object_id
        now = _now()
        state, changed_at = self._state_override.get(
            oid, (detail.control_state_code, detail.state_changed_at)
        )
        decisions = self._merged_decisions(detail)
        if (
            state == "DECISION_SUPPORT"
            and not any(d.decision_status_code == _PENDING for d in decisions)
            and now >= self._next_proposal.get(oid, datetime.max)
        ):
            self._add_proposal(detail, now)
            self._next_proposal.pop(oid, None)
            decisions = self._merged_decisions(detail)
        return replace(
            detail,
            control_state_code=state,
            state_changed_at=changed_at,
            decisions=decisions,
        )

    def _merged_decisions(self, detail: TrafficObjectDetail) -> tuple[ControlDecisionRead, ...]:
        oid = detail.traffic_object_id
        merged = (*self._extra.get(oid, ()), *detail.decisions)
        return tuple(self._patched(d) for d in merged)

    def _patched(self, decision: ControlDecisionRead) -> ControlDecisionRead:
        patch = self._patches.get(decision.control_decision_id)
        return replace(decision, **patch) if patch else decision

    def _new_decision_id(self, object_id: int) -> int:
        self._serial += 1
        decision_id = _EXTRA_ID_BASE + self._serial
        self._extra_owner[decision_id] = object_id
        return decision_id

    def _add_proposal(self, detail: TrafficObjectDetail, now: datetime) -> None:
        oid = detail.traffic_object_id
        decision_id = self._new_decision_id(oid)
        phases: list[DecisionPhaseRead] = []
        for number, phase in enumerate(detail.signal_program.phases, start=1):
            delta = ((decision_id * 3 + oid + number) % 9) - 4
            green = max(phase.min_green_s, min(phase.max_green_s, phase.default_green_s + delta))
            phases.append(DecisionPhaseRead(number, phase.phase_id, green, decision_id))
        decision = ControlDecisionRead(
            control_decision_id=decision_id,
            traffic_object_id=oid,
            observed_at=now - timedelta(seconds=2),
            created_at=now,
            control_method_code="DQL",
            arbitration_rule_code="DQL_WITH_ASCT_OFFSET",
            decision_status_code=_PENDING,
            offset_s=(oid * 3) % 20,
            decided_by=None,
            decided_at=None,
            reject_reason=None,
            phases=tuple(phases),
            validations=tuple(
                DecisionValidationRead(code, True, True, None, decision_id)
                for code in _VALIDATION_CODES
            ),
        )
        self._extra.setdefault(oid, []).insert(0, decision)
        self._overview_text[oid] = "Ожидает подтверждения"

    def _find_decision(self, decision_id: int) -> tuple[TrafficObjectDetail, ControlDecisionRead] | None:
        oid = self._extra_owner.get(decision_id, decision_id // 100)
        detail = self.object_detail(oid)
        if detail is None:
            return None
        for decision in detail.decisions:
            if decision.control_decision_id == decision_id:
                return detail, decision
        return None

    def _after_decision(self, object_id: int, overview_text: str,
                        severity: str, event: str) -> None:
        self._overview_text[object_id] = overview_text
        self._next_proposal[object_id] = _now() + timedelta(seconds=_PROPOSAL_DELAY_S)
        self._push_event(object_id, severity, event)

    def _push_event(self, object_id: int, severity: str, event: str) -> None:
        short = _OBJECT_BY_ID[object_id][2]
        self._events.insert(0, NotificationRow(_now(), severity, event, short, False))
        del self._events[5:]

def _now() -> datetime:
    return datetime.now().replace(microsecond=0)

QueueSeries = WaitSeries  # ряд значений по подходу: (название, значения)

@dataclass(frozen=True)
class LaneMovementRead:
    movement_type_code: str
    signal_group_id: int

@dataclass(frozen=True)
class LaneRead:
    lane_id: int
    lane_no: int
    lane_type_code: str
    movements: tuple[LaneMovementRead, ...]

@dataclass(frozen=True)
class ApproachRead:
    approach_id: int
    approach_no: int
    street_name: str | None
    heading_deg: int
    monitored_length_m: float
    speed_limit_kmh: int
    lanes: tuple[LaneRead, ...]

@dataclass(frozen=True)
class SignalGroupRead:
    signal_group_id: int
    code: str
    name: str | None
    kind_code: str
    approach_id: int | None

@dataclass(frozen=True)
class PhaseRead:
    phase_id: int
    phase_no: int
    name: str | None
    min_green_s: int
    default_green_s: int
    max_green_s: int
    yellow_s: int
    all_red_s: int
    signal_group_ids: tuple[int, ...]
    signal_program_id: int = 0

@dataclass(frozen=True)
class SignalProgramRead:
    signal_program_id: int
    name: str
    is_fallback: bool
    phases: tuple[PhaseRead, ...]

@dataclass(frozen=True)
class SafetyLimitRead:
    max_wait_s: int
    min_cycle_s: int
    max_cycle_s: int
    max_observation_age_s: int
    min_data_confidence: float
    traffic_object_id: int = 0

@dataclass(frozen=True)
class SignalStateRead:
    signal_group_id: int
    state: str

@dataclass(frozen=True)
class LaneMeasurementRead:
    lane_id: int
    observed_at: datetime
    vehicle_count: int
    queued_vehicles: int
    queue_length_m: float
    mean_speed_kmh: float | None
    mean_wait_s: float
    is_congested: bool
    data_confidence: float
    density_veh_km: float | None = None

@dataclass(frozen=True)
class DecisionPhaseRead:
    sequence_no: int
    phase_id: int
    green_s: int
    control_decision_id: int = 0

@dataclass(frozen=True)
class DecisionValidationRead:
    validation_check_code: str
    passed: bool
    is_blocking: bool
    details: str | None
    control_decision_id: int = 0

@dataclass(frozen=True)
class ControlDecisionRead:
    control_decision_id: int
    traffic_object_id: int
    observed_at: datetime | None
    created_at: datetime
    control_method_code: str
    arbitration_rule_code: str
    decision_status_code: str
    offset_s: int | None
    decided_by: int | None
    decided_at: datetime | None
    reject_reason: str | None
    phases: tuple[DecisionPhaseRead, ...]
    validations: tuple[DecisionValidationRead, ...]

    def validation_report(self) -> ValidationReport:
        return ValidationReport(
            control_decision_id=self.control_decision_id,
            items=tuple(
                ValidationItem(v.validation_check_code, v.passed, v.is_blocking, v.details)
                for v in self.validations
            ),
        )

@dataclass(frozen=True)
class TrafficObjectDetail:
    traffic_object_id: int
    name: str
    intersection_name: str
    intersection_type_code: str
    road_network_name: str
    traffic_complex_name: str | None
    is_controllable: bool
    control_state_code: str
    state_changed_at: datetime
    approaches: tuple[ApproachRead, ...]
    signal_groups: tuple[SignalGroupRead, ...]
    signal_program: SignalProgramRead
    safety_limit: SafetyLimitRead
    current_phase_no: int
    current_interval: str        # GREEN | YELLOW | ALL_RED
    interval_elapsed_s: float
    cycle_position_s: float
    signal_states: tuple[SignalStateRead, ...]
    measurements: tuple[LaneMeasurementRead, ...]
    queue_history_labels: tuple[str, ...]
    queue_history: tuple[QueueSeries, ...]
    decisions: tuple[ControlDecisionRead, ...]
    updated_at: datetime
    intersection_id: int = 0
    traffic_complex_id: int | None = None

class ObjectDetailProvider(Protocol):
    def object_detail(self, object_id: int) -> TrafficObjectDetail | None: ...


class ControlActions(Protocol):
    def confirm_decision(self, decision_id: int, note: str | None = None) -> ActionResult: ...

    def reject_decision(self, decision_id: int, reason: str) -> ActionResult: ...

    def take_over(self, object_id: int, note: str | None = None) -> ActionResult: ...

    def release_manual(self, object_id: int, note: str | None = None) -> ActionResult: ...

    def preview_manual(self, request: ManualCommandRequest) -> ValidationReport: ...

    def send_manual(self, request: ManualCommandRequest) -> ActionResult: ...


class DataProvider(OverviewProvider, ObjectDetailProvider, ControlActions, Protocol):
    """Полный поставщик данных клиента."""

def _cut(parts: list[str]) -> str:
    return "; ".join(parts)[:300]


def _validate_manual(detail: TrafficObjectDetail, request: ManualCommandRequest) -> ValidationReport:
    program = detail.signal_program
    limit = detail.safety_limit
    by_id = {p.phase_id: p for p in program.phases}
    ordered = sorted(request.phases, key=lambda i: i.sequence_no)
    known = [(item, by_id[item.phase_id]) for item in ordered if item.phase_id in by_id]

    cycle = sum(item.green_s + phase.yellow_s + phase.all_red_s for item, phase in known)
    timing: list[str] = []
    for item, phase in known:
        if item.green_s < phase.min_green_s:
            timing.append(
                f"фаза {phase.phase_no}: зелёный {item.green_s} с ниже минимума {phase.min_green_s} с"
            )
        elif item.green_s > phase.max_green_s:
            timing.append(
                f"фаза {phase.phase_no}: зелёный {item.green_s} с выше максимума {phase.max_green_s} с"
            )
        wait = cycle - item.green_s - phase.yellow_s
        if wait > limit.max_wait_s:
            timing.append(
                f"фаза {phase.phase_no}: ожидание {wait} с выше предельного {limit.max_wait_s} с"
            )
    if known and not (limit.min_cycle_s <= cycle <= limit.max_cycle_s):
        timing.append(f"цикл {cycle} с вне диапазона {limit.min_cycle_s}–{limit.max_cycle_s} с")

    ids = [item.phase_id for item in ordered]
    topology: list[str] = []
    if len(set(ids)) != len(ids):
        topology.append("одна и та же фаза указана дважды")
    unknown = [i for i in ids if i not in by_id]
    if unknown:
        topology.append("неизвестные фазы: " + ", ".join(str(i) for i in unknown))
    missing = [p.phase_no for p in program.phases if p.phase_id not in ids]
    if missing:
        topology.append("в команде нет фаз: " + ", ".join(str(n) for n in missing))

    applicability: list[str] = []
    if detail.control_state_code != "MANUAL":
        applicability.append("объект не переведён на ручное управление")
    if not detail.is_controllable:
        applicability.append("объект вне зоны покрытия системы")

    return ValidationReport(items=(
        ValidationItem(
            "TIMING", not timing, False,
            _cut(timing) if timing else "Длительности и цикл в допустимых пределах",
        ),
        ValidationItem(
            "TOPOLOGY", not topology, True,
            _cut(topology) if topology else "Промежуточные такты программы не изменялись",
        ),
        ValidationItem(
            "APPLICABILITY", not applicability, True,
            _cut(applicability) if applicability else "Объект находится на ручном управлении",
        ),
    ))

_NETWORK_NAME = "Учебная дорожная сеть"
_COMPLEX_BY_OBJECT = {1: "Центральный комплекс", 2: "Центральный комплекс", 3: "Центральный комплекс",
                      4: "Речной комплекс", 5: "Речной комплекс", 6: "Речной комплекс"}
_HEADINGS = (0, 90, 180, 270)
_APPROACH_WEIGHTS = (1.0, 0.55, 0.9, 0.5)
_LANE_MOVEMENTS = (("LEFT",), ("STRAIGHT",), ("STRAIGHT", "RIGHT"))
_LANE_FACTORS = (0.6, 1.0, 0.8)
_MONITORED_M = 120.0
_HISTORY_POINTS = 13
_HISTORY_STEP_S = 300
_OBJECT_BY_ID = {row[0]: row for row in _OBJECTS}

def _build_program(oid: int) -> SignalProgramRead:
    green_ns = 30 + (oid % 3) * 4
    green_ew = 24 + (oid % 2) * 6
    groups = {no: oid * 10 + no for no in (1, 2, 3, 4)}
    phases = (
        PhaseRead(oid * 10 + 1, 1, "Север–Юг", 10, green_ns, 60, 3, 2, (groups[1], groups[3]), oid),
        PhaseRead(oid * 10 + 2, 2, "Запад–Восток", 10, green_ew, 60, 3, 2, (groups[2], groups[4]), oid),
    )
    return SignalProgramRead(oid, "Основная программа", False, phases)

def _locate_in_cycle(program: SignalProgramRead, position: float) -> tuple[PhaseRead, str, float]:
    start = 0.0
    for phase in program.phases:
        for interval, length in (
            ("GREEN", phase.default_green_s),
            ("YELLOW", phase.yellow_s),
            ("ALL_RED", phase.all_red_s),
        ):
            if position < start + length:
                return phase, interval, position - start
            start += length
    last = program.phases[-1]
    return last, "ALL_RED", 0.0

def _build_decisions(oid: int, state: str, anchor: datetime,
                     program: SignalProgramRead) -> tuple[ControlDecisionRead, ...]:
    if state == "AUTOMATED":
        plan = [("SENT", "DQL"), ("SENT", "ASCT"), ("SENT", "DQL"),
                ("REJECTED_BY_VALIDATION", "DQL"), ("SENT", "DQL"), ("SENT", "ASCT")]
    elif state == "DECISION_SUPPORT":
        first = _PENDING if oid == 2 else "CONFIRMED"
        plan = [(first, "DQL"), ("REJECTED_BY_OPERATOR", "ASCT"), ("CONFIRMED", "DQL"),
                ("CONFIRMED", "DQL"), ("REJECTED_BY_VALIDATION", "DQL"), ("CONFIRMED", "ASCT")]
    elif state == "MANUAL":
        plan = [("SENT", "MANUAL"), ("SENT", "MANUAL"), ("CONFIRMED", "DQL"), ("CONFIRMED", "ASCT")]
    else:
        plan = [("SENT", "CLASSIC"), ("CANCELLED", "DQL")]

    arbitration = {"DQL": "DQL_WITH_ASCT_OFFSET", "ASCT": "ASCT_RULES",
                   "CLASSIC": "CLASSIC_FALLBACK", "MANUAL": "OPERATOR_COMMAND"}
    result: list[ControlDecisionRead] = []
    for index, (status, method) in enumerate(plan):
        decision_id = oid * 100 + index + 1
        created = anchor - timedelta(seconds=25 + index * 95 + oid * 7)
        by_operator = status in ("CONFIRMED", "REJECTED_BY_OPERATOR") or method == "MANUAL"
        decided_at = None if status == _PENDING or not by_operator \
            else created + timedelta(seconds=8 + index)
        phases = []
        for number, phase in enumerate(program.phases, start=1):
            delta = 0 if method == "CLASSIC" else ((index * 3 + oid + number) % 9) - 4
            green = max(phase.min_green_s, min(phase.max_green_s, phase.default_green_s + delta))
            phases.append(DecisionPhaseRead(number, phase.phase_id, green, decision_id))

        failed = status == "REJECTED_BY_VALIDATION"
        validations = tuple(
            DecisionValidationRead(
                code,
                passed=not (failed and code == "TIMING"),
                is_blocking=not (method == "MANUAL" and code != "TOPOLOGY"),
                details="Длительность зелёного фазы 2 меньше допустимого минимума"
                if failed and code == "TIMING" else None,
                control_decision_id=decision_id,
            )
            for code in _VALIDATION_CODES
        )
        reject_reason = None
        if status == "REJECTED_BY_OPERATOR":
            reject_reason = "Отклонено оператором"
        elif failed:
            reject_reason = "Не пройдена проверка временных параметров"

        result.append(ControlDecisionRead(
            control_decision_id=decision_id,
            traffic_object_id=oid,
            observed_at=None if method == "MANUAL" else created - timedelta(seconds=2),
            created_at=created,
            control_method_code=method,
            arbitration_rule_code=arbitration[method],
            decision_status_code=status,
            offset_s=(oid * 3) % 20 if method in ("DQL", "ASCT") else None,
            decided_by=_DEMO_USER_ID if by_operator else None,
            decided_at=decided_at,
            reject_reason=reject_reason,
            phases=tuple(phases),
            validations=validations,
        ))
    return tuple(result)

def _build_object_detail(object_id: int, seed: int | None) -> TrafficObjectDetail | None:
    spec = _OBJECT_BY_ID.get(object_id)
    if spec is None:
        return None
    oid, name, _short, state, data_ok, base_queue, _decision, *_rest = spec

    ts = time.time()
    now = datetime.now().replace(microsecond=0)
    rng = random.Random((seed if seed is not None else int(ts // 5)) * 100 + oid)

    parts = name.split(" — ")
    street_ns, street_ew = parts[0], parts[-1]

    approaches: list[ApproachRead] = []
    groups: list[SignalGroupRead] = []
    for index, heading in enumerate(_HEADINGS):
        no = index + 1
        approach_id = oid * 10 + no
        group_id = oid * 10 + no
        lanes = tuple(
            LaneRead(
                lane_id=approach_id * 10 + lane_no,
                lane_no=lane_no,
                lane_type_code="GENERAL",
                movements=tuple(LaneMovementRead(code, group_id) for code in movements),
            )
            for lane_no, movements in enumerate(_LANE_MOVEMENTS, start=1)
        )
        approaches.append(ApproachRead(
            approach_id, no, street_ns if no in (1, 3) else street_ew,
            heading, _MONITORED_M, 60, lanes,
        ))
        groups.append(SignalGroupRead(group_id, f"SG{no}", f"Группа подхода {no}", "VEHICLE", approach_id))

    program = _build_program(oid)
    cycle = sum(p.default_green_s + p.yellow_s + p.all_red_s for p in program.phases)
    position = (ts + oid * 7) % cycle
    phase, interval, elapsed = _locate_in_cycle(program, position)
    signal_states = tuple(
        SignalStateRead(
            group.signal_group_id,
            interval if interval in ("GREEN", "YELLOW") and group.signal_group_id in phase.signal_group_ids
            else "RED",
        )
        for group in groups
    )

    measurements: list[LaneMeasurementRead] = []
    history_labels: tuple[str, ...] = ()
    history: tuple[QueueSeries, ...] = ()
    if data_ok and base_queue is not None:
        for approach, weight in zip(approaches, _APPROACH_WEIGHTS):
            approach_queue = min(base_queue * weight * rng.uniform(0.85, 1.15), _MONITORED_M * 0.95)
            for lane, factor in zip(approach.lanes, _LANE_FACTORS):
                length = round(min(approach_queue * factor * rng.uniform(0.9, 1.1), _MONITORED_M), 1)
                queued = max(0, round(length / 7.0))
                measurements.append(LaneMeasurementRead(
                    lane_id=lane.lane_id,
                    observed_at=now,
                    vehicle_count=queued + rng.randint(1, 4),
                    queued_vehicles=queued,
                    queue_length_m=length,
                    mean_speed_kmh=round(rng.uniform(3, 14), 1) if length > 0 else 35.0,
                    mean_wait_s=round(length * 0.9 + rng.uniform(0, 8), 1),
                    is_congested=length >= _MONITORED_M * 0.7,
                    data_confidence=round(rng.uniform(0.88, 0.98), 2),
                    density_veh_km=round(queued / (_MONITORED_M / 1000.0), 1),
                ))

        newest = int(ts // _HISTORY_STEP_S)
        buckets = range(newest - _HISTORY_POINTS + 1, newest + 1)
        history_labels = tuple(f"{datetime.fromtimestamp(b * _HISTORY_STEP_S):%H:%M}" for b in buckets)
        series = []
        for approach, weight in zip(approaches, _APPROACH_WEIGHTS):
            values = []
            for bucket in buckets:
                noise = random.Random(oid * 100000 + approach.approach_no * 10000 + bucket).uniform(-3, 3)
                value = base_queue * weight * (0.7 + 0.3 * math.sin(bucket / 2.3 + oid + approach.approach_no)) + noise
                values.append(round(max(0.0, value), 1))
            series.append(QueueSeries(f"Подход {approach.approach_no} · {approach.street_name}", tuple(values)))
        history = tuple(series)

    return TrafficObjectDetail(
        traffic_object_id=oid,
        name=name,
        intersection_name=name,
        intersection_type_code="CROSS",
        road_network_name=_NETWORK_NAME,
        traffic_complex_name=_COMPLEX_BY_OBJECT.get(oid),
        is_controllable=True,
        control_state_code=state,
        state_changed_at=now - timedelta(minutes=12 + oid * 5),
        approaches=tuple(approaches),
        signal_groups=tuple(groups),
        signal_program=program,
        safety_limit=SafetyLimitRead(120, 40, 120, 10, 0.7, oid),
        current_phase_no=phase.phase_no,
        current_interval=interval,
        interval_elapsed_s=round(elapsed, 1),
        cycle_position_s=round(position, 1),
        signal_states=signal_states,
        measurements=tuple(measurements),
        queue_history_labels=history_labels,
        queue_history=history,
        decisions=_build_decisions(oid, state, _ANCHOR, program),
        updated_at=now,
        intersection_id=oid,
        traffic_complex_id=1 if oid <= 3 else 2,
    )

_ANCHOR = datetime.now().replace(microsecond=0)