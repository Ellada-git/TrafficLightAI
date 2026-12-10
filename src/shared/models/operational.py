from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    true,
)
from sqlalchemy.orm import Mapped, MappedColumn, mapped_column

from src.shared.models.base import Base

_TZ = DateTime(timezone=True)

def _int_pk() -> MappedColumn[int]:
    return mapped_column(Integer, Identity(always=True), primary_key=True)


def _bigint_pk() -> MappedColumn[int]:
    return mapped_column(BigInteger, Identity(always=True), primary_key=True)

class ObjectState(Base):

    __tablename__ = "object_state"

    traffic_object_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("traffic_object.traffic_object_id"),
        primary_key=True,
    )
    control_state_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("control_state.control_state_id")
    )
    changed_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())
    changed_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("app_user.app_user_id")
    )

class StateChange(Base):

    __tablename__ = "state_change"

    state_change_id: Mapped[int] = _bigint_pk()
    traffic_object_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("traffic_object.traffic_object_id")
    )
    from_state_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("control_state.control_state_id")
    )
    to_state_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("control_state.control_state_id")
    )
    state_change_reason_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("state_change_reason.state_change_reason_id")
    )
    app_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("app_user.app_user_id")
    )
    changed_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())
    note: Mapped[str | None] = mapped_column(String(300))


class ModeAdmission(Base):

    __tablename__ = "mode_admission"

    mode_admission_id: Mapped[int] = _int_pk()
    traffic_object_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("traffic_object.traffic_object_id")
    )
    admitted_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("app_user.app_user_id")
    )
    admitted_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())
    basis_run_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("experiment_run.experiment_run_id")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(_TZ)
    revoked_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("app_user.app_user_id")
    )

class LaneMeasurement(Base):

    __tablename__ = "lane_measurement"

    lane_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("lane.lane_id"), primary_key=True
    )
    observed_at: Mapped[datetime] = mapped_column(_TZ, primary_key=True)
    vehicle_count: Mapped[int] = mapped_column(Integer)
    queued_vehicles: Mapped[int] = mapped_column(Integer)
    queue_length_m: Mapped[Decimal] = mapped_column(Numeric(7, 1))
    mean_speed_kmh: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    density_veh_km: Mapped[Decimal | None] = mapped_column(Numeric(6, 1))
    mean_wait_s: Mapped[Decimal] = mapped_column(Numeric(7, 1))
    is_congested: Mapped[bool] = mapped_column(Boolean)
    data_confidence: Mapped[Decimal] = mapped_column(Numeric(3, 2))


class LaneMeasurementMix(Base):

    __tablename__ = "lane_measurement_mix"

    lane_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("lane.lane_id"), primary_key=True
    )
    observed_at: Mapped[datetime] = mapped_column(_TZ, primary_key=True)
    vehicle_type_id: Mapped[int] = mapped_column(
        SmallInteger,
        ForeignKey("vehicle_type.vehicle_type_id"),
        primary_key=True,
    )
    vehicle_count: Mapped[int] = mapped_column(Integer)

class ControlDecision(Base):

    __tablename__ = "control_decision"

    control_decision_id: Mapped[int] = _bigint_pk()
    traffic_object_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("traffic_object.traffic_object_id")
    )
    observed_at: Mapped[datetime | None] = mapped_column(_TZ)
    created_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())
    control_method_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("control_method.control_method_id")
    )
    arbitration_rule_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("arbitration_rule.arbitration_rule_id")
    )
    decision_status_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("decision_status.decision_status_id")
    )
    offset_s: Mapped[int | None] = mapped_column(Integer)
    decided_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("app_user.app_user_id")
    )
    decided_at: Mapped[datetime | None] = mapped_column(_TZ)
    reject_reason: Mapped[str | None] = mapped_column(String(300))

class DecisionPhase(Base):

    __tablename__ = "decision_phase"
    __table_args__ = (UniqueConstraint("control_decision_id", "phase_id"),)

    control_decision_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("control_decision.control_decision_id", ondelete="CASCADE"),
        primary_key=True,
    )
    sequence_no: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    phase_id: Mapped[int] = mapped_column(Integer, ForeignKey("phase.phase_id"))
    green_s: Mapped[int] = mapped_column(Integer)


class DecisionValidation(Base):

    __tablename__ = "decision_validation"

    control_decision_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("control_decision.control_decision_id", ondelete="CASCADE"),
        primary_key=True,
    )
    validation_check_id: Mapped[int] = mapped_column(
        SmallInteger,
        ForeignKey("validation_check.validation_check_id"),
        primary_key=True,
    )
    passed: Mapped[bool] = mapped_column(Boolean)
    is_blocking: Mapped[bool] = mapped_column(Boolean, server_default=true())
    details: Mapped[str | None] = mapped_column(String(300))

class ControllerCommand(Base):

    __tablename__ = "controller_command"

    controller_command_id: Mapped[int] = _bigint_pk()
    control_decision_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("control_decision.control_decision_id"),
        unique=True,
    )
    road_controller_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("road_controller.road_controller_id")
    )
    command_status_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("command_status.command_status_id")
    )
    sent_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())
    valid_until: Mapped[datetime] = mapped_column(_TZ)
    executed_at: Mapped[datetime | None] = mapped_column(_TZ)
    result_message: Mapped[str | None] = mapped_column(String(300))

class Incident(Base):

    __tablename__ = "incident"

    incident_id: Mapped[int] = _bigint_pk()
    traffic_object_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("traffic_object.traffic_object_id")
    )
    lane_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("lane.lane_id")
    )
    incident_kind_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("incident_kind.incident_kind_id")
    )
    detected_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())
    description: Mapped[str | None] = mapped_column(String(300))
    is_confirmed: Mapped[bool | None] = mapped_column(Boolean)
    resolved_at: Mapped[datetime | None] = mapped_column(_TZ)
    resolved_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("app_user.app_user_id")
    )


class EventLog(Base):

    __tablename__ = "event_log"

    event_log_id: Mapped[int] = _bigint_pk()
    occurred_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())
    event_type_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("event_type.event_type_id")
    )
    traffic_object_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("traffic_object.traffic_object_id")
    )
    app_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("app_user.app_user_id")
    )
    control_decision_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("control_decision.control_decision_id")
    )
    details: Mapped[str | None] = mapped_column(String(500))
    acknowledged_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("app_user.app_user_id")
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(_TZ)