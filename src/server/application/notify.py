from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

CHANNEL = "tlai_events"
CONTROL_CHANNEL = "tlai_control"

class NotifyKind(StrEnum):
    EVENT = "event"
    DECISION = "decision"
    STATE = "state"
    COMMAND = "command"
    INCIDENT = "incident"

class ControlRequestKind(StrEnum):
    STATE_CHANGED = "state_changed"
    DECISION_CONFIRMED = "decision_confirmed"
    MANUAL_COMMAND = "manual_command"

@dataclass(frozen=True)
class NotifyMessage:
    kind: NotifyKind
    key: int

@dataclass(frozen=True)
class ControlRequest:
    kind: ControlRequestKind
    key: int

def _encode(kind: str, key: int) -> str:
    return json.dumps({"kind": kind, "id": key}, separators=(",", ":"))

def _decode(raw: str | None) -> tuple[str, int] | None:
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
    return kind, key

async def _send(session: AsyncSession, channel: str, payload: str) -> None:
    await session.execute(
        text("SELECT pg_notify(:channel, :payload)"),
        {"channel": channel, "payload": payload},
    )

def encode_payload(kind: NotifyKind, key: int) -> str:
    return _encode(kind.value, key)

def parse_payload(raw: str | None) -> NotifyMessage | None:
    decoded = _decode(raw)
    if decoded is None:
        return None
    kind, key = decoded
    try:
        return NotifyMessage(NotifyKind(kind), key)
    except ValueError:
        return None

async def notify(session: AsyncSession, kind: NotifyKind, key: int) -> None:
    await _send(session, CHANNEL, encode_payload(kind, key))

def encode_control_payload(kind: ControlRequestKind, key: int) -> str:
    return _encode(kind.value, key)

def parse_control_payload(raw: str | None) -> ControlRequest | None:
    decoded = _decode(raw)
    if decoded is None:
        return None
    kind, key = decoded
    try:
        return ControlRequest(ControlRequestKind(kind), key)
    except ValueError:
        return None

async def notify_control(
    session: AsyncSession, kind: ControlRequestKind, key: int
) -> None:
    await _send(session, CONTROL_CHANNEL, encode_control_payload(kind, key))