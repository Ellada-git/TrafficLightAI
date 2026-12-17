from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.application.control_service import load_state_locked
from src.server.application.notify import NotifyKind, notify
from src.server.operational.arbiter import ArbiterDecision
from src.server.operational.domain import ObjectObservation
from src.server.operational.state_estimator import StateVector
from src.shared.models import (
    ArbitrationRule,
    CommandStatus,
    ControlDecision,
    ControllerCommand,
    ControlMethod,
    ControlState,
    DecisionPhase,
    DecisionStatus,
    DecisionValidation,
    EventLog,
    EventType,
    LaneMeasurement,
    LaneMeasurementMix,
    ModeAdmission,
    ObjectState,
    ValidationCheck,
)
from src.shared.models.reference import VehicleType
from src.shared.schemas import (
    CommandStatusCode,
    ControlStateCode,
    DecisionStatusCode,
    EventTypeCode,
)

# Справочники
@dataclass(frozen=True)
class References:
    methods: dict[str, int]
    rules: dict[str, int]
    statuses: dict[str, int]
    checks: dict[str, int]
    command_statuses: dict[str, int]
    event_types: dict[str, int]
    vehicle_types: dict[str, int]

    def method_code(self, method_id: int) -> str:
        return _code_of(self.methods, method_id)

    def status_code(self, status_id: int) -> str:
        return _code_of(self.statuses, status_id)

def _code_of(mapping: dict[str, int], value: int) -> str:
    for code, key in mapping.items():
        if key == value:
            return code
    raise RuntimeError(f"Неизвестный идентификатор справочника: {value}")

async def load_references(session: AsyncSession) -> References:
    async def read(model: type) -> dict[str, int]:
        key = model.__mapper__.primary_key[0]
        rows = await session.execute(select(model.code, key))
        result = dict(rows.all())
        if not result:
            raise RuntimeError(
                f"Справочник {model.__tablename__} пуст: примените "
                "scripts/database/002_reference_data.sql"
            )
        return result

    return References(
        methods=await read(ControlMethod),
        rules=await read(ArbitrationRule),
        statuses=await read(DecisionStatus),
        checks=await read(ValidationCheck),
        command_statuses=await read(CommandStatus),
        event_types=await read(EventType),
        vehicle_types=await read(VehicleType),
    )

# Режим объекта
async def read_control_state(session: AsyncSession, object_id: int) -> ControlStateCode:
    code = await session.scalar(
        select(ControlState.code)
        .join(ObjectState, ObjectState.control_state_id == ControlState.control_state_id)
        .where(ObjectState.traffic_object_id == object_id)
    )
    return ControlStateCode(code) if code else ControlStateCode.CLASSIC

async def has_active_admission(session: AsyncSession, object_id: int) -> bool:
    found = await session.scalar(
        select(ModeAdmission.mode_admission_id).where(
            ModeAdmission.traffic_object_id == object_id,
            ModeAdmission.revoked_at.is_(None),
        )
    )
    return found is not None

# События
async def record_event(
    session: AsyncSession,
    refs: References,
    code: EventTypeCode,
    details: str,
    *,
    object_id: int | None = None,
    decision_id: int | None = None,
) -> None:
    event = EventLog(
        event_type_id=refs.event_types[code.value],
        traffic_object_id=object_id,
        control_decision_id=decision_id,
        details=details[:500],
    )
    session.add(event)
    await session.flush()
    await notify(session, NotifyKind.EVENT, event.event_log_id)

# Измерения
def _number(value: float, limit: float, digits: int = 1) -> Decimal:
    return Decimal(f"{min(max(value, 0.0), limit):.{digits}f}")

async def ensure_partitions(session: AsyncSession, today: date) -> None:
    following = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    for month in (today, following):
        await session.execute(
            text("SELECT create_measurement_partition(CAST(:month AS date))"),
            {"month": month},
        )

