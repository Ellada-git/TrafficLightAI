from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from src.server.application.access_scope import (
    Scope,
    ensure_exists,
    flush_or_http,
    get_visible,
    object_condition,
    object_id_condition,
)
from src.server.application.control_modes import (
    ModeContext,
    Transition,
    TransitionDenied,
    ensure_decision_awaiting,
    ensure_manual_command_allowed,
    ensure_operator_decision_allowed,
    plan_release,
    plan_revoke_admission,
    plan_set_mode,
    plan_takeover,
)
from src.server.application.notify import (
    ControlRequestKind,
    NotifyKind,
    notify,
    notify_control,
)
from src.server.operational.validation import (
    BasePhase,
    CommandPhase,
    SafetyLimits,
    ValidationContext,
    validate,
)
from src.shared.models import (
    ArbitrationRule,
    ControlDecision,
    ControlMethod,
    ControlState,
    DecisionPhase,
    DecisionStatus,
    DecisionValidation,
    EventLog,
    EventType,
    ExperimentRun,
    Intersection,
    ModeAdmission,
    ObjectState,
    Phase,
    RoadController,
    RunKind,
    RunStatus,
    SafetyLimit,
    SignalProgram,
    StateChange,
    StateChangeReason,
    SumoScenario,
    TrafficObject,
    ValidationCheck,
)
from src.shared.schemas import (
    ArbitrationRuleCode,
    ControlDecisionRead,
    ControlMethodCode,
    ControlStateCode,
    DecisionConfirmRequest,
    DecisionPhaseInput,
    DecisionPhaseRead,
    DecisionRejectRequest,
    DecisionStatusCode,
    DecisionValidationRead,
    EventTypeCode,
    ManualCommandRequest,
    ManualReleaseRequest,
    ManualTakeoverRequest,
    ModeAdmissionCreate,
    ModeAdmissionRead,
    ObjectStateRead,
    RunKindCode,
    RunStatusCode,
    SetModeRequest,
    StateChangeRead,
    UserInfo,
    ValidationReport,
)

# Вспомогательные функции
def _now() -> datetime:
    return datetime.now(UTC)


def _denied(exc: TransitionDenied) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, exc.message)


async def _ref_id(
    session: AsyncSession,
    pk_column: ColumnElement[int],
    code_column: ColumnElement[str],
    code: str,
) -> int:
    value = await session.scalar(select(pk_column).where(code_column == code))
    if value is None:
        raise RuntimeError(
            f"Значение справочника {code} отсутствует "
            "(примените scripts/database/002_reference_data.sql)"
        )
    return value

async def _state_id(session: AsyncSession, code: ControlStateCode) -> int:
    return await _ref_id(
        session, ControlState.control_state_id, ControlState.code, code.value
    )

async def _status_id(session: AsyncSession, code: DecisionStatusCode) -> int:
    return await _ref_id(
        session,
        DecisionStatus.decision_status_id,
        DecisionStatus.code,
        code.value,
    )

async def _state_code(session: AsyncSession, state_id: int) -> ControlStateCode:
    code = await session.scalar(
        select(ControlState.code).where(ControlState.control_state_id == state_id)
    )
    if code is None:
        raise RuntimeError(f"Неизвестный control_state_id={state_id}")
    return ControlStateCode(code)

async def _status_code(session: AsyncSession, status_id: int) -> str:
    code = await session.scalar(
        select(DecisionStatus.code).where(
            DecisionStatus.decision_status_id == status_id
        )
    )
    if code is None:
        raise RuntimeError(f"Неизвестный decision_status_id={status_id}")
    return code

async def _visible_object(
    session: AsyncSession, scope: Scope, object_id: int
) -> TrafficObject:
    return await get_visible(
        session,
        TrafficObject,
        TrafficObject.traffic_object_id,
        object_id,
        object_condition(scope),
        "светофорный объект",
    )

async def _has_active_admission(session: AsyncSession, object_id: int) -> bool:
    found = await session.scalar(
        select(ModeAdmission.mode_admission_id).where(
            ModeAdmission.traffic_object_id == object_id,
            ModeAdmission.revoked_at.is_(None),
        )
    )
    return found is not None

