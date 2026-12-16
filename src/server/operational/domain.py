from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from src.server.operational.validation import CommandPhase, SafetyLimits

# Класс транспортного средства SUMO
VEHICLE_CODE_BY_VCLASS: dict[str, str] = {
    "passenger": "CAR",
    "truck": "TRUCK",
    "bus": "BUS",
    "motorcycle": "MOTORCYCLE",
    "bicycle": "BICYCLE",
    "emergency": "EMERGENCY",
}
DEFAULT_VEHICLE_CODE = "CAR"

# Приведённые единицы по умолчанию (вес транспортного средства в очереди).
DEFAULT_PCU_WEIGHTS: dict[str, float] = {
    "CAR": 1.0,
    "TRUCK": 2.0,
    "BUS": 2.0,
    "MOTORCYCLE": 0.5,
    "BICYCLE": 0.5,
    "EMERGENCY": 1.0,
}

class Interval(StrEnum):
    GREEN = "GREEN"
    YELLOW = "YELLOW"
    ALL_RED = "ALL_RED"
    UNKNOWN = "UNKNOWN"

@dataclass(frozen=True)
class OperationalConfig:
    # Шаг уровней длительностей для DQL, с.
    delta_s: int = 5
    # Размеры вектора состояния DQL (недостающее заполняется нулями).
    max_approaches: int = 4
    max_lanes_per_approach: int = 3
    max_phases: int = 4
    # Минимальная полнота наблюдений: доля наблюдаемых полос объекта.
    min_completeness: float = 1.0
    # Скорость, ниже которой транспортное средство считается стоящим, м/с.
    halting_speed_ms: float = 0.1
    # Максимальный зазор в очереди и от стоп-линии до первого ТС, м.
    queue_gap_m: float = 8.0
    pcu_weights: Mapping[str, float] = field(
        default_factory=lambda: dict(DEFAULT_PCU_WEIGHTS)
    )

# Топология объекта
@dataclass(frozen=True)
class PhaseDef:
    phase_id: int
    phase_no: int
    signal_program_id: int
    name: str | None
    min_green_s: int
    default_green_s: int
    max_green_s: int
    yellow_s: int
    all_red_s: int
    signal_group_ids: tuple[int, ...] = ()

@dataclass(frozen=True)
class ProgramDef:
    signal_program_id: int
    name: str
    is_fallback: bool
    phases: tuple[PhaseDef, ...]

@dataclass(frozen=True)
class LaneDef:
    lane_id: int
    approach_id: int
    approach_no: int
    lane_no: int
    sumo_lane_id: str | None
    monitored_length_m: float
    speed_limit_kmh: float
    # Сигнальные группы, обслуживающие полосу (через lane_movement).
    signal_group_ids: tuple[int, ...] = ()

@dataclass(frozen=True)
class ApproachDef:
    approach_id: int
    approach_no: int
    heading_deg: int | None
    monitored_length_m: float
    speed_limit_kmh: float
    lanes: tuple[LaneDef, ...] = ()

@dataclass(frozen=True)
class NeighborLink:
    from_object_id: int
    to_object_id: int
    length_m: float
    free_flow_speed_kmh: float

@dataclass(frozen=True)
class NeighborState:
    traffic_object_id: int
    observed_at: datetime
    cycle_s: float | None = None
    cycle_position_s: float | None = None
    current_phase_no: int | None = None
    load: float | None = None

@dataclass(frozen=True)
class ObjectTopology:
    traffic_object_id: int
    name: str
    is_controllable: bool
    programs: tuple[ProgramDef, ...]
    approaches: tuple[ApproachDef, ...]
    limits: SafetyLimits | None = None
    sumo_tls_id: str | None = None
    command_ttl_s: int | None = None
    has_road_controller: bool = False
    intersection_type_code: str = "CROSS"
    links: tuple[NeighborLink, ...] = ()

    @property
    def lanes(self) -> tuple[LaneDef, ...]:
        return tuple(
            sorted(
                (lane for approach in self.approaches for lane in approach.lanes),
                key=lambda lane: (lane.approach_no, lane.lane_no),
            )
        )

    @property
    def observed_lanes(self) -> tuple[LaneDef, ...]:
        return tuple(lane for lane in self.lanes if lane.sumo_lane_id)

    @property
    def base_program(self) -> ProgramDef | None:
        for program in self.programs:
            if program.is_fallback:
                return program
        return self.programs[0] if self.programs else None

# Наблюдения
@dataclass(frozen=True)
class LaneObservation:
    lane_id: int
    vehicle_count: int
    queued_vehicles: int
    queue_length_m: float
    mean_speed_kmh: float | None
    mean_wait_s: float
    # Число ТС по кодам справочника vehicle_type.
    vehicle_mix: Mapping[str, int]
    data_confidence: float

@dataclass(frozen=True)
class ControllerPhaseState:
    phase_no: int | None
    interval: Interval
    elapsed_s: float
    remaining_s: float
    # Положение внутри цикла и длина цикла, с (None, если не определены).
    cycle_position_s: float | None
    cycle_s: float | None
    program_id: str


@dataclass(frozen=True)
class ObjectObservation:
    traffic_object_id: int
    observed_at: datetime
    lanes: tuple[LaneObservation, ...]
    current_phase_no: int | None = None
    phase_elapsed_s: float | None = None

# Команда контроллеру
@dataclass(frozen=True)
class ControllerCommand:
    phases: tuple[CommandPhase, ...]
    ttl_s: int
    offset_s: int | None = None

@dataclass(frozen=True)
class CommandResult:
    ok: bool
    message: str
    applied_at: datetime | None = None
    valid_until: datetime | None = None