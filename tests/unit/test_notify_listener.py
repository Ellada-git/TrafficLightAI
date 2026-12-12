import asyncio
from types import SimpleNamespace

import pytest

from src.server.application import auth_service as svc
from src.server.application import pg_listener
from src.server.application.notify import (
    CHANNEL,
    NotifyKind,
    encode_payload,
    notify,
    parse_payload,
)
from src.server.application.pg_listener import PgListener, Routed, deliver
from src.server.application.ws_hub import Connection, WsHub
from src.shared.schemas import EventTypeCode, RoleCode, UserInfo, WsPong

class FakeWebSocket:
    async def send_text(self, data: str) -> None:  # pragma: no cover
        pass

    async def close(self, code: int = 1000) -> None:  # pragma: no cover
        pass

def _conn(*roles: RoleCode) -> Connection:
    user = UserInfo(
        app_user_id=1,
        login="u",
        full_name="U",
        roles=list(roles) or [RoleCode.OPERATOR],
    )
    return Connection(FakeWebSocket(), user, None)  # type: ignore[arg-type]

def _queued(conn: Connection) -> list[object]:
    items: list[object] = []
    while not conn.queue.empty():
        items.append(conn.queue.get_nowait())
    return items

def test_encode_is_compact_json() -> None:
    assert encode_payload(NotifyKind.EVENT, 123) == '{"kind":"event","id":123}'

@pytest.mark.parametrize("kind", list(NotifyKind))
def test_payload_roundtrip(kind: NotifyKind) -> None:
    message = parse_payload(encode_payload(kind, 77))
    assert message is not None
    assert message.kind is kind
    assert message.key == 77

@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "мусор",
        "[]",
        "123",
        '{"kind":"event"}',
        '{"id":1}',
        '{"kind":"unknown","id":1}',
        '{"kind":"event","id":0}',
        '{"kind":"event","id":-5}',
        '{"kind":"event","id":true}',
        '{"kind":"event","id":"1"}',
        '{"kind":1,"id":1}',
    ],
)
def test_malformed_payload_is_rejected(raw: str | None) -> None:
    assert parse_payload(raw) is None

def test_notify_calls_pg_notify_with_channel_and_payload() -> None:
    calls: list[tuple[str, dict[str, str]]] = []

    class RecordingSession:
        async def execute(self, statement: object, params: dict[str, str]):
            calls.append((str(statement), params))

    asyncio.run(notify(RecordingSession(), NotifyKind.DECISION, 9))  # type: ignore[arg-type]
    (sql, params), = calls
    assert "pg_notify" in sql
    assert params == {
        "channel": CHANNEL,
        "payload": '{"kind":"decision","id":9}',
    }

def test_record_event_flushes_and_notifies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    notified: list[tuple[NotifyKind, int]] = []

    async def fake_notify(_session: object, kind: NotifyKind, key: int) -> None:
        notified.append((kind, key))

    class RecordingSession:
        def __init__(self) -> None:
            self.added: list[object] = []
            self.flushes = 0

        async def scalar(self, _statement: object) -> int:
            return 3  # event_type_id

        def add(self, obj: object) -> None:
            self.added.append(obj)

        async def flush(self) -> None:
            self.flushes += 1
            for obj in self.added:
                obj.event_log_id = 42  # type: ignore[attr-defined]

    monkeypatch.setattr(svc, "notify", fake_notify)
    session = RecordingSession()
    asyncio.run(
        svc.record_event(
            session,  # type: ignore[arg-type]
            EventTypeCode.LOGIN_SUCCESS,
            app_user_id=7,
            details="тест",
        )
    )
    assert session.flushes == 1
    assert notified == [(NotifyKind.EVENT, 42)]

def test_deliver_to_object_reaches_only_its_subscribers() -> None:
    hub = WsHub()
    a, b = _conn(), _conn()
    for conn in (a, b):
        hub.register(conn)
    hub.subscribe(a, [5])
    hub.subscribe(b, [6])

    assert deliver(hub, Routed(5, WsPong())) == 1
    assert len(_queued(a)) == 1
    assert _queued(b) == []