async def _record_event(
    session: AsyncSession,
    code: EventTypeCode,
    *,
    user_id: int | None,
    object_id: int | None,
    details: str,
    decision_id: int | None = None,
) -> None:
    event_type_id = await session.scalar(
        select(EventType.event_type_id).where(EventType.code == code.value)
    )
    if event_type_id is None:
        raise RuntimeError(
            f"Тип события {code.value} отсутствует в справочнике event_type "
            "(примените scripts/database/002_reference_data.sql)"
        )
    event = EventLog(
        event_type_id=event_type_id,
        app_user_id=user_id,
        traffic_object_id=object_id,
        control_decision_id=decision_id,
        details=details[:500],
    )
    session.add(event)
    await session.flush()
    await notify(session, NotifyKind.EVENT, event.event_log_id)

def _state_read(row: ObjectState, code: ControlStateCode) -> ObjectStateRead:
    return ObjectStateRead.model_validate(row).model_copy(
        update={"control_state_code": code.value}
    )

# Состояние объекта
async def create_initial_state(
    session: AsyncSession, traffic_object_id: int, *, changed_by: int | None
) -> ObjectState:
    row = ObjectState(
        traffic_object_id=traffic_object_id,
        control_state_id=await _state_id(session, ControlStateCode.CLASSIC),
        changed_by=changed_by,
    )
    session.add(row)
    await flush_or_http(
        session, unique="Состояние объекта уже существует"
    )
    return row

