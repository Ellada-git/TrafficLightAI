from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

CHANNEL = "tlai_events"

class NotifyKind(StrEnum):
    EVENT = "event"
    DECISION = "decision"
    STATE = "state"
    COMMAND = "command"
    INCIDENT = "incident"

@dataclass(frozen=True)
class NotifyMessage:
    kind: NotifyKind
    key: int

def encode_payload(kind: NotifyKind, key: int) -> str:
    return json.dumps(
        {"kind": kind.value, "id": key}, separators=(",", ":")
    )

def parse_payload(raw: str | None) -> NotifyMessage | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    kind = data.get("kind")
    key = data.get("id")
    if not isinstance(kind, str):
        return None
    if not isinstance(key, int) or isinstance(key, bool) or key <= 0:
        return None
    try:
        return NotifyMessage(NotifyKind(kind), key)
    except ValueError:
        return None

async def notify(session: AsyncSession, kind: NotifyKind, key: int) -> None:
    await session.execute(
        text("SELECT pg_notify(:channel, :payload)"),
        {"channel": CHANNEL, "payload": encode_payload(kind, key)},
    )