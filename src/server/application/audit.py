from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.shared.models import AuditLog
from src.shared.schemas import UserInfo

Change = tuple[Any, Any]

_KEY_MAX = 64


def snapshot(entity: object, attributes: Iterable[str]) -> dict[str, Any]:
    return {name: getattr(entity, name) for name in attributes}

def _is_number(value: object) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(
        value, bool
    )

def _same(old: Any, new: Any) -> bool:
    if _is_number(old) and _is_number(new):
        return Decimal(str(old)) == Decimal(str(new))
    if isinstance(old, (list, tuple, set)) and isinstance(
        new, (list, tuple, set)
    ):
        return list(old) == list(new)
    return bool(old == new)

def diff(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, Change]:
    changes: dict[str, Change] = {}
    for name, new_value in new.items():
        if name in old and _same(old[name], new_value):
            continue
        changes[name] = (old.get(name), new_value)
    return changes

def creation_changes(new: Mapping[str, Any]) -> dict[str, Change]:
    return {name: (None, value) for name, value in new.items()}

def deletion_changes(old: Mapping[str, Any]) -> dict[str, Change]:
    return {name: (value, None) for name, value in old.items()}

def format_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (list, tuple, set)):
        items = sorted(value) if isinstance(value, set) else value
        return ",".join(str(format_value(item)) for item in items)
    return str(value)

async def record_changes(
    session: AsyncSession,
    user: UserInfo,
    entity_name: str,
    entity_key: object,
    changes: Mapping[str, Change],
) -> int:
    if not changes:
        return 0
    key = str(entity_key)[:_KEY_MAX]
    session.add_all(
        AuditLog(
            app_user_id=user.app_user_id,
            entity_name=entity_name[:_KEY_MAX],
            entity_key=key,
            attribute_name=attribute[:_KEY_MAX],
            old_value=format_value(old),
            new_value=format_value(new),
        )
        for attribute, (old, new) in changes.items()
    )
    await session.flush()
    return len(changes)