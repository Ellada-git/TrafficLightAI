from datetime import UTC, datetime
from typing import Annotated, Literal, Self

from pydantic import Field, TypeAdapter, model_validator

from src.shared.schemas.base import ContractModel, RequestModel
from src.shared.schemas.control import (
    ControlDecisionRead,
    ControllerCommandRead,
    Note300,
    ObjectStateRead,
)
from src.shared.schemas.network import EntityId
from src.shared.schemas.reference import Severity

# Журнал событий и уведомления
class EventLogRead(ContractModel):
    event_log_id: int
    occurred_at: datetime
    event_type_id: int
    traffic_object_id: int | None
    app_user_id: int | None
    control_decision_id: int | None
    details: str | None
    acknowledged_by: int | None
    acknowledged_at: datetime | None
    # Заполняются сервисным слоем из справочника event_type.
    event_type_code: str | None = None
    event_type_name: str | None = None
    severity: Severity | None = None


class EventLogFilter(RequestModel):
    date_from: datetime | None = None
    date_to: datetime | None = None
    traffic_object_id: EntityId | None = None
    severity: Severity | None = None
    only_unacknowledged: bool = False
    limit: int = Field(default=100, ge=1, le=500)
    offset: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _period_order(self) -> Self:
        if (
            self.date_from is not None
            and self.date_to is not None
            and self.date_from > self.date_to
        ):
            raise ValueError("date_from не должно быть позже date_to")
        return self


# Инциденты
class IncidentRead(ContractModel):
    incident_id: int
    traffic_object_id: int
    lane_id: int | None
    incident_kind_id: int
    detected_at: datetime
    description: str | None
    is_confirmed: bool | None
    resolved_at: datetime | None
    resolved_by: int | None
    incident_kind_code: str | None = None

class IncidentConfirmRequest(RequestModel):
    is_confirmed: bool
    description: Note300 | None = None

# Телеметрия для информационной панели
class LaneMeasurementRead(ContractModel):
    lane_id: int
    observed_at: datetime
    vehicle_count: int
    queued_vehicles: int
    queue_length_m: float
    mean_speed_kmh: float | None
    density_veh_km: float | None
    mean_wait_s: float
    is_congested: bool
    data_confidence: float

class ObjectSnapshot(ContractModel):
    traffic_object_id: int
    observed_at: datetime
    control_state_code: str | None = None
    current_phase_id: int | None = None
    lanes: list[LaneMeasurementRead] = Field(default_factory=list)

# сообщения сервера клиенту
def _now() -> datetime:
    return datetime.now(UTC)

class _WsServerBase(ContractModel):
    sent_at: datetime = Field(default_factory=_now)

class WsErrorPayload(ContractModel):
    code: str
    message: str

class WsSubscribedPayload(ContractModel):
    traffic_object_ids: list[int]

class WsEvent(_WsServerBase):
    type: Literal["event"] = "event"
    payload: EventLogRead

class WsDecisionProposed(_WsServerBase):
    type: Literal["decision_proposed"] = "decision_proposed"
    payload: ControlDecisionRead

class WsDecisionUpdated(_WsServerBase):
    type: Literal["decision_updated"] = "decision_updated"
    payload: ControlDecisionRead

class WsStateChanged(_WsServerBase):
    type: Literal["state_changed"] = "state_changed"
    payload: ObjectStateRead

class WsCommandResult(_WsServerBase):
    type: Literal["command_result"] = "command_result"
    payload: ControllerCommandRead

class WsIncident(_WsServerBase):
    type: Literal["incident"] = "incident"
    payload: IncidentRead

class WsSnapshot(_WsServerBase):
    type: Literal["snapshot"] = "snapshot"
    payload: ObjectSnapshot

class WsSubscribed(_WsServerBase):
    type: Literal["subscribed"] = "subscribed"
    payload: WsSubscribedPayload

class WsPong(_WsServerBase):
    type: Literal["pong"] = "pong"

class WsError(_WsServerBase):
    type: Literal["error"] = "error"
    payload: WsErrorPayload

WsServerMessage = Annotated[
    WsEvent
    | WsDecisionProposed
    | WsDecisionUpdated
    | WsStateChanged
    | WsCommandResult
    | WsIncident
    | WsSnapshot
    | WsSubscribed
    | WsPong
    | WsError,
    Field(discriminator="type"),
]

# сообщения клиента серверу
class WsSubscribe(RequestModel):
    type: Literal["subscribe"] = "subscribe"
    # None - все объекты, закреплённые за пользователем.
    traffic_object_ids: list[EntityId] | None = None

class WsUnsubscribe(RequestModel):
    type: Literal["unsubscribe"] = "unsubscribe"
    traffic_object_ids: list[EntityId] | None = None

class WsPing(RequestModel):
    type: Literal["ping"] = "ping"

WsClientMessage = Annotated[
    WsSubscribe | WsUnsubscribe | WsPing,
    Field(discriminator="type"),
]

WS_SERVER_MESSAGE_ADAPTER: TypeAdapter[WsServerMessage] = TypeAdapter(
    WsServerMessage
)
WS_CLIENT_MESSAGE_ADAPTER: TypeAdapter[WsClientMessage] = TypeAdapter(
    WsClientMessage
)