import asyncio
import logging
from typing import Annotated

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.application.auth_service import (
    AuthenticationError,
    resolve_user,
)
from src.server.application.ws_hub import (
    CLOSE_POLICY_VIOLATION,
    Connection,
    hub,
)
from src.shared.db import get_async_session_factory
from src.shared.models import OperatorAssignment, TrafficObject
from src.shared.schemas import (
    WS_CLIENT_MESSAGE_ADAPTER,
    RoleCode,
    UserInfo,
    WsClientMessage,
    WsError,
    WsErrorPayload,
    WsPing,
    WsPong,
    WsSubscribe,
    WsSubscribed,
    WsSubscribedPayload,
    WsUnsubscribe,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["WebSocket"])

REVALIDATE_INTERVAL_S = 60.0

# Вспомогательные функции
def _error(code: str, message: str) -> WsError:
    return WsError(payload=WsErrorPayload(code=code, message=message))

def _subscribed(conn: Connection) -> WsSubscribed:
    return WsSubscribed(
        payload=WsSubscribedPayload(
            traffic_object_ids=sorted(conn.subscriptions)
        )
    )

async def _reject(websocket: WebSocket, code: str, message: str) -> None:
    await websocket.send_text(_error(code, message).model_dump_json())
    await websocket.close(code=CLOSE_POLICY_VIOLATION)

async def _load_access(
    session: AsyncSession, user: UserInfo
) -> tuple[frozenset[int] | None, set[int]]:
    assigned: set[int] = set()
    if RoleCode.OPERATOR in user.roles:
        rows = await session.scalars(
            select(OperatorAssignment.traffic_object_id).where(
                OperatorAssignment.app_user_id == user.app_user_id
            )
        )
        assigned = set(rows.all())
    if RoleCode.ADMIN in user.roles:
        return None, assigned
    return frozenset(assigned), assigned

async def _resolve_requested(
    session: AsyncSession, conn: Connection, requested: list[int] | None
) -> tuple[set[int], list[int]]:
    if conn.allowed is None:
        query = select(TrafficObject.traffic_object_id)
        if requested is not None:
            query = query.where(
                TrafficObject.traffic_object_id.in_(requested)
            )
        universe = set((await session.scalars(query)).all())
    else:
        universe = set(conn.allowed)

    if requested is None:
        return universe, []
    wanted = list(dict.fromkeys(requested))
    granted = {object_id for object_id in wanted if object_id in universe}
    denied = [object_id for object_id in wanted if object_id not in universe]
    return granted, denied

async def _handle(conn: Connection, message: WsClientMessage) -> None:
    match message:
        case WsPing():
            conn.send(WsPong())
        case WsSubscribe(traffic_object_ids=requested):
            async with get_async_session_factory()() as session:
                granted, denied = await _resolve_requested(
                    session, conn, requested
                )
            hub.subscribe(conn, granted)
            conn.send(_subscribed(conn))
            if denied:
                conn.send(
                    _error(
                        "objects_not_allowed",
                        "Объекты не найдены или недоступны: "
                        + ", ".join(str(object_id) for object_id in denied),
                    )
                )
        case WsUnsubscribe(traffic_object_ids=requested):
            targets = (
                set(conn.subscriptions)
                if requested is None
                else set(requested)
            )
            hub.unsubscribe(conn, targets)
            conn.send(_subscribed(conn))


async def _on_text(conn: Connection, text: str) -> None:
    try:
        message = WS_CLIENT_MESSAGE_ADAPTER.validate_json(text)
    except ValidationError as exc:
        errors = exc.errors(include_url=False)
        reason = errors[0]["msg"] if errors else "ошибка разбора"
        conn.send(
            _error("invalid_message", f"Некорректное сообщение: {reason}")
        )
        return
    await _handle(conn, message)

async def _revalidate_loop(conn: Connection, token: str) -> None:
    while True:
        await asyncio.sleep(REVALIDATE_INTERVAL_S)
        try:
            async with get_async_session_factory()() as session:
                user = await resolve_user(session, token)
                allowed, _auto = await _load_access(session, user)
        except AuthenticationError as exc:
            conn.send(
                _error("blocked" if exc.blocked else "unauthorized", exc.message)
            )
            conn.close(CLOSE_POLICY_VIOLATION)
            return
        except Exception:  # noqa: BLE001
            # Временный сбой БД не должен рвать соединения: повторим позже.
            logger.exception("Не удалось перепроверить WebSocket-подключение")
            continue
        revoked = hub.update_permissions(conn, user, allowed)
        if revoked:
            conn.send(_subscribed(conn))


# Эндпоинт
@router.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    token: Annotated[str | None, Query()] = None,
) -> None:
    await websocket.accept()
    if not token:
        await _reject(
            websocket, "unauthorized", "Не передан токен (параметр token)"
        )
        return
    # Сессия БД живёт только на время проверки, а не всё соединение.
    try:
        async with get_async_session_factory()() as session:
            user = await resolve_user(session, token)
            allowed, auto_subscribe = await _load_access(session, user)
    except AuthenticationError as exc:
        await _reject(
            websocket, "blocked" if exc.blocked else "unauthorized", exc.message
        )
        return

    conn = Connection(websocket, user, allowed)
    hub.register(conn)
    hub.subscribe(conn, auto_subscribe)
    conn.send(_subscribed(conn))

    writer = asyncio.create_task(conn.run_writer())
    revalidator = asyncio.create_task(_revalidate_loop(conn, token))
    try:
        while True:
            try:
                text = await websocket.receive_text()
            except KeyError:
                conn.send(
                    _error(
                        "invalid_message",
                        "Поддерживаются только текстовые сообщения (JSON)",
                    )
                )
                continue
            await _on_text(conn, text)
    except WebSocketDisconnect:
        pass
    finally:
        hub.unregister(conn)
        writer.cancel()
        revalidator.cancel()
        await asyncio.gather(writer, revalidator, return_exceptions=True)