from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from src.shared.db import dispose_engine, session_scope  # noqa: E402
from src.shared.models import (  # noqa: E402
    AppUser,
    Approach,
    Intersection,
    Lane,
    LaneMovement,
    ObjectLink,
    ObservationSource,
    OperatorAssignment,
    Phase,
    PhaseSignalGroup,
    RoadController,
    RoadNetwork,
    SafetyLimit,
    SignalGroup,
    SignalProgram,
    TrafficComplex,
    TrafficObject,
)
from src.shared.models.operational import ObjectState  # noqa: E402
from src.shared.models.reference import (  # noqa: E402
    ControlState,
    DeviceKind,
    IntersectionType,
    LaneType,
    MovementType,
    SignalGroupKind,
)

NET_FILE = PROJECT_ROOT / "data" / "sumo" / "demo.net.xml"
NETWORK_NAME = "Демонстрационная сеть"
COMPLEX_NAME = "Демонстрационный комплекс"

SPEED_LIMIT_KMH = 50
MONITORED_LENGTH_M = 150.0
COMMAND_TTL_S = 130  # максимальный цикл (120 с) и небольшой запас

MIN_GREEN_S = 10
MAX_GREEN_S = 60
SAFETY = {
    "max_wait_s": 120,
    "min_cycle_s": 40,
    "max_cycle_s": 120,
    "max_observation_age_s": 5,
    "min_data_confidence": Decimal("0.80"),
}

# Номера подходов идут по часовой стрелке от севера.
HEADINGS = {1: 0, 2: 90, 3: 180, 4: 270}
SIDES = {1: "с севера", 2: "с востока", 3: "с юга", 4: "с запада"}
# Фазы: номер, название, открываемые подходы.
PHASES = ((1, "Север-Юг", (1, 3)), (2, "Запад-Восток", (2, 4)))

@dataclass(frozen=True)
class ObjectSpec:
    tls_id: str
    name: str
    edges: dict[int, str]  # номер подхода -> участок SUMO
    streets: dict[int, str]

OBJECTS = (
    ObjectSpec(
        "J1",
        "Перекрёсток Главная — Первая",
        {1: "N1J1", 2: "J2J1", 3: "S1J1", 4: "W1J1"},
        {1: "ул. Первая", 2: "ул. Главная", 3: "ул. Первая", 4: "ул. Главная"},
    ),
    ObjectSpec(
        "J2",
        "Перекрёсток Главная — Вторая",
        {1: "N2J2", 2: "E2J2", 3: "S2J2", 4: "J1J2"},
        {1: "ул. Вторая", 2: "ул. Главная", 3: "ул. Вторая", 4: "ул. Главная"},
    ),
)
# Участок от одного объекта к другому: (откуда, куда, участок SUMO).
LINKS = (("J1", "J2", "J1J2"), ("J2", "J1", "J2J1"))

class SeedError(Exception):
    """Файл сети или справочники БД не подходят для заполнения."""

@dataclass(frozen=True)
class NetInfo:
    lane_lengths: dict[str, float]
    programs: dict[str, list[tuple[int, str]]]

def read_net(path: Path) -> NetInfo:
    if not path.is_file():
        raise SeedError(f"Нет файла {path}: сначала запустите scripts/build_sumo_network.py")
    root = ET.parse(path).getroot()
    lengths = {
        lane.get("id"): float(lane.get("length"))
        for edge in root.findall("edge")
        if edge.get("function") != "internal"
        for lane in edge.findall("lane")
    }
    programs = {
        logic.get("id"): [
            (round(float(p.get("duration"))), p.get("state")) for p in logic.findall("phase")
        ]
        for logic in root.findall("tlLogic")
    }
    for spec in OBJECTS:
        for edge_id in spec.edges.values():
            for index in (0, 1):
                if f"{edge_id}_{index}" not in lengths:
                    raise SeedError(f"В сети нет полосы {edge_id}_{index}")
        steps = programs.get(spec.tls_id)
        if steps is None or len(steps) != 3 * len(PHASES):
            raise SeedError(
                f"Для светофора {spec.tls_id} ожидается {3 * len(PHASES)} тактов программы"
            )
    return NetInfo(lengths, programs)

