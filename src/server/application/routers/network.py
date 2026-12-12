from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.application.access_scope import (
    ScopeDep,
    approach_condition,
    complex_condition,
    create_entity,
    delete_entity,
    ensure_exists,
    get_or_404,
    get_visible,
    intersection_condition,
    lane_condition,
    lane_movement_condition,
    network_condition,
    object_condition,
    object_link_condition,
    update_entity,
)
from src.server.application.auth_service import AdminDep, SessionDep
from src.server.application.control_service import create_initial_state
from src.shared.models import (
    Approach,
    Intersection,
    IntersectionType,
    Lane,
    LaneMovement,
    LaneType,
    MovementType,
    ObjectLink,
    ObservationSource,
    RoadController,
    RoadNetwork,
    SafetyLimit,
    SignalGroup,
    SignalProgram,
    TrafficComplex,
    TrafficObject,
)
from src.shared.schemas import (
    ApproachCreate,
    ApproachDetail,
    ApproachRead,
    ApproachUpdate,
    IntersectionCreate,
    IntersectionDetail,
    IntersectionRead,
    IntersectionUpdate,
    LaneCreate,
    LaneDetail,
    LaneMovementCreate,
    LaneMovementRead,
    LaneMovementUpdate,
    LaneRead,
    LaneUpdate,
    ObjectLinkCreate,
    ObjectLinkRead,
    ObjectLinkUpdate,
    ObservationSourceRead,
    RoadControllerRead,
    RoadNetworkCreate,
    RoadNetworkRead,
    RoadNetworkUpdate,
    SafetyLimitRead,
    SignalProgramRead,
    TrafficComplexCreate,
    TrafficComplexRead,
    TrafficComplexUpdate,
    TrafficObjectCreate,
    TrafficObjectDetail,
    TrafficObjectRead,
    TrafficObjectUpdate,
)

router = APIRouter(tags=["Конфигурация сети"])

IdPath = Annotated[int, Path(gt=0, le=2_147_483_647)]
SmallIdPath = Annotated[int, Path(gt=0, le=32_767)]
IdQuery = Annotated[int | None, Query(gt=0, le=2_147_483_647)]

# Проверки ссылок
async def _check_complex(
    session: AsyncSession, complex_id: int, road_network_id: int
) -> None:
    complex_ = await ensure_exists(
        session, TrafficComplex, complex_id, "светофорный комплекс"
    )
    if complex_.road_network_id != road_network_id:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Комплекс принадлежит другой дорожной сети",
        )

async def _check_object_source(
    session: AsyncSession, source_id: int, intersection_id: int
) -> None:
    source_intersection = await session.scalar(
        select(TrafficObject.intersection_id)
        .join(
            ObservationSource,
            ObservationSource.traffic_object_id
            == TrafficObject.traffic_object_id,
        )
        .where(ObservationSource.observation_source_id == source_id)
    )
    if source_intersection is None:
        await ensure_exists(
            session, ObservationSource, source_id, "источник наблюдений"
        )
    if source_intersection != intersection_id:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Источник наблюдений относится к другому перекрёстку",
        )

async def _check_signal_group(
    session: AsyncSession, signal_group_id: int, intersection_id: int
) -> None:
    group_intersection = await session.scalar(
        select(TrafficObject.intersection_id)
        .join(
            SignalGroup,
            SignalGroup.traffic_object_id == TrafficObject.traffic_object_id,
        )
        .where(SignalGroup.signal_group_id == signal_group_id)
    )
    if group_intersection is None:
        await ensure_exists(
            session, SignalGroup, signal_group_id, "сигнальная группа"
        )
    if group_intersection != intersection_id:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Сигнальная группа относится к другому перекрёстку",
        )

# Дорожные сети
@router.get("/networks", response_model=list[RoadNetworkRead])
async def list_networks(
    session: SessionDep, scope: ScopeDep
) -> list[RoadNetworkRead]:
    rows = await session.scalars(
        select(RoadNetwork)
        .where(network_condition(scope))
        .order_by(RoadNetwork.road_network_id)
    )
    return [RoadNetworkRead.model_validate(r) for r in rows.all()]

