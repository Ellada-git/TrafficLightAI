from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, HTTPException, status
from sqlalchemy import ColumnElement, or_, select, true
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import InstrumentedAttribute

from src.server.application.auth_service import (
    SessionDep,
    record_event,
    require_role,
)
from src.shared.models import (
    Approach,
    Base,
    Intersection,
    Lane,
    LaneMovement,
    ObjectLink,
    OperatorAssignment,
    RoadNetwork,
    TrafficComplex,
    TrafficObject,
)
from src.shared.schemas import EventTypeCode, RoleCode, UserInfo

SQLSTATE_NOT_NULL = "23502"
SQLSTATE_FOREIGN_KEY = "23503"
SQLSTATE_UNIQUE = "23505"
SQLSTATE_CHECK = "23514"

ReaderDep = Annotated[
    UserInfo,
    Depends(
        require_role(RoleCode.ADMIN, RoleCode.OPERATOR, RoleCode.RESEARCHER)
    ),
]

# Область видимости
@dataclass(frozen=True)
class Scope:
    object_ids: frozenset[int] | None

    @property
    def unrestricted(self) -> bool:
        return self.object_ids is None

    def can_access_object(self, traffic_object_id: int) -> bool:
        return (
            self.object_ids is None or traffic_object_id in self.object_ids
        )

async def load_scope(session: AsyncSession, user: UserInfo) -> Scope:
    if RoleCode.ADMIN in user.roles or RoleCode.RESEARCHER in user.roles:
        return Scope(None)
    rows = await session.scalars(
        select(OperatorAssignment.traffic_object_id).where(
            OperatorAssignment.app_user_id == user.app_user_id
        )
    )
    return Scope(frozenset(rows.all()))

async def get_scope(user: ReaderDep, session: SessionDep) -> Scope:
    return await load_scope(session, user)

ScopeDep = Annotated[Scope, Depends(get_scope)]

def object_id_condition(
    scope: Scope, column: InstrumentedAttribute[Any]
) -> ColumnElement[bool]:
    if scope.object_ids is None:
        return true()
    return column.in_(sorted(scope.object_ids))

def object_condition(scope: Scope) -> ColumnElement[bool]:
    return object_id_condition(scope, TrafficObject.traffic_object_id)

def _visible_intersection_ids(scope: Scope):  # noqa: ANN202
    return select(TrafficObject.intersection_id).where(
        object_condition(scope)
    )

def intersection_condition(scope: Scope) -> ColumnElement[bool]:
    if scope.object_ids is None:
        return true()
    return Intersection.intersection_id.in_(_visible_intersection_ids(scope))

def network_condition(scope: Scope) -> ColumnElement[bool]:
    if scope.object_ids is None:
        return true()
    return RoadNetwork.road_network_id.in_(
        select(Intersection.road_network_id).where(
            Intersection.intersection_id.in_(_visible_intersection_ids(scope))
        )
    )

def complex_condition(scope: Scope) -> ColumnElement[bool]:
    if scope.object_ids is None:
        return true()
    return TrafficComplex.traffic_complex_id.in_(
        select(TrafficObject.traffic_complex_id).where(
            object_condition(scope),
            TrafficObject.traffic_complex_id.is_not(None),
        )
    )

def approach_condition(scope: Scope) -> ColumnElement[bool]:
    if scope.object_ids is None:
        return true()
    return Approach.intersection_id.in_(_visible_intersection_ids(scope))

def lane_condition(scope: Scope) -> ColumnElement[bool]:
    if scope.object_ids is None:
        return true()
    return Lane.approach_id.in_(
        select(Approach.approach_id).where(approach_condition(scope))
    )

def lane_movement_condition(scope: Scope) -> ColumnElement[bool]:
    if scope.object_ids is None:
        return true()
    return LaneMovement.lane_id.in_(
        select(Lane.lane_id).where(lane_condition(scope))
    )

def object_link_condition(scope: Scope) -> ColumnElement[bool]:
    if scope.object_ids is None:
        return true()
    ids = sorted(scope.object_ids)
    return or_(
        ObjectLink.from_object_id.in_(ids),
        ObjectLink.to_object_id.in_(ids),
    )

