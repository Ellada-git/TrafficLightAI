from datetime import datetime
from typing import Annotated, Self

from pydantic import Field, StringConstraints, computed_field, model_validator

from src.shared.schemas.base import ContractModel, RequestModel
from src.shared.schemas.network import EntityId, Seconds
from src.shared.schemas.reference import (
    ArbitrationRuleCode,
    ControlMethodCode,
    ControlStateCode,
    ValidationCheckCode,
)

Note300 = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
]
Details300 = Annotated[str, StringConstraints(max_length=300)]


# Режим управления объекта
class ObjectStateRead(ContractModel):
    traffic_object_id: int
    control_state_id: int
    changed_at: datetime
    changed_by: int | None
    control_state_code: str | None = None

class SetModeRequest(RequestModel):

    traffic_object_id: EntityId
    control_state: ControlStateCode
    note: Note300 | None = None

    @model_validator(mode="after")
    def _manual_not_settable(self) -> Self:
        if self.control_state is ControlStateCode.MANUAL:
            raise ValueError(
                "ручное управление включается перехватом оператора, "
                "а не установкой режима"
            )
        return self

class StateChangeRead(ContractModel):
    state_change_id: int
    traffic_object_id: int
    from_state_id: int
    to_state_id: int
    state_change_reason_id: int
    app_user_id: int | None
    changed_at: datetime
    note: str | None
    from_state_code: str | None = None
    to_state_code: str | None = None
    reason_code: str | None = None

# Допуск к автоматизированному режиму
class ModeAdmissionCreate(RequestModel):
    traffic_object_id: EntityId
    basis_run_id: EntityId

class ModeAdmissionRead(ContractModel):
    mode_admission_id: int
    traffic_object_id: int
    admitted_by: int
    admitted_at: datetime
    basis_run_id: int
    revoked_at: datetime | None
    revoked_by: int | None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_active(self) -> bool:
        return self.revoked_at is None


# Ручное управление
class ManualTakeoverRequest(RequestModel):
    traffic_object_id: EntityId
    note: Note300 | None = None

class ManualReleaseRequest(RequestModel):
    traffic_object_id: EntityId
    note: Note300 | None = None

class DecisionPhaseInput(RequestModel):
    sequence_no: int = Field(gt=0, le=32_767)
    phase_id: EntityId
    green_s: Seconds

def _check_phases(phases: list[DecisionPhaseInput]) -> None:
    numbers = [p.sequence_no for p in phases]
    if len(set(numbers)) != len(numbers):
        raise ValueError("sequence_no фаз в решении должны быть уникальны")
    ids = [p.phase_id for p in phases]
    if len(set(ids)) != len(ids):
        raise ValueError("одна и та же фаза не может входить в решение дважды")

class ManualCommandRequest(RequestModel):

    traffic_object_id: EntityId
    phases: list[DecisionPhaseInput] = Field(min_length=1)
    offset_s: int | None = Field(default=None, ge=0)
    note: Note300 | None = None
    confirm_warnings: bool = False

    @model_validator(mode="after")
    def _phases_unique(self) -> Self:
        _check_phases(self.phases)
        return self

# Предложения и решения
class DecisionProposal(ContractModel):
    traffic_object_id: int
    observed_at: datetime | None = None
    control_method: ControlMethodCode
    arbitration_rule: ArbitrationRuleCode
    phases: list[DecisionPhaseInput] = Field(min_length=1)
    offset_s: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _phases_unique(self) -> Self:
        _check_phases(self.phases)
        return self

class DecisionPhaseRead(ContractModel):
    control_decision_id: int
    sequence_no: int
    phase_id: int
    green_s: int

class DecisionValidationRead(ContractModel):
    control_decision_id: int
    validation_check_id: int
    passed: bool
    is_blocking: bool
    details: str | None
    validation_check_code: str | None = None

class ControlDecisionRead(ContractModel):
    control_decision_id: int
    traffic_object_id: int
    observed_at: datetime | None
    created_at: datetime
    control_method_id: int
    arbitration_rule_id: int
    decision_status_id: int
    offset_s: int | None
    decided_by: int | None
    decided_at: datetime | None
    reject_reason: str | None
    control_method_code: str | None = None
    arbitration_rule_code: str | None = None
    decision_status_code: str | None = None
    # Заполняются сервисным слоем из decision_phase / decision_validation.
    phases: list[DecisionPhaseRead] = Field(default_factory=list)
    validations: list[DecisionValidationRead] = Field(default_factory=list)

class DecisionConfirmRequest(RequestModel):
    note: Note300 | None = None

class DecisionRejectRequest(RequestModel):
    reason: Note300

# Проверка допустимости
class ValidationItem(ContractModel):
    validation_check: ValidationCheckCode
    passed: bool
    is_blocking: bool = True
    details: Details300 | None = None


class ValidationReport(ContractModel):
    control_decision_id: int | None = None
    items: list[ValidationItem] = Field(default_factory=list)

    @computed_field
    @property
    def is_admissible(self) -> bool:
        return all(item.passed or not item.is_blocking for item in self.items)

    @computed_field
    @property
    def has_warnings(self) -> bool:
        return any(
            not item.passed and not item.is_blocking for item in self.items
        )

# Команда дорожному контроллеру
class ControllerCommandRead(ContractModel):
    controller_command_id: int
    control_decision_id: int
    road_controller_id: int
    command_status_id: int
    sent_at: datetime
    valid_until: datetime
    executed_at: datetime | None
    result_message: str | None
    command_status_code: str | None = None