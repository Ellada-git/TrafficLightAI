import asyncio

from src.server.application.ws_hub import (
    CLOSE_GOING_AWAY,
    CLOSE_POLICY_VIOLATION,
    CLOSE_TRY_AGAIN_LATER,
    QUEUE_MAX_SIZE,
    CloseRequest,
    Connection,
    WsHub,
)
from src.shared.schemas import RoleCode, UserInfo, WsPong

class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.closed_with: int | None = None

    async def send_text(self, data: str) -> None:
        self.sent.append(data)

    async def close(self, code: int = 1000) -> None:
        self.closed_with = code

def _conn(*roles: RoleCode, allowed: frozenset[int] | None = None) -> Connection:
    user = UserInfo(
        app_user_id=1,
        login="u",
        full_name="U",
        roles=list(roles) or [RoleCode.OPERATOR],
    )
    return Connection(FakeWebSocket(), user, allowed)  # type: ignore[arg-type]

def _queued(conn: Connection) -> list[object]:
    items: list[object] = []
    while not conn.queue.empty():
        items.append(conn.queue.get_nowait())
    return items

def test_publish_reaches_only_subscribers_of_object() -> None:
    hub = WsHub()
    a, b = _conn(), _conn()
    for conn in (a, b):
        hub.register(conn)
    hub.subscribe(a, [10])
    hub.subscribe(b, [20])

    assert hub.publish_to_object(10, WsPong()) == 1
    assert len(_queued(a)) == 1
    assert _queued(b) == []

def test_published_text_is_json_with_type() -> None:
    hub = WsHub()
    conn = _conn()
    hub.register(conn)
    hub.subscribe(conn, [1])
    hub.publish_to_object(1, WsPong())
    (text,) = _queued(conn)
    assert '"type":"pong"' in text

def test_unsubscribe_stops_delivery() -> None:
    hub = WsHub()
    conn = _conn()
    hub.register(conn)
    hub.subscribe(conn, [1, 2])
    hub.unsubscribe(conn, [1])
    assert hub.publish_to_object(1, WsPong()) == 0
    assert hub.publish_to_object(2, WsPong()) == 1
    assert conn.subscriptions == {2}

def test_unregister_removes_connection_everywhere() -> None:
    hub = WsHub()
    conn = _conn()
    hub.register(conn)
    hub.subscribe(conn, [1, 2])
    hub.unregister(conn)
    assert hub.connection_count == 0
    assert hub.publish_to_object(1, WsPong()) == 0
    assert hub.broadcast(WsPong()) == 0

def test_broadcast_can_be_limited_by_role() -> None:
    hub = WsHub()
    admin, operator = _conn(RoleCode.ADMIN), _conn(RoleCode.OPERATOR)
    hub.register(admin)
    hub.register(operator)
    assert hub.broadcast(WsPong(), role=RoleCode.ADMIN) == 1
    assert len(_queued(admin)) == 1
    assert _queued(operator) == []
    assert hub.broadcast(WsPong()) == 2

def test_slow_consumer_is_dropped_with_1013() -> None:
    hub = WsHub()
    conn = _conn()
    hub.register(conn)
    hub.subscribe(conn, [1])
    for _ in range(QUEUE_MAX_SIZE):
        assert hub.publish_to_object(1, WsPong()) == 1

    assert hub.publish_to_object(1, WsPong()) == 0  # очередь переполнена
    assert conn.closing
    assert _queued(conn) == [CloseRequest(CLOSE_TRY_AGAIN_LATER)]
    # после закрытия новые сообщения не принимаются
    assert hub.publish_to_object(1, WsPong()) == 0

def test_close_keeps_messages_queued_before_it() -> None:
    conn = _conn()
    conn.send(WsPong())
    conn.close(CLOSE_POLICY_VIOLATION)
    conn.send(WsPong())  # после close игнорируется
    items = _queued(conn)
    assert len(items) == 2
    assert items[1] == CloseRequest(CLOSE_POLICY_VIOLATION)

def test_update_permissions_revokes_subscriptions() -> None:
    hub = WsHub()
    conn = _conn(allowed=frozenset({1, 2, 3}))
    hub.register(conn)
    hub.subscribe(conn, [1, 2, 3])

    revoked = hub.update_permissions(conn, conn.user, frozenset({2}))
    assert revoked == [1, 3]
    assert conn.subscriptions == {2}
    assert hub.publish_to_object(1, WsPong()) == 0

def test_update_permissions_for_unrestricted_user_keeps_subscriptions() -> None:
    hub = WsHub()
    conn = _conn(RoleCode.ADMIN, allowed=None)
    hub.register(conn)
    hub.subscribe(conn, [5, 6])
    assert hub.update_permissions(conn, conn.user, None) == []
    assert conn.subscriptions == {5, 6}

def test_close_all_queues_close_for_every_connection() -> None:
    hub = WsHub()
    a, b = _conn(), _conn()
    hub.register(a)
    hub.register(b)
    hub.close_all()
    assert _queued(a) == [CloseRequest(CLOSE_GOING_AWAY)]
    assert _queued(b) == [CloseRequest(CLOSE_GOING_AWAY)]

def test_writer_sends_messages_then_closes() -> None:
    async def scenario() -> FakeWebSocket:
        conn = _conn()
        conn.enqueue("first")
        conn.enqueue("second")
        conn.close(CLOSE_POLICY_VIOLATION)
        await conn.run_writer()
        return conn.websocket  # type: ignore[return-value]

    websocket = asyncio.run(scenario())
    assert websocket.sent == ["first", "second"]
    assert websocket.closed_with == CLOSE_POLICY_VIOLATION