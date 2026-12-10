from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
    true,
)
from sqlalchemy.orm import Mapped, MappedColumn, mapped_column

from src.shared.models.base import Base

_TZ = DateTime(timezone=True)

def _int_pk() -> MappedColumn[int]:
    return mapped_column(Integer, Identity(always=True), primary_key=True)

class RoadNetwork(Base):
    __tablename__ = "road_network"
    road_network_id: Mapped[int] = _int_pk()
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    sumo_net_file: Mapped[str | None] = mapped_column(String(260))
    created_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())


class TrafficComplex(Base):
    __tablename__ = "traffic_complex"
    __table_args__ = (UniqueConstraint("road_network_id", "name"),)
    traffic_complex_id: Mapped[int] = _int_pk()
    road_network_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("road_network.road_network_id")
    )
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text)

class Intersection(Base):
    __tablename__ = "intersection"
    __table_args__ = (UniqueConstraint("road_network_id", "name"),)
    intersection_id: Mapped[int] = _int_pk()
    road_network_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("road_network.road_network_id")
    )
    intersection_type_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("intersection_type.intersection_type_id")
    )
    name: Mapped[str] = mapped_column(String(100))
    address: Mapped[str | None] = mapped_column(String(200))
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    sumo_node_id: Mapped[str | None] = mapped_column(String(64))


class TrafficObject(Base):
    __tablename__ = "traffic_object"
    traffic_object_id: Mapped[int] = _int_pk()
    intersection_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("intersection.intersection_id"), unique=True
    )
    traffic_complex_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("traffic_complex.traffic_complex_id")
    )
    name: Mapped[str] = mapped_column(String(100))
    is_controllable: Mapped[bool] = mapped_column(Boolean, server_default=false())
    sumo_tls_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())


class ObjectLink(Base):
    __tablename__ = "object_link"
    __table_args__ = (UniqueConstraint("from_object_id", "to_object_id"),)
    object_link_id: Mapped[int] = _int_pk()
    from_object_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("traffic_object.traffic_object_id")
    )
    to_object_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("traffic_object.traffic_object_id")
    )
    length_m: Mapped[Decimal] = mapped_column(Numeric(7, 1))
    free_flow_speed_kmh: Mapped[int] = mapped_column(SmallInteger)


class RoadController(Base):
    __tablename__ = "road_controller"
    road_controller_id: Mapped[int] = _int_pk()
    traffic_object_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("traffic_object.traffic_object_id"), unique=True
    )
    device_kind_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("device_kind.device_kind_id")
    )
    endpoint: Mapped[str | None] = mapped_column(String(200))
    command_ttl_s: Mapped[int] = mapped_column(Integer)


class ObservationSource(Base):
    __tablename__ = "observation_source"
    __table_args__ = (UniqueConstraint("traffic_object_id", "name"),)
    observation_source_id: Mapped[int] = _int_pk()
    traffic_object_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("traffic_object.traffic_object_id")
    )
    device_kind_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("device_kind.device_kind_id")
    )
    name: Mapped[str] = mapped_column(String(100))
    endpoint: Mapped[str | None] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=true())

class Approach(Base):
    __tablename__ = "approach"
    __table_args__ = (UniqueConstraint("intersection_id", "approach_no"),)
    approach_id: Mapped[int] = _int_pk()
    intersection_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("intersection.intersection_id")
    )
    approach_no: Mapped[int] = mapped_column(SmallInteger)
    street_name: Mapped[str | None] = mapped_column(String(120))
    heading_deg: Mapped[int | None] = mapped_column(SmallInteger)
    monitored_length_m: Mapped[Decimal] = mapped_column(Numeric(6, 1))
    speed_limit_kmh: Mapped[int] = mapped_column(SmallInteger)
    sumo_edge_id: Mapped[str | None] = mapped_column(String(64))


class Lane(Base):
    __tablename__ = "lane"
    __table_args__ = (UniqueConstraint("approach_id", "lane_no"),)
    lane_id: Mapped[int] = _int_pk()
    approach_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("approach.approach_id")
    )
    lane_no: Mapped[int] = mapped_column(SmallInteger)
    lane_type_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("lane_type.lane_type_id")
    )
    width_m: Mapped[Decimal | None] = mapped_column(Numeric(3, 1))
    observation_source_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("observation_source.observation_source_id")
    )
    sumo_lane_id: Mapped[str | None] = mapped_column(String(64))

class SignalGroup(Base):
    __tablename__ = "signal_group"
    __table_args__ = (UniqueConstraint("traffic_object_id", "code"),)
    signal_group_id: Mapped[int] = _int_pk()
    traffic_object_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("traffic_object.traffic_object_id")
    )
    signal_group_kind_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("signal_group_kind.signal_group_kind_id")
    )
    code: Mapped[str] = mapped_column(String(16))
    name: Mapped[str | None] = mapped_column(String(100))
    approach_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("approach.approach_id")
    )

class LaneMovement(Base):
    __tablename__ = "lane_movement"
    lane_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("lane.lane_id"), primary_key=True
    )
    movement_type_id: Mapped[int] = mapped_column(
        SmallInteger,
        ForeignKey("movement_type.movement_type_id"),
        primary_key=True,
    )
    to_approach_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("approach.approach_id")
    )
    signal_group_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("signal_group.signal_group_id")
    )

class SafetyLimit(Base):
    __tablename__ = "safety_limit"
    traffic_object_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("traffic_object.traffic_object_id"),
        primary_key=True,
    )
    max_wait_s: Mapped[int] = mapped_column(Integer, server_default=text("120"))
    min_cycle_s: Mapped[int] = mapped_column(Integer)
    max_cycle_s: Mapped[int] = mapped_column(Integer)
    max_observation_age_s: Mapped[int] = mapped_column(Integer)
    min_data_confidence: Mapped[Decimal] = mapped_column(Numeric(3, 2))

class SignalProgram(Base):
    __tablename__ = "signal_program"
    __table_args__ = (UniqueConstraint("traffic_object_id", "name"),)
    signal_program_id: Mapped[int] = _int_pk()
    traffic_object_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("traffic_object.traffic_object_id")
    )
    name: Mapped[str] = mapped_column(String(100))
    is_fallback: Mapped[bool] = mapped_column(Boolean, server_default=false())

class Phase(Base):
    __tablename__ = "phase"
    __table_args__ = (UniqueConstraint("signal_program_id", "phase_no"),)
    phase_id: Mapped[int] = _int_pk()
    signal_program_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("signal_program.signal_program_id", ondelete="CASCADE")
    )
    phase_no: Mapped[int] = mapped_column(SmallInteger)
    name: Mapped[str | None] = mapped_column(String(100))
    min_green_s: Mapped[int] = mapped_column(Integer)
    default_green_s: Mapped[int] = mapped_column(Integer)
    max_green_s: Mapped[int] = mapped_column(Integer)
    yellow_s: Mapped[int] = mapped_column(Integer)
    all_red_s: Mapped[int] = mapped_column(Integer)

class PhaseSignalGroup(Base):
    __tablename__ = "phase_signal_group"
    phase_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("phase.phase_id", ondelete="CASCADE"),
        primary_key=True,
    )
    signal_group_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("signal_group.signal_group_id"),
        primary_key=True,
    )