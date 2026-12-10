from __future__ import annotations

from sqlalchemy import CHAR, Identity, SmallInteger, String
from sqlalchemy.orm import Mapped, MappedColumn, mapped_column

from src.shared.models.base import Base


def _smallint_pk() -> MappedColumn[int]:
    return mapped_column(SmallInteger, Identity(always=True), primary_key=True)


class CodeNameMixin:
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(100))

class AppRole(CodeNameMixin, Base):
    __tablename__ = "app_role"
    app_role_id: Mapped[int] = _smallint_pk()

class DeviceKind(CodeNameMixin, Base):
    __tablename__ = "device_kind"
    device_kind_id: Mapped[int] = _smallint_pk()
    category: Mapped[str] = mapped_column(String(12))  # SOURCE | CONTROLLER

class VehicleType(CodeNameMixin, Base):
    __tablename__ = "vehicle_type"
    vehicle_type_id: Mapped[int] = _smallint_pk()
    sumo_vclass: Mapped[str] = mapped_column(String(32))

class MovementType(CodeNameMixin, Base):
    __tablename__ = "movement_type"
    movement_type_id: Mapped[int] = _smallint_pk()
    sumo_dir: Mapped[str] = mapped_column(CHAR(1))

class LaneType(CodeNameMixin, Base):
    __tablename__ = "lane_type"
    lane_type_id: Mapped[int] = _smallint_pk()

class IntersectionType(CodeNameMixin, Base):
    __tablename__ = "intersection_type"
    intersection_type_id: Mapped[int] = _smallint_pk()
    approach_count: Mapped[int] = mapped_column(SmallInteger)

class SignalGroupKind(CodeNameMixin, Base):
    __tablename__ = "signal_group_kind"
    signal_group_kind_id: Mapped[int] = _smallint_pk()

class ControlState(CodeNameMixin, Base):
    __tablename__ = "control_state"
    control_state_id: Mapped[int] = _smallint_pk()

class ControlMethod(CodeNameMixin, Base):
    __tablename__ = "control_method"
    control_method_id: Mapped[int] = _smallint_pk()

class ArbitrationRule(CodeNameMixin, Base):
    __tablename__ = "arbitration_rule"
    arbitration_rule_id: Mapped[int] = _smallint_pk()

class DecisionStatus(CodeNameMixin, Base):
    __tablename__ = "decision_status"
    decision_status_id: Mapped[int] = _smallint_pk()

class ValidationCheck(CodeNameMixin, Base):
    __tablename__ = "validation_check"
    validation_check_id: Mapped[int] = _smallint_pk()

class CommandStatus(CodeNameMixin, Base):
    __tablename__ = "command_status"
    command_status_id: Mapped[int] = _smallint_pk()

class StateChangeReason(CodeNameMixin, Base):
    __tablename__ = "state_change_reason"
    state_change_reason_id: Mapped[int] = _smallint_pk()

class EventType(CodeNameMixin, Base):
    __tablename__ = "event_type"
    event_type_id: Mapped[int] = _smallint_pk()
    severity: Mapped[str] = mapped_column(String(8))  # INFO | WARNING | CRITICAL

class IncidentKind(CodeNameMixin, Base):
    __tablename__ = "incident_kind"
    incident_kind_id: Mapped[int] = _smallint_pk()

class RunKind(CodeNameMixin, Base):
    __tablename__ = "run_kind"
    run_kind_id: Mapped[int] = _smallint_pk()

class RunStatus(CodeNameMixin, Base):
    __tablename__ = "run_status"
    run_status_id: Mapped[int] = _smallint_pk()

class MetricType(CodeNameMixin, Base):
    __tablename__ = "metric_type"
    metric_type_id: Mapped[int] = _smallint_pk()
    unit: Mapped[str] = mapped_column(String(16))