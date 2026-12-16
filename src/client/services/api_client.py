from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QByteArray, QEventLoop, QObject, QTimer, QUrl, QUrlQuery
from PySide6.QtNetwork import (
    QNetworkAccessManager,
    QNetworkProxy,
    QNetworkReply,
    QNetworkRequest,
)

from src.client.services.settings import API_PREFIX, REQUEST_TIMEOUT_MS, ConnectionSettings

SYNC_TIMEOUT_MS = 10_000

STATUS_MESSAGES = {
    401: "Сессия недействительна. Выполните вход заново.",
    403: "Недостаточно прав для выполнения операции.",
    404: "Запрошенный объект или маршрут не найден на сервере.",
    409: "Операция конфликтует с текущим состоянием данных.",
    422: "Данные не прошли проверку на сервере.",
    500: "Внутренняя ошибка сервера.",
}

class ApiError(Exception):
    def __init__(self, status: int, message: str, report: dict | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.report = report

    @property
    def is_network(self) -> bool:
        return self.status == 0

    @property
    def not_found(self) -> bool:
        return self.status in (404, 405)

def describe_network_error(error: QNetworkReply.NetworkError) -> str:
    net = QNetworkReply.NetworkError
    if error in (net.TimeoutError, net.OperationCanceledError):
        return "Превышено время ожидания ответа сервера."
    if error == net.ConnectionRefusedError:
        return "Сервер недоступен: соединение отклонено."
    if error == net.HostNotFoundError:
        return "Адрес сервера не найден. Проверьте параметры подключения."
    return "Не удалось подключиться к серверу."

def parse_error_detail(status: int, body: bytes) -> tuple[str, dict | None]:
    fallback = STATUS_MESSAGES.get(status, f"Ошибка сервера (код {status}).")
    try:
        payload = json.loads(body.decode("utf-8")) if body else None
    except (ValueError, UnicodeDecodeError):
        return fallback, None
    detail = payload.get("detail") if isinstance(payload, dict) else None
    if isinstance(detail, str) and detail:
        return detail, None
    if isinstance(detail, dict):
        message = detail.get("message")
        report = detail.get("report")
        return (message if isinstance(message, str) and message else fallback,
                report if isinstance(report, dict) else None)
    if isinstance(detail, list) and detail:
        parts = []
        for item in detail:
            if not isinstance(item, dict):
                continue
            loc = ".".join(str(p) for p in item.get("loc", ()) if p not in ("body", "query", "path"))
            msg = item.get("msg", "")
            parts.append(f"{loc}: {msg}" if loc else str(msg))
        if parts:
            return "; ".join(parts), None
    return fallback, None

@dataclass(frozen=True)
class ApiResponse:
    status: int
    data: Any

Callback = Callable[[Any], None]
ErrorCallback = Callable[[ApiError], None]

class ApiClient(QObject):
    def __init__(self, settings: ConnectionSettings, token: str | None = None,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._token = token
        self._manager = QNetworkAccessManager(self)
        self._manager.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self._pending: set[QNetworkReply] = set()

    @property
    def settings(self) -> ConnectionSettings:
        return self._settings

    @property
    def token(self) -> str | None:
        return self._token

    def set_token(self, token: str | None) -> None:
        self._token = token

    # transport
    def _url(self, path: str, query: dict | None) -> QUrl:
        url = QUrl(f"{self._settings.base_url}{API_PREFIX}{path}")
        if query:
            items = QUrlQuery()
            for key, value in query.items():
                if value is None:
                    continue
                if isinstance(value, bool):
                    value = "true" if value else "false"
                items.addQueryItem(key, str(value))
            url.setQuery(items)
        return url

    def _build(self, method: str, path: str, query: dict | None, body: Any,
               timeout_ms: int) -> QNetworkReply:
        request = QNetworkRequest(self._url(path, query))
        request.setTransferTimeout(timeout_ms)
        request.setRawHeader(b"Accept", b"application/json")
        if self._token:
            request.setRawHeader(b"Authorization", f"Bearer {self._token}".encode())
        payload = QByteArray()
        if body is not None:
            request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
            payload = QByteArray(json.dumps(body, ensure_ascii=False, default=str).encode("utf-8"))
        return self._manager.sendCustomRequest(request, method.upper().encode(), payload)

    @staticmethod
    def _finish(reply: QNetworkReply) -> ApiResponse:
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        raw = bytes(reply.readAll().data())
        if status is None:
            raise ApiError(0, describe_network_error(reply.error()))
        status = int(status)
        if status >= 400:
            message, report = parse_error_detail(status, raw)
            raise ApiError(status, message, report)
        if status == 204 or not raw:
            return ApiResponse(status, None)
        try:
            return ApiResponse(status, json.loads(raw.decode("utf-8")))
        except (ValueError, UnicodeDecodeError) as error:
            raise ApiError(status, "Сервер вернул некорректный ответ.") from error

    def send(self, method: str, path: str, *, query: dict | None = None, body: Any = None,
             on_success: Callback | None = None, on_error: ErrorCallback | None = None,
             timeout_ms: int = REQUEST_TIMEOUT_MS) -> QNetworkReply:
        reply = self._build(method, path, query, body, timeout_ms)
        self._pending.add(reply)

        def done() -> None:
            self._pending.discard(reply)
            try:
                response = self._finish(reply)
            except ApiError as error:
                if on_error:
                    on_error(error)
            else:
                if on_success:
                    on_success(response.data)
            finally:
                reply.deleteLater()

        reply.finished.connect(done)
        return reply

    def call(self, method: str, path: str, *, query: dict | None = None, body: Any = None,
             timeout_ms: int = SYNC_TIMEOUT_MS) -> Any:
        reply = self._build(method, path, query, body, timeout_ms)
        loop = QEventLoop()
        reply.finished.connect(loop.quit)
        guard = QTimer()
        guard.setSingleShot(True)
        guard.timeout.connect(reply.abort)
        guard.start(timeout_ms + 1000)
        if not reply.isFinished():
            loop.exec()
        guard.stop()
        try:
            return self._finish(reply).data
        finally:
            reply.deleteLater()

    def abort_all(self) -> None:
        for reply in list(self._pending):
            reply.abort()

    # shortcuts
    def get(self, path: str, **query: Any) -> Any:
        return self.call("GET", path, query=query or None)

    def post(self, path: str, body: Any = None) -> Any:
        return self.call("POST", path, body=body if body is not None else {})

    def put(self, path: str, body: Any) -> Any:
        return self.call("PUT", path, body=body)

    def patch(self, path: str, body: Any) -> Any:
        return self.call("PATCH", path, body=body)

    # авторизация
    def login(self, login: str, password: str) -> dict:
        return self.post("/auth/login", {"login": login, "password": password})

    def me(self) -> dict:
        return self.get("/auth/me")

    def reference(self) -> dict:
        return self.get("/reference")

    # пользователи
    def list_users(self) -> list[dict]:
        return self.get("/users")

    def create_user(self, body: dict) -> dict:
        return self.post("/users", body)

    def update_user(self, user_id: int, body: dict) -> dict:
        return self.patch(f"/users/{user_id}", body)

    def get_assignments(self, user_id: int) -> list[dict]:
        return self.get(f"/users/{user_id}/assignments")

    def put_assignments(self, user_id: int, traffic_object_ids: list[int]) -> Any:
        return self.put(f"/users/{user_id}/assignments", {"traffic_object_ids": traffic_object_ids})

    # сеть и пределы
    def list_traffic_objects(self) -> list[dict]:
        return self.get("/traffic-objects")

    def get_traffic_object(self, object_id: int) -> dict:
        return self.get(f"/traffic-objects/{object_id}")

    def get_safety_limit(self, object_id: int) -> dict:
        return self.get(f"/traffic-objects/{object_id}/safety-limit")

    def put_safety_limit(self, object_id: int, body: dict) -> dict:
        return self.put(f"/traffic-objects/{object_id}/safety-limit", body)

    def update_observation_source(self, source_id: int, body: dict) -> dict:
        return self.patch(f"/observation-sources/{source_id}", body)

    def update_road_controller(self, controller_id: int, body: dict) -> dict:
        return self.patch(f"/road-controllers/{controller_id}", body)

    # режимы и допуск
    def list_object_states(self) -> list[dict]:
        return self.get("/object-states")

    def get_object_state(self, object_id: int) -> dict:
        return self.get(f"/traffic-objects/{object_id}/state")

    def state_history(self, object_id: int, limit: int = 50, offset: int = 0) -> list[dict]:
        return self.get(f"/traffic-objects/{object_id}/state-history", limit=limit, offset=offset)

    def list_mode_admissions(self, traffic_object_id: int | None = None,
                             active_only: bool = False, limit: int = 50, offset: int = 0) -> list[dict]:
        return self.get("/mode-admissions", traffic_object_id=traffic_object_id,
                        active_only=active_only, limit=limit, offset=offset)

    def create_mode_admission(self, traffic_object_id: int, basis_run_id: int) -> dict:
        return self.post("/mode-admissions", {"traffic_object_id": traffic_object_id,
                                              "basis_run_id": basis_run_id})

    def revoke_mode_admission(self, admission_id: int) -> dict:
        return self.post(f"/mode-admissions/{admission_id}/revoke")

    def set_control_mode(self, traffic_object_id: int, control_state: str, note: str | None = None) -> dict:
        return self.post("/control/mode", {"traffic_object_id": traffic_object_id,
                                           "control_state": control_state, "note": note})

    # решения
    def list_decisions(self, traffic_object_id: int | None = None, status: str | None = None,
                       limit: int = 50, offset: int = 0) -> list[dict]:
        return self.get("/decisions", traffic_object_id=traffic_object_id, status=status,
                        limit=limit, offset=offset)

    def get_decision(self, decision_id: int) -> dict:
        return self.get(f"/decisions/{decision_id}")

    def confirm_decision(self, decision_id: int, note: str | None = None) -> dict:
        return self.post(f"/decisions/{decision_id}/confirm", {"note": note})

    def reject_decision(self, decision_id: int, reason: str) -> dict:
        return self.post(f"/decisions/{decision_id}/reject", {"reason": reason})

    # ручное управление
    def takeover(self, traffic_object_id: int, note: str | None = None) -> dict:
        return self.post("/control/takeover", {"traffic_object_id": traffic_object_id, "note": note})

    def release(self, traffic_object_id: int, note: str | None = None) -> dict:
        return self.post("/control/release", {"traffic_object_id": traffic_object_id, "note": note})

    def manual_command(self, body: dict) -> dict:
        return self.post("/control/manual-command", body)

    def validate_manual_command(self, body: dict) -> dict:
        return self.post("/control/manual-command/validate", body)