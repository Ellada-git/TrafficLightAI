from datetime import datetime
from typing import Annotated, Self

from pydantic import Field, StringConstraints, model_validator

from src.shared.schemas.base import ContractModel, RequestModel

EntityId = Annotated[int, Field(gt=0, le=2_147_483_647)]
SmallId = Annotated[int, Field(gt=0, le=32_767)]
Seconds = Annotated[int, Field(gt=0, le=2_147_483_647)]

Name100 = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Name120 = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Text200 = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
Path260 = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=260)
]
SumoId = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]
Code16 = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)
]


# Дорожная сеть
class RoadNetworkCreate(RequestModel):
    name: Name100
    description: str | None = None
    sumo_net_file: Path260 | None = None

class RoadNetworkUpdate(RequestModel):
    name: Name100 | None = None
    description: str | None = None
    sumo_net_file: Path260 | None = None

class RoadNetworkRead(ContractModel):
    road_network_id: int
    name: str
    description: str | None
    sumo_net_file: str | None
    created_at: datetime

# Светофорный комплекс
class TrafficComplexCreate(RequestModel):
    road_network_id: EntityId
    name: Name100
    description: str | None = None

class TrafficComplexUpdate(RequestModel):
    name: Name100 | None = None
    description: str | None = None

class TrafficComplexRead(ContractModel):
    traffic_complex_id: int
    road_network_id: int
    name: str
    description: str | None

# Перекрёсток
class IntersectionCreate(RequestModel):
    road_network_id: EntityId
    intersection_type_id: SmallId
    name: Name100
    address: Text200 | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    sumo_node_id: SumoId | None = None

class IntersectionUpdate(RequestModel):
    intersection_type_id: SmallId | None = None
    name: Name100 | None = None
    address: Text200 | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    sumo_node_id: SumoId | None = None

class IntersectionRead(ContractModel):
    intersection_id: int
    road_network_id: int
    intersection_type_id: int
    name: str
    address: str | None
    latitude: float | None
    longitude: float | None
    sumo_node_id: str | None

# Светофорный объект
class TrafficObjectCreate(RequestModel):
    intersection_id: EntityId
    traffic_complex_id: EntityId | None = None
    name: Name100
    is_controllable: bool = False
    sumo_tls_id: SumoId | None = None

class TrafficObjectUpdate(RequestModel):
    traffic_complex_id: EntityId | None = None
    name: Name100 | None = None
    is_controllable: bool | None = None
    sumo_tls_id: SumoId | None = None

class TrafficObjectRead(ContractModel):
    traffic_object_id: int
    intersection_id: int
    traffic_complex_id: int | None
    name: str
    is_controllable: bool
    sumo_tls_id: str | None
    created_at: datetime

# Связь смежных светофорных объектов
class ObjectLinkCreate(RequestModel):
    from_object_id: EntityId
    to_object_id: EntityId
    length_m: float = Field(gt=0, le=999_999.9)
    free_flow_speed_kmh: SmallId

    @model_validator(mode="after")
    def _objects_differ(self) -> Self:
        if self.from_object_id == self.to_object_id:
            raise ValueError(
                "from_object_id и to_object_id не должны совпадать"
            )
        return self

class ObjectLinkUpdate(RequestModel):
    length_m: float | None = Field(default=None, gt=0, le=999_999.9)
    free_flow_speed_kmh: SmallId | None = None

class ObjectLinkRead(ContractModel):
    object_link_id: int
    from_object_id: int
    to_object_id: int
    length_m: float
    free_flow_speed_kmh: int

# Дорожный контроллер
class RoadControllerCreate(RequestModel):
    traffic_object_id: EntityId
    device_kind_id: SmallId
    endpoint: Text200 | None = None
    command_ttl_s: Seconds

class RoadControllerUpdate(RequestModel):
    device_kind_id: SmallId | None = None
    endpoint: Text200 | None = None
    command_ttl_s: Seconds | None = None

class RoadControllerRead(ContractModel):
    road_controller_id: int
    traffic_object_id: int
    device_kind_id: int
    endpoint: str | None
    command_ttl_s: int

# Источник наблюдений
class ObservationSourceCreate(RequestModel):
    traffic_object_id: EntityId
    device_kind_id: SmallId
    name: Name100
    endpoint: Text200 | None = None
    is_active: bool = True

class ObservationSourceUpdate(RequestModel):
    device_kind_id: SmallId | None = None
    name: Name100 | None = None
    endpoint: Text200 | None = None
    is_active: bool | None = None

class ObservationSourceRead(ContractModel):
    observation_source_id: int
    traffic_object_id: int
    device_kind_id: int
    name: str
    endpoint: str | None
    is_active: bool

# Подход
class ApproachCreate(RequestModel):
    intersection_id: EntityId
    approach_no: SmallId
    street_name: Name120 | None = None
    heading_deg: int | None = Field(default=None, ge=0, le=359)
    monitored_length_m: float = Field(gt=0, le=99_999.9)
    speed_limit_kmh: SmallId
    sumo_edge_id: SumoId | None = None

class ApproachUpdate(RequestModel):
    approach_no: SmallId | None = None
    street_name: Name120 | None = None
    heading_deg: int | None = Field(default=None, ge=0, le=359)
    monitored_length_m: float | None = Field(default=None, gt=0, le=99_999.9)
    speed_limit_kmh: SmallId | None = None
    sumo_edge_id: SumoId | None = None

class ApproachRead(ContractModel):
    approach_id: int
    intersection_id: int
    approach_no: int
    street_name: str | None
    heading_deg: int | None
    monitored_length_m: float
    speed_limit_kmh: int
    sumo_edge_id: str | None

