from collections.abc import Sequence
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path, Query, status
from sqlalchemy import ColumnElement, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.application.access_scope import (
    Scope,
    ScopeDep,
    create_entity,
    delete_entity,
    ensure_exists,
    flush_or_http,
    get_or_404,
    get_visible,
    log_change,
    object_condition,
    object_id_condition,
    update_entity,
)
from src.server.application.audit import (
    creation_changes,
    deletion_changes,
    diff,
    record_changes,
    snapshot,
)
from src.server.application.auth_service import AdminDep, SessionDep
from src.shared.models import (
    Approach,
    DeviceKind,
    ObservationSource,
    Phase,
    PhaseSignalGroup,
    RoadController,
    SafetyLimit,
    SignalGroup,
    SignalGroupKind,
    SignalProgram,
    TrafficObject,
)
from src.shared.schemas import (
    ObservationSourceCreate,
    ObservationSourceRead,
    ObservationSourceUpdate,
    PhaseCreate,
    PhaseRead,
    PhaseUpdate,
    RoadControllerCreate,
    RoadControllerRead,
    RoadControllerUpdate,
    SafetyLimitRead,
    SafetyLimitWrite,
    SignalGroupCreate,
    SignalGroupRead,
    SignalGroupUpdate,
    SignalProgramCreate,
    SignalProgramDetail,
    SignalProgramRead,
    SignalProgramUpdate,
)

router = APIRouter(tags=["Светофорные данные"])

IdPath = Annotated[int, Path(gt=0, le=2_147_483_647)]
IdQuery = Annotated[int | None, Query(gt=0, le=2_147_483_647)]

DEVICE_SOURCE = "SOURCE"
DEVICE_CONTROLLER = "CONTROLLER"

# Атрибуты
AUDIT_SAFETY_LIMIT = "safety_limit"
SAFETY_LIMIT_FIELDS = (
    "max_wait_s",
    "min_cycle_s",
    "max_cycle_s",
    "max_observation_age_s",
    "min_data_confidence",
)
AUDIT_PHASE = "phase"
PHASE_FIELDS = (
    "signal_program_id",
    "phase_no",
    "name",
    "min_green_s",
    "default_green_s",
    "max_green_s",
    "yellow_s",
    "all_red_s",
)
PHASE_GROUPS_FIELD = "signal_group_ids"

# Условия видимости
def _program_condition(scope: Scope) -> ColumnElement[bool]:
    return object_id_condition(scope, SignalProgram.traffic_object_id)

def _phase_condition(scope: Scope) -> ColumnElement[bool]:
    if scope.unrestricted:
        return true()
    return Phase.signal_program_id.in_(
        select(SignalProgram.signal_program_id).where(_program_condition(scope))
    )

# Проверки ссылок
async def _check_device_kind(
    session: AsyncSession, device_kind_id: int, category: str, title: str
) -> None:
    kind = await ensure_exists(
        session, DeviceKind, device_kind_id, "вид устройства"
    )
    if kind.category != category:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Вид устройства не подходит: требуется {title}",
        )

async def _check_group_approach(
    session: AsyncSession, traffic_object: TrafficObject, approach_id: int
) -> None:
    approach = await ensure_exists(session, Approach, approach_id, "подход")
    if approach.intersection_id != traffic_object.intersection_id:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Подход относится к другому перекрёстку",
        )

async def _check_phase_groups(
    session: AsyncSession, group_ids: Sequence[int], traffic_object_id: int
) -> list[int]:
    unique_ids = list(dict.fromkeys(group_ids))
    if not unique_ids:
        return []
    rows = await session.execute(
        select(SignalGroup.signal_group_id, SignalGroup.traffic_object_id).where(
            SignalGroup.signal_group_id.in_(unique_ids)
        )
    )
    found = {group_id: object_id for group_id, object_id in rows.all()}
    missing = [i for i in unique_ids if i not in found]
    if missing:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Сигнальные группы не найдены: "
            + ", ".join(str(i) for i in missing),
        )
    foreign = [i for i in unique_ids if found[i] != traffic_object_id]
    if foreign:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Сигнальные группы относятся к другому объекту: "
            + ", ".join(str(i) for i in foreign),
        )
    return unique_ids

