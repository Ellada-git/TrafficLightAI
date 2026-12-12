from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import psycopg
from psycopg.conninfo import make_conninfo
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.application.notify import (
    CHANNEL,
    NotifyKind,
    NotifyMessage,
    parse_payload,
)
from src.server.application.ws_hub import WsHub, hub as default_hub
from src.shared.config import get_settings
from src.shared.db import get_async_session_factory
from src.shared.models import (
    ArbitrationRule,
    CommandStatus,
    ControlDecision,
    ControllerCommand,
    ControlMethod,
    ControlState,
    DecisionPhase,
    DecisionStatus,
    DecisionValidation,
    EventLog,
    EventType,
    Incident,
    IncidentKind,
    ObjectState,
    RoadController,
    ValidationCheck,
)
from src.shared.schemas import (
    ContractModel,
    ControlDecisionRead,
    ControllerCommandRead,
    DecisionPhaseRead,
    DecisionValidationRead,
    EventLogRead,
    IncidentRead,
    ObjectStateRead,
    RoleCode,
    Severity,
    WsCommandResult,
    WsDecisionProposed,
    WsDecisionUpdated,
    WsEvent,
    WsIncident,
    WsStateChanged,
)

logger = logging.getLogger(__name__)

RECONNECT_MIN_S = 1.0
RECONNECT_MAX_S = 30.0

AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"

SessionFactory = Callable[[], AsyncSession]
Connector = Callable[[], Awaitable[psycopg.AsyncConnection]]

@dataclass(frozen=True)
class Routed:
    traffic_object_id: int | None
    message: ContractModel

async def _load_event(session: AsyncSession, key: int) -> Routed | None:
    row = (
        await session.execute(
            select(EventLog, EventType)
            .join(EventType, EventType.event_type_id == EventLog.event_type_id)
            .where(EventLog.event_log_id == key)
        )
    ).one_or_none()
    if row is None:
        return None
    event, event_type = row
    payload = EventLogRead.model_validate(event).model_copy(
        update={
            "event_type_code": event_type.code,
            "event_type_name": event_type.name,
            "severity": Severity(event_type.severity),
        }
    )
    return Routed(event.traffic_object_id, WsEvent(payload=payload))


async def _load_decision(session: AsyncSession, key: int) -> Routed | None:
    row = (
        await session.execute(
            select(
                ControlDecision,
                ControlMethod.code,
                ArbitrationRule.code,
                DecisionStatus.code,
            )
            .join(
                ControlMethod,
                ControlMethod.control_method_id
                == ControlDecision.control_method_id,
            )
            .join(
                ArbitrationRule,
                ArbitrationRule.arbitration_rule_id
                == ControlDecision.arbitration_rule_id,
            )
            .join(
                DecisionStatus,
                DecisionStatus.decision_status_id
                == ControlDecision.decision_status_id,
            )
            .where(ControlDecision.control_decision_id == key)
        )
    ).one_or_none()
    if row is None:
        return None
    decision, method_code, rule_code, status_code = row

    phases = (
        await session.scalars(
            select(DecisionPhase)
            .where(DecisionPhase.control_decision_id == key)
            .order_by(DecisionPhase.sequence_no)
        )
    ).all()
    validations = (
        await session.execute(
            select(DecisionValidation, ValidationCheck.code)
            .join(
                ValidationCheck,
                ValidationCheck.validation_check_id
                == DecisionValidation.validation_check_id,
            )
            .where(DecisionValidation.control_decision_id == key)
            .order_by(DecisionValidation.validation_check_id)
        )
    ).all()

    payload = ControlDecisionRead.model_validate(decision).model_copy(
        update={
            "control_method_code": method_code,
            "arbitration_rule_code": rule_code,
            "decision_status_code": status_code,
            "phases": [DecisionPhaseRead.model_validate(p) for p in phases],
            "validations": [
                DecisionValidationRead.model_validate(v).model_copy(
                    update={"validation_check_code": code}
                )
                for v, code in validations
            ],
        }
    )
    message: ContractModel = (
        WsDecisionProposed(payload=payload)
        if status_code == AWAITING_CONFIRMATION
        else WsDecisionUpdated(payload=payload)
    )
    return Routed(decision.traffic_object_id, message)


async def _load_state(session: AsyncSession, key: int) -> Routed | None:
    row = (
        await session.execute(
            select(ObjectState, ControlState.code)
            .join(
                ControlState,
                ControlState.control_state_id == ObjectState.control_state_id,
            )
            .where(ObjectState.traffic_object_id == key)
        )
    ).one_or_none()
    if row is None:
        return None
    state, code = row
    payload = ObjectStateRead.model_validate(state).model_copy(
        update={"control_state_code": code}
    )
    return Routed(state.traffic_object_id, WsStateChanged(payload=payload))