# Доступ к записям
async def get_visible(
    session: AsyncSession,
    model: type[Base],
    pk_column: InstrumentedAttribute[Any],
    key: int,
    condition: ColumnElement[bool],
    label: str,
) -> Any:
    row = await session.scalar(
        select(model).where(pk_column == key, condition)
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Не найдено: {label}")
    return row

async def get_or_404(
    session: AsyncSession, model: type[Base], key: Any, label: str
) -> Any:
    row = await session.get(model, key)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Не найдено: {label}")
    return row

async def ensure_exists(
    session: AsyncSession, model: type[Base], key: Any, label: str
) -> Any:
    row = await session.get(model, key)
    if row is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Не найдено: {label} (id={key})",
        )
    return row

# Запись
async def flush_or_http(
    session: AsyncSession,
    *,
    unique: str = "Запись с такими значениями уже существует",
    references: str = (
        "Операция нарушает связи: запись используется другими данными"
    ),
) -> None:
    try:
        await session.flush()
    except IntegrityError as exc:
        state = getattr(exc.orig, "sqlstate", None)
        if state == SQLSTATE_UNIQUE:
            raise HTTPException(status.HTTP_409_CONFLICT, unique) from exc
        if state == SQLSTATE_FOREIGN_KEY:
            raise HTTPException(status.HTTP_409_CONFLICT, references) from exc
        if state in (SQLSTATE_CHECK, SQLSTATE_NOT_NULL):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Значения нарушают ограничения базы данных",
            ) from exc
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Операция нарушает ограничения целостности данных",
        ) from exc
    except DataError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Значение вне допустимого диапазона",
        ) from exc

def apply_update(entity: Base, body: Any) -> list[str]:
    data = body.model_dump(exclude_unset=True)
    if not data:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Не передано ни одного изменяемого поля",
        )
    attrs = {a.key: a for a in sa_inspect(type(entity)).column_attrs}
    changed: list[str] = []
    for name, value in data.items():
        attr = attrs.get(name)
        if attr is None:
            continue
        if value is None and not attr.columns[0].nullable:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                f"Поле {name} не может быть пустым",
            )
        if getattr(entity, name) != value:
            setattr(entity, name, value)
            changed.append(name)
    return changed

async def log_change(
    session: AsyncSession,
    admin: UserInfo,
    details: str,
    *,
    traffic_object_id: int | None = None,
) -> None:
    await record_event(
        session,
        EventTypeCode.PARAMETER_CHANGED,
        app_user_id=admin.app_user_id,
        traffic_object_id=traffic_object_id,
        details=details,
    )

def entity_key(entity: Base) -> int | tuple[Any, ...]:
    identity = sa_inspect(entity).identity
    if identity is None:
        raise RuntimeError("У записи ещё нет первичного ключа")
    return identity[0] if len(identity) == 1 else tuple(identity)

def _key_text(key: int | tuple[Any, ...]) -> str:
    if isinstance(key, tuple):
        return "/".join(str(part) for part in key)
    return str(key)

async def create_entity(
    session: AsyncSession,
    admin: UserInfo,
    row: Base,
    label: str,
    *,
    unique: str = "Запись с такими значениями уже существует",
    object_bound: bool = False,
) -> None:
    session.add(row)
    await flush_or_http(session, unique=unique)
    await session.refresh(row)
    key = entity_key(row)
    name = getattr(row, "name", None)
    title = f" «{name}»" if name else ""
    await log_change(
        session,
        admin,
        f"Создано: {label}{title} (id={_key_text(key)})",
        traffic_object_id=key if object_bound and isinstance(key, int) else None,
    )

async def update_entity(
    session: AsyncSession,
    admin: UserInfo,
    row: Base,
    body: Any,
    label: str,
    *,
    unique: str = "Запись с такими значениями уже существует",
    object_bound: bool = False,
    extra_changes: list[str] | None = None,
) -> None:
    changed = apply_update(row, body)
    changed.extend(extra_changes or [])
    await flush_or_http(session, unique=unique)
    if not changed:
        return
    key = entity_key(row)
    await log_change(
        session,
        admin,
        f"Изменено: {label} (id={_key_text(key)}): {', '.join(changed)}",
        traffic_object_id=key if object_bound and isinstance(key, int) else None,
    )

async def delete_entity(
    session: AsyncSession,
    admin: UserInfo,
    row: Base,
    label: str,
    *,
    references: str = (
        "Запись нельзя удалить: она используется другими данными"
    ),
) -> None:
    key = entity_key(row)
    await session.delete(row)
    await flush_or_http(session, references=references)
    await log_change(
        session, admin, f"Удалено: {label} (id={_key_text(key)})"
    )