async def save_measurements(
    session: AsyncSession,
    refs: References,
    state: StateVector,
    observation: ObjectObservation,
) -> None:
    observed_at = state.observed_at
    rows = [
        {
            "lane_id": lane.lane_id,
            "observed_at": observed_at,
            "vehicle_count": lane.vehicle_count,
            "queued_vehicles": lane.queued_vehicles,
            "queue_length_m": _number(lane.queue_length_m, 999999.9),
            "mean_speed_kmh": None
            if lane.mean_speed_kmh is None
            else _number(lane.mean_speed_kmh, 9999.9),
            "density_veh_km": _number(lane.density_veh_km, 99999.9),
            "mean_wait_s": _number(lane.mean_wait_s, 999999.9),
            "is_congested": lane.is_congested,
            "data_confidence": _number(lane.data_confidence, 1.0, 2),
        }
        for lane in state.lanes
    ]
    if not rows:
        return
    await session.execute(insert(LaneMeasurement).values(rows).on_conflict_do_nothing())

    valid_lanes = {lane.lane_id for lane in state.lanes}
    mix = [
        {
            "lane_id": lane.lane_id,
            "observed_at": observed_at,
            "vehicle_type_id": refs.vehicle_types[code],
            "vehicle_count": count,
        }
        for lane in observation.lanes
        if lane.lane_id in valid_lanes
        for code, count in lane.vehicle_mix.items()
        if count > 0 and code in refs.vehicle_types
    ]
    if mix:
        await session.execute(insert(LaneMeasurementMix).values(mix).on_conflict_do_nothing())


# Решения
async def cancel_decisions(
    session: AsyncSession,
    refs: References,
    object_id: int,
    reason: str,
    statuses: tuple[DecisionStatusCode, ...],
    *,
    include_manual: bool = False,
) -> list[int]:
    query = (
        update(ControlDecision)
        .where(
            ControlDecision.traffic_object_id == object_id,
            ControlDecision.decision_status_id.in_(
                [refs.statuses[s.value] for s in statuses]
            ),
        )
        .values(
            decision_status_id=refs.statuses[DecisionStatusCode.CANCELLED.value],
            reject_reason=reason[:300],
        )
        .returning(ControlDecision.control_decision_id)
        .execution_options(synchronize_session=False)
    )
    if not include_manual:
        query = query.where(ControlDecision.control_method_id != refs.methods["MANUAL"])
    cancelled = list((await session.scalars(query)).all())
    for decision_id in cancelled:
        await notify(session, NotifyKind.DECISION, decision_id)
    return cancelled


async def cancel_decision(
    session: AsyncSession, refs: References, decision: ControlDecision, reason: str
) -> None:
    decision.decision_status_id = refs.statuses[DecisionStatusCode.CANCELLED.value]
    decision.reject_reason = reason[:300]
    await session.flush()
    await notify(session, NotifyKind.DECISION, decision.control_decision_id)


