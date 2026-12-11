from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, status
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.application.auth_service import CurrentUserDep, SessionDep
from src.shared.models import (
    AppRole,
    ArbitrationRule,
    Base,
    CommandStatus,
    ControlMethod,
    ControlState,
    DecisionStatus,
    DeviceKind,
    EventType,
    IncidentKind,
    IntersectionType,
    LaneType,
    MetricType,
    MovementType,
    RunKind,
    RunStatus,
    SignalGroupKind,
    StateChangeReason,
    ValidationCheck,
    VehicleType,
)
from src.shared.schemas import (
    AppRoleRead,
    ArbitrationRuleRead,
    CommandStatusRead,
    ContractModel,
    ControlMethodRead,
    ControlStateRead,
    DecisionStatusRead,
    DeviceKindRead,
    EventTypeRead,
    IncidentKindRead,
    IntersectionTypeRead,
    LaneTypeRead,
    MetricTypeRead,
    MovementTypeRead,
    ReferenceCatalog,
    RunKindRead,
    RunStatusRead,
    SignalGroupKindRead,
    StateChangeReasonRead,
    ValidationCheckRead,
    VehicleTypeRead,
)

router = APIRouter(prefix="/reference", tags=["Справочники"])

@dataclass(frozen=True)
class ReferenceEntry:
    model: type[Base]
    schema: type[ContractModel]

REFERENCE_REGISTRY: dict[str, ReferenceEntry] = {
    "app_roles": ReferenceEntry(AppRole, AppRoleRead),
    "vehicle_types": ReferenceEntry(VehicleType, VehicleTypeRead),
    "movement_types": ReferenceEntry(MovementType, MovementTypeRead),
    "lane_types": ReferenceEntry(LaneType, LaneTypeRead),
    "intersection_types": ReferenceEntry(
        IntersectionType, IntersectionTypeRead
    ),
    "signal_group_kinds": ReferenceEntry(
        SignalGroupKind, SignalGroupKindRead
    ),
    "control_states": ReferenceEntry(ControlState, ControlStateRead),
    "control_methods": ReferenceEntry(ControlMethod, ControlMethodRead),
    "arbitration_rules": ReferenceEntry(ArbitrationRule, ArbitrationRuleRead),
    "decision_statuses": ReferenceEntry(DecisionStatus, DecisionStatusRead),
    "validation_checks": ReferenceEntry(ValidationCheck, ValidationCheckRead),
    "command_statuses": ReferenceEntry(CommandStatus, CommandStatusRead),
    "event_types": ReferenceEntry(EventType, EventTypeRead),
    "incident_kinds": ReferenceEntry(IncidentKind, IncidentKindRead),
    "device_kinds": ReferenceEntry(DeviceKind, DeviceKindRead),
    "run_kinds": ReferenceEntry(RunKind, RunKindRead),
    "run_statuses": ReferenceEntry(RunStatus, RunStatusRead),
    "metric_types": ReferenceEntry(MetricType, MetricTypeRead),
    "state_change_reasons": ReferenceEntry(
        StateChangeReason, StateChangeReasonRead
    ),
}

async def _load(
    session: AsyncSession, entry: ReferenceEntry
) -> list[ContractModel]:
    primary_key = sa_inspect(entry.model).primary_key[0]
    rows = await session.scalars(select(entry.model).order_by(primary_key))
    return [entry.schema.model_validate(row) for row in rows.all()]

@router.get("", response_model=ReferenceCatalog)
async def get_catalog(
    session: SessionDep, _user: CurrentUserDep
) -> ReferenceCatalog:
    data: dict[str, list[ContractModel]] = {}
    for name, entry in REFERENCE_REGISTRY.items():
        data[name] = await _load(session, entry)
    return ReferenceCatalog(**data)

@router.get("/{name}", response_model=None)
async def get_reference(
    name: Annotated[str, Path(min_length=1, max_length=64)],
    session: SessionDep,
    _user: CurrentUserDep,
) -> list[ContractModel]:
    entry = REFERENCE_REGISTRY.get(name)
    if entry is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "Справочник не найден. Доступные: "
            + ", ".join(sorted(REFERENCE_REGISTRY)),
        )
    return await _load(session, entry)