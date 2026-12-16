from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status

from src.server.application import control_service as service
from src.server.application.access_scope import Scope, ScopeDep, load_scope
from src.server.application.auth_service import (
    AdminDep,
    SessionDep,
    require_role,
)
from src.shared.schemas import (
    ControlDecisionRead,
    DecisionConfirmRequest,
    DecisionRejectRequest,
    DecisionStatusCode,
    ManualCommandRequest,
    ManualReleaseRequest,
    ManualTakeoverRequest,
    ModeAdmissionCreate,
    ModeAdmissionRead,
    ObjectStateRead,
    RoleCode,
    SetModeRequest,
    StateChangeRead,
    UserInfo,
    ValidationReport,
)

router = APIRouter(tags=["Управление режимами и решениями"])

IdPath = Annotated[int, Path(gt=0, le=2_147_483_647)]
IdQuery = Annotated[int | None, Query(gt=0, le=2_147_483_647)]
LimitQuery = Annotated[int, Query(ge=1, le=200)]
OffsetQuery = Annotated[int, Query(ge=0)]

# Администратор видит все объекты: ограничивать область видимости нечем.
ADMIN_SCOPE = Scope(None)

OperatorDep = Annotated[UserInfo, Depends(require_role(RoleCode.OPERATOR))]


async def get_operator_scope(user: OperatorDep, session: SessionDep) -> Scope:
    return await load_scope(session, user)


OperatorScopeDep = Annotated[Scope, Depends(get_operator_scope)]

# Состояние объектов
@router.get("/object-states", response_model=list[ObjectStateRead])
async def list_object_states(
    session: SessionDep, scope: ScopeDep
) -> list[ObjectStateRead]:
    return await service.list_states(session, scope)

@router.get(
    "/traffic-objects/{object_id}/state", response_model=ObjectStateRead
)
async def get_object_state(
    object_id: IdPath, session: SessionDep, scope: ScopeDep
) -> ObjectStateRead:
    return await service.get_state(session, scope, object_id)

@router.get(
    "/traffic-objects/{object_id}/state-history",
    response_model=list[StateChangeRead],
)
async def get_state_history(
    object_id: IdPath,
    session: SessionDep,
    scope: ScopeDep,
    limit: LimitQuery = 50,
    offset: OffsetQuery = 0,
) -> list[StateChangeRead]:
    return await service.list_state_changes(
        session, scope, object_id, limit=limit, offset=offset
    )

# Допуск к автоматизированному режиму (только администратор)
@router.get("/mode-admissions", response_model=list[ModeAdmissionRead])
async def list_mode_admissions(
    session: SessionDep,
    _admin: AdminDep,
    traffic_object_id: IdQuery = None,
    active_only: bool = False,
    limit: LimitQuery = 50,
    offset: OffsetQuery = 0,
) -> list[ModeAdmissionRead]:
    return await service.list_admissions(
        session,
        traffic_object_id=traffic_object_id,
        active_only=active_only,
        limit=limit,
        offset=offset,
    )

@router.post(
    "/mode-admissions",
    response_model=ModeAdmissionRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_mode_admission(
    body: ModeAdmissionCreate, session: SessionDep, admin: AdminDep
) -> ModeAdmissionRead:
    return await service.create_admission(session, admin, ADMIN_SCOPE, body)

@router.post(
    "/mode-admissions/{admission_id}/revoke", response_model=ModeAdmissionRead
)
async def revoke_mode_admission(
    admission_id: IdPath, session: SessionDep, admin: AdminDep
) -> ModeAdmissionRead:
    return await service.revoke_admission(
        session, admin, ADMIN_SCOPE, admission_id
    )

# Режим управления (только администратор)
@router.post("/control/mode", response_model=ObjectStateRead)
async def set_control_mode(
    body: SetModeRequest, session: SessionDep, admin: AdminDep
) -> ObjectStateRead:
    return await service.set_mode(session, admin, ADMIN_SCOPE, body)

# Решения системы
@router.get("/decisions", response_model=list[ControlDecisionRead])
async def list_decisions(
    session: SessionDep,
    scope: ScopeDep,
    traffic_object_id: IdQuery = None,
    decision_status: Annotated[
        DecisionStatusCode | None, Query(alias="status")
    ] = None,
    limit: LimitQuery = 50,
    offset: OffsetQuery = 0,
) -> list[ControlDecisionRead]:
    return await service.list_decisions(
        session,
        scope,
        traffic_object_id=traffic_object_id,
        decision_status=decision_status,
        limit=limit,
        offset=offset,
    )

@router.get("/decisions/{decision_id}", response_model=ControlDecisionRead)
async def get_decision(
    decision_id: IdPath, session: SessionDep, scope: ScopeDep
) -> ControlDecisionRead:
    return await service.get_decision(session, scope, decision_id)

@router.post(
    "/decisions/{decision_id}/confirm", response_model=ControlDecisionRead
)
async def confirm_decision(
    decision_id: IdPath,
    body: DecisionConfirmRequest,
    session: SessionDep,
    operator: OperatorDep,
    scope: OperatorScopeDep,
) -> ControlDecisionRead:
    return await service.confirm_decision(
        session, operator, scope, decision_id, body
    )

@router.post(
    "/decisions/{decision_id}/reject", response_model=ControlDecisionRead
)
async def reject_decision(
    decision_id: IdPath,
    body: DecisionRejectRequest,
    session: SessionDep,
    operator: OperatorDep,
    scope: OperatorScopeDep,
) -> ControlDecisionRead:
    return await service.reject_decision(
        session, operator, scope, decision_id, body
    )

# Ручное управление (оператор)
@router.post("/control/takeover", response_model=ObjectStateRead)
async def takeover_control(
    body: ManualTakeoverRequest,
    session: SessionDep,
    operator: OperatorDep,
    scope: OperatorScopeDep,
) -> ObjectStateRead:
    return await service.takeover(session, operator, scope, body)

@router.post("/control/release", response_model=ObjectStateRead)
async def release_control(
    body: ManualReleaseRequest,
    session: SessionDep,
    operator: OperatorDep,
    scope: OperatorScopeDep,
) -> ObjectStateRead:
    return await service.release(session, operator, scope, body)

@router.post(
    "/control/manual-command",
    response_model=ControlDecisionRead,
    status_code=status.HTTP_201_CREATED,
)
async def submit_manual_command(
    body: ManualCommandRequest,
    session: SessionDep,
    operator: OperatorDep,
    scope: OperatorScopeDep,
) -> ControlDecisionRead:
    return await service.submit_manual_command(session, operator, scope, body)

@router.post("/control/manual-command/validate", response_model=ValidationReport)
async def validate_manual_command(
    body: ManualCommandRequest,
    session: SessionDep,
    _operator: OperatorDep,
    scope: OperatorScopeDep,
) -> ValidationReport:
    return await service.validate_manual_command(session, scope, body)