# Сигнальные группы
@router.get("/signal-groups", response_model=list[SignalGroupRead])
async def list_signal_groups(
    session: SessionDep, scope: ScopeDep, traffic_object_id: IdQuery = None
) -> list[SignalGroupRead]:
    query = select(SignalGroup).where(
        object_id_condition(scope, SignalGroup.traffic_object_id)
    )
    if traffic_object_id is not None:
        query = query.where(SignalGroup.traffic_object_id == traffic_object_id)
    rows = await session.scalars(query.order_by(SignalGroup.signal_group_id))
    return [SignalGroupRead.model_validate(r) for r in rows.all()]

@router.get("/signal-groups/{group_id}", response_model=SignalGroupRead)
async def get_signal_group(
    group_id: IdPath, session: SessionDep, scope: ScopeDep
) -> SignalGroupRead:
    row = await get_visible(
        session,
        SignalGroup,
        SignalGroup.signal_group_id,
        group_id,
        object_id_condition(scope, SignalGroup.traffic_object_id),
        "сигнальная группа",
    )
    return SignalGroupRead.model_validate(row)

@router.post(
    "/signal-groups",
    response_model=SignalGroupRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_signal_group(
    body: SignalGroupCreate, session: SessionDep, admin: AdminDep
) -> SignalGroupRead:
    traffic_object = await ensure_exists(
        session, TrafficObject, body.traffic_object_id, "светофорный объект"
    )
    await ensure_exists(
        session,
        SignalGroupKind,
        body.signal_group_kind_id,
        "вид сигнальной группы",
    )
    if body.approach_id is not None:
        await _check_group_approach(session, traffic_object, body.approach_id)
    row = SignalGroup(**body.model_dump())
    await create_entity(
        session,
        admin,
        row,
        "сигнальная группа",
        unique="Сигнальная группа с таким кодом уже есть у этого объекта",
    )
    return SignalGroupRead.model_validate(row)

@router.patch("/signal-groups/{group_id}", response_model=SignalGroupRead)
async def update_signal_group(
    group_id: IdPath,
    body: SignalGroupUpdate,
    session: SessionDep,
    admin: AdminDep,
) -> SignalGroupRead:
    row = await get_or_404(session, SignalGroup, group_id, "сигнальная группа")
    if body.signal_group_kind_id is not None:
        await ensure_exists(
            session,
            SignalGroupKind,
            body.signal_group_kind_id,
            "вид сигнальной группы",
        )
    if body.approach_id is not None:
        traffic_object = await get_or_404(
            session, TrafficObject, row.traffic_object_id, "светофорный объект"
        )
        await _check_group_approach(session, traffic_object, body.approach_id)
    await update_entity(
        session,
        admin,
        row,
        body,
        "сигнальная группа",
        unique="Сигнальная группа с таким кодом уже есть у этого объекта",
    )
    return SignalGroupRead.model_validate(row)

@router.delete("/signal-groups/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_signal_group(
    group_id: IdPath, session: SessionDep, admin: AdminDep
) -> None:
    row = await get_or_404(session, SignalGroup, group_id, "сигнальная группа")
    await delete_entity(
        session,
        admin,
        row,
        "сигнальная группа",
        references=(
            "Группу нельзя удалить: она используется в фазах "
            "или направлениях полос"
        ),
    )

# Программы регулирования
_PROGRAM_UNIQUE = (
    "Программа с таким названием уже есть у объекта "
    "либо резервная программа объекта уже задана"
)

@router.get("/signal-programs", response_model=list[SignalProgramRead])
async def list_signal_programs(
    session: SessionDep, scope: ScopeDep, traffic_object_id: IdQuery = None
) -> list[SignalProgramRead]:
    query = select(SignalProgram).where(_program_condition(scope))
    if traffic_object_id is not None:
        query = query.where(
            SignalProgram.traffic_object_id == traffic_object_id
        )
    rows = await session.scalars(query.order_by(SignalProgram.signal_program_id))
    return [SignalProgramRead.model_validate(r) for r in rows.all()]

async def _phase_reads(
    session: AsyncSession, phases: Sequence[Phase]
) -> list[PhaseRead]:
    if not phases:
        return []
    rows = await session.execute(
        select(PhaseSignalGroup.phase_id, PhaseSignalGroup.signal_group_id)
        .where(PhaseSignalGroup.phase_id.in_([p.phase_id for p in phases]))
        .order_by(PhaseSignalGroup.phase_id, PhaseSignalGroup.signal_group_id)
    )
    groups: dict[int, list[int]] = {}
    for phase_id, group_id in rows.all():
        groups.setdefault(phase_id, []).append(group_id)
    return [
        PhaseRead.model_validate(p).model_copy(
            update={"signal_group_ids": groups.get(p.phase_id, [])}
        )
        for p in phases
    ]

async def _phase_group_ids(session: AsyncSession, phase_id: int) -> list[int]:
    rows = await session.scalars(
        select(PhaseSignalGroup.signal_group_id)
        .where(PhaseSignalGroup.phase_id == phase_id)
        .order_by(PhaseSignalGroup.signal_group_id)
    )
    return list(rows.all())

@router.get("/signal-programs/{program_id}", response_model=SignalProgramDetail)
async def get_signal_program_detail(
    program_id: IdPath, session: SessionDep, scope: ScopeDep
) -> SignalProgramDetail:
    program = await get_visible(
        session,
        SignalProgram,
        SignalProgram.signal_program_id,
        program_id,
        _program_condition(scope),
        "программа регулирования",
    )
    phases = (
        await session.scalars(
            select(Phase)
            .where(Phase.signal_program_id == program_id)
            .order_by(Phase.phase_no)
        )
    ).all()
    return SignalProgramDetail.model_validate(program).model_copy(
        update={"phases": await _phase_reads(session, phases)}
    )

@router.post(
    "/signal-programs",
    response_model=SignalProgramRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_signal_program(
    body: SignalProgramCreate, session: SessionDep, admin: AdminDep
) -> SignalProgramRead:
    await ensure_exists(
        session, TrafficObject, body.traffic_object_id, "светофорный объект"
    )
    row = SignalProgram(**body.model_dump())
    await create_entity(
        session, admin, row, "программа регулирования", unique=_PROGRAM_UNIQUE
    )
    return SignalProgramRead.model_validate(row)

@router.patch(
    "/signal-programs/{program_id}", response_model=SignalProgramRead
)
async def update_signal_program(
    program_id: IdPath,
    body: SignalProgramUpdate,
    session: SessionDep,
    admin: AdminDep,
) -> SignalProgramRead:
    row = await get_or_404(
        session, SignalProgram, program_id, "программа регулирования"
    )
    await update_entity(
        session,
        admin,
        row,
        body,
        "программа регулирования",
        unique=_PROGRAM_UNIQUE,
    )
    return SignalProgramRead.model_validate(row)

@router.delete(
    "/signal-programs/{program_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_signal_program(
    program_id: IdPath, session: SessionDep, admin: AdminDep
) -> None:
    row = await get_or_404(
        session, SignalProgram, program_id, "программа регулирования"
    )
    await delete_entity(
        session,
        admin,
        row,
        "программа регулирования",
        references=(
            "Программу нельзя удалить: её фазы используются в решениях"
        ),
    )

# Фазы
_PHASE_UNIQUE = "Фаза с таким номером уже есть в этой программе"

@router.get("/phases", response_model=list[PhaseRead])
async def list_phases(
    session: SessionDep, scope: ScopeDep, signal_program_id: IdQuery = None
) -> list[PhaseRead]:
    query = select(Phase).where(_phase_condition(scope))
    if signal_program_id is not None:
        query = query.where(Phase.signal_program_id == signal_program_id)
    phases = (
        await session.scalars(
            query.order_by(Phase.signal_program_id, Phase.phase_no)
        )
    ).all()
    return await _phase_reads(session, phases)

@router.get("/phases/{phase_id}", response_model=PhaseRead)
async def get_phase(
    phase_id: IdPath, session: SessionDep, scope: ScopeDep
) -> PhaseRead:
    row = await get_visible(
        session, Phase, Phase.phase_id, phase_id, _phase_condition(scope), "фаза"
    )
    return (await _phase_reads(session, [row]))[0]

@router.post(
    "/phases", response_model=PhaseRead, status_code=status.HTTP_201_CREATED
)
async def create_phase(
    body: PhaseCreate, session: SessionDep, admin: AdminDep
) -> PhaseRead:
    program = await ensure_exists(
        session, SignalProgram, body.signal_program_id, "программа регулирования"
    )
    group_ids = await _check_phase_groups(
        session, body.signal_group_ids, program.traffic_object_id
    )
    row = Phase(**body.model_dump(exclude={"signal_group_ids"}))
    await create_entity(session, admin, row, "фаза", unique=_PHASE_UNIQUE)
    session.add_all(
        PhaseSignalGroup(phase_id=row.phase_id, signal_group_id=group_id)
        for group_id in group_ids
    )
    await flush_or_http(session)

    created = snapshot(row, PHASE_FIELDS)
    created[PHASE_GROUPS_FIELD] = sorted(group_ids)
    await record_changes(
        session, admin, AUDIT_PHASE, row.phase_id, creation_changes(created)
    )
    return (await _phase_reads(session, [row]))[0]

@router.patch("/phases/{phase_id}", response_model=PhaseRead)
async def update_phase(
    phase_id: IdPath,
    body: PhaseUpdate,
    session: SessionDep,
    admin: AdminDep,
) -> PhaseRead:
    row = await get_or_404(session, Phase, phase_id, "фаза")
    old = snapshot(row, PHASE_FIELDS)
    new_groups: list[int] | None = None
    extra: list[str] = []
    if body.signal_group_ids is not None:
        program = await get_or_404(
            session, SignalProgram, row.signal_program_id, "программа регулирования"
        )
        target = set(
            await _check_phase_groups(
                session, body.signal_group_ids, program.traffic_object_id
            )
        )
        current_rows = (
            await session.scalars(
                select(PhaseSignalGroup).where(
                    PhaseSignalGroup.phase_id == phase_id
                )
            )
        ).all()
        current = {r.signal_group_id for r in current_rows}
        old[PHASE_GROUPS_FIELD] = sorted(current)
        new_groups = sorted(target)
        if target != current:
            for link in current_rows:
                if link.signal_group_id not in target:
                    await session.delete(link)
            for group_id in sorted(target - current):
                session.add(
                    PhaseSignalGroup(phase_id=phase_id, signal_group_id=group_id)
                )
            extra.append("signal_group_ids")
    await update_entity(
        session, admin, row, body, "фаза", unique=_PHASE_UNIQUE, extra_changes=extra
    )
    new = snapshot(row, PHASE_FIELDS)
    if new_groups is not None:
        new[PHASE_GROUPS_FIELD] = new_groups
    await record_changes(
        session, admin, AUDIT_PHASE, phase_id, diff(old, new)
    )
    return (await _phase_reads(session, [row]))[0]

@router.delete("/phases/{phase_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_phase(
    phase_id: IdPath, session: SessionDep, admin: AdminDep
) -> None:
    row = await get_or_404(session, Phase, phase_id, "фаза")
    removed = snapshot(row, PHASE_FIELDS)
    removed[PHASE_GROUPS_FIELD] = await _phase_group_ids(session, phase_id)
    await delete_entity(
        session,
        admin,
        row,
        "фаза",
        references="Фазу нельзя удалить: она используется в решениях",
    )
    await record_changes(
        session, admin, AUDIT_PHASE, phase_id, deletion_changes(removed)
    )

# Ограничения безопасности объекта (один набор на объект)
def _differs(current: Any, new: Any) -> bool:
    if isinstance(current, Decimal):
        return float(current) != float(new)
    return bool(current != new)

@router.get(
    "/traffic-objects/{object_id}/safety-limit",
    response_model=SafetyLimitRead,
)
async def get_safety_limit(
    object_id: IdPath, session: SessionDep, scope: ScopeDep
) -> SafetyLimitRead:
    await get_visible(
        session,
        TrafficObject,
        TrafficObject.traffic_object_id,
        object_id,
        object_condition(scope),
        "светофорный объект",
    )
    row = await session.get(SafetyLimit, object_id)
    if row is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "Не найдено: ограничения безопасности объекта",
        )
    return SafetyLimitRead.model_validate(row)

@router.put(
    "/traffic-objects/{object_id}/safety-limit",
    response_model=SafetyLimitRead,
)
async def put_safety_limit(
    object_id: IdPath,
    body: SafetyLimitWrite,
    session: SessionDep,
    admin: AdminDep,
) -> SafetyLimitRead:
    await get_or_404(session, TrafficObject, object_id, "светофорный объект")
    data = body.model_dump()
    row = await session.get(SafetyLimit, object_id)
    created = row is None
    old: dict[str, Any] = {}
    if row is None:
        row = SafetyLimit(traffic_object_id=object_id, **data)
        session.add(row)
        summary = "заданы ограничения безопасности"
    else:
        old = snapshot(row, SAFETY_LIMIT_FIELDS)
        changed = [k for k, v in data.items() if _differs(getattr(row, k), v)]
        for name in changed:
            setattr(row, name, data[name])
        summary = (
            "изменены ограничения безопасности: " + ", ".join(changed)
            if changed
            else ""
        )
    await flush_or_http(session)
    await session.refresh(row)

    new = snapshot(row, SAFETY_LIMIT_FIELDS)
    await record_changes(
        session,
        admin,
        AUDIT_SAFETY_LIMIT,
        object_id,
        creation_changes(new) if created else diff(old, new),
    )
    if summary:
        await log_change(
            session,
            admin,
            f"Объект id={object_id}: {summary}",
            traffic_object_id=object_id,
        )
    return SafetyLimitRead.model_validate(row)

@router.delete(
    "/traffic-objects/{object_id}/safety-limit",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_safety_limit(
    object_id: IdPath, session: SessionDep, admin: AdminDep
) -> None:
    row = await get_or_404(
        session, SafetyLimit, object_id, "ограничения безопасности объекта"
    )
    removed = snapshot(row, SAFETY_LIMIT_FIELDS)
    await delete_entity(
        session, admin, row, "ограничения безопасности объекта"
    )
    await record_changes(
        session,
        admin,
        AUDIT_SAFETY_LIMIT,
        object_id,
        deletion_changes(removed),
    )


# Источники наблюдений
_SOURCE_UNIQUE = "Источник с таким названием уже есть у этого объекта"

@router.get("/observation-sources", response_model=list[ObservationSourceRead])
async def list_observation_sources(
    session: SessionDep, scope: ScopeDep, traffic_object_id: IdQuery = None
) -> list[ObservationSourceRead]:
    query = select(ObservationSource).where(
        object_id_condition(scope, ObservationSource.traffic_object_id)
    )
    if traffic_object_id is not None:
        query = query.where(
            ObservationSource.traffic_object_id == traffic_object_id
        )
    rows = await session.scalars(
        query.order_by(ObservationSource.observation_source_id)
    )
    return [ObservationSourceRead.model_validate(r) for r in rows.all()]

@router.get(
    "/observation-sources/{source_id}", response_model=ObservationSourceRead
)
async def get_observation_source(
    source_id: IdPath, session: SessionDep, scope: ScopeDep
) -> ObservationSourceRead:
    row = await get_visible(
        session,
        ObservationSource,
        ObservationSource.observation_source_id,
        source_id,
        object_id_condition(scope, ObservationSource.traffic_object_id),
        "источник наблюдений",
    )
    return ObservationSourceRead.model_validate(row)

@router.post(
    "/observation-sources",
    response_model=ObservationSourceRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_observation_source(
    body: ObservationSourceCreate, session: SessionDep, admin: AdminDep
) -> ObservationSourceRead:
    await ensure_exists(
        session, TrafficObject, body.traffic_object_id, "светофорный объект"
    )
    await _check_device_kind(
        session, body.device_kind_id, DEVICE_SOURCE, "источник наблюдений"
    )
    row = ObservationSource(**body.model_dump())
    await create_entity(
        session, admin, row, "источник наблюдений", unique=_SOURCE_UNIQUE
    )
    return ObservationSourceRead.model_validate(row)

@router.patch(
    "/observation-sources/{source_id}", response_model=ObservationSourceRead
)
async def update_observation_source(
    source_id: IdPath,
    body: ObservationSourceUpdate,
    session: SessionDep,
    admin: AdminDep,
) -> ObservationSourceRead:
    row = await get_or_404(
        session, ObservationSource, source_id, "источник наблюдений"
    )
    if body.device_kind_id is not None:
        await _check_device_kind(
            session, body.device_kind_id, DEVICE_SOURCE, "источник наблюдений"
        )
    await update_entity(
        session, admin, row, body, "источник наблюдений", unique=_SOURCE_UNIQUE
    )
    return ObservationSourceRead.model_validate(row)

@router.delete(
    "/observation-sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_observation_source(
    source_id: IdPath, session: SessionDep, admin: AdminDep
) -> None:
    row = await get_or_404(
        session, ObservationSource, source_id, "источник наблюдений"
    )
    await delete_entity(
        session,
        admin,
        row,
        "источник наблюдений",
        references="Источник нельзя удалить: он привязан к полосам",
    )

# Дорожные контроллеры
_CONTROLLER_UNIQUE = "У этого объекта уже есть дорожный контроллер"

@router.get("/road-controllers", response_model=list[RoadControllerRead])
async def list_road_controllers(
    session: SessionDep, scope: ScopeDep, traffic_object_id: IdQuery = None
) -> list[RoadControllerRead]:
    query = select(RoadController).where(
        object_id_condition(scope, RoadController.traffic_object_id)
    )
    if traffic_object_id is not None:
        query = query.where(RoadController.traffic_object_id == traffic_object_id)
    rows = await session.scalars(query.order_by(RoadController.road_controller_id))
    return [RoadControllerRead.model_validate(r) for r in rows.all()]

@router.get(
    "/road-controllers/{controller_id}", response_model=RoadControllerRead
)
async def get_road_controller(
    controller_id: IdPath, session: SessionDep, scope: ScopeDep
) -> RoadControllerRead:
    row = await get_visible(
        session,
        RoadController,
        RoadController.road_controller_id,
        controller_id,
        object_id_condition(scope, RoadController.traffic_object_id),
        "дорожный контроллер",
    )
    return RoadControllerRead.model_validate(row)

@router.post(
    "/road-controllers",
    response_model=RoadControllerRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_road_controller(
    body: RoadControllerCreate, session: SessionDep, admin: AdminDep
) -> RoadControllerRead:
    await ensure_exists(
        session, TrafficObject, body.traffic_object_id, "светофорный объект"
    )
    await _check_device_kind(
        session, body.device_kind_id, DEVICE_CONTROLLER, "дорожный контроллер"
    )
    row = RoadController(**body.model_dump())
    await create_entity(
        session, admin, row, "дорожный контроллер", unique=_CONTROLLER_UNIQUE
    )
    return RoadControllerRead.model_validate(row)

@router.patch(
    "/road-controllers/{controller_id}", response_model=RoadControllerRead
)
async def update_road_controller(
    controller_id: IdPath,
    body: RoadControllerUpdate,
    session: SessionDep,
    admin: AdminDep,
) -> RoadControllerRead:
    row = await get_or_404(
        session, RoadController, controller_id, "дорожный контроллер"
    )
    if body.device_kind_id is not None:
        await _check_device_kind(
            session,
            body.device_kind_id,
            DEVICE_CONTROLLER,
            "дорожный контроллер",
        )
    await update_entity(
        session, admin, row, body, "дорожный контроллер", unique=_CONTROLLER_UNIQUE
    )
    return RoadControllerRead.model_validate(row)

@router.delete(
    "/road-controllers/{controller_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_road_controller(
    controller_id: IdPath, session: SessionDep, admin: AdminDep
) -> None:
    row = await get_or_404(
        session, RoadController, controller_id, "дорожный контроллер"
    )
    await delete_entity(
        session,
        admin,
        row,
        "дорожный контроллер",
        references="Контроллер нельзя удалить: на него отправлялись команды",
    )