async def _load_command(session: AsyncSession, key: int) -> Routed | None:
    row = (
        await session.execute(
            select(
                ControllerCommand,
                CommandStatus.code,
                RoadController.traffic_object_id,
            )
            .join(
                CommandStatus,
                CommandStatus.command_status_id
                == ControllerCommand.command_status_id,
            )
            .join(
                RoadController,
                RoadController.road_controller_id
                == ControllerCommand.road_controller_id,
            )
            .where(ControllerCommand.controller_command_id == key)
        )
    ).one_or_none()
    if row is None:
        return None
    command, status_code, object_id = row
    payload = ControllerCommandRead.model_validate(command).model_copy(
        update={"command_status_code": status_code}
    )
    return Routed(object_id, WsCommandResult(payload=payload))

async def _load_incident(session: AsyncSession, key: int) -> Routed | None:
    row = (
        await session.execute(
            select(Incident, IncidentKind.code)
            .join(
                IncidentKind,
                IncidentKind.incident_kind_id == Incident.incident_kind_id,
            )
            .where(Incident.incident_id == key)
        )
    ).one_or_none()
    if row is None:
        return None
    incident, code = row
    payload = IncidentRead.model_validate(incident).model_copy(
        update={"incident_kind_code": code}
    )
    return Routed(incident.traffic_object_id, WsIncident(payload=payload))

_LOADERS: dict[
    NotifyKind, Callable[[AsyncSession, int], Awaitable[Routed | None]]
] = {
    NotifyKind.EVENT: _load_event,
    NotifyKind.DECISION: _load_decision,
    NotifyKind.STATE: _load_state,
    NotifyKind.COMMAND: _load_command,
    NotifyKind.INCIDENT: _load_incident,
}


async def build_message(
    session: AsyncSession, message: NotifyMessage
) -> Routed | None:
    return await _LOADERS[message.kind](session, message.key)


def deliver(hub: WsHub, routed: Routed) -> int:
    if routed.traffic_object_id is not None:
        return hub.publish_to_object(routed.traffic_object_id, routed.message)
    return hub.broadcast(routed.message, role=RoleCode.ADMIN)

async def _default_connect() -> psycopg.AsyncConnection:
    settings = get_settings()
    conninfo = make_conninfo(
        host=settings.db_host,
        port=settings.db_port,
        dbname=settings.db_name,
        user=settings.db_user,
        password=settings.db_password.get_secret_value(),
        application_name=f"{settings.app_name}-listener",
        options="-c timezone=UTC",
    )
    return await psycopg.AsyncConnection.connect(conninfo, autocommit=True)

def _default_session_factory() -> AsyncSession:
    return get_async_session_factory()()

class PgListener:
    def __init__(
        self,
        hub: WsHub | None = None,
        *,
        connect: Connector = _default_connect,
        session_factory: SessionFactory = _default_session_factory,
        reconnect_min_s: float = RECONNECT_MIN_S,
        reconnect_max_s: float = RECONNECT_MAX_S,
    ) -> None:
        self._hub = hub if hub is not None else default_hub
        self._connect = connect
        self._session_factory = session_factory
        self._reconnect_min_s = reconnect_min_s
        self._reconnect_max_s = reconnect_max_s
        self._task: asyncio.Task[None] | None = None

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if self.is_running:
            return
        self._task = asyncio.create_task(self.run(), name="pg-listener")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def handle_payload(self, raw: str | None) -> int:
        message = parse_payload(raw)
        if message is None:
            logger.warning("Пропущено уведомление неверного формата: %r", raw)
            return 0
        try:
            async with self._session_factory() as session:
                routed = await build_message(session, message)
        except Exception:  # noqa: BLE001
            logger.exception(
                "Не удалось прочитать запись для уведомления %s", message
            )
            return 0
        if routed is None:
            logger.warning("Запись уведомления не найдена: %s", message)
            return 0
        return deliver(self._hub, routed)

    async def run(self) -> None:
        delay = self._reconnect_min_s
        while True:
            try:
                async with await self._connect() as conn:
                    await conn.execute(f"LISTEN {CHANNEL}")
                    delay = self._reconnect_min_s
                    logger.info("Слушатель подписан на канал %s", CHANNEL)
                    async for item in conn.notifies():
                        await self.handle_payload(item.payload)
                logger.warning("Соединение слушателя закрыто")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Слушатель потерял соединение с БД: %s. "
                    "Повтор через %.0f с",
                    exc,
                    delay,
                )
            await asyncio.sleep(delay)
            delay = min(delay * 2, self._reconnect_max_s)