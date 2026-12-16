from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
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
_DEMO_USER_NAME = "Иванов И. И."
_ADMIN_NAME = "Смирнов П. А."
_USER_IDS = {_DEMO_USER_NAME: _DEMO_USER_ID, _ADMIN_NAME: 2}
_PENDING = "AWAITING_CONFIRMATION"
_PROPOSAL_DELAY_S = 30
_EXTRA_ID_BASE = 10_000
_LIVE_ID_BASE = 1_000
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

# Журнал событий, решений и смен состояния
@dataclass(frozen=True)
class ObjectOption:
    object_id: int
    name: str
    short_name: str

@dataclass(frozen=True)
class EventFilter:
    date_from: datetime | None = None
    date_to: datetime | None = None
    traffic_object_id: int | None = None
    severity: str | None = None  # INFO | WARNING | CRITICAL
    only_unacknowledged: bool = False
    limit: int = 200

@dataclass(frozen=True)
class EventRow:
    event_log_id: int
    occurred_at: datetime
    event_type_code: str
    event_type_name: str
    severity: str  # INFO | WARNING | CRITICAL
    traffic_object_id: int | None
    object_name: str | None
    details: str | None
    acknowledged_by: int | None
    acknowledged_by_name: str | None
    acknowledged_at: datetime | None

    @property
    def is_acknowledged(self) -> bool:
        return self.acknowledged_at is not None

@dataclass(frozen=True)
class DecisionLogRow:
    control_decision_id: int
    created_at: datetime
    traffic_object_id: int
    object_name: str
    control_method_code: str
    decision_status_code: str
    phases_text: str
    decided_by_name: str
    command_status_code: str | None
    note: str

@dataclass(frozen=True)
class StateChangeRow:
    state_change_id: int
    changed_at: datetime
    traffic_object_id: int
    object_name: str
    from_state_code: str
    to_state_code: str
    reason_code: str
    user_name: str
    note: str | None

class EventsProvider(Protocol):
    def object_options(self) -> tuple[ObjectOption, ...]: ...
    def list_events(self, event_filter: EventFilter) -> tuple[EventRow, ...]: ...
    def acknowledge_events(self, event_ids: tuple[int, ...]) -> ActionResult: ...
    def list_decision_log(self, event_filter: EventFilter) -> tuple[DecisionLogRow, ...]: ...
    def list_state_changes(self, event_filter: EventFilter) -> tuple[StateChangeRow, ...]: ...

# Пользователи и роли
ROLE_CODES = ("OPERATOR", "ADMIN", "RESEARCHER")

@dataclass(frozen=True)
class UserRow:
    app_user_id: int
    login: str
    full_name: str
    roles: tuple[str, ...]
    is_blocked: bool
    last_login_at: datetime | None
    object_ids: tuple[int, ...]

@dataclass(frozen=True)
class UserCreateRequest:
    login: str
    password: str
    full_name: str
    roles: tuple[str, ...]
    object_ids: tuple[int, ...] = ()

@dataclass(frozen=True)
class UserUpdateRequest:
    full_name: str | None = None
    is_blocked: bool | None = None
    roles: tuple[str, ...] | None = None
    password: str | None = None
    object_ids: tuple[int, ...] | None = None

class UsersProvider(Protocol):
    def object_options(self) -> tuple[ObjectOption, ...]: ...
    def list_users(self) -> tuple[UserRow, ...]: ...
    def create_user(self, request: UserCreateRequest) -> ActionResult: ...
    def update_user(self, app_user_id: int, request: UserUpdateRequest) -> ActionResult: ...

# Режимы и допуск
@dataclass(frozen=True)
class AdmissionRow:
    object_id: int
    name: str
    short_name: str
    control_state: str
    is_covered: bool
    run_id: int | None
    run_finished_at: datetime | None
    admitted_at: datetime | None
    admitted_by_name: str | None
    revoked_at: datetime | None

    @property
    def is_active(self) -> bool:
        return self.admitted_at is not None and self.revoked_at is None

    @property
    def is_ready(self) -> bool:
        return self.is_covered and self.run_id is not None

class AdmissionsProvider(Protocol):
    def list_admissions(self) -> tuple[AdmissionRow, ...]: ...
    def list_state_changes(self, event_filter: EventFilter) -> tuple[StateChangeRow, ...]: ...
    def admit_object(self, object_id: int) -> ActionResult: ...
    def revoke_admission(self, object_id: int) -> ActionResult: ...
    def set_decision_support(self, object_id: int) -> ActionResult: ...

# Конфигурация сети
DEVICE_KINDS = {
    "SUMO": "Эмулятор SUMO",
    "CAMERA": "Камера",
    "RADAR": "Радар",
    "FIELD": "Полевой контроллер",
}

@dataclass(frozen=True)
class SourceRow:
    name: str
    kind_code: str
    is_active: bool

@dataclass(frozen=True)
class NetworkObjectRow:
    object_id: int
    name: str
    short_name: str
    complex_name: str | None
    is_controllable: bool
    controller_kind_code: str
    controller_endpoint: str
    command_ttl_s: int
    sources: tuple[SourceRow, ...]

@dataclass(frozen=True)
class NetworkObjectUpdate:
    name: str
    complex_name: str | None
    is_controllable: bool
    controller_endpoint: str
    command_ttl_s: int
    active_sources: tuple[str, ...]

class NetworkConfigProvider(Protocol):
    def list_network_objects(self) -> tuple[NetworkObjectRow, ...]: ...
    def complex_names(self) -> tuple[str, ...]: ...
    def object_detail(self, object_id: int) -> TrafficObjectDetail | None: ...
    def update_network_object(self, object_id: int, update: NetworkObjectUpdate) -> ActionResult: ...

