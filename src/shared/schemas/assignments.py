from datetime import datetime

from pydantic import Field

from src.shared.schemas.base import ContractModel, RequestModel
from src.shared.schemas.network import EntityId

class OperatorAssignmentRead(ContractModel):
    traffic_object_id: int
    assigned_at: datetime

class OperatorAssignmentsPut(RequestModel):
    traffic_object_ids: list[EntityId] = Field(max_length=1000)