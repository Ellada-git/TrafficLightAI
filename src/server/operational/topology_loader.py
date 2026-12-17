from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.operational.domain import (
    ApproachDef,
    LaneDef,
    NeighborLink,
    ObjectTopology,
    PhaseDef,
    ProgramDef,
)
from src.server.operational.validation import SafetyLimits
from src.shared.models import (
    Approach,
    Intersection,
    Lane,
    LaneMovement,
    ObjectLink,
    ObservationSource,
    Phase,
    PhaseSignalGroup,
    RoadController,
    SafetyLimit,
    SignalProgram,
    TrafficObject,
)
from src.shared.models.reference import IntersectionType

logger = logging.getLogger(__name__)

@dataclass(frozen=True)
class LoadedObject:
    topology: ObjectTopology
    road_controller_id: int | None
    blind_lane_ids: frozenset[int]

    @property
    def traffic_object_id(self) -> int:
        return self.topology.traffic_object_id

    def problems(self) -> list[str]:
        topology = self.topology
        found: list[str] = []
        if not topology.sumo_tls_id:
            found.append("не задан sumo_tls_id")
        if topology.base_program is None or not topology.base_program.phases:
            found.append("нет программы регулирования с фазами")
        if not topology.observed_lanes:
            found.append("нет полос, привязанных к SUMO")
        if not topology.has_road_controller:
            found.append("не настроен дорожный контроллер")
        if topology.limits is None:
            found.append("не заданы ограничения безопасности")
        return found

async def _rows(session: AsyncSession, query: Any) -> list[Any]:
    return list((await session.scalars(query)).all())

def _group(rows: Iterable[Any], attribute: str) -> dict[int, list[Any]]:
    grouped: dict[int, list[Any]] = defaultdict(list)
    for row in rows:
        grouped[getattr(row, attribute)].append(row)
    return grouped