# Параметры и ограничения
@dataclass(frozen=True)
class SafetyRow:
    object_id: int
    name: str
    short_name: str
    max_wait_s: int
    min_cycle_s: int
    max_cycle_s: int
    max_observation_age_s: int
    min_data_confidence: float
    program_cycle_s: int

@dataclass(frozen=True)
class SafetyUpdate:
    max_wait_s: int
    min_cycle_s: int
    max_cycle_s: int
    max_observation_age_s: int
    min_data_confidence: float

@dataclass(frozen=True)
class ParameterChangeRow:
    change_id: int
    changed_at: datetime
    traffic_object_id: int
    object_name: str
    parameter_name: str
    old_value: str
    new_value: str
    user_name: str

class SafetyProvider(Protocol):
    def list_safety_limits(self) -> tuple[SafetyRow, ...]: ...
    def update_safety_limit(self, object_id: int, update: SafetyUpdate) -> ActionResult: ...
    def list_parameter_changes(self) -> tuple[ParameterChangeRow, ...]: ...

# Отчёты
REPORT_QUEUES = "QUEUES"
REPORT_DECISIONS = "DECISIONS"
REPORT_MODES = "MODES"
REPORT_METRICS = (REPORT_QUEUES, REPORT_DECISIONS, REPORT_MODES)

@dataclass(frozen=True)
class ReportParams:
    date_from: date
    date_to: date
    object_ids: tuple[int, ...]
    metrics: tuple[str, ...] = REPORT_METRICS

@dataclass(frozen=True)
class ReportKpi:
    avg_wait_s: float | None
    max_queue_m: float | None
    accepted: int | None
    rejected: int | None
    critical_events: int

@dataclass(frozen=True)
class ReportRow:
    object_id: int
    name: str
    short_name: str
    avg_wait_s: float | None
    max_queue_m: float | None
    accepted: int | None
    rejected: int | None
    auto_share_pct: float | None

@dataclass(frozen=True)
class ReportResult:
    generated_at: datetime
    params: ReportParams
    kpi: ReportKpi
    hour_labels: tuple[str, ...]
    wait_series: tuple[WaitSeries, ...]
    rows: tuple[ReportRow, ...]

class ReportsProvider(Protocol):
    def object_options(self) -> tuple[ObjectOption, ...]: ...
    def build_report(self, params: ReportParams) -> ReportResult: ...

