import asyncio
from collections.abc import Iterable
from dataclasses import dataclass

from fastapi import WebSocket

from src.shared.schemas import ContractModel, RoleCode, UserInfo

QUEUE_MAX_SIZE = 256

CLOSE_GOING_AWAY = 1001
CLOSE_POLICY_VIOLATION = 1008
CLOSE_TRY_AGAIN_LATER = 1013


@dataclass(frozen=True)
class CloseRequest:
    code: int

class Connection:
    def __init__(
        self,
        websocket: WebSocket,
        user: UserInfo,
        allowed: frozenset[int] | None,
    ) -> None:
        self.websocket = websocket
        self.user = user
        # Объекты, на которые пользователь вправе подписываться;
        self.allowed = allowed
        self.subscriptions: set[int] = set()
        self.queue: asyncio.Queue[str | CloseRequest] = asyncio.Queue(
            maxsize=QUEUE_MAX_SIZE
        )
        self._closing = False

    @property
    def closing(self) -> bool:
        return self._closing

    def enqueue(self, text: str) -> bool:
        if self._closing:
            return False
        try:
            self.queue.put_nowait(text)
        except asyncio.QueueFull:
            self.close(CLOSE_TRY_AGAIN_LATER)
            return False
        return True

    def send(self, message: ContractModel) -> bool:
        return self.enqueue(message.model_dump_json())

    def close(self, code: int = CLOSE_POLICY_VIOLATION) -> None:
        if self._closing:
            return
        self._closing = True
        if self.queue.full():
            while not self.queue.empty():
                self.queue.get_nowait()
        self.queue.put_nowait(CloseRequest(code))

    async def run_writer(self) -> None:
        try:
            while True:
                item = await self.queue.get()
                if isinstance(item, CloseRequest):
                    await self.websocket.close(code=item.code)
                    return
                await self.websocket.send_text(item)
        except Exception:  # noqa: BLE001
            return


class WsHub:
    def __init__(self) -> None:
        self._connections: set[Connection] = set()
        self._by_object: dict[int, set[Connection]] = {}

    @property
    def connection_count(self) -> int:
        return len(self._connections)

    def register(self, conn: Connection) -> None:
        self._connections.add(conn)

    def unregister(self, conn: Connection) -> None:
        self._connections.discard(conn)
        self.unsubscribe(conn, list(conn.subscriptions))

    def subscribe(self, conn: Connection, object_ids: Iterable[int]) -> None:
        for object_id in object_ids:
            conn.subscriptions.add(object_id)
            self._by_object.setdefault(object_id, set()).add(conn)

    def unsubscribe(self, conn: Connection, object_ids: Iterable[int]) -> None:
        for object_id in object_ids:
            conn.subscriptions.discard(object_id)
            subscribers = self._by_object.get(object_id)
            if subscribers is not None:
                subscribers.discard(conn)
                if not subscribers:
                    del self._by_object[object_id]

    def update_permissions(
        self,
        conn: Connection,
        user: UserInfo,
        allowed: frozenset[int] | None,
    ) -> list[int]:
        conn.user = user
        conn.allowed = allowed
        if allowed is None:
            return []
        revoked = sorted(conn.subscriptions - allowed)
        self.unsubscribe(conn, revoked)
        return revoked

    def publish_to_object(
        self, traffic_object_id: int, message: ContractModel
    ) -> int:
        text = message.model_dump_json()
        delivered = 0
        for conn in tuple(self._by_object.get(traffic_object_id, ())):
            if conn.enqueue(text):
                delivered += 1
        return delivered

    def broadcast(
        self, message: ContractModel, *, role: RoleCode | None = None
    ) -> int:
        text = message.model_dump_json()
        delivered = 0
        for conn in tuple(self._connections):
            if role is not None and role not in conn.user.roles:
                continue
            if conn.enqueue(text):
                delivered += 1
        return delivered

    def close_all(self, code: int = CLOSE_GOING_AWAY) -> None:
        for conn in tuple(self._connections):
            conn.close(code)

hub = WsHub()

def get_hub() -> WsHub:
    return hub