def reference_id(session: Session, model: type, code: str) -> int:
    key = model.__mapper__.primary_key[0]
    value = session.scalar(select(key).where(model.code == code))
    if value is None:
        raise SeedError(
            f"В справочнике {model.__tablename__} нет кода {code}: "
            "примените scripts/database/002_reference_data.sql"
        )
    return value

def add(session: Session, row):
    session.add(row)
    session.flush()
    return row

def seed_object(
    session: Session, spec: ObjectSpec, net: NetInfo, network_id: int, complex_id: int
) -> TrafficObject:
    intersection = add(session, Intersection(
        road_network_id=network_id,
        intersection_type_id=reference_id(session, IntersectionType, "CROSS"),
        name=spec.name,
        sumo_node_id=spec.tls_id,
    ))
    obj = add(session, TrafficObject(
        intersection_id=intersection.intersection_id,
        traffic_complex_id=complex_id,
        name=spec.name,
        is_controllable=True,
        sumo_tls_id=spec.tls_id,
    ))
    object_id = obj.traffic_object_id

    add(session, ObjectState(
        traffic_object_id=object_id,
        control_state_id=reference_id(session, ControlState, "CLASSIC"),
    ))
    add(session, SafetyLimit(traffic_object_id=object_id, **SAFETY))
    add(session, RoadController(
        traffic_object_id=object_id,
        device_kind_id=reference_id(session, DeviceKind, "SUMO_CONTROLLER"),
        endpoint=f"sumo://{spec.tls_id}",
        command_ttl_s=COMMAND_TTL_S,
    ))

    source_kind = reference_id(session, DeviceKind, "SUMO_SOURCE")
    lane_type = reference_id(session, LaneType, "GENERAL")
    group_kind = reference_id(session, SignalGroupKind, "VEHICLE")

    approaches: dict[int, Approach] = {}
    for number, edge_id in spec.edges.items():
        length = min(net.lane_lengths[f"{edge_id}_0"], MONITORED_LENGTH_M)
        approaches[number] = add(session, Approach(
            intersection_id=intersection.intersection_id,
            approach_no=number,
            street_name=spec.streets[number],
            heading_deg=HEADINGS[number],
            monitored_length_m=Decimal(f"{length:.1f}"),
            speed_limit_kmh=SPEED_LIMIT_KMH,
            sumo_edge_id=edge_id,
        ))

    groups: dict[int, int] = {}
    for number, approach in approaches.items():
        source = add(session, ObservationSource(
            traffic_object_id=object_id,
            device_kind_id=source_kind,
            name=f"Камера SUMO: подход {SIDES[number]}",
            endpoint=f"sumo://{spec.edges[number]}",
        ))
        group = add(session, SignalGroup(
            traffic_object_id=object_id,
            signal_group_kind_id=group_kind,
            code=f"SG{number}",
            name=f"Группа подхода {SIDES[number]}",
            approach_id=approach.approach_id,
        ))
        groups[number] = group.signal_group_id

        # Куда ведут направления: выход на сторону другого подхода.
        right = approaches[(number + 2) % 4 + 1]
        straight = approaches[(number + 1) % 4 + 1]
        left = approaches[number % 4 + 1]
        # lane_no 1 - левая полоса (у осевой), в SUMO это индекс 1.
        lanes = (
            (1, 1, (("LEFT", left),)),
            (2, 0, (("STRAIGHT", straight), ("RIGHT", right))),
        )
        for lane_no, sumo_index, movements in lanes:
            lane = add(session, Lane(
                approach_id=approach.approach_id,
                lane_no=lane_no,
                lane_type_id=lane_type,
                width_m=Decimal("3.2"),
                observation_source_id=source.observation_source_id,
                sumo_lane_id=f"{spec.edges[number]}_{sumo_index}",
            ))
            for code, target in movements:
                add(session, LaneMovement(
                    lane_id=lane.lane_id,
                    movement_type_id=reference_id(session, MovementType, code),
                    to_approach_id=target.approach_id,
                    signal_group_id=group.signal_group_id,
                ))

    program = add(session, SignalProgram(
        traffic_object_id=object_id, name="Базовая программа", is_fallback=True
    ))
    steps = net.programs[spec.tls_id]
    for index, (phase_no, name, opened) in enumerate(PHASES):
        green, yellow, all_red = (steps[3 * index + i][0] for i in range(3))
        phase = add(session, Phase(
            signal_program_id=program.signal_program_id,
            phase_no=phase_no,
            name=name,
            min_green_s=MIN_GREEN_S,
            default_green_s=green,
            max_green_s=MAX_GREEN_S,
            yellow_s=yellow,
            all_red_s=all_red,
        ))
        for number in opened:
            add(session, PhaseSignalGroup(
                phase_id=phase.phase_id, signal_group_id=groups[number]
            ))
    return obj