async def save_decision(
    session: AsyncSession,
    refs: References,
    object_id: int,
    observed_at: datetime | None,
    choice: ArbiterDecision,
    expected_state: ControlStateCode,
) -> int | None:
    if choice.plan is None or choice.rule is None or choice.report is None:
        return None
    _row, current = await load_state_locked(session, object_id)
    if current is not expected_state:
        return None
    status = (
        DecisionStatusCode.AWAITING_CONFIRMATION
        if current is ControlStateCode.DECISION_SUPPORT
        else DecisionStatusCode.CREATED
    )
    await cancel_decisions(
        session,
        refs,
        object_id,
        "Отменено: сформировано новое решение",
        (DecisionStatusCode.AWAITING_CONFIRMATION, DecisionStatusCode.CREATED),
    )

    plan = choice.plan
    decision = ControlDecision(
        traffic_object_id=object_id,
        observed_at=observed_at,
        control_method_id=refs.methods[plan.method.value],
        arbitration_rule_id=refs.rules[choice.rule.value],
        decision_status_id=refs.statuses[status.value],
        offset_s=plan.offset_s,
    )
    session.add(decision)
    await session.flush()
    decision_id = decision.control_decision_id

    session.add_all(
        DecisionPhase(
            control_decision_id=decision_id,
            sequence_no=item.sequence_no,
            phase_id=item.phase_id,
            green_s=item.green_s,
        )
        for item in plan.phases
    )
    session.add_all(
        DecisionValidation(
            control_decision_id=decision_id,
            validation_check_id=refs.checks[item.validation_check.value],
            passed=item.passed,
            is_blocking=item.is_blocking,
            details=item.details,
        )
        for item in choice.report.items
    )
    await session.flush()

    # Варианты, отклонённые проверкой, не хранятся решениями - только в журнале.
    rejected = [n for n in choice.notes if "Нарушение:" in n or "Предупреждение:" in n]
    if rejected:
        await record_event(
            session,
            refs,
            EventTypeCode.DECISION_REJECTED,
            "; ".join(rejected),
            object_id=object_id,
            decision_id=decision_id,
        )
    await notify(session, NotifyKind.DECISION, decision_id)
    return decision_id


async def pending_decision_ids(
    session: AsyncSession, refs: References, object_ids: list[int]
) -> list[tuple[int, int]]:
    rows = await session.execute(
        select(ControlDecision.control_decision_id, ControlDecision.traffic_object_id)
        .where(
            ControlDecision.traffic_object_id.in_(object_ids),
            ControlDecision.decision_status_id
            == refs.statuses[DecisionStatusCode.CONFIRMED.value],
        )
        .order_by(ControlDecision.control_decision_id)
    )
    return [tuple(row) for row in rows.all()]


# Команды контроллеру
async def create_command(
    session: AsyncSession,
    refs: References,
    decision: ControlDecision,
    road_controller_id: int,
    ttl_s: int,
) -> int:
    now = datetime.now(UTC)
    command = ControllerCommand(
        control_decision_id=decision.control_decision_id,
        road_controller_id=road_controller_id,
        command_status_id=refs.command_statuses[CommandStatusCode.SENT.value],
        sent_at=now,
        valid_until=now + timedelta(seconds=ttl_s),
    )
    session.add(command)
    decision.decision_status_id = refs.statuses[DecisionStatusCode.SENT.value]
    await session.flush()
    await notify(session, NotifyKind.COMMAND, command.controller_command_id)
    await notify(session, NotifyKind.DECISION, decision.control_decision_id)
    return command.controller_command_id

async def finish_command(
    session: AsyncSession,
    refs: References,
    command_id: int,
    status: CommandStatusCode,
    message: str,
) -> None:
    values: dict[str, object] = {
        "command_status_id": refs.command_statuses[status.value],
        "result_message": message[:300],
    }
    if status is CommandStatusCode.EXECUTED:
        values["executed_at"] = datetime.now(UTC)
    await session.execute(
        update(ControllerCommand)
        .where(ControllerCommand.controller_command_id == command_id)
        .values(**values)
    )
    await notify(session, NotifyKind.COMMAND, command_id)

async def expire_commands(session: AsyncSession, refs: References) -> list[int]:
    expired = list((await session.scalars(
        update(ControllerCommand)
        .where(
            ControllerCommand.command_status_id
            == refs.command_statuses[CommandStatusCode.SENT.value],
            ControllerCommand.valid_until <= datetime.now(UTC),
        )
        .values(
            command_status_id=refs.command_statuses[CommandStatusCode.TIMED_OUT.value],
            result_message="Нет подтверждения до окончания срока действия",
        )
        .returning(ControllerCommand.controller_command_id)
        .execution_options(synchronize_session=False)
    )).all())
    for command_id in expired:
        await notify(session, NotifyKind.COMMAND, command_id)
    return expired