from enum import StrEnum

from pydantic import Field

from src.shared.schemas.base import ContractModel

# Перечисления кодов
class Severity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"

class DeviceCategory(StrEnum):
    SOURCE = "SOURCE"
    CONTROLLER = "CONTROLLER"

class ControlStateCode(StrEnum):
    CLASSIC = "CLASSIC"
    DECISION_SUPPORT = "DECISION_SUPPORT"
    AUTOMATED = "AUTOMATED"
    MANUAL = "MANUAL"

class ControlMethodCode(StrEnum):
    CLASSIC = "CLASSIC"
    ASCT = "ASCT"
    DQL = "DQL"
    MANUAL = "MANUAL"

class ArbitrationRuleCode(StrEnum):
    DQL_WITH_ASCT_OFFSET = "DQL_WITH_ASCT_OFFSET"
    ASCT_RULES = "ASCT_RULES"
    CLASSIC_FALLBACK = "CLASSIC_FALLBACK"
    OPERATOR_COMMAND = "OPERATOR_COMMAND"

class DecisionStatusCode(StrEnum):
    CREATED = "CREATED"
    REJECTED_BY_VALIDATION = "REJECTED_BY_VALIDATION"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    CONFIRMED = "CONFIRMED"
    REJECTED_BY_OPERATOR = "REJECTED_BY_OPERATOR"
    CANCELLED = "CANCELLED"
    SENT = "SENT"

class ValidationCheckCode(StrEnum):
    TIMING = "TIMING"
    TOPOLOGY = "TOPOLOGY"
    APPLICABILITY = "APPLICABILITY"

class CommandStatusCode(StrEnum):
    SENT = "SENT"
    EXECUTED = "EXECUTED"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"

class EventTypeCode(StrEnum):
    LOGIN_SUCCESS = "LOGIN_SUCCESS"
    LOGIN_FAILED = "LOGIN_FAILED"
    USER_CHANGED = "USER_CHANGED"
    PARAMETER_CHANGED = "PARAMETER_CHANGED"
    STATE_CHANGED = "STATE_CHANGED"
    DECISION_APPLIED = "DECISION_APPLIED"
    DECISION_REJECTED = "DECISION_REJECTED"
    DATA_UNRELIABLE = "DATA_UNRELIABLE"
    SOURCE_FAILURE = "SOURCE_FAILURE"
    CONTROLLER_LINK_LOST = "CONTROLLER_LINK_LOST"
    FALLBACK_TO_CLASSIC = "FALLBACK_TO_CLASSIC"
    INCIDENT_SUSPECTED = "INCIDENT_SUSPECTED"
    PROCESS_FAILURE = "PROCESS_FAILURE"
    SIMULATION_FINISHED = "SIMULATION_FINISHED"

class IncidentKindCode(StrEnum):
    SUSPECTED_ACCIDENT = "SUSPECTED_ACCIDENT"
    LANE_BLOCKED = "LANE_BLOCKED"
    CONGESTION = "CONGESTION"
    STOPPED_VEHICLE = "STOPPED_VEHICLE"

class RunKindCode(StrEnum):
    TRAINING = "TRAINING"
    EVALUATION = "EVALUATION"

class RunStatusCode(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"

class StateChangeReasonCode(StrEnum):
    ADMIN_SET = "ADMIN_SET"
    ADMIN_ADMISSION = "ADMIN_ADMISSION"
    ADMIN_REVOCATION = "ADMIN_REVOCATION"
    OPERATOR_TAKEOVER = "OPERATOR_TAKEOVER"
    OPERATOR_RETURN = "OPERATOR_RETURN"
    DATA_FAILURE = "DATA_FAILURE"
    LINK_LOST = "LINK_LOST"

# Схемы справочников
class _CodeNameRead(ContractModel):
    code: str
    name: str

class AppRoleRead(_CodeNameRead):
    app_role_id: int

class VehicleTypeRead(_CodeNameRead):
    vehicle_type_id: int
    sumo_vclass: str

class MovementTypeRead(_CodeNameRead):
    movement_type_id: int
    sumo_dir: str

class LaneTypeRead(_CodeNameRead):
    lane_type_id: int

class IntersectionTypeRead(_CodeNameRead):
    intersection_type_id: int
    approach_count: int

class SignalGroupKindRead(_CodeNameRead):
    signal_group_kind_id: int

class ControlStateRead(_CodeNameRead):
    control_state_id: int

class ControlMethodRead(_CodeNameRead):
    control_method_id: int

class ArbitrationRuleRead(_CodeNameRead):
    arbitration_rule_id: int

class DecisionStatusRead(_CodeNameRead):
    decision_status_id: int

class ValidationCheckRead(_CodeNameRead):
    validation_check_id: int

class CommandStatusRead(_CodeNameRead):
    command_status_id: int

class EventTypeRead(_CodeNameRead):
    event_type_id: int
    severity: str

class IncidentKindRead(_CodeNameRead):
    incident_kind_id: int

class DeviceKindRead(_CodeNameRead):
    device_kind_id: int
    category: str

class RunKindRead(_CodeNameRead):
    run_kind_id: int

class RunStatusRead(_CodeNameRead):
    run_status_id: int

class MetricTypeRead(_CodeNameRead):
    metric_type_id: int
    unit: str

class StateChangeReasonRead(_CodeNameRead):
    state_change_reason_id: int

class ReferenceCatalog(ContractModel):
    app_roles: list[AppRoleRead] = Field(default_factory=list)
    vehicle_types: list[VehicleTypeRead] = Field(default_factory=list)
    movement_types: list[MovementTypeRead] = Field(default_factory=list)
    lane_types: list[LaneTypeRead] = Field(default_factory=list)
    intersection_types: list[IntersectionTypeRead] = Field(default_factory=list)
    signal_group_kinds: list[SignalGroupKindRead] = Field(default_factory=list)
    control_states: list[ControlStateRead] = Field(default_factory=list)
    control_methods: list[ControlMethodRead] = Field(default_factory=list)
    arbitration_rules: list[ArbitrationRuleRead] = Field(default_factory=list)
    decision_statuses: list[DecisionStatusRead] = Field(default_factory=list)
    validation_checks: list[ValidationCheckRead] = Field(default_factory=list)
    command_statuses: list[CommandStatusRead] = Field(default_factory=list)
    event_types: list[EventTypeRead] = Field(default_factory=list)
    incident_kinds: list[IncidentKindRead] = Field(default_factory=list)
    device_kinds: list[DeviceKindRead] = Field(default_factory=list)
    run_kinds: list[RunKindRead] = Field(default_factory=list)
    run_statuses: list[RunStatusRead] = Field(default_factory=list)
    metric_types: list[MetricTypeRead] = Field(default_factory=list)
    state_change_reasons: list[StateChangeReasonRead] = Field(
        default_factory=list
    )