async def load_objects(
    session: AsyncSession, road_network_id: int | None = None
) -> dict[int, LoadedObject]:
    query = (
        select(TrafficObject, IntersectionType.code)
        .join(Intersection, Intersection.intersection_id == TrafficObject.intersection_id)
        .join(
            IntersectionType,
            IntersectionType.intersection_type_id == Intersection.intersection_type_id,
        )
        .where(
            TrafficObject.is_controllable.is_(True),
            TrafficObject.sumo_tls_id.is_not(None),
        )
        .order_by(TrafficObject.traffic_object_id)
        .execution_options(populate_existing=True)
    )
    if road_network_id is not None:
        query = query.where(Intersection.road_network_id == road_network_id)
    objects = (await session.execute(query)).all()
    if not objects:
        return {}

    object_ids = [obj.traffic_object_id for obj, _ in objects]
    intersection_ids = [obj.intersection_id for obj, _ in objects]

    def fresh(statement: Any) -> Any:
        # Параметры перечитываются периодически: кэш сессии не используется.
        return statement.execution_options(populate_existing=True)

    programs = await _rows(session, fresh(
        select(SignalProgram).where(SignalProgram.traffic_object_id.in_(object_ids))
        .order_by(SignalProgram.signal_program_id)
    ))
    phases = await _rows(session, fresh(
        select(Phase)
        .where(Phase.signal_program_id.in_([p.signal_program_id for p in programs]))
        .order_by(Phase.signal_program_id, Phase.phase_no)
    ))
    phase_groups = await _rows(session, fresh(
        select(PhaseSignalGroup)
        .where(PhaseSignalGroup.phase_id.in_([p.phase_id for p in phases]))
        .order_by(PhaseSignalGroup.signal_group_id)
    ))
    approaches = await _rows(session, fresh(
        select(Approach).where(Approach.intersection_id.in_(intersection_ids))
        .order_by(Approach.approach_no)
    ))
    lanes = await _rows(session, fresh(
        select(Lane).where(Lane.approach_id.in_([a.approach_id for a in approaches]))
        .order_by(Lane.lane_no)
    ))
    movements = await _rows(session, fresh(
        select(LaneMovement).where(LaneMovement.lane_id.in_([x.lane_id for x in lanes]))
    ))
    active_sources = set(await _rows(
        session,
        select(ObservationSource.observation_source_id).where(
            ObservationSource.traffic_object_id.in_(object_ids),
            ObservationSource.is_active.is_(True),
        ),
    ))
    limits = {
        row.traffic_object_id: row
        for row in await _rows(session, fresh(
            select(SafetyLimit).where(SafetyLimit.traffic_object_id.in_(object_ids))
        ))
    }
    controllers = {
        row.traffic_object_id: row
        for row in await _rows(session, fresh(
            select(RoadController).where(RoadController.traffic_object_id.in_(object_ids))
        ))
    }
    links = await _rows(session, fresh(
        select(ObjectLink).where(
            ObjectLink.from_object_id.in_(object_ids)
            | ObjectLink.to_object_id.in_(object_ids)
        ).order_by(ObjectLink.object_link_id)
    ))

    programs_by_object = _group(programs, "traffic_object_id")
    phases_by_program = _group(phases, "signal_program_id")
    groups_by_phase = _group(phase_groups, "phase_id")
    approaches_by_intersection = _group(approaches, "intersection_id")
    lanes_by_approach = _group(lanes, "approach_id")
    movements_by_lane = _group(movements, "lane_id")

    def phase_def(row: Phase) -> PhaseDef:
        return PhaseDef(
            phase_id=row.phase_id,
            phase_no=row.phase_no,
            signal_program_id=row.signal_program_id,
            name=row.name,
            min_green_s=row.min_green_s,
            default_green_s=row.default_green_s,
            max_green_s=row.max_green_s,
            yellow_s=row.yellow_s,
            all_red_s=row.all_red_s,
            signal_group_ids=tuple(
                item.signal_group_id for item in groups_by_phase.get(row.phase_id, [])
            ),
        )

    def lane_def(row: Lane, approach: Approach) -> LaneDef:
        return LaneDef(
            lane_id=row.lane_id,
            approach_id=approach.approach_id,
            approach_no=approach.approach_no,
            lane_no=row.lane_no,
            sumo_lane_id=row.sumo_lane_id,
            monitored_length_m=float(approach.monitored_length_m),
            speed_limit_kmh=float(approach.speed_limit_kmh),
            signal_group_ids=tuple(sorted(
                {m.signal_group_id for m in movements_by_lane.get(row.lane_id, [])}
            )),
        )

    result: dict[int, LoadedObject] = {}
    for obj, type_code in objects:
        object_id = obj.traffic_object_id
        approach_rows = approaches_by_intersection.get(obj.intersection_id, [])
        limit = limits.get(object_id)
        controller = controllers.get(object_id)

        topology = ObjectTopology(
            traffic_object_id=object_id,
            name=obj.name,
            is_controllable=obj.is_controllable,
            programs=tuple(
                ProgramDef(
                    signal_program_id=p.signal_program_id,
                    name=p.name,
                    is_fallback=p.is_fallback,
                    phases=tuple(
                        phase_def(x) for x in phases_by_program.get(p.signal_program_id, [])
                    ),
                )
                for p in programs_by_object.get(object_id, [])
            ),
            approaches=tuple(
                ApproachDef(
                    approach_id=a.approach_id,
                    approach_no=a.approach_no,
                    heading_deg=a.heading_deg,
                    monitored_length_m=float(a.monitored_length_m),
                    speed_limit_kmh=float(a.speed_limit_kmh),
                    lanes=tuple(
                        lane_def(x, a) for x in lanes_by_approach.get(a.approach_id, [])
                    ),
                )
                for a in approach_rows
            ),
            limits=None if limit is None else SafetyLimits(
                max_wait_s=limit.max_wait_s,
                min_cycle_s=limit.min_cycle_s,
                max_cycle_s=limit.max_cycle_s,
                max_observation_age_s=limit.max_observation_age_s,
                min_data_confidence=float(limit.min_data_confidence),
            ),
            sumo_tls_id=obj.sumo_tls_id,
            command_ttl_s=controller.command_ttl_s if controller else None,
            has_road_controller=controller is not None,
            intersection_type_code=type_code,
            links=tuple(
                NeighborLink(
                    from_object_id=link.from_object_id,
                    to_object_id=link.to_object_id,
                    length_m=float(link.length_m),
                    free_flow_speed_kmh=float(link.free_flow_speed_kmh),
                )
                for link in links
                if object_id in (link.from_object_id, link.to_object_id)
            ),
        )

        blind = frozenset(
            lane.lane_id
            for a in approach_rows
            for lane in lanes_by_approach.get(a.approach_id, [])
            if lane.sumo_lane_id and lane.observation_source_id not in active_sources
        )
        result[object_id] = LoadedObject(
            topology=topology,
            road_controller_id=controller.road_controller_id if controller else None,
            blind_lane_ids=blind,
        )
    return result