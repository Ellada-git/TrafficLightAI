from pydantic import BaseModel, ConfigDict


class ContractModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")


class RequestModel(ContractModel):
    model_config = ConfigDict(extra="forbid")