class MockDataProvider:
    def __init__(self, seed: int | None = None) -> None:
        self._seed = seed
        self._state_override: dict[int, tuple[str, datetime]] = {}
        self._patches: dict[int, dict[str, Any]] = {}
        self._extra: dict[int, list[ControlDecisionRead]] = {}
        self._extra_owner: dict[int, int] = {}
        self._overview_text: dict[int, str] = {}
        self._next_proposal: dict[int, datetime] = {}
        self._serial = 0
        self._t0 = _now()
        self._ack: dict[int, tuple[str, datetime]] = {}
        self._live_events: list[EventRow] = []
        self._live_changes: list[StateChangeRow] = []
        self._event_serial = 0
        self._change_serial = 0
        self._users: dict[int, UserRow] = {
            uid: replace(row, last_login_at=None if minutes is None else self._t0 - timedelta(minutes=minutes))
            for uid, (row, minutes) in _USER_SEED.items()
        }
        self._uncovered: set[int] = set(_UNCOVERED)
        self._net_cfg: dict[int, NetworkObjectRow] = {
            oid: NetworkObjectRow(
                oid, name, short, _COMPLEX_BY_OBJECT[oid], oid not in _UNCOVERED,
                kind, endpoint, ttl, tuple(SourceRow(*src) for src in sources),
            )
            for (oid, name, short, *_r) in _OBJECTS
            for (kind, endpoint, ttl, sources) in [_NETWORK_SEED[oid]]
        }
        self._safety: dict[int, SafetyUpdate] = {}
        self._param_changes: list[ParameterChangeRow] = [
            ParameterChangeRow(
                index, self._t0 - timedelta(minutes=minutes), oid, _OBJECT_BY_ID[oid][2],
                param, old, new, _ADMIN_NAME,
            )
            for index, (minutes, oid, param, old, new) in enumerate(_PARAM_SEED, start=1)
        ]
        self._admissions: dict[int, tuple[int, datetime, str, datetime | None]] = {
            oid: (run, self._t0 - timedelta(minutes=minutes), _ADMIN_NAME, None)
            for oid, (run, minutes) in _ADMISSION_SEED.items()
        }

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
                is_read=(not unread) or (index + 1) in self._ack,
            )
            for index, (minutes, severity, event, object_id, unread) in enumerate(_NOTIFICATIONS)
        )
        live_notifications = tuple(
            NotificationRow(
                occurred_at=row.occurred_at,
                severity=row.severity.lower(),
                event=row.event_type_name,
                object_name=row.object_name or "—",
                is_read=row.is_acknowledged,
            )
            for row in self._live_view()[:5]
        )
        notifications = (*live_notifications, *base_notifications)[:8]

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
        previous = detail.control_state_code
        self._state_override[object_id] = ("MANUAL", now)
        for decision in detail.decisions:
            if decision.decision_status_code == _PENDING:
                self._patches[decision.control_decision_id] = {"decision_status_code": "CANCELLED"}
        self._overview_text[object_id] = "Ручное управление"
        self._next_proposal.pop(object_id, None)
        self._push_event(object_id, "info", "Перехват управления оператором")
        self._push_change(object_id, previous, "MANUAL", "OPERATOR_TAKEOVER", note)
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
        self._push_change(object_id, "MANUAL", "DECISION_SUPPORT", "OPERATOR_RETURN", note)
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

    # Журнал событий
    def object_options(self) -> tuple[ObjectOption, ...]:
        return tuple(ObjectOption(spec[0], spec[1], spec[2]) for spec in _OBJECTS)

    def list_events(self, event_filter: EventFilter) -> tuple[EventRow, ...]:
        rows = [row for row in self._all_events() if _event_matches(row, event_filter)]
        rows.sort(key=lambda r: (r.occurred_at, r.event_log_id), reverse=True)
        return tuple(rows[: event_filter.limit])

    def acknowledge_events(self, event_ids: tuple[int, ...]) -> ActionResult:
        known = {row.event_log_id: row for row in self._all_events()}
        requested = list(dict.fromkeys(event_ids))
        if not requested:
            return ActionResult(False, "Не выбрано ни одного события.")
        pending = [i for i in requested if i in known and not known[i].is_acknowledged]
        if not pending:
            if any(i not in known for i in requested):
                return ActionResult(False, "Выбранные события не найдены.")
            return ActionResult(False, "Выбранные события уже приняты.")
        moment = _now()
        for event_id in pending:
            self._ack[event_id] = (_DEMO_USER_NAME, moment)
        return ActionResult(True, f"Принято событий: {len(pending)}.")

    def list_decision_log(self, event_filter: EventFilter) -> tuple[DecisionLogRow, ...]:
        rows: list[DecisionLogRow] = []
        for option in self.object_options():
            if event_filter.traffic_object_id not in (None, option.object_id):
                continue
            detail = self.object_detail(option.object_id)
            if detail is None:
                continue
            numbers = {p.phase_id: p.phase_no for p in detail.signal_program.phases}
            for decision in detail.decisions:
                if not _in_period(decision.created_at, event_filter):
                    continue
                greens = " · ".join(
                    f"Ф{numbers.get(p.phase_id, p.sequence_no)} {p.green_s}"
                    for p in sorted(decision.phases, key=lambda p: p.sequence_no)
                )
                rows.append(DecisionLogRow(
                    control_decision_id=decision.control_decision_id,
                    created_at=decision.created_at,
                    traffic_object_id=option.object_id,
                    object_name=option.short_name,
                    control_method_code=decision.control_method_code,
                    decision_status_code=decision.decision_status_code,
                    phases_text=greens or "—",
                    decided_by_name=_DEMO_USER_NAME if decision.decided_by is not None else "Система",
                    command_status_code="EXECUTED" if decision.decision_status_code == "SENT" else None,
                    note=_decision_log_note(decision),
                ))
        rows.sort(key=lambda r: (r.created_at, r.control_decision_id), reverse=True)
        return tuple(rows[: event_filter.limit])

    def list_state_changes(self, event_filter: EventFilter) -> tuple[StateChangeRow, ...]:
        t0 = self._t0
        rows = [
            StateChangeRow(
                state_change_id=index,
                changed_at=t0 - timedelta(minutes=minutes),
                traffic_object_id=object_id,
                object_name=_OBJECT_BY_ID[object_id][2],
                from_state_code=from_code,
                to_state_code=to_code,
                reason_code=reason,
                user_name=user or "Система",
                note=note,
            )
            for index, (minutes, object_id, from_code, to_code, reason, user, note)
            in enumerate(_CHANGE_SEED, start=1)
        ]
        rows.extend(self._live_changes)
        rows = [
            row for row in rows
            if _in_period(row.changed_at, event_filter)
            and event_filter.traffic_object_id in (None, row.traffic_object_id)
        ]
        rows.sort(key=lambda r: (r.changed_at, r.state_change_id), reverse=True)
        return tuple(rows[: event_filter.limit])

    # Отчёты
    def build_report(self, params: ReportParams) -> ReportResult:
        days = max((params.date_to - params.date_from).days + 1, 1)
        metrics = set(params.metrics)
        selected = [o for o in self.object_options() if o.object_id in params.object_ids]
        selected_ids = {o.object_id for o in selected}

        rows: list[ReportRow] = []
        series: list[WaitSeries] = []
        for option in selected:
            oid = option.object_id
            rng = random.Random(f"{oid}:{params.date_from.isoformat()}:{params.date_to.isoformat()}")

            waits = _report_waits(oid, days, rng)
            avg_wait = round(sum(waits) / len(waits), 1) if REPORT_QUEUES in metrics else None
            max_queue = (
                float(round(_REPORT_QUEUE[oid] * (1 + 0.04 * min(days - 1, 5))))
                if REPORT_QUEUES in metrics else None
            )
            if REPORT_QUEUES in metrics:
                series.append(WaitSeries(option.short_name, tuple(waits)))

            accepted = rejected = None
            if REPORT_DECISIONS in metrics:
                factor = 1.0 if days == 1 else rng.uniform(0.9, 1.1)
                accepted = round(_REPORT_ACCEPTED[oid] * days * factor)
                rejected = round(_REPORT_REJECTED[oid] * days * factor)

            auto_share = None
            if REPORT_MODES in metrics:
                share = _REPORT_AUTO[oid] + (0.0 if days == 1 else rng.uniform(-3.0, 3.0))
                auto_share = round(max(0.0, min(100.0, share)), 1)

            rows.append(ReportRow(
                object_id=oid,
                name=option.name,
                short_name=option.short_name,
                avg_wait_s=avg_wait,
                max_queue_m=max_queue,
                accepted=accepted,
                rejected=rejected,
                auto_share_pct=auto_share,
            ))

        waits_known = [r.avg_wait_s for r in rows if r.avg_wait_s is not None]
        queues_known = [r.max_queue_m for r in rows if r.max_queue_m is not None]
        critical = sum(
            1
            for event in self._all_events()
            if event.severity == "CRITICAL"
            and event.traffic_object_id in selected_ids
            and params.date_from <= event.occurred_at.date() <= params.date_to
        )
        kpi = ReportKpi(
            avg_wait_s=round(sum(waits_known) / len(waits_known), 1) if waits_known else None,
            max_queue_m=max(queues_known) if queues_known else None,
            accepted=sum(r.accepted for r in rows if r.accepted is not None) if REPORT_DECISIONS in metrics else None,
            rejected=sum(r.rejected for r in rows if r.rejected is not None) if REPORT_DECISIONS in metrics else None,
            critical_events=critical,
        )
        return ReportResult(
            generated_at=_now(),
            params=params,
            kpi=kpi,
            hour_labels=tuple(f"{hour:02d}" for hour in range(24)),
            wait_series=tuple(series),
            rows=tuple(rows),
        )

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
        changes: dict[str, Any] = {}
        safety = self._safety.get(oid)
        if safety is not None:
            changes["safety_limit"] = SafetyLimitRead(
                safety.max_wait_s, safety.min_cycle_s, safety.max_cycle_s,
                safety.max_observation_age_s, safety.min_data_confidence, oid,
            )
        if self._net_cfg[oid].name != _OBJECT_BY_ID[oid][1]:
            changes["name"] = self._net_cfg[oid].name
        if self._net_cfg[oid].complex_name != _COMPLEX_BY_OBJECT[oid]:
            changes["traffic_complex_name"] = self._net_cfg[oid].complex_name
        return replace(
            detail,
            control_state_code=state,
            state_changed_at=changed_at,
            decisions=decisions,
            **changes,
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
        self._event_serial += 1
        self._live_events.insert(0, EventRow(
            event_log_id=_LIVE_ID_BASE + self._event_serial,
            occurred_at=_now(),
            event_type_code=_LIVE_EVENT_CODES.get(event, "STATE_CHANGED"),
            event_type_name=event,
            severity=severity.upper(),
            traffic_object_id=object_id,
            object_name=_OBJECT_BY_ID[object_id][2],
            details=f"Выполнил: {_DEMO_USER_NAME}",
            acknowledged_by=None,
            acknowledged_by_name=None,
            acknowledged_at=None,
        ))

    def _push_change(self, object_id: int, from_code: str, to_code: str,
                     reason: str, note: str | None, user: str = _DEMO_USER_NAME) -> None:
        self._change_serial += 1
        self._live_changes.insert(0, StateChangeRow(
            state_change_id=_LIVE_ID_BASE + self._change_serial,
            changed_at=_now(),
            traffic_object_id=object_id,
            object_name=_OBJECT_BY_ID[object_id][2],
            from_state_code=from_code,
            to_state_code=to_code,
            reason_code=reason,
            user_name=user,
            note=note,
        ))

    # Пользователи
    def list_users(self) -> tuple[UserRow, ...]:
        return tuple(sorted(self._users.values(), key=lambda u: u.login))

    def create_user(self, request: UserCreateRequest) -> ActionResult:
        login = request.login.strip()
        if any(u.login.lower() == login.lower() for u in self._users.values()):
            return ActionResult(False, "Пользователь с таким логином уже существует.")
        problem = _check_user_fields(request.full_name, request.roles, request.password, required=True)
        if problem:
            return ActionResult(False, problem)
        uid = max(self._users, default=0) + 1
        self._users[uid] = UserRow(
            uid, login, request.full_name.strip(), _sorted_roles(request.roles), False, None,
            tuple(sorted(request.object_ids)) if "OPERATOR" in request.roles else (),
        )
        return ActionResult(True, f"Учётная запись «{login}» создана.")

    def update_user(self, app_user_id: int, request: UserUpdateRequest) -> ActionResult:
        user = self._users.get(app_user_id)
        if user is None:
            return ActionResult(False, "Пользователь не найден.")
        full_name = user.full_name if request.full_name is None else request.full_name
        roles = user.roles if request.roles is None else request.roles
        problem = _check_user_fields(full_name, roles, request.password, required=False)
        if problem:
            return ActionResult(False, problem)
        if request.is_blocked and "ADMIN" in user.roles and not any(
            u.app_user_id != app_user_id and "ADMIN" in u.roles and not u.is_blocked
            for u in self._users.values()
        ):
            return ActionResult(False, "Нельзя заблокировать последнего активного администратора.")
        objects = user.object_ids if request.object_ids is None else tuple(sorted(request.object_ids))
        self._users[app_user_id] = replace(
            user,
            full_name=full_name.strip(),
            roles=_sorted_roles(roles),
            is_blocked=user.is_blocked if request.is_blocked is None else request.is_blocked,
            object_ids=objects if "OPERATOR" in roles else (),
        )
        if request.is_blocked is not None:
            return ActionResult(True, "Учётная запись заблокирована." if request.is_blocked
                                else "Учётная запись разблокирована.")
        return ActionResult(True, "Изменения сохранены.")

    # Допуск
    def _state_of(self, object_id: int) -> str:
        return self._state_override.get(object_id, (_OBJECT_BY_ID[object_id][3], self._t0))[0]

    def list_admissions(self) -> tuple[AdmissionRow, ...]:
        rows = []
        for oid, name, short, *_rest in _OBJECTS:
            run = _EVAL_RUNS.get(oid)
            admission = self._admissions.get(oid)
            rows.append(AdmissionRow(
                object_id=oid, name=name, short_name=short,
                control_state=self._state_of(oid),
                is_covered=oid not in self._uncovered,
                run_id=run[0] if run else None,
                run_finished_at=self._t0 - timedelta(minutes=run[1]) if run else None,
                admitted_at=admission[1] if admission else None,
                admitted_by_name=admission[2] if admission else None,
                revoked_at=admission[3] if admission else None,
            ))
        return tuple(rows)

    def _admission_of(self, object_id: int) -> AdmissionRow | None:
        return next((r for r in self.list_admissions() if r.object_id == object_id), None)

    def admit_object(self, object_id: int) -> ActionResult:
        row = self._admission_of(object_id)
        if row is None:
            return ActionResult(False, "Объект не найден.")
        if not row.is_covered:
            return ActionResult(False, "Объект вне зоны покрытия системы.")
        if row.run_id is None:
            return ActionResult(False, "Нет завершённого запуска оценки в SUMO.")
        if row.is_active:
            return ActionResult(False, "Допуск уже действует.")
        if row.control_state == "MANUAL":
            return ActionResult(False, "Объект на ручном управлении: сначала верните его оператору в режим поддержки решений.")
        now = _now()
        self._admissions[object_id] = (row.run_id, now, _ADMIN_NAME, None)
        self._state_override[object_id] = ("AUTOMATED", now)
        self._push_change(object_id, row.control_state, "AUTOMATED", "ADMIN_ADMISSION",
                          f"Допуск на основании запуска оценки № {row.run_id}", _ADMIN_NAME)
        return ActionResult(True, "Объект допущен к автоматизированному режиму.")

    def revoke_admission(self, object_id: int) -> ActionResult:
        row = self._admission_of(object_id)
        if row is None or not row.is_active:
            return ActionResult(False, "Действующего допуска нет.")
        now = _now()
        run, admitted_at, admitted_by, _ = self._admissions[object_id]
        self._admissions[object_id] = (run, admitted_at, admitted_by, now)
        self._state_override[object_id] = ("DECISION_SUPPORT", now)
        self._push_change(object_id, row.control_state, "DECISION_SUPPORT", "ADMIN_REVOCATION",
                          "Допуск отозван", _ADMIN_NAME)
        return ActionResult(True, "Допуск отозван, объект переведён в режим поддержки решений.")

    def set_decision_support(self, object_id: int) -> ActionResult:
        row = self._admission_of(object_id)
        if row is None:
            return ActionResult(False, "Объект не найден.")
        if not row.is_covered:
            return ActionResult(False, "Объект вне зоны покрытия системы.")
        if row.control_state == "DECISION_SUPPORT":
            return ActionResult(False, "Объект уже в режиме поддержки решений.")
        if row.is_active:
            return ActionResult(False, "Сначала отзовите допуск к автоматизированному режиму.")
        self._state_override[object_id] = ("DECISION_SUPPORT", _now())
        self._push_change(object_id, row.control_state, "DECISION_SUPPORT", "ADMIN_SET", None, _ADMIN_NAME)
        return ActionResult(True, "Установлен режим поддержки принятия решений.")

    # Конфигурация сети
    def complex_names(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(_COMPLEX_BY_OBJECT.values()))

    def list_network_objects(self) -> tuple[NetworkObjectRow, ...]:
        return tuple(self._net_cfg[row[0]] for row in _OBJECTS)

    def update_network_object(self, object_id: int, update: NetworkObjectUpdate) -> ActionResult:
        row = self._net_cfg.get(object_id)
        if row is None:
            return ActionResult(False, "Объект не найден.")
        name = update.name.strip()
        if not name or len(name) > 100:
            return ActionResult(False, "Название объекта: от 1 до 100 символов.")
        if update.command_ttl_s <= 0:
            return ActionResult(False, "Срок действия команды должен быть больше нуля.")
        if update.complex_name is not None and update.complex_name not in self.complex_names():
            return ActionResult(False, "Светофорный комплекс не найден.")
        sources = tuple(replace(src, is_active=src.name in update.active_sources) for src in row.sources)
        if update.is_controllable and not any(src.is_active for src in sources):
            return ActionResult(False, "Нельзя включить управляемость: нет ни одного активного источника наблюдений.")
        if not update.is_controllable and row.is_controllable:
            admission = self._admissions.get(object_id)
            if admission is not None and admission[3] is None:
                return ActionResult(False, "Объект допущен к автоматизированному режиму: сначала отзовите допуск.")
        self._net_cfg[object_id] = replace(
            row, name=name, complex_name=update.complex_name, is_controllable=update.is_controllable,
            controller_endpoint=update.controller_endpoint.strip(), command_ttl_s=update.command_ttl_s,
            sources=sources,
        )
        (self._uncovered.discard if update.is_controllable else self._uncovered.add)(object_id)
        return ActionResult(True, "Конфигурация объекта сохранена.")

    # Ограничения безопасности
    def _program_cycle(self, object_id: int) -> int:
        detail = _build_object_detail(object_id, self._seed)
        if detail is None:
            return 0
        return sum(p.default_green_s + p.yellow_s + p.all_red_s for p in detail.signal_program.phases)

    def list_safety_limits(self) -> tuple[SafetyRow, ...]:
        rows = []
        for oid, name, short, *_rest in _OBJECTS:
            limit = self._safety.get(oid) or SafetyUpdate(*_SAFETY_DEFAULT)
            rows.append(SafetyRow(
                oid, name, short, limit.max_wait_s, limit.min_cycle_s, limit.max_cycle_s,
                limit.max_observation_age_s, limit.min_data_confidence, self._program_cycle(oid),
            ))
        return tuple(rows)

    def update_safety_limit(self, object_id: int, update: SafetyUpdate) -> ActionResult:
        if object_id not in _OBJECT_BY_ID:
            return ActionResult(False, "Объект не найден.")
        if min(update.max_wait_s, update.min_cycle_s, update.max_cycle_s, update.max_observation_age_s) <= 0:
            return ActionResult(False, "Временные параметры должны быть больше нуля.")
        if update.max_cycle_s < update.min_cycle_s:
            return ActionResult(False, "Максимальный цикл не может быть меньше минимального.")
        if not 0.0 <= update.min_data_confidence <= 1.0:
            return ActionResult(False, "Порог достоверности должен быть в диапазоне от 0 до 1.")
        cycle = self._program_cycle(object_id)
        if not update.min_cycle_s <= cycle <= update.max_cycle_s:
            return ActionResult(
                False, f"Действующая программа (цикл {cycle} с) не укладывается в диапазон "
                       f"{update.min_cycle_s}–{update.max_cycle_s} с.",
            )
        old = self._safety.get(object_id) or SafetyUpdate(*_SAFETY_DEFAULT)
        labels = (
            ("Предельное время ожидания, с", "max_wait_s"),
            ("Минимальный цикл, с", "min_cycle_s"),
            ("Максимальный цикл, с", "max_cycle_s"),
            ("Предельный возраст наблюдения, с", "max_observation_age_s"),
            ("Порог достоверности данных", "min_data_confidence"),
        )
        changed = [(t, getattr(old, f), getattr(update, f)) for t, f in labels if getattr(old, f) != getattr(update, f)]
        if not changed:
            return ActionResult(False, "Значения не изменились.")
        self._safety[object_id] = update
        for title, before, after in changed:
            self._param_changes.insert(0, ParameterChangeRow(
                _LIVE_ID_BASE + len(self._param_changes) + 1, _now(), object_id, _OBJECT_BY_ID[object_id][2],
                title, str(before), str(after), _ADMIN_NAME,
            ))
        self._push_event(object_id, "info", "Изменены параметры ограничений")
        return ActionResult(True, "Ограничения безопасности сохранены, изменение записано в журнал.")

    def list_parameter_changes(self) -> tuple[ParameterChangeRow, ...]:
        return tuple(sorted(self._param_changes, key=lambda r: r.changed_at, reverse=True))

    def _live_view(self) -> list[EventRow]:
        return [_with_ack(row, self._ack.get(row.event_log_id)) for row in self._live_events]

    def _all_events(self) -> list[EventRow]:
        rows: list[EventRow] = []
        for index, seed in enumerate(_EVENT_SEED, start=1):
            rows.append(_with_ack(_seed_event(index, self._t0, seed), self._ack.get(index)))
        rows.extend(self._live_view())
        return rows

def _now() -> datetime:
    return datetime.now().replace(microsecond=0)

_EVENT_TYPES = {
    "LOGIN_SUCCESS": ("Успешный вход", "INFO"),
    "LOGIN_FAILED": ("Неудачная попытка входа", "WARNING"),
    "USER_CHANGED": ("Изменение учётной записи", "INFO"),
    "PARAMETER_CHANGED": ("Изменение параметров", "INFO"),
    "STATE_CHANGED": ("Смена состояния объекта", "INFO"),
    "DECISION_APPLIED": ("Применено решение в автоматизированном режиме", "INFO"),
    "DECISION_REJECTED": ("Решение отклонено", "WARNING"),
    "DATA_UNRELIABLE": ("Недостоверные данные наблюдения", "WARNING"),
    "SOURCE_FAILURE": ("Отказ источника наблюдений", "CRITICAL"),
    "CONTROLLER_LINK_LOST": ("Потеря связи с контроллером", "CRITICAL"),
    "FALLBACK_TO_CLASSIC": ("Переход на классический режим", "CRITICAL"),
    "INCIDENT_SUSPECTED": ("Подозрение на происшествие", "WARNING"),
    "PROCESS_FAILURE": ("Сбой процесса серверной части", "CRITICAL"),
    "SIMULATION_FINISHED": ("Завершён запуск моделирования", "INFO"),
}

_LIVE_EVENT_CODES = {
    "Решение подтверждено оператором": "DECISION_APPLIED",
    "Решение отклонено": "DECISION_REJECTED",
    "Перехват управления оператором": "STATE_CHANGED",
    "Возврат в режим поддержки принятия решений": "STATE_CHANGED",
    "Команда оператора передана контроллеру": "DECISION_APPLIED",
    "Изменены параметры ограничений": "PARAMETER_CHANGED",
}

_EVENT_SEED = (
    (3, "FALLBACK_TO_CLASSIC", 4,
     "Недостоверные данные наблюдения: объект переведён на классическую программу", None, 0),
    (9, "DATA_UNRELIABLE", 4, "Достоверность данных 41 % ниже порога 70 %", None, 0),
    (18, "INCIDENT_SUSPECTED", 5,
     "Подход 3, полоса 1: очередь 95 м не сокращается, возможна блокировка полосы", None, 0),
    (27, "DECISION_REJECTED", 2, "Оператор отклонил решение: не соответствует обстановке", None, 0),
    (41, "DECISION_APPLIED", 1,
     "Метод DQL со сдвигом ASCT: решение передано контроллеру без подтверждения", _DEMO_USER_NAME, 2),
    (58, "STATE_CHANGED", 5,
     "Режим DECISION_SUPPORT -> MANUAL (перехват управления оператором)", _DEMO_USER_NAME, 3),
    (95, "SOURCE_FAILURE", 4, "Источник «Камера подхода 2» не отвечает более 30 с", None, 0),
    (140, "LOGIN_FAILED", None, "Неудачная попытка входа, логин: petrov", None, 0),
    (230, "PARAMETER_CHANGED", 3,
     "Изменены ограничения безопасности: предельное ожидание 120 с", _ADMIN_NAME, 5),
    (310, "DECISION_APPLIED", 6,
     "Метод ASCT: правила ASCT, решение передано контроллеру без подтверждения", None, 0),
    (420, "LOGIN_SUCCESS", None, "Вход в систему: ivanov", _DEMO_USER_NAME, 1),
    (1500, "DECISION_REJECTED", 2, "Оператор отклонил решение: цикл превышает допустимый", _DEMO_USER_NAME, 4),
    (1700, "STATE_CHANGED", 2, "Режим CLASSIC -> DECISION_SUPPORT (ADMIN_SET)", _ADMIN_NAME, 1),
    (2900, "DATA_UNRELIABLE", 4, "Достоверность данных 52 % ниже порога 70 %", None, 0),
    (4000, "STATE_CHANGED", 1, "Режим DECISION_SUPPORT -> AUTOMATED (ADMIN_ADMISSION)", _ADMIN_NAME, 1),
    (4300, "INCIDENT_SUSPECTED", 3,
     "Подход 1, полоса 2: остановившееся транспортное средство", _DEMO_USER_NAME, 6),
    (5000, "STATE_CHANGED", 6, "Режим DECISION_SUPPORT -> AUTOMATED (ADMIN_ADMISSION)", _ADMIN_NAME, 2),
    (5800, "DECISION_APPLIED", 1,
     "Метод DQL со сдвигом ASCT: решение передано контроллеру без подтверждения", None, 0),
    (7200, "LOGIN_FAILED", None, "Неудачная попытка входа, логин: admin2", _ADMIN_NAME, 10),
    (8800, "SIMULATION_FINISHED", None,
     "Завершён запуск оценки № 4: среднее ожидание 21,4 с", _DEMO_USER_NAME, 30),
    (9000, "STATE_CHANGED", 1, "Режим AUTOMATED -> DECISION_SUPPORT (ADMIN_REVOCATION)", _ADMIN_NAME, 1),
    (11500, "PARAMETER_CHANGED", 1, "Изменены ограничения безопасности: цикл 40–120 с", _ADMIN_NAME, 3),
    (13000, "CONTROLLER_LINK_LOST", 5,
     "Контроллер не отвечает, объект переведён на классическую программу", _ADMIN_NAME, 12),
    (15000, "DECISION_REJECTED", 3, "Решение отклонено проверкой допустимости: временные параметры", None, 0),
    (19500, "DECISION_APPLIED", 6,
     "Метод DQL со сдвигом ASCT: решение передано контроллеру без подтверждения", None, 0),
    (26000, "PROCESS_FAILURE", None,
     "Процесс оперативного контура завершился с ошибкой и перезапущен", _ADMIN_NAME, 20),
    (31000, "USER_CHANGED", None, "Создана учётная запись petrov, роль: OPERATOR", _ADMIN_NAME, 1),
    (35000, "FALLBACK_TO_CLASSIC", 4,
     "Недостоверные данные наблюдения: объект переведён на классическую программу", _ADMIN_NAME, 8),
)

_USER_SEED = {
    1: (UserRow(1, "ivanov", "Иванов И. И.", ("OPERATOR",), False, None, (1, 2, 3, 5)), 20),
    2: (UserRow(2, "smirnov", "Смирнов П. А.", ("ADMIN",), False, None, ()), 95),
    3: (UserRow(3, "petrova", "Петрова А. С.", ("OPERATOR",), False, None, (4, 6)), 1500),
    4: (UserRow(4, "sidorov", "Сидоров К. Л.", ("RESEARCHER",), False, None, ()), 4300),
    5: (UserRow(5, "kuznetsov", "Кузнецов Д. В.", ("OPERATOR", "RESEARCHER"), True, None, (2,)), 20000),
}

_EVAL_RUNS = {1: (4, 4300), 2: (7, 2900), 5: (9, 1200), 6: (4, 4300)}
_ADMISSION_SEED = {1: (4, 4000), 6: (4, 5000)}
_UNCOVERED = {4}

def _sorted_roles(roles: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(code for code in ROLE_CODES if code in roles)

def _check_user_fields(full_name: str, roles: tuple[str, ...], password: str | None,
                       required: bool) -> str | None:
    if not full_name.strip():
        return "Укажите ФИО."
    if not roles:
        return "Выберите хотя бы одну роль."
    if (required or password) and len(password or "") < 8:
        return "Пароль должен содержать не менее 8 символов."
    return None

_NETWORK_SEED = {
    1: ("SUMO", "sumo://tls-1", 30, (("Источник SUMO", "SUMO", True), ("Камера К-1", "CAMERA", True))),
    2: ("SUMO", "sumo://tls-2", 30, (("Источник SUMO", "SUMO", True), ("Камера К-2", "CAMERA", True))),
    3: ("SUMO", "sumo://tls-3", 30, (("Источник SUMO", "SUMO", True),)),
    4: ("FIELD", "10.20.4.14:502", 20, (("Камера К-4", "CAMERA", False),)),
    5: ("SUMO", "sumo://tls-5", 30, (("Источник SUMO", "SUMO", True), ("Радар Р-5", "RADAR", True))),
    6: ("SUMO", "sumo://tls-6", 30, (("Источник SUMO", "SUMO", True), ("Камера К-6", "CAMERA", True))),
}

_SAFETY_DEFAULT = (120, 40, 120, 10, 0.7)
# минут назад, объект, параметр, было, стало
_PARAM_SEED = (
    (2600, 2, "Предельное время ожидания, с", "90", "120"),
    (7200, 5, "Предельный возраст наблюдения, с", "15", "10"),
    (14400, 1, "Порог достоверности данных", "0.6", "0.7"),
)

_CHANGE_SEED = (
    (3, 4, "DECISION_SUPPORT", "CLASSIC", "DATA_FAILURE", None, "Недостоверные данные наблюдения"),
    (58, 5, "DECISION_SUPPORT", "MANUAL", "OPERATOR_TAKEOVER", _DEMO_USER_NAME,
     "Перехват управления оператором"),
    (1700, 2, "CLASSIC", "DECISION_SUPPORT", "ADMIN_SET", _ADMIN_NAME, None),
    (4000, 1, "DECISION_SUPPORT", "AUTOMATED", "ADMIN_ADMISSION", _ADMIN_NAME,
     "Допуск на основании запуска оценки № 4"),
    (5000, 6, "DECISION_SUPPORT", "AUTOMATED", "ADMIN_ADMISSION", _ADMIN_NAME,
     "Допуск на основании запуска оценки № 4"),
    (9000, 1, "AUTOMATED", "DECISION_SUPPORT", "ADMIN_REVOCATION", _ADMIN_NAME, "Допуск отозван"),
    (12900, 5, "CLASSIC", "DECISION_SUPPORT", "ADMIN_SET", _ADMIN_NAME, None),
    (13000, 5, "DECISION_SUPPORT", "CLASSIC", "LINK_LOST", None, "Потеря связи с контроллером"),
    (34000, 4, "CLASSIC", "DECISION_SUPPORT", "ADMIN_SET", _ADMIN_NAME, None),
    (35000, 4, "DECISION_SUPPORT", "CLASSIC", "DATA_FAILURE", None, "Недостоверные данные наблюдения"),
)

def _seed_event(index: int, t0: datetime, seed: tuple) -> EventRow:
    minutes, code, object_id, details, ack_by, ack_after = seed
    name, severity = _EVENT_TYPES[code]
    occurred = t0 - timedelta(minutes=minutes)
    return EventRow(
        event_log_id=index,
        occurred_at=occurred,
        event_type_code=code,
        event_type_name=name,
        severity=severity,
        traffic_object_id=object_id,
        object_name=_OBJECT_BY_ID[object_id][2] if object_id is not None else None,
        details=details,
        acknowledged_by=_USER_IDS.get(ack_by) if ack_by else None,
        acknowledged_by_name=ack_by,
        acknowledged_at=occurred + timedelta(minutes=ack_after) if ack_by else None,
    )

def _with_ack(row: EventRow, ack: tuple[str, datetime] | None) -> EventRow:
    if ack is None:
        return row
    name, moment = ack
    return replace(
        row,
        acknowledged_by=_USER_IDS.get(name),
        acknowledged_by_name=name,
        acknowledged_at=moment,
    )

def _in_period(moment: datetime, event_filter: EventFilter) -> bool:
    if event_filter.date_from is not None and moment < event_filter.date_from:
        return False
    if event_filter.date_to is not None and moment > event_filter.date_to:
        return False
    return True

def _event_matches(row: EventRow, event_filter: EventFilter) -> bool:
    if not _in_period(row.occurred_at, event_filter):
        return False
    if event_filter.traffic_object_id is not None and row.traffic_object_id != event_filter.traffic_object_id:
        return False
    if event_filter.severity is not None and row.severity != event_filter.severity:
        return False
    if event_filter.only_unacknowledged and row.is_acknowledged:
        return False
    return True

def _decision_log_note(decision: ControlDecisionRead) -> str:
    if decision.reject_reason:
        return decision.reject_reason
    if decision.decision_status_code == _PENDING:
        return "Ожидает решения оператора"
    if decision.decision_status_code == "SENT" and decision.decided_by is None:
        return "Передано без участия оператора"
    return "—"

_REPORT_WAIT = {1: 21.0, 2: 31.0, 3: 17.0, 4: 14.0, 5: 41.0, 6: 20.0}
_REPORT_QUEUE = {1: 38.0, 2: 62.0, 3: 24.0, 4: 17.0, 5: 55.0, 6: 41.0}
_REPORT_ACCEPTED = {1: 3, 2: 2, 3: 2, 4: 1, 5: 2, 6: 4}
_REPORT_REJECTED = {1: 1, 2: 1, 3: 0, 4: 0, 5: 0, 6: 1}
_REPORT_AUTO = {1: 78.0, 2: 12.0, 3: 8.0, 4: 0.0, 5: 5.0, 6: 61.0}

def _hour_profile(hour: int) -> float:
    middle = hour + 0.5
    morning = math.exp(-(((middle - 8.0) / 2.0) ** 2))
    evening = math.exp(-(((middle - 17.5) / 2.5) ** 2))
    return 0.35 + morning + 0.9 * evening

_PROFILE = tuple(_hour_profile(hour) for hour in range(24))
_WAIT_SHAPE = tuple(value / (sum(_PROFILE) / 24) for value in _PROFILE)

def _report_waits(object_id: int, days: int, rng: random.Random) -> list[float]:
    base = _REPORT_WAIT[object_id]
    factor = 1.0 if days == 1 else rng.uniform(0.94, 1.06)
    raw = [base * _WAIT_SHAPE[hour] * (1 + rng.uniform(-0.04, 0.04)) for hour in range(24)]
    scale = base * factor / (sum(raw) / 24)
    return [round(value * scale, 1) for value in raw]

QueueSeries = WaitSeries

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


class DataProvider(
    OverviewProvider,
    ObjectDetailProvider,
    ControlActions,
    EventsProvider,
    ReportsProvider,
    UsersProvider,
    AdmissionsProvider,
    NetworkConfigProvider,
    SafetyProvider,
    Protocol,
):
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