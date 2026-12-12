from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol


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

def _clamp(value: float, low: int, high: int) -> int:
    return int(max(low, min(high, round(value))))

class MockDataProvider:
    def __init__(self, seed: int | None = None) -> None:
        self._seed = seed

    def snapshot(self) -> OverviewSnapshot:
        now = datetime.now().replace(microsecond=0)
        seed = self._seed if self._seed is not None else int(time.time() // 5)
        rng = random.Random(seed)

        objects: list[ObjectRow] = []
        nodes: list[NetworkNode] = []
        loads: dict[int, int] = {}
        short_names: dict[int, str] = {}
        for oid, name, short, state, data_ok, queue, decision, x, y, load in _OBJECTS:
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

        notifications = tuple(
            NotificationRow(
                occurred_at=now - timedelta(minutes=minutes),
                severity=severity,
                event=event,
                object_name=short_names[object_id],
                is_read=not unread,
            )
            for minutes, severity, event, object_id, unread in _NOTIFICATIONS
        )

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

    def object_detail(self, object_id: int) -> TrafficObjectDetail | None:
        """Подробные данные светофорного объекта для экрана S04."""
        return _build_object_detail(object_id, self._seed)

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

@dataclass(frozen=True)
class DecisionPhaseRead:
    sequence_no: int
    phase_id: int
    green_s: int

@dataclass(frozen=True)
class DecisionValidationRead:
    validation_check_code: str
    passed: bool
    is_blocking: bool
    details: str | None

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

class ObjectDetailProvider(Protocol):
    def object_detail(self, object_id: int) -> TrafficObjectDetail | None: ...

class DataProvider(OverviewProvider, ObjectDetailProvider, Protocol):
    """Полный поставщик данных клиента."""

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
        PhaseRead(oid * 10 + 1, 1, "Север–Юг", 10, green_ns, 60, 3, 2, (groups[1], groups[3])),
        PhaseRead(oid * 10 + 2, 2, "Запад–Восток", 10, green_ew, 60, 3, 2, (groups[2], groups[4])),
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
        first = "AWAITING_CONFIRMATION" if oid == 2 else "CONFIRMED"
        plan = [(first, "DQL"), ("REJECTED_BY_OPERATOR", "ASCT"), ("CONFIRMED", "DQL"),
                ("CONFIRMED", "DQL"), ("REJECTED_BY_VALIDATION", "DQL"), ("CONFIRMED", "ASCT")]
    elif state == "MANUAL":
        plan = [("SENT", "MANUAL"), ("SENT", "MANUAL"), ("CONFIRMED", "DQL"), ("CONFIRMED", "ASCT")]
    else:
        plan = [("SENT", "CLASSIC"), ("CANCELLED", "DQL")]

    arbitration = {"DQL": "DQL_WITH_ASCT_OFFSET", "ASCT": "ASCT_RULES",
                   "CLASSIC": "CLASSIC_FALLBACK", "MANUAL": "OPERATOR_COMMAND"}
    checks = ("TIMING", "TOPOLOGY", "APPLICABILITY")
    result: list[ControlDecisionRead] = []
    for index, (status, method) in enumerate(plan):
        created = anchor - timedelta(seconds=25 + index * 95 + oid * 7)
        by_operator = status in ("CONFIRMED", "REJECTED_BY_OPERATOR") or method == "MANUAL"
        decided_at = None if status == "AWAITING_CONFIRMATION" or not by_operator \
            else created + timedelta(seconds=8 + index)
        phases = []
        for number, phase in enumerate(program.phases, start=1):
            delta = 0 if method == "CLASSIC" else ((index * 3 + oid + number) % 9) - 4
            green = max(phase.min_green_s, min(phase.max_green_s, phase.default_green_s + delta))
            phases.append(DecisionPhaseRead(number, phase.phase_id, green))

        failed = status == "REJECTED_BY_VALIDATION"
        validations = tuple(
            DecisionValidationRead(
                code,
                passed=not (failed and code == "TIMING"),
                is_blocking=not (method == "MANUAL" and code != "TOPOLOGY"),
                details="Длительность зелёного фазы 2 меньше допустимого минимума"
                if failed and code == "TIMING" else None,
            )
            for code in checks
        )
        reject_reason = None
        if status == "REJECTED_BY_OPERATOR":
            reject_reason = "Отклонено оператором"
        elif failed:
            reject_reason = "Не пройдена проверка временных параметров"

        result.append(ControlDecisionRead(
            control_decision_id=oid * 100 + index + 1,
            traffic_object_id=oid,
            observed_at=None if method == "MANUAL" else created - timedelta(seconds=2),
            created_at=created,
            control_method_code=method,
            arbitration_rule_code=arbitration[method],
            decision_status_code=status,
            offset_s=(oid * 3) % 20 if method in ("DQL", "ASCT") else None,
            decided_by=1 if by_operator else None,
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
        safety_limit=SafetyLimitRead(120, 40, 120, 10, 0.7),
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
    )

_ANCHOR = datetime.now().replace(microsecond=0)