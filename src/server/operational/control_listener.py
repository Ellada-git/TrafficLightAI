from __future__ import annotations

import asyncio
import contextlib
import logging

from src.server.application.notify import (
    CONTROL_CHANNEL,
    ControlRequest,
    parse_control_payload,
)
from src.server.application.pg_listener import (
    RECONNECT_MAX_S,
    RECONNECT_MIN_S,
    Connector,
    _default_connect,
)

logger = logging.getLogger(__name__)

ControlQueue = asyncio.Queue

class ControlListener:
    def __init__(self, queue: ControlQueue, *, connect: Connector = _default_connect) -> None:
        self._queue = queue
        self._connect = connect
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="control-listener")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def _run(self) -> None:
        delay = RECONNECT_MIN_S
        while True:
            try:
                async with await self._connect() as conn:
                    await conn.execute(f"LISTEN {CONTROL_CHANNEL}")
                    delay = RECONNECT_MIN_S
                    logger.info("Слушатель подписан на канал %s", CONTROL_CHANNEL)
                    self._queue.put_nowait(None)
                    async for item in conn.notifies():
                        request: ControlRequest | None = parse_control_payload(item.payload)
                        if request is None:
                            logger.warning("Неверный формат уведомления: %r", item.payload)
                            continue
                        self._queue.put_nowait(request)
                logger.warning("Соединение слушателя закрыто")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Слушатель управления потерял соединение с БД: %s. Повтор через %.0f с",
                    exc, delay,
                )
            await asyncio.sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX_S)