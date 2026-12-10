from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, MappedColumn, mapped_column

from src.shared.models.base import Base

_TZ = DateTime(timezone=True)

def _int_pk() -> MappedColumn[int]:
    return mapped_column(Integer, Identity(always=True), primary_key=True)

class SumoScenario(Base):

    __tablename__ = "sumo_scenario"

    sumo_scenario_id: Mapped[int] = _int_pk()
    road_network_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("road_network.road_network_id")
    )
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    route_file: Mapped[str | None] = mapped_column(String(260))
    duration_s: Mapped[int] = mapped_column(Integer)
    step_length_s: Mapped[Decimal] = mapped_column(Numeric(3, 2))
    random_seed: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("app_user.app_user_id")
    )
    created_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())


class ScenarioFlow(Base):

    __tablename__ = "scenario_flow"

    scenario_flow_id: Mapped[int] = _int_pk()
    sumo_scenario_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("sumo_scenario.sumo_scenario_id", ondelete="CASCADE"),
    )
    from_approach_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("approach.approach_id")
    )
    to_approach_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("approach.approach_id")
    )
    vehicle_type_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("vehicle_type.vehicle_type_id")
    )
    begin_s: Mapped[int] = mapped_column(Integer)
    end_s: Mapped[int] = mapped_column(Integer)
    vehicles_per_hour: Mapped[int] = mapped_column(Integer)


class ScenarioDisturbance(Base):

    __tablename__ = "scenario_disturbance"

    scenario_disturbance_id: Mapped[int] = _int_pk()
    sumo_scenario_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("sumo_scenario.sumo_scenario_id", ondelete="CASCADE"),
    )
    lane_id: Mapped[int] = mapped_column(Integer, ForeignKey("lane.lane_id"))
    incident_kind_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("incident_kind.incident_kind_id")
    )
    begin_s: Mapped[int] = mapped_column(Integer)
    end_s: Mapped[int] = mapped_column(Integer)


class MlModel(Base):

    __tablename__ = "ml_model"
    __table_args__ = (UniqueConstraint("name", "version"),)

    ml_model_id: Mapped[int] = _int_pk()
    name: Mapped[str] = mapped_column(String(100))
    version: Mapped[int] = mapped_column(Integer)
    intersection_type_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("intersection_type.intersection_type_id")
    )
    state_dim: Mapped[int] = mapped_column(Integer)
    action_dim: Mapped[int] = mapped_column(Integer)
    file_path: Mapped[str] = mapped_column(String(260))
    hyperparameters: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())


class ExperimentRun(Base):

    __tablename__ = "experiment_run"

    experiment_run_id: Mapped[int] = _int_pk()
    sumo_scenario_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("sumo_scenario.sumo_scenario_id")
    )
    run_kind_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("run_kind.run_kind_id")
    )
    control_method_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("control_method.control_method_id")
    )
    ml_model_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("ml_model.ml_model_id")
    )
    run_status_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("run_status.run_status_id")
    )
    random_seed: Mapped[int] = mapped_column(Integer)
    started_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("app_user.app_user_id")
    )
    queued_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(_TZ)
    finished_at: Mapped[datetime | None] = mapped_column(_TZ)
    error_message: Mapped[str | None] = mapped_column(String(500))


class ExperimentMetric(Base):

    __tablename__ = "experiment_metric"

    experiment_run_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("experiment_run.experiment_run_id", ondelete="CASCADE"),
        primary_key=True,
    )
    metric_type_id: Mapped[int] = mapped_column(
        SmallInteger,
        ForeignKey("metric_type.metric_type_id"),
        primary_key=True,
    )
    metric_value: Mapped[Decimal] = mapped_column(Numeric(14, 4))


class TrainingEpisode(Base):

    __tablename__ = "training_episode"

    experiment_run_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("experiment_run.experiment_run_id", ondelete="CASCADE"),
        primary_key=True,
    )
    episode_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    total_reward: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    avg_wait_s: Mapped[Decimal | None] = mapped_column(Numeric(10, 3))
    epsilon: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))