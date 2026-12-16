from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from PySide6.QtCore import QObject, QTimer, QUrl, QUrlQuery, Signal
from PySide6.QtNetwork import QAbstractSocket
from PySide6.QtWebSockets import QWebSocket

from src.client.services.settings import API_PREFIX, ConnectionSettings

PING_INTERVAL_MS = 20_000
PONG_TIMEOUT_MS = 10_000
RECONNECT_DELAYS_MS = (1000, 2000, 5000, 10_000, 30_000)

# Типы сообщений сервера
SERVER_TYPES = (
    "event", "decision_proposed", "decision_updated", "state_changed",
    "command_result", "incident", "snapshot", "subscribed", "pong", "error",
)

STATE_CONNECTING = "connecting"
STATE_CONNECTED = "connected"
STATE_DISCONNECTED = "disconnected"
STATE_STOPPED = "stopped"

@dataclass(frozen=True)
class WsEnvelope:
    type: str
    sent_at: datetime | None
    payload: Any

def ws_url(settings: ConnectionSettings, token: str) -> QUrl:
    host = f"[{settings.host}]" if ":" in settings.host else settings.host
    url = QUrl(f"ws://{host}:{settings.port}{API_PREFIX}/ws")
    query = QUrlQuery()
    query.addQueryItem("token", token)
    url.setQuery(query)
    return url

def _parse_moment(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None

def parse_envelope(text: str) -> WsEnvelope | None:
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("type") not in SERVER_TYPES:
        return None
    return WsEnvelope(data["type"], _parse_moment(data.get("sent_at")), data.get("payload"))

class WsClient(QObject):
    state_changed_signal = Signal(str)  # строка STATE_*
    envelope = Signal(object)  # любой WsEnvelope

    event_received = Signal(dict)  # type == "event" (имя event занято QObject)
    decision_proposed = Signal(dict)
    decision_updated = Signal(dict)
    state_changed = Signal(dict)
    command_result = Signal(dict)
    incident = Signal(dict)
    snapshot = Signal(dict)
    subscribed = Signal(list)
    pong = Signal()
    server_error = Signal(str, str)  # code, message

    def __init__(self, settings: ConnectionSettings, token: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._token = token
        self._state = STATE_STOPPED
        self._attempt = 0
        self._auth_failed = False
        self._subscription: list[int] | None = None
        self._subscription_set = False

        self._socket = QWebSocket()
        self._socket.setParent(self)
        self._socket.connected.connect(self._on_connected)
        self._socket.disconnected.connect(self._on_disconnected)
        self._socket.textMessageReceived.connect(self._on_text)
        self._socket.errorOccurred.connect(self._on_error)

        self._ping_timer = QTimer(self)
        self._ping_timer.setInterval(PING_INTERVAL_MS)
        self._ping_timer.timeout.connect(self._send_ping)
        self._pong_timer = QTimer(self)
        self._pong_timer.setSingleShot(True)
        self._pong_timer.setInterval(PONG_TIMEOUT_MS)
        self._pong_timer.timeout.connect(self._on_pong_timeout)
        self._reconnect_timer = QTimer(self)
        self._reconnect_timer.setSingleShot(True)
        self._reconnect_timer.timeout.connect(self._open)

    @property
    def state(self) -> str:
        return self._state

    def _set_state(self, state: str) -> None:
        if state != self._state:
            self._state = state
            self.state_changed_signal.emit(state)

    # control
    def start(self) -> None:
        self._auth_failed = False
        self._attempt = 0
        self._open()

    def stop(self) -> None:
        self._reconnect_timer.stop()
        self._ping_timer.stop()
        self._pong_timer.stop()
        self._set_state(STATE_STOPPED)
        if self._socket.state() != QAbstractSocket.SocketState.UnconnectedState:
            self._socket.close()

    def _open(self) -> None:
        self._set_state(STATE_CONNECTING)
        self._socket.open(ws_url(self._settings, self._token))

    # client
    def subscribe(self, traffic_object_ids: list[int] | None = None) -> None:
        self._subscription = list(traffic_object_ids) if traffic_object_ids is not None else None
        self._subscription_set = True
        self._send({"type": "subscribe", "traffic_object_ids": self._subscription})

    def unsubscribe(self, traffic_object_ids: list[int] | None = None) -> None:
        self._send({"type": "unsubscribe", "traffic_object_ids": traffic_object_ids})

    def _send_ping(self) -> None:
        if self._send({"type": "ping"}):
            self._pong_timer.start()

    def _send(self, message: dict) -> bool:
        if self._socket.state() != QAbstractSocket.SocketState.ConnectedState:
            return False
        self._socket.sendTextMessage(json.dumps(message))
        return True

    # handlers
    def _on_connected(self) -> None:
        reconnected = self._attempt > 0
        self._attempt = 0
        self._ping_timer.start()
        if reconnected and self._subscription_set:
            self._send({"type": "subscribe", "traffic_object_ids": self._subscription})
        self._set_state(STATE_CONNECTED)

    def _on_disconnected(self) -> None:
        self._ping_timer.stop()
        self._pong_timer.stop()
        if self._state == STATE_STOPPED:
            return
        self._set_state(STATE_DISCONNECTED)
        if self._auth_failed:
            return
        delay = RECONNECT_DELAYS_MS[min(self._attempt, len(RECONNECT_DELAYS_MS) - 1)]
        self._attempt += 1
        self._reconnect_timer.start(delay)

    def _on_error(self, _error) -> None:
        # Состояние и повторное подключение обрабатывает disconnected.
        if self._socket.state() == QAbstractSocket.SocketState.UnconnectedState:
            self._on_disconnected()

    def _on_pong_timeout(self) -> None:
        self._socket.abort()
        self._on_disconnected()

    def _on_text(self, text: str) -> None:
        message = parse_envelope(text)
        if message is None:
            return
        self.dispatch(message)

    def dispatch(self, message: WsEnvelope) -> None:
        self.envelope.emit(message)
        payload = message.payload
        kind = message.type
        if kind == "pong":
            self._pong_timer.stop()
            self.pong.emit()
        elif kind == "subscribed":
            ids = payload.get("traffic_object_ids", []) if isinstance(payload, dict) else []
            self.subscribed.emit(list(ids))
        elif kind == "error":
            code = str(payload.get("code", "")) if isinstance(payload, dict) else ""
            text = str(payload.get("message", "")) if isinstance(payload, dict) else ""
            if code in ("unauthorized", "blocked"):
                self._auth_failed = True
            self.server_error.emit(code, text)
        elif isinstance(payload, dict):
            getattr(self, "event_received" if kind == "event" else kind).emit(payload)