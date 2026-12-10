from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    SmallInteger,
    String,
    Text,
    false,
    func,
)
from sqlalchemy.orm import Mapped, MappedColumn, mapped_column

from src.shared.models.base import Base

_TZ = DateTime(timezone=True)

def _int_pk() -> MappedColumn[int]:
    return mapped_column(Integer, Identity(always=True), primary_key=True)

def _bigint_pk() -> MappedColumn[int]:
    return mapped_column(BigInteger, Identity(always=True), primary_key=True)

class AppUser(Base):
    __tablename__ = "app_user"
    app_user_id: Mapped[int] = _int_pk()
    login: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(150))
    is_blocked: Mapped[bool] = mapped_column(Boolean, server_default=false())
    created_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(_TZ)

class UserRole(Base):
    __tablename__ = "user_role"
    app_user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("app_user.app_user_id", ondelete="CASCADE"),
        primary_key=True,
    )
    app_role_id: Mapped[int] = mapped_column(
        SmallInteger,
        ForeignKey("app_role.app_role_id"),
        primary_key=True,
    )


class SystemParameter(Base):
    __tablename__ = "system_parameter"
    parameter_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    parameter_value: Mapped[str] = mapped_column(Text)
    unit: Mapped[str | None] = mapped_column(String(16))
    description: Mapped[str] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())
    updated_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("app_user.app_user_id")
    )

class OperatorAssignment(Base):
    __tablename__ = "operator_assignment"
    app_user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("app_user.app_user_id", ondelete="CASCADE"),
        primary_key=True,
    )
    traffic_object_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("traffic_object.traffic_object_id"),
        primary_key=True,
    )
    assigned_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())


class AuditLog(Base):
    __tablename__ = "audit_log"
    audit_log_id: Mapped[int] = _bigint_pk()
    changed_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now())
    app_user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("app_user.app_user_id")
    )
    entity_name: Mapped[str] = mapped_column(String(64))
    entity_key: Mapped[str] = mapped_column(String(64))
    attribute_name: Mapped[str] = mapped_column(String(64))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)