def seed(session: Session, net: NetInfo) -> dict[str, int]:
    network = add(session, RoadNetwork(
        name=NETWORK_NAME,
        description="Два связанных перекрёстка для эмуляции в SUMO",
        sumo_net_file=NET_FILE.relative_to(PROJECT_ROOT).as_posix(),
    ))
    group = add(session, TrafficComplex(
        road_network_id=network.road_network_id, name=COMPLEX_NAME
    ))
    ids = {
        spec.tls_id: seed_object(
            session, spec, net, network.road_network_id, group.traffic_complex_id
        ).traffic_object_id
        for spec in OBJECTS
    }
    for source, target, edge_id in LINKS:
        add(session, ObjectLink(
            from_object_id=ids[source],
            to_object_id=ids[target],
            length_m=Decimal(f"{net.lane_lengths[f'{edge_id}_0']:.1f}"),
            free_flow_speed_kmh=SPEED_LIMIT_KMH,
        ))
    return ids

def existing_objects(session: Session) -> dict[str, int]:
    rows = session.execute(
        select(TrafficObject.sumo_tls_id, TrafficObject.traffic_object_id)
        .join(Intersection, Intersection.intersection_id == TrafficObject.intersection_id)
        .join(RoadNetwork, RoadNetwork.road_network_id == Intersection.road_network_id)
        .where(RoadNetwork.name == NETWORK_NAME)
    )
    return dict(rows.all())

def assign_operator(session: Session, login: str, object_ids: list[int]) -> None:
    user_id = session.scalar(select(AppUser.app_user_id).where(AppUser.login == login))
    if user_id is None:
        raise SeedError(f"Пользователь {login!r} не найден")
    for object_id in object_ids:
        if session.get(OperatorAssignment, (user_id, object_id)) is None:
            add(session, OperatorAssignment(app_user_id=user_id, traffic_object_id=object_id))

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--operator", metavar="LOGIN", help="закрепить объекты за этим пользователем"
    )
    args = parser.parse_args()

    try:
        with session_scope() as session:
            ids = existing_objects(session)
            if ids:
                print("Демонстрационная сеть уже есть в БД, повторно не создаётся.")
            else:
                ids = seed(session, read_net(NET_FILE))
                print("Демонстрационная сеть создана.")
            if args.operator:
                assign_operator(session, args.operator, list(ids.values()))
                print(f"Объекты закреплены за пользователем {args.operator!r}.")
    except SeedError as exc:
        print(exc)
        return 1
    finally:
        dispose_engine()

    for tls_id, object_id in sorted(ids.items()):
        print(f"  {tls_id}: traffic_object_id={object_id}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())