async def load_state_locked(
    session: AsyncSession, traffic_object_id: int
) -> tuple[ObjectState, ControlStateCode]:
    row = await session.scalar(
        select(ObjectState)
        .where(ObjectState.traffic_object_id == traffic_object_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        row = await create_initial_state(
            session, traffic_object_id, changed_by=None
        )
    return row, await _state_code(session, row.control_state_id)

async def _peek_state_code(
    session: AsyncSession, traffic_object_id: int
) -> ControlStateCode:
    code = await session.scalar(
        select(ControlState.code)
        .join(
            ObjectState,
            ObjectState.control_state_id == ControlState.control_state_id,
        )
        .where(ObjectState.traffic_object_id == traffic_object_id)
    )
    return ControlStateCode(code) if code is not None else ControlStateCode.CLASSIC

async def _cancel_obsolete_decisions(
    session: AsyncSession, object_id: int, target: ControlStateCode
) -> list[int]:
    statuses: list[DecisionStatusCode] = []
    if target is not ControlStateCode.DECISION_SUPPORT:
        statuses.append(DecisionStatusCode.AWAITING_CONFIRMATION)
    if target is ControlStateCode.MANUAL:
        statuses.append(DecisionStatusCode.CONFIRMED)
    if not statuses:
        return []

    status_ids = [await _status_id(session, item) for item in statuses]
    cancelled_id = await _status_id(session, DecisionStatusCode.CANCELLED)
    manual_id = await _ref_id(
        session,
        ControlMethod.control_method_id,
        ControlMethod.code,
        ControlMethodCode.MANUAL.value,
    )
    result = await session.scalars(
        update(ControlDecision)
        .where(
            ControlDecision.traffic_object_id == object_id,
            ControlDecision.decision_status_id.in_(status_ids),
            ControlDecision.control_method_id != manual_id,
        )
        .values(
            decision_status_id=cancelled_id,
            reject_reason=f"Отменено: объект переведён в режим {target.value}",
        )
        .returning(ControlDecision.control_decision_id)
        .execution_options(synchronize_session=False)
    )
    return list(result.all())

async def apply_transition(
    session: AsyncSession,
    row: ObjectState,
    current: ControlStateCode,
    transition: Transition,
    *,
    user_id: int | None,
    note: str | None = None,
) -> None:
    to_id = await _state_id(session, transition.target)
    reason_id = await _ref_id(
        session,
        StateChangeReason.state_change_reason_id,
        StateChangeReason.code,
        transition.reason.value,
    )
    object_id = row.traffic_object_id
    session.add(
        StateChange(
            traffic_object_id=object_id,
            from_state_id=row.control_state_id,
            to_state_id=to_id,
            state_change_reason_id=reason_id,
            app_user_id=user_id,
            note=note,
        )
    )
    row.control_state_id = to_id
    row.changed_at = _now()
    row.changed_by = user_id
    await flush_or_http(session)

    cancelled = await _cancel_obsolete_decisions(
        session, object_id, transition.target
    )
    details = (
        f"Объект id={object_id}: режим {current.value} -> "
        f"{transition.target.value} ({transition.reason.value})"
    )
    if note:
        details += f"; {note}"
    await _record_event(
        session,
        EventTypeCode.STATE_CHANGED,
        user_id=user_id,
        object_id=object_id,
        details=details,
    )
    await notify(session, NotifyKind.STATE, object_id)
    for decision_id in cancelled:
        await notify(session, NotifyKind.DECISION, decision_id)
    await notify_control(session, ControlRequestKind.STATE_CHANGED, object_id)

async def list_states(
    session: AsyncSession, scope: Scope
) -> list[ObjectStateRead]:
    rows = await session.execute(
        select(ObjectState, ControlState.code)
        .join(
            ControlState,
            ControlState.control_state_id == ObjectState.control_state_id,
        )
        .where(object_id_condition(scope, ObjectState.traffic_object_id))
        .order_by(ObjectState.traffic_object_id)
    )
    return [_state_read(row, ControlStateCode(code)) for row, code in rows.all()]

async def get_state(
    session: AsyncSession, scope: Scope, object_id: int
) -> ObjectStateRead:
    await _visible_object(session, scope, object_id)
    row = await session.scalar(
        select(ObjectState)
        .where(ObjectState.traffic_object_id == object_id)
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Не найдено: состояние объекта"
        )
    return _state_read(row, await _state_code(session, row.control_state_id))

async def list_state_changes(
    session: AsyncSession,
    scope: Scope,
    object_id: int,
    *,
    limit: int,
    offset: int,
) -> list[StateChangeRead]:
    await _visible_object(session, scope, object_id)
    from_state = aliased(ControlState)
    to_state = aliased(ControlState)
    rows = await session.execute(
        select(
            StateChange, from_state.code, to_state.code, StateChangeReason.code
        )
        .join(from_state, from_state.control_state_id == StateChange.from_state_id)
        .join(to_state, to_state.control_state_id == StateChange.to_state_id)
        .join(
            StateChangeReason,
            StateChangeReason.state_change_reason_id
            == StateChange.state_change_reason_id,
        )
        .where(StateChange.traffic_object_id == object_id)
        .order_by(StateChange.changed_at.desc(), StateChange.state_change_id.desc())
        .limit(limit)
        .offset(offset)
    )
    return [
        StateChangeRead.model_validate(change).model_copy(
            update={
                "from_state_code": from_code,
                "to_state_code": to_code,
                "reason_code": reason_code,
            }
        )
        for change, from_code, to_code, reason_code in rows.all()
    ]

# Установка режима, перехват, возврат
async def set_mode(
    session: AsyncSession, admin: UserInfo, scope: Scope, body: SetModeRequest
) -> ObjectStateRead:
    obj = await _visible_object(session, scope, body.traffic_object_id)
    row, current = await load_state_locked(session, obj.traffic_object_id)
    ctx = ModeContext(
        is_controllable=obj.is_controllable,
        has_active_admission=await _has_active_admission(
            session, obj.traffic_object_id
        ),
    )
    try:
        transition = plan_set_mode(current, body.control_state, ctx)
    except TransitionDenied as exc:
        raise _denied(exc) from exc
    await apply_transition(
        session,
        row,
        current,
        transition,
        user_id=admin.app_user_id,
        note=body.note,
    )
    return _state_read(row, transition.target)

async def takeover(
    session: AsyncSession,
    operator: UserInfo,
    scope: Scope,
    body: ManualTakeoverRequest,
) -> ObjectStateRead:
    obj = await _visible_object(session, scope, body.traffic_object_id)
    row, current = await load_state_locked(session, obj.traffic_object_id)
    try:
        transition = plan_takeover(
            current, ModeContext(is_controllable=obj.is_controllable)
        )
    except TransitionDenied as exc:
        raise _denied(exc) from exc
    await apply_transition(
        session,
        row,
        current,
        transition,
        user_id=operator.app_user_id,
        note=body.note,
    )
    return _state_read(row, transition.target)

async def release(
    session: AsyncSession,
    operator: UserInfo,
    scope: Scope,
    body: ManualReleaseRequest,
) -> ObjectStateRead:
    obj = await _visible_object(session, scope, body.traffic_object_id)
    row, current = await load_state_locked(session, obj.traffic_object_id)
    try:
        transition = plan_release(current)
    except TransitionDenied as exc:
        raise _denied(exc) from exc
    await apply_transition(
        session,
        row,
        current,
        transition,
        user_id=operator.app_user_id,
        note=body.note,
    )
    return _state_read(row, transition.target)

# Допуск к автоматизированному режиму
async def list_admissions(
    session: AsyncSession,
    *,
    traffic_object_id: int | None,
    active_only: bool,
    limit: int,
    offset: int,
) -> list[ModeAdmissionRead]:
    query = select(ModeAdmission)
    if traffic_object_id is not None:
        query = query.where(ModeAdmission.traffic_object_id == traffic_object_id)
    if active_only:
        query = query.where(ModeAdmission.revoked_at.is_(None))
    rows = await session.scalars(
        query.order_by(ModeAdmission.mode_admission_id.desc())
        .limit(limit)
        .offset(offset)
    )
    return [ModeAdmissionRead.model_validate(row) for row in rows.all()]

async def create_admission(
    session: AsyncSession,
    admin: UserInfo,
    scope: Scope,
    body: ModeAdmissionCreate,
) -> ModeAdmissionRead:
    obj = await _visible_object(session, scope, body.traffic_object_id)
    if not obj.is_controllable:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Допуск возможен только для объекта в зоне покрытия системы",
        )

    run = await ensure_exists(
        session, ExperimentRun, body.basis_run_id, "запуск эксперимента"
    )
    codes = (
        await session.execute(
            select(RunStatus.code, RunKind.code)
            .select_from(ExperimentRun)
            .join(RunStatus, RunStatus.run_status_id == ExperimentRun.run_status_id)
            .join(RunKind, RunKind.run_kind_id == ExperimentRun.run_kind_id)
            .where(ExperimentRun.experiment_run_id == run.experiment_run_id)
        )
    ).one()
    status_code, kind_code = codes
    if kind_code != RunKindCode.EVALUATION.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Основанием допуска может быть только запуск оценки",
        )
    if status_code != RunStatusCode.COMPLETED.value:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Запуск оценки не завершён успешно"
        )

    scenario = await session.get(SumoScenario, run.sumo_scenario_id)
    intersection = await session.get(Intersection, obj.intersection_id)
    if (
        scenario is None
        or intersection is None
        or scenario.road_network_id != intersection.road_network_id
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Запуск выполнен для другой дорожной сети",
        )

    row = ModeAdmission(
        traffic_object_id=obj.traffic_object_id,
        admitted_by=admin.app_user_id,
        basis_run_id=run.experiment_run_id,
    )
    session.add(row)
    await flush_or_http(
        session, unique="У объекта уже есть активный допуск"
    )
    await session.refresh(row)
    await _record_event(
        session,
        EventTypeCode.STATE_CHANGED,
        user_id=admin.app_user_id,
        object_id=obj.traffic_object_id,
        details=(
            f"Объект id={obj.traffic_object_id}: оформлен допуск к "
            f"автоматизированному режиму (допуск id={row.mode_admission_id}, "
            f"основание - запуск id={run.experiment_run_id})"
        ),
    )
    return ModeAdmissionRead.model_validate(row)