def test_deliver_without_object_goes_to_admins_only() -> None:
    hub = WsHub()
    admin, operator = _conn(RoleCode.ADMIN), _conn(RoleCode.OPERATOR)
    hub.register(admin)
    hub.register(operator)

    assert deliver(hub, Routed(None, WsPong())) == 1
    assert len(_queued(admin)) == 1
    assert _queued(operator) == []

class FakeSession:
    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

def _listener(hub: WsHub, **kwargs: object) -> PgListener:
    return PgListener(hub, session_factory=FakeSession, **kwargs)  # type: ignore[arg-type]

def _subscribed_hub(object_id: int) -> tuple[WsHub, Connection]:
    hub = WsHub()
    conn = _conn()
    hub.register(conn)
    hub.subscribe(conn, [object_id])
    return hub, conn

def test_handle_payload_reads_record_and_delivers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[NotifyKind, int]] = []

    async def fake_build(_session: object, message: object) -> Routed:
        seen.append((message.kind, message.key))  # type: ignore[attr-defined]
        return Routed(5, WsPong())

    monkeypatch.setattr(pg_listener, "build_message", fake_build)
    hub, conn = _subscribed_hub(5)

    delivered = asyncio.run(
        _listener(hub).handle_payload(encode_payload(NotifyKind.EVENT, 11))
    )
    assert delivered == 1
    assert seen == [(NotifyKind.EVENT, 11)]
    assert len(_queued(conn)) == 1

def test_handle_payload_ignores_malformed_without_reading_db(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_build(*_args: object) -> Routed:  # pragma: no cover
        raise AssertionError("чтение БД не должно вызываться")

    monkeypatch.setattr(pg_listener, "build_message", fail_build)
    hub, conn = _subscribed_hub(5)

    assert asyncio.run(_listener(hub).handle_payload("мусор")) == 0
    assert _queued(conn) == []

def test_handle_payload_survives_read_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken_build(*_args: object) -> Routed:
        raise RuntimeError("БД недоступна")

    monkeypatch.setattr(pg_listener, "build_message", broken_build)
    hub, conn = _subscribed_hub(5)

    payload = encode_payload(NotifyKind.STATE, 5)
    assert asyncio.run(_listener(hub).handle_payload(payload)) == 0
    assert _queued(conn) == []

def test_handle_payload_when_record_is_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def missing_build(*_args: object) -> None:
        return None

    monkeypatch.setattr(pg_listener, "build_message", missing_build)
    hub, conn = _subscribed_hub(5)

    payload = encode_payload(NotifyKind.INCIDENT, 5)
    assert asyncio.run(_listener(hub).handle_payload(payload)) == 0
    assert _queued(conn) == []

class FakeConnection:
    def __init__(self, payloads: list[str]) -> None:
        self.payloads = payloads
        self.executed: list[str] = []

    async def __aenter__(self) -> "FakeConnection":
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

    async def execute(self, query: str) -> None:
        self.executed.append(query)

    async def notifies(self):  # noqa: ANN201
        for payload in self.payloads:
            yield SimpleNamespace(payload=payload)

def test_run_reconnects_after_failure_and_delivers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_build(_session: object, _message: object) -> Routed:
        return Routed(5, WsPong())

    monkeypatch.setattr(pg_listener, "build_message", fake_build)
    hub, conn = _subscribed_hub(5)
    connections: list[FakeConnection] = []
    calls = 0

    async def connect() -> FakeConnection:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("БД недоступна")
        if calls == 2:
            fake = FakeConnection([encode_payload(NotifyKind.EVENT, 1)])
            connections.append(fake)
            return fake
        await asyncio.sleep(3600)  # третье подключение «висит»
        raise AssertionError("недостижимо")  # pragma: no cover

    async def scenario() -> None:
        listener = _listener(
            hub,
            connect=connect,
            reconnect_min_s=0.0,
            reconnect_max_s=0.0,
        )
        listener.start()
        assert listener.is_running
        for _ in range(300):
            if calls >= 3:
                break
            await asyncio.sleep(0.01)
        await listener.stop()
        assert not listener.is_running

    asyncio.run(scenario())

    assert calls == 3
    assert connections[0].executed == [f"LISTEN {CHANNEL}"]
    assert len(_queued(conn)) == 1

def test_stop_without_start_is_safe() -> None:
    asyncio.run(_listener(WsHub()).stop())