@router.get("/networks/{network_id}", response_model=RoadNetworkRead)
async def get_network(
    network_id: IdPath, session: SessionDep, scope: ScopeDep
) -> RoadNetworkRead:
    row = await get_visible(
        session,
        RoadNetwork,
        RoadNetwork.road_network_id,
        network_id,
        network_condition(scope),
        "дорожная сеть",
    )
    return RoadNetworkRead.model_validate(row)

@router.post(
    "/networks",
    response_model=RoadNetworkRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_network(
    body: RoadNetworkCreate, session: SessionDep, admin: AdminDep
) -> RoadNetworkRead:
    row = RoadNetwork(**body.model_dump())
    await create_entity(
        session,
        admin,
        row,
        "дорожная сеть",
        unique="Дорожная сеть с таким названием уже существует",
    )
    return RoadNetworkRead.model_validate(row)

@router.patch("/networks/{network_id}", response_model=RoadNetworkRead)
async def update_network(
    network_id: IdPath,
    body: RoadNetworkUpdate,
    session: SessionDep,
    admin: AdminDep,
) -> RoadNetworkRead:
    row = await get_or_404(session, RoadNetwork, network_id, "дорожная сеть")
    await update_entity(
        session,
        admin,
        row,
        body,
        "дорожная сеть",
        unique="Дорожная сеть с таким названием уже существует",
    )
    return RoadNetworkRead.model_validate(row)

@router.delete("/networks/{network_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_network(
    network_id: IdPath, session: SessionDep, admin: AdminDep
) -> None:
    row = await get_or_404(session, RoadNetwork, network_id, "дорожная сеть")
    await delete_entity(
        session,
        admin,
        row,
        "дорожная сеть",
        references=(
            "Сеть нельзя удалить: в ней есть комплексы, перекрёстки "
            "или сценарии моделирования"
        ),
    )

# Светофорные комплексы
@router.get("/complexes", response_model=list[TrafficComplexRead])
async def list_complexes(
    session: SessionDep,
    scope: ScopeDep,
    road_network_id: IdQuery = None,
) -> list[TrafficComplexRead]:
    query = select(TrafficComplex).where(complex_condition(scope))
    if road_network_id is not None:
        query = query.where(TrafficComplex.road_network_id == road_network_id)
    rows = await session.scalars(
        query.order_by(TrafficComplex.traffic_complex_id)
    )
    return [TrafficComplexRead.model_validate(r) for r in rows.all()]

@router.get("/complexes/{complex_id}", response_model=TrafficComplexRead)
async def get_complex(
    complex_id: IdPath, session: SessionDep, scope: ScopeDep
) -> TrafficComplexRead:
    row = await get_visible(
        session,
        TrafficComplex,
        TrafficComplex.traffic_complex_id,
        complex_id,
        complex_condition(scope),
        "светофорный комплекс",
    )
    return TrafficComplexRead.model_validate(row)

@router.post(
    "/complexes",
    response_model=TrafficComplexRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_complex(
    body: TrafficComplexCreate, session: SessionDep, admin: AdminDep
) -> TrafficComplexRead:
    await ensure_exists(
        session, RoadNetwork, body.road_network_id, "дорожная сеть"
    )
    row = TrafficComplex(**body.model_dump())
    await create_entity(
        session,
        admin,
        row,
        "светофорный комплекс",
        unique="Комплекс с таким названием уже есть в этой сети",
    )
    return TrafficComplexRead.model_validate(row)

@router.patch("/complexes/{complex_id}", response_model=TrafficComplexRead)
async def update_complex(
    complex_id: IdPath,
    body: TrafficComplexUpdate,
    session: SessionDep,
    admin: AdminDep,
) -> TrafficComplexRead:
    row = await get_or_404(
        session, TrafficComplex, complex_id, "светофорный комплекс"
    )
    await update_entity(
        session,
        admin,
        row,
        body,
        "светофорный комплекс",
        unique="Комплекс с таким названием уже есть в этой сети",
    )
    return TrafficComplexRead.model_validate(row)

@router.delete("/complexes/{complex_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_complex(
    complex_id: IdPath, session: SessionDep, admin: AdminDep
) -> None:
    row = await get_or_404(
        session, TrafficComplex, complex_id, "светофорный комплекс"
    )
    await delete_entity(
        session,
        admin,
        row,
        "светофорный комплекс",
        references="Комплекс нельзя удалить: в него входят светофорные объекты",
    )

# Перекрёстки
@router.get("/intersections", response_model=list[IntersectionRead])
async def list_intersections(
    session: SessionDep,
    scope: ScopeDep,
    road_network_id: IdQuery = None,
) -> list[IntersectionRead]:
    query = select(Intersection).where(intersection_condition(scope))
    if road_network_id is not None:
        query = query.where(Intersection.road_network_id == road_network_id)
    rows = await session.scalars(query.order_by(Intersection.intersection_id))
    return [IntersectionRead.model_validate(r) for r in rows.all()]

@router.get(
    "/intersections/{intersection_id}", response_model=IntersectionDetail
)
async def get_intersection_detail(
    intersection_id: IdPath, session: SessionDep, scope: ScopeDep
) -> IntersectionDetail:
    """Перекрёсток с подходами, полосами и разрешёнными направлениями."""
    intersection = await get_visible(
        session,
        Intersection,
        Intersection.intersection_id,
        intersection_id,
        intersection_condition(scope),
        "перекрёсток",
    )
    approaches = (
        await session.scalars(
            select(Approach)
            .where(Approach.intersection_id == intersection_id)
            .order_by(Approach.approach_no)
        )
    ).all()
    approach_ids = [a.approach_id for a in approaches]
    lanes = (
        (
            await session.scalars(
                select(Lane)
                .where(Lane.approach_id.in_(approach_ids))
                .order_by(Lane.approach_id, Lane.lane_no)
            )
        ).all()
        if approach_ids
        else []
    )
    lane_ids = [lane.lane_id for lane in lanes]
    movements = (
        (
            await session.scalars(
                select(LaneMovement)
                .where(LaneMovement.lane_id.in_(lane_ids))
                .order_by(LaneMovement.lane_id, LaneMovement.movement_type_id)
            )
        ).all()
        if lane_ids
        else []
    )

    movements_by_lane: dict[int, list[LaneMovementRead]] = {}
    for movement in movements:
        movements_by_lane.setdefault(movement.lane_id, []).append(
            LaneMovementRead.model_validate(movement)
        )
    lanes_by_approach: dict[int, list[LaneDetail]] = {}
    for lane in lanes:
        detail = LaneDetail.model_validate(lane).model_copy(
            update={"movements": movements_by_lane.get(lane.lane_id, [])}
        )
        lanes_by_approach.setdefault(lane.approach_id, []).append(detail)

    approach_details = [
        ApproachDetail.model_validate(a).model_copy(
            update={"lanes": lanes_by_approach.get(a.approach_id, [])}
        )
        for a in approaches
    ]
    return IntersectionDetail.model_validate(intersection).model_copy(
        update={"approaches": approach_details}
    )

@router.post(
    "/intersections",
    response_model=IntersectionRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_intersection(
    body: IntersectionCreate, session: SessionDep, admin: AdminDep
) -> IntersectionRead:
    await ensure_exists(
        session, RoadNetwork, body.road_network_id, "дорожная сеть"
    )
    await ensure_exists(
        session,
        IntersectionType,
        body.intersection_type_id,
        "тип перекрёстка",
    )
    row = Intersection(**body.model_dump())
    await create_entity(
        session,
        admin,
        row,
        "перекрёсток",
        unique="Перекрёсток с таким названием уже есть в этой сети",
    )
    return IntersectionRead.model_validate(row)

@router.patch(
    "/intersections/{intersection_id}", response_model=IntersectionRead
)
async def update_intersection(
    intersection_id: IdPath,
    body: IntersectionUpdate,
    session: SessionDep,
    admin: AdminDep,
) -> IntersectionRead:
    row = await get_or_404(session, Intersection, intersection_id, "перекрёсток")
    if body.intersection_type_id is not None:
        await ensure_exists(
            session,
            IntersectionType,
            body.intersection_type_id,
            "тип перекрёстка",
        )
    await update_entity(
        session,
        admin,
        row,
        body,
        "перекрёсток",
        unique="Перекрёсток с таким названием уже есть в этой сети",
    )
    return IntersectionRead.model_validate(row)

@router.delete(
    "/intersections/{intersection_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_intersection(
    intersection_id: IdPath, session: SessionDep, admin: AdminDep
) -> None:
    row = await get_or_404(session, Intersection, intersection_id, "перекрёсток")
    await delete_entity(
        session,
        admin,
        row,
        "перекрёсток",
        references=(
            "Перекрёсток нельзя удалить: у него есть подходы "
            "или светофорный объект"
        ),
    )

# Светофорные объекты
@router.get("/traffic-objects", response_model=list[TrafficObjectRead])
async def list_traffic_objects(
    session: SessionDep,
    scope: ScopeDep,
    traffic_complex_id: IdQuery = None,
    intersection_id: IdQuery = None,
) -> list[TrafficObjectRead]:
    query = select(TrafficObject).where(object_condition(scope))
    if traffic_complex_id is not None:
        query = query.where(
            TrafficObject.traffic_complex_id == traffic_complex_id
        )
    if intersection_id is not None:
        query = query.where(TrafficObject.intersection_id == intersection_id)
    rows = await session.scalars(query.order_by(TrafficObject.traffic_object_id))
    return [TrafficObjectRead.model_validate(r) for r in rows.all()]

@router.get(
    "/traffic-objects/{object_id}", response_model=TrafficObjectDetail
)
async def get_traffic_object_detail(
    object_id: IdPath, session: SessionDep, scope: ScopeDep
) -> TrafficObjectDetail:
    """Объект с ограничениями безопасности, контроллером, источниками и программами."""
    row = await get_visible(
        session,
        TrafficObject,
        TrafficObject.traffic_object_id,
        object_id,
        object_condition(scope),
        "светофорный объект",
    )
    safety = await session.get(SafetyLimit, object_id)
    controller = await session.scalar(
        select(RoadController).where(
            RoadController.traffic_object_id == object_id
        )
    )
    sources = (
        await session.scalars(
            select(ObservationSource)
            .where(ObservationSource.traffic_object_id == object_id)
            .order_by(ObservationSource.observation_source_id)
        )
    ).all()
    programs = (
        await session.scalars(
            select(SignalProgram)
            .where(SignalProgram.traffic_object_id == object_id)
            .order_by(SignalProgram.signal_program_id)
        )
    ).all()
    return TrafficObjectDetail.model_validate(row).model_copy(
        update={
            "safety_limit": (
                SafetyLimitRead.model_validate(safety) if safety else None
            ),
            "road_controller": (
                RoadControllerRead.model_validate(controller)
                if controller
                else None
            ),
            "observation_sources": [
                ObservationSourceRead.model_validate(s) for s in sources
            ],
            "signal_programs": [
                SignalProgramRead.model_validate(p) for p in programs
            ],
        }
    )

@router.post(
    "/traffic-objects",
    response_model=TrafficObjectRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_traffic_object(
    body: TrafficObjectCreate, session: SessionDep, admin: AdminDep
) -> TrafficObjectRead:
    intersection = await ensure_exists(
        session, Intersection, body.intersection_id, "перекрёсток"
    )
    if body.traffic_complex_id is not None:
        await _check_complex(
            session, body.traffic_complex_id, intersection.road_network_id
        )
    row = TrafficObject(**body.model_dump())
    await create_entity(
        session,
        admin,
        row,
        "светофорный объект",
        unique="Для этого перекрёстка светофорный объект уже существует",
        object_bound=True,
    )
    # Новый объект всегда начинает в классическом режиме.
    await create_initial_state(
        session, row.traffic_object_id, changed_by=admin.app_user_id
    )
    return TrafficObjectRead.model_validate(row)

@router.patch(
    "/traffic-objects/{object_id}", response_model=TrafficObjectRead
)
async def update_traffic_object(
    object_id: IdPath,
    body: TrafficObjectUpdate,
    session: SessionDep,
    admin: AdminDep,
) -> TrafficObjectRead:
    row = await get_or_404(
        session, TrafficObject, object_id, "светофорный объект"
    )
    if body.traffic_complex_id is not None:
        intersection = await get_or_404(
            session, Intersection, row.intersection_id, "перекрёсток"
        )
        await _check_complex(
            session, body.traffic_complex_id, intersection.road_network_id
        )
    await update_entity(
        session,
        admin,
        row,
        body,
        "светофорный объект",
        object_bound=True,
    )
    return TrafficObjectRead.model_validate(row)

@router.delete(
    "/traffic-objects/{object_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_traffic_object(
    object_id: IdPath, session: SessionDep, admin: AdminDep
) -> None:
    row = await get_or_404(
        session, TrafficObject, object_id, "светофорный объект"
    )
    await delete_entity(
        session,
        admin,
        row,
        "светофорный объект",
        references=(
            "Объект нельзя удалить: с ним связаны контроллер, программы, "
            "журнал, решения или другие данные"
        ),
    )

# Связи смежных объектов
@router.get("/object-links", response_model=list[ObjectLinkRead])
async def list_object_links(
    session: SessionDep, scope: ScopeDep, object_id: IdQuery = None
) -> list[ObjectLinkRead]:
    query = select(ObjectLink).where(object_link_condition(scope))
    if object_id is not None:
        query = query.where(
            (ObjectLink.from_object_id == object_id)
            | (ObjectLink.to_object_id == object_id)
        )
    rows = await session.scalars(query.order_by(ObjectLink.object_link_id))
    return [ObjectLinkRead.model_validate(r) for r in rows.all()]

@router.get("/object-links/{link_id}", response_model=ObjectLinkRead)
async def get_object_link(
    link_id: IdPath, session: SessionDep, scope: ScopeDep
) -> ObjectLinkRead:
    row = await get_visible(
        session,
        ObjectLink,
        ObjectLink.object_link_id,
        link_id,
        object_link_condition(scope),
        "связь объектов",
    )
    return ObjectLinkRead.model_validate(row)

@router.post(
    "/object-links",
    response_model=ObjectLinkRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_object_link(
    body: ObjectLinkCreate, session: SessionDep, admin: AdminDep
) -> ObjectLinkRead:
    await ensure_exists(
        session, TrafficObject, body.from_object_id, "объект-источник потока"
    )
    await ensure_exists(
        session, TrafficObject, body.to_object_id, "объект-получатель потока"
    )
    row = ObjectLink(**body.model_dump())
    await create_entity(
        session,
        admin,
        row,
        "связь объектов",
        unique="Связь между этими объектами уже существует",
    )
    return ObjectLinkRead.model_validate(row)

@router.patch("/object-links/{link_id}", response_model=ObjectLinkRead)
async def update_object_link(
    link_id: IdPath,
    body: ObjectLinkUpdate,
    session: SessionDep,
    admin: AdminDep,
) -> ObjectLinkRead:
    row = await get_or_404(session, ObjectLink, link_id, "связь объектов")
    await update_entity(session, admin, row, body, "связь объектов")
    return ObjectLinkRead.model_validate(row)

@router.delete("/object-links/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_object_link(
    link_id: IdPath, session: SessionDep, admin: AdminDep
) -> None:
    row = await get_or_404(session, ObjectLink, link_id, "связь объектов")
    await delete_entity(session, admin, row, "связь объектов")

# Подходы
@router.get("/approaches", response_model=list[ApproachRead])
async def list_approaches(
    session: SessionDep, scope: ScopeDep, intersection_id: IdQuery = None
) -> list[ApproachRead]:
    query = select(Approach).where(approach_condition(scope))
    if intersection_id is not None:
        query = query.where(Approach.intersection_id == intersection_id)
    rows = await session.scalars(
        query.order_by(Approach.intersection_id, Approach.approach_no)
    )
    return [ApproachRead.model_validate(r) for r in rows.all()]

@router.get("/approaches/{approach_id}", response_model=ApproachRead)
async def get_approach(
    approach_id: IdPath, session: SessionDep, scope: ScopeDep
) -> ApproachRead:
    row = await get_visible(
        session,
        Approach,
        Approach.approach_id,
        approach_id,
        approach_condition(scope),
        "подход",
    )
    return ApproachRead.model_validate(row)

@router.post(
    "/approaches",
    response_model=ApproachRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_approach(
    body: ApproachCreate, session: SessionDep, admin: AdminDep
) -> ApproachRead:
    await ensure_exists(
        session, Intersection, body.intersection_id, "перекрёсток"
    )
    row = Approach(**body.model_dump())
    await create_entity(
        session,
        admin,
        row,
        "подход",
        unique="Подход с таким номером уже есть на этом перекрёстке",
    )
    return ApproachRead.model_validate(row)

@router.patch("/approaches/{approach_id}", response_model=ApproachRead)
async def update_approach(
    approach_id: IdPath,
    body: ApproachUpdate,
    session: SessionDep,
    admin: AdminDep,
) -> ApproachRead:
    row = await get_or_404(session, Approach, approach_id, "подход")
    await update_entity(
        session,
        admin,
        row,
        body,
        "подход",
        unique="Подход с таким номером уже есть на этом перекрёстке",
    )
    return ApproachRead.model_validate(row)

@router.delete("/approaches/{approach_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_approach(
    approach_id: IdPath, session: SessionDep, admin: AdminDep
) -> None:
    row = await get_or_404(session, Approach, approach_id, "подход")
    await delete_entity(
        session,
        admin,
        row,
        "подход",
        references="Подход нельзя удалить: у него есть полосы или связи",
    )

# Полосы
@router.get("/lanes", response_model=list[LaneRead])
async def list_lanes(
    session: SessionDep, scope: ScopeDep, approach_id: IdQuery = None
) -> list[LaneRead]:
    query = select(Lane).where(lane_condition(scope))
    if approach_id is not None:
        query = query.where(Lane.approach_id == approach_id)
    rows = await session.scalars(query.order_by(Lane.approach_id, Lane.lane_no))
    return [LaneRead.model_validate(r) for r in rows.all()]

@router.get("/lanes/{lane_id}", response_model=LaneRead)
async def get_lane(
    lane_id: IdPath, session: SessionDep, scope: ScopeDep
) -> LaneRead:
    row = await get_visible(
        session, Lane, Lane.lane_id, lane_id, lane_condition(scope), "полоса"
    )
    return LaneRead.model_validate(row)

@router.post(
    "/lanes", response_model=LaneRead, status_code=status.HTTP_201_CREATED
)
async def create_lane(
    body: LaneCreate, session: SessionDep, admin: AdminDep
) -> LaneRead:
    approach = await ensure_exists(
        session, Approach, body.approach_id, "подход"
    )
    await ensure_exists(session, LaneType, body.lane_type_id, "тип полосы")
    if body.observation_source_id is not None:
        await _check_object_source(
            session, body.observation_source_id, approach.intersection_id
        )
    row = Lane(**body.model_dump())
    await create_entity(
        session,
        admin,
        row,
        "полоса",
        unique="Полоса с таким номером уже есть на этом подходе",
    )
    return LaneRead.model_validate(row)

@router.patch("/lanes/{lane_id}", response_model=LaneRead)
async def update_lane(
    lane_id: IdPath,
    body: LaneUpdate,
    session: SessionDep,
    admin: AdminDep,
) -> LaneRead:
    row = await get_or_404(session, Lane, lane_id, "полоса")
    if body.lane_type_id is not None:
        await ensure_exists(session, LaneType, body.lane_type_id, "тип полосы")
    if body.observation_source_id is not None:
        approach = await get_or_404(session, Approach, row.approach_id, "подход")
        await _check_object_source(
            session, body.observation_source_id, approach.intersection_id
        )
    await update_entity(
        session,
        admin,
        row,
        body,
        "полоса",
        unique="Полоса с таким номером уже есть на этом подходе",
    )
    return LaneRead.model_validate(row)

@router.delete("/lanes/{lane_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_lane(
    lane_id: IdPath, session: SessionDep, admin: AdminDep
) -> None:
    row = await get_or_404(session, Lane, lane_id, "полоса")
    await delete_entity(
        session,
        admin,
        row,
        "полоса",
        references=(
            "Полосу нельзя удалить: с ней связаны направления, измерения "
            "или сценарии"
        ),
    )

# Разрешённые направления движения на полосе
@router.get("/lane-movements", response_model=list[LaneMovementRead])
async def list_lane_movements(
    session: SessionDep, scope: ScopeDep, lane_id: IdQuery = None
) -> list[LaneMovementRead]:
    query = select(LaneMovement).where(lane_movement_condition(scope))
    if lane_id is not None:
        query = query.where(LaneMovement.lane_id == lane_id)
    rows = await session.scalars(
        query.order_by(LaneMovement.lane_id, LaneMovement.movement_type_id)
    )
    return [LaneMovementRead.model_validate(r) for r in rows.all()]

@router.post(
    "/lane-movements",
    response_model=LaneMovementRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_lane_movement(
    body: LaneMovementCreate, session: SessionDep, admin: AdminDep
) -> LaneMovementRead:
    lane = await ensure_exists(session, Lane, body.lane_id, "полоса")
    await ensure_exists(
        session, MovementType, body.movement_type_id, "тип направления"
    )
    approach = await get_or_404(session, Approach, lane.approach_id, "подход")
    await _check_signal_group(
        session, body.signal_group_id, approach.intersection_id
    )
    if body.to_approach_id is not None:
        await ensure_exists(
            session, Approach, body.to_approach_id, "подход назначения"
        )
    row = LaneMovement(**body.model_dump())
    await create_entity(
        session,
        admin,
        row,
        "направление полосы",
        unique="Для полосы уже задано такое направление",
    )
    return LaneMovementRead.model_validate(row)

@router.patch(
    "/lane-movements/{lane_id}/{movement_type_id}",
    response_model=LaneMovementRead,
)
async def update_lane_movement(
    lane_id: IdPath,
    movement_type_id: SmallIdPath,
    body: LaneMovementUpdate,
    session: SessionDep,
    admin: AdminDep,
) -> LaneMovementRead:
    row = await get_or_404(
        session, LaneMovement, (lane_id, movement_type_id), "направление полосы"
    )
    if body.signal_group_id is not None:
        lane = await get_or_404(session, Lane, lane_id, "полоса")
        approach = await get_or_404(
            session, Approach, lane.approach_id, "подход"
        )
        await _check_signal_group(
            session, body.signal_group_id, approach.intersection_id
        )
    if body.to_approach_id is not None:
        await ensure_exists(
            session, Approach, body.to_approach_id, "подход назначения"
        )
    await update_entity(session, admin, row, body, "направление полосы")
    return LaneMovementRead.model_validate(row)

@router.delete(
    "/lane-movements/{lane_id}/{movement_type_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_lane_movement(
    lane_id: IdPath,
    movement_type_id: SmallIdPath,
    session: SessionDep,
    admin: AdminDep,
) -> None:
    row = await get_or_404(
        session, LaneMovement, (lane_id, movement_type_id), "направление полосы"
    )
    await delete_entity(session, admin, row, "направление полосы")