async def revoke_admission(
    session: AsyncSession, admin: UserInfo, scope: Scope, admission_id: int
) -> ModeAdmissionRead:
    row = await session.scalar(
        select(ModeAdmission)
        .where(ModeAdmission.mode_admission_id == admission_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Не найдено: допуск")
    await _visible_object(session, scope, row.traffic_object_id)
    if row.revoked_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Допуск уже отозван")

    state_row, current = await load_state_locked(session, row.traffic_object_id)
    row.revoked_at = _now()
    row.revoked_by = admin.app_user_id
    await flush_or_http(session)
    await _record_event(
        session,
        EventTypeCode.STATE_CHANGED,
        user_id=admin.app_user_id,
        object_id=row.traffic_object_id,
        details=(
            f"Объект id={row.traffic_object_id}: отозван допуск "
            f"id={row.mode_admission_id}"
        ),
    )
    transition = plan_revoke_admission(current)
    if transition is not None:
        await apply_transition(
            session,
            state_row,
            current,
            transition,
            user_id=admin.app_user_id,
            note="Допуск отозван",
        )
    return ModeAdmissionRead.model_validate(row)

# Решения
async def read_decisions(
    session: AsyncSession,
    *conditions: ColumnElement[bool],
    limit: int | None = None,
    offset: int = 0,
) -> list[ControlDecisionRead]:
    query = (
        select(
            ControlDecision,
            ControlMethod.code,
            ArbitrationRule.code,
            DecisionStatus.code,
        )
        .join(
            ControlMethod,
            ControlMethod.control_method_id == ControlDecision.control_method_id,
        )
        .join(
            ArbitrationRule,
            ArbitrationRule.arbitration_rule_id
            == ControlDecision.arbitration_rule_id,
        )
        .join(
            DecisionStatus,
            DecisionStatus.decision_status_id
            == ControlDecision.decision_status_id,
        )
        .where(*conditions)
        .order_by(
            ControlDecision.created_at.desc(),
            ControlDecision.control_decision_id.desc(),
        )
        .execution_options(populate_existing=True)
    )
    if limit is not None:
        query = query.limit(limit).offset(offset)
    rows = (await session.execute(query)).all()
    if not rows:
        return []

    ids = [decision.control_decision_id for decision, *_ in rows]
    phases_by_decision: dict[int, list[DecisionPhaseRead]] = {}
    phases = await session.scalars(
        select(DecisionPhase)
        .where(DecisionPhase.control_decision_id.in_(ids))
        .order_by(DecisionPhase.control_decision_id, DecisionPhase.sequence_no)
    )
    for phase in phases.all():
        phases_by_decision.setdefault(phase.control_decision_id, []).append(
            DecisionPhaseRead.model_validate(phase)
        )

    validations_by_decision: dict[int, list[DecisionValidationRead]] = {}
    validations = await session.execute(
        select(DecisionValidation, ValidationCheck.code)
        .join(
            ValidationCheck,
            ValidationCheck.validation_check_id
            == DecisionValidation.validation_check_id,
        )
        .where(DecisionValidation.control_decision_id.in_(ids))
        .order_by(
            DecisionValidation.control_decision_id,
            DecisionValidation.validation_check_id,
        )
    )
    for validation, check_code in validations.all():
        validations_by_decision.setdefault(
            validation.control_decision_id, []
        ).append(
            DecisionValidationRead.model_validate(validation).model_copy(
                update={"validation_check_code": check_code}
            )
        )

    return [
        ControlDecisionRead.model_validate(decision).model_copy(
            update={
                "control_method_code": method_code,
                "arbitration_rule_code": rule_code,
                "decision_status_code": status_code,
                "phases": phases_by_decision.get(
                    decision.control_decision_id, []
                ),
                "validations": validations_by_decision.get(
                    decision.control_decision_id, []
                ),
            }
        )
        for decision, method_code, rule_code, status_code in rows
    ]

async def list_decisions(
    session: AsyncSession,
    scope: Scope,
    *,
    traffic_object_id: int | None,
    decision_status: DecisionStatusCode | None,
    limit: int,
    offset: int,
) -> list[ControlDecisionRead]:
    conditions: list[ColumnElement[bool]] = [
        object_id_condition(scope, ControlDecision.traffic_object_id)
    ]
    if traffic_object_id is not None:
        conditions.append(ControlDecision.traffic_object_id == traffic_object_id)
    if decision_status is not None:
        conditions.append(DecisionStatus.code == decision_status.value)
    return await read_decisions(session, *conditions, limit=limit, offset=offset)

async def get_decision(
    session: AsyncSession, scope: Scope, decision_id: int
) -> ControlDecisionRead:
    reads = await read_decisions(
        session,
        ControlDecision.control_decision_id == decision_id,
        object_id_condition(scope, ControlDecision.traffic_object_id),
    )
    if not reads:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Не найдено: решение")
    return reads[0]

async def _lock_pending_decision(
    session: AsyncSession, scope: Scope, decision_id: int
) -> ControlDecision:
    decision = await session.get(ControlDecision, decision_id)
    if decision is None or not scope.can_access_object(decision.traffic_object_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Не найдено: решение")

    _row, current = await load_state_locked(session, decision.traffic_object_id)
    locked = await session.scalar(
        select(ControlDecision)
        .where(ControlDecision.control_decision_id == decision_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Не найдено: решение")
    try:
        ensure_operator_decision_allowed(current)
        ensure_decision_awaiting(
            await _status_code(session, locked.decision_status_id)
        )
    except TransitionDenied as exc:
        raise _denied(exc) from exc
    return locked

async def confirm_decision(
    session: AsyncSession,
    operator: UserInfo,
    scope: Scope,
    decision_id: int,
    _body: DecisionConfirmRequest,
) -> ControlDecisionRead:
    decision = await _lock_pending_decision(session, scope, decision_id)
    decision.decision_status_id = await _status_id(
        session, DecisionStatusCode.CONFIRMED
    )
    decision.decided_by = operator.app_user_id
    decision.decided_at = _now()
    await flush_or_http(session)
    await notify(session, NotifyKind.DECISION, decision_id)
    await notify_control(
        session, ControlRequestKind.DECISION_CONFIRMED, decision_id
    )
    return await get_decision(session, scope, decision_id)

async def reject_decision(
    session: AsyncSession,
    operator: UserInfo,
    scope: Scope,
    decision_id: int,
    body: DecisionRejectRequest,
) -> ControlDecisionRead:
    decision = await _lock_pending_decision(session, scope, decision_id)
    decision.decision_status_id = await _status_id(
        session, DecisionStatusCode.REJECTED_BY_OPERATOR
    )
    decision.decided_by = operator.app_user_id
    decision.decided_at = _now()
    decision.reject_reason = body.reason
    await flush_or_http(session)
    await _record_event(
        session,
        EventTypeCode.DECISION_REJECTED,
        user_id=operator.app_user_id,
        object_id=decision.traffic_object_id,
        decision_id=decision_id,
        details=f"Оператор отклонил решение id={decision_id}: {body.reason}",
    )
    await notify(session, NotifyKind.DECISION, decision_id)
    return await get_decision(session, scope, decision_id)

# Ручная команда
async def _build_validation_context(
    session: AsyncSession,
    obj: TrafficObject,
    phases: Sequence[DecisionPhaseInput],
    *,
    control_state: ControlStateCode,
) -> ValidationContext:
    rows = await session.scalars(
        select(Phase)
        .join(
            SignalProgram,
            SignalProgram.signal_program_id == Phase.signal_program_id,
        )
        .where(SignalProgram.traffic_object_id == obj.traffic_object_id)
    )
    base: dict[int, BasePhase] = {}
    members: dict[int, set[int]] = {}
    for phase in rows.all():
        base[phase.phase_id] = BasePhase(
            phase_id=phase.phase_id,
            signal_program_id=phase.signal_program_id,
            min_green_s=phase.min_green_s,
            max_green_s=phase.max_green_s,
            yellow_s=phase.yellow_s,
            all_red_s=phase.all_red_s,
        )
        members.setdefault(phase.signal_program_id, set()).add(phase.phase_id)

    limit_row = await session.get(SafetyLimit, obj.traffic_object_id)
    limits = (
        None
        if limit_row is None
        else SafetyLimits(
            max_wait_s=limit_row.max_wait_s,
            min_cycle_s=limit_row.min_cycle_s,
            max_cycle_s=limit_row.max_cycle_s,
            max_observation_age_s=limit_row.max_observation_age_s,
            min_data_confidence=float(limit_row.min_data_confidence),
        )
    )
    controller_id = await session.scalar(
        select(RoadController.road_controller_id).where(
            RoadController.traffic_object_id == obj.traffic_object_id
        )
    )
    return ValidationContext(
        phases=tuple(
            CommandPhase(
                sequence_no=item.sequence_no,
                phase_id=item.phase_id,
                green_s=item.green_s,
            )
            for item in phases
        ),
        base_phases=base,
        program_phases={key: frozenset(value) for key, value in members.items()},
        limits=limits,
        is_controllable=obj.is_controllable,
        has_road_controller=controller_id is not None,
        is_manual_command=True,
        control_state=control_state,
    )


async def validate_manual_command(
    session: AsyncSession, scope: Scope, body: ManualCommandRequest
) -> ValidationReport:
    obj = await _visible_object(session, scope, body.traffic_object_id)
    current = await _peek_state_code(session, obj.traffic_object_id)
    context = await _build_validation_context(
        session, obj, body.phases, control_state=current
    )
    return validate(context)


def _enforce_report(report: ValidationReport, *, confirm_warnings: bool) -> None:
    if not report.is_admissible:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            {
                "message": "Команда не прошла проверку допустимости",
                "report": report.model_dump(mode="json"),
            },
        )
    if report.has_warnings and not confirm_warnings:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {
                "message": (
                    "Команда содержит предупреждения: подтвердите передачу "
                    "(confirm_warnings=true)"
                ),
                "report": report.model_dump(mode="json"),
            },
        )

async def submit_manual_command(
    session: AsyncSession,
    operator: UserInfo,
    scope: Scope,
    body: ManualCommandRequest,
) -> ControlDecisionRead:
    obj = await _visible_object(session, scope, body.traffic_object_id)
    _row, current = await load_state_locked(session, obj.traffic_object_id)
    try:
        ensure_manual_command_allowed(current)
    except TransitionDenied as exc:
        raise _denied(exc) from exc

    context = await _build_validation_context(
        session, obj, body.phases, control_state=current
    )
    report = validate(context)
    _enforce_report(report, confirm_warnings=body.confirm_warnings)

    decision = ControlDecision(
        traffic_object_id=obj.traffic_object_id,
        observed_at=None,
        control_method_id=await _ref_id(
            session,
            ControlMethod.control_method_id,
            ControlMethod.code,
            ControlMethodCode.MANUAL.value,
        ),
        arbitration_rule_id=await _ref_id(
            session,
            ArbitrationRule.arbitration_rule_id,
            ArbitrationRule.code,
            ArbitrationRuleCode.OPERATOR_COMMAND.value,
        ),
        decision_status_id=await _status_id(
            session, DecisionStatusCode.CONFIRMED
        ),
        offset_s=body.offset_s,
        decided_by=operator.app_user_id,
        decided_at=_now(),
    )
    session.add(decision)
    await flush_or_http(session)
    decision_id = decision.control_decision_id

    session.add_all(
        DecisionPhase(
            control_decision_id=decision_id,
            sequence_no=item.sequence_no,
            phase_id=item.phase_id,
            green_s=item.green_s,
        )
        for item in sorted(body.phases, key=lambda p: p.sequence_no)
    )
    for check in report.items:
        session.add(
            DecisionValidation(
                control_decision_id=decision_id,
                validation_check_id=await _ref_id(
                    session,
                    ValidationCheck.validation_check_id,
                    ValidationCheck.code,
                    check.validation_check.value,
                ),
                passed=check.passed,
                is_blocking=check.is_blocking,
                details=check.details,
            )
        )
    await flush_or_http(session)

    await notify(session, NotifyKind.DECISION, decision_id)
    await notify_control(session, ControlRequestKind.MANUAL_COMMAND, decision_id)
    return await get_decision(session, scope, decision_id)