# Полоса
class LaneCreate(RequestModel):
    approach_id: EntityId
    lane_no: SmallId
    lane_type_id: SmallId
    width_m: float | None = Field(default=None, gt=0, le=99.9)
    observation_source_id: EntityId | None = None
    sumo_lane_id: SumoId | None = None

class LaneUpdate(RequestModel):
    lane_no: SmallId | None = None
    lane_type_id: SmallId | None = None
    width_m: float | None = Field(default=None, gt=0, le=99.9)
    observation_source_id: EntityId | None = None
    sumo_lane_id: SumoId | None = None

class LaneRead(ContractModel):
    lane_id: int
    approach_id: int
    lane_no: int
    lane_type_id: int
    width_m: float | None
    observation_source_id: int | None
    sumo_lane_id: str | None

# Сигнальная группа
class SignalGroupCreate(RequestModel):
    traffic_object_id: EntityId
    signal_group_kind_id: SmallId
    code: Code16
    name: Name100 | None = None
    approach_id: EntityId | None = None

class SignalGroupUpdate(RequestModel):
    signal_group_kind_id: SmallId | None = None
    code: Code16 | None = None
    name: Name100 | None = None
    approach_id: EntityId | None = None

class SignalGroupRead(ContractModel):
    signal_group_id: int
    traffic_object_id: int
    signal_group_kind_id: int
    code: str
    name: str | None
    approach_id: int | None

# Разрешённое направление движения на полосе
class LaneMovementCreate(RequestModel):
    lane_id: EntityId
    movement_type_id: SmallId
    to_approach_id: EntityId | None = None
    signal_group_id: EntityId

class LaneMovementUpdate(RequestModel):
    to_approach_id: EntityId | None = None
    signal_group_id: EntityId | None = None

class LaneMovementRead(ContractModel):
    lane_id: int
    movement_type_id: int
    to_approach_id: int | None
    signal_group_id: int

# Другое
class SafetyLimitWrite(RequestModel):
    max_wait_s: Seconds = 120
    min_cycle_s: Seconds
    max_cycle_s: Seconds
    max_observation_age_s: Seconds
    min_data_confidence: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _cycle_bounds(self) -> Self:
        if self.min_cycle_s > self.max_cycle_s:
            raise ValueError("min_cycle_s не должно превышать max_cycle_s")
        return self

class SafetyLimitRead(ContractModel):
    traffic_object_id: int
    max_wait_s: int
    min_cycle_s: int
    max_cycle_s: int
    max_observation_age_s: int
    min_data_confidence: float

# Программа регулирования и фазы
class SignalProgramCreate(RequestModel):
    traffic_object_id: EntityId
    name: Name100
    is_fallback: bool = False

class SignalProgramUpdate(RequestModel):
    name: Name100 | None = None
    is_fallback: bool | None = None

class SignalProgramRead(ContractModel):
    signal_program_id: int
    traffic_object_id: int
    name: str
    is_fallback: bool

def _check_green_order(
    min_green: int | None, default_green: int | None, max_green: int | None
) -> None:
    """min_green_s <= default_green_s <= max_green_s среди переданных значений."""
    if min_green is not None and default_green is not None:
        if min_green > default_green:
            raise ValueError("min_green_s не должно превышать default_green_s")
    if default_green is not None and max_green is not None:
        if default_green > max_green:
            raise ValueError("default_green_s не должно превышать max_green_s")
    if min_green is not None and max_green is not None:
        if min_green > max_green:
            raise ValueError("min_green_s не должно превышать max_green_s")

class PhaseCreate(RequestModel):
    signal_program_id: EntityId
    phase_no: SmallId
    name: Name100 | None = None
    min_green_s: Seconds
    default_green_s: Seconds
    max_green_s: Seconds
    yellow_s: Seconds
    all_red_s: int = Field(ge=0, le=2_147_483_647)
    signal_group_ids: list[EntityId] = Field(default_factory=list)

    @model_validator(mode="after")
    def _green_order(self) -> Self:
        _check_green_order(
            self.min_green_s, self.default_green_s, self.max_green_s
        )
        return self

class PhaseUpdate(RequestModel):
    phase_no: SmallId | None = None
    name: Name100 | None = None
    min_green_s: Seconds | None = None
    default_green_s: Seconds | None = None
    max_green_s: Seconds | None = None
    yellow_s: Seconds | None = None
    all_red_s: int | None = Field(default=None, ge=0, le=2_147_483_647)
    # None - состав групп не меняется; список - полная замена состава.
    signal_group_ids: list[EntityId] | None = None

    @model_validator(mode="after")
    def _green_order(self) -> Self:
        _check_green_order(
            self.min_green_s, self.default_green_s, self.max_green_s
        )
        return self

class PhaseRead(ContractModel):
    phase_id: int
    signal_program_id: int
    phase_no: int
    name: str | None
    min_green_s: int
    default_green_s: int
    max_green_s: int
    yellow_s: int
    all_red_s: int
    signal_group_ids: list[int] = Field(default_factory=list)

class PhaseSignalGroupRead(ContractModel):
    phase_id: int
    signal_group_id: int


# Детали
class LaneDetail(LaneRead):
    movements: list[LaneMovementRead] = Field(default_factory=list)

class ApproachDetail(ApproachRead):
    lanes: list[LaneDetail] = Field(default_factory=list)

class IntersectionDetail(IntersectionRead):
    approaches: list[ApproachDetail] = Field(default_factory=list)

class SignalProgramDetail(SignalProgramRead):
    phases: list[PhaseRead] = Field(default_factory=list)

class TrafficObjectDetail(TrafficObjectRead):
    safety_limit: SafetyLimitRead | None = None
    road_controller: RoadControllerRead | None = None
    observation_sources: list[ObservationSourceRead] = Field(
        default_factory=list
    )
    signal_programs: list[SignalProgramRead] = Field(default_factory=list)