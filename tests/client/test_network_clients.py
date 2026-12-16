from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from src.client.services.api_client import ApiClient, ApiError, parse_error_detail
from src.client.services.settings import ConnectionSettings
from src.client.services.ws_client import STATE_CONNECTED, WsClient, parse_envelope, ws_url

LOG: list[tuple[str, str, dict | None, str | None]] = []

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # noqa: D401
        pass

    def _reply(self, status: int, payload) -> None:
        raw = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        LOG.append((self.command, self.path, body, self.headers.get("Authorization")))
        if self.path.endswith("/auth/login"):
            self._reply(200, {"access_token": "tok", "token_type": "bearer",
                              "user": {"app_user_id": 1, "login": "a", "full_name": "А", "roles": ["ADMIN"]}})
        elif "manual-command" in self.path:
            self._reply(422, {"detail": {"message": "Команда недопустима", "report": {"is_admissible": False}}})
        elif "/users/9" in self.path:
            self._reply(404, {"detail": "Пользователь не найден"})
        elif "/decisions" in self.path and self.command == "GET":
            self._reply(422, {"detail": [{"loc": ["query", "limit"], "msg": "слишком большое"}]})
        else:
            self._reply(200, [{"ok": True}])

    do_GET = do_POST = do_PUT = do_PATCH = _handle

@pytest.fixture()
def server():
    LOG.clear()
    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()

@pytest.fixture()
def api(qapp, server):
    return ApiClient(ConnectionSettings("127.0.0.1", server))

def test_login_and_bearer(api):
    data = api.login("a", "pw")
    assert data["access_token"] == "tok"
    api.set_token("tok")
    api.list_users()
    assert LOG[-1][3] == "Bearer tok"
    assert LOG[-1][1].endswith("/api/v1/users")

def test_methods_and_query(api):
    api.update_user(3, {"is_blocked": True})
    assert LOG[-1][0] == "PATCH" and LOG[-1][2] == {"is_blocked": True}
    api.put_assignments(3, [1, 2])
    assert LOG[-1][0] == "PUT" and LOG[-1][2] == {"traffic_object_ids": [1, 2]}
    api.list_mode_admissions(active_only=True)
    assert "active_only=true" in LOG[-1][1]

def test_error_formats(api):
    with pytest.raises(ApiError) as info:
        api.manual_command({"traffic_object_id": 1, "phases": []})
    assert info.value.status == 422 and info.value.report == {"is_admissible": False}
    assert info.value.message == "Команда недопустима"
    with pytest.raises(ApiError) as info:
        api.update_user(9, {})
    assert info.value.not_found and info.value.message == "Пользователь не найден"
    with pytest.raises(ApiError) as info:
        api.list_decisions()
    assert "limit" in info.value.message

def test_network_error(qapp):
    client = ApiClient(ConnectionSettings("127.0.0.1", 1))
    with pytest.raises(ApiError) as info:
        client.me()
    assert info.value.is_network

def _run_loop(loop, ms: int = 5000) -> None:
    from PySide6.QtCore import QTimer

    guard = QTimer()
    guard.setSingleShot(True)
    guard.timeout.connect(loop.quit)
    guard.start(ms)
    loop.exec()
    guard.stop()

def test_async_send(qapp, api):
    from PySide6.QtCore import QEventLoop

    result = {}
    loop = QEventLoop()
    api.send("GET", "/users", on_success=lambda d: (result.setdefault("d", d), loop.quit()))
    _run_loop(loop)
    qapp.processEvents()
    assert result["d"] == [{"ok": True}]

def test_parse_error_detail():
    assert parse_error_detail(500, b"")[0].startswith("Внутренняя")
    assert parse_error_detail(400, b"not json")[0]

def test_parse_envelope():
    msg = parse_envelope('{"type":"pong","sent_at":"2026-01-01T10:00:00Z"}')
    assert msg.type == "pong" and msg.sent_at is not None
    assert parse_envelope('{"type":"unknown"}') is None
    assert parse_envelope("not json") is None

def test_ws_url_encodes_token():
    url = ws_url(ConnectionSettings("127.0.0.1", 8000), "a b&c")
    assert url.scheme() == "ws" and url.path() == "/api/v1/ws"
    assert "a b&c" in url.query(url.ComponentFormattingOption.FullyDecoded) or "token=" in url.query()

def test_ws_roundtrip(qapp):
    from PySide6.QtCore import QEventLoop
    from PySide6.QtNetwork import QHostAddress
    from PySide6.QtWebSockets import QWebSocketServer

    server = QWebSocketServer("t", QWebSocketServer.SslMode.NonSecureMode)
    assert server.listen(QHostAddress.SpecialAddress.LocalHost, 0)
    received: list[str] = []
    clients = []

    def on_connection():
        sock = server.nextPendingConnection()
        clients.append(sock)
        received.append(sock.requestUrl().toString())

        def on_text(text):
            received.append(text)
            message = json.loads(text)
            if message["type"] == "subscribe":
                sock.sendTextMessage(json.dumps({"type": "subscribed", "sent_at": "2026-01-01T10:00:00Z",
                                                 "payload": {"traffic_object_ids": [1, 2]}}))
                sock.sendTextMessage(json.dumps({"type": "event", "sent_at": "2026-01-01T10:00:01Z",
                                                 "payload": {"event_log_id": 5}}))

        sock.textMessageReceived.connect(on_text)

    server.newConnection.connect(on_connection)
    client = WsClient(ConnectionSettings("127.0.0.1", server.serverPort()), "secret")
    got = {}
    loop = QEventLoop()
    client.subscribed.connect(lambda ids: got.setdefault("ids", ids))
    client.event_received.connect(lambda p: (got.setdefault("event", p), loop.quit()))
    client.state_changed_signal.connect(lambda s: s == STATE_CONNECTED and client.subscribe([1, 2]))
    client.start()
    _run_loop(loop)
    client.stop()
    qapp.processEvents()
    snapshot = (list(received), dict(got))
    received, got = snapshot[0], snapshot[1]
    assert "token=secret" in received[0]
    assert got["ids"] == [1, 2] and got["event"] == {"event_log_id": 5}