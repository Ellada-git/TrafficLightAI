from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass

from PySide6.QtCore import QSettings

ORGANIZATION = "TrafficLightClient"
APPLICATION = "DesktopClient"

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000

API_PREFIX = "/api/v1"
HEALTH_PATH = "/health"
LOGIN_PATH = f"{API_PREFIX}/auth/login"

REQUEST_TIMEOUT_MS = 5000

_KEY_HOST = "server/host"
_KEY_PORT = "server/port"
_KEY_DEMO = "mode/demo"

_LABEL_RE = re.compile(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)$")

def validate_host(value: str) -> str | None:
    host = value.strip()
    if not host:
        return "Укажите адрес сервера."
    if len(host) > 253:
        return "Адрес сервера слишком длинный."
    if ":" in host:
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            return "Некорректный IPv6-адрес."
        return None
    if not all(_LABEL_RE.match(label) for label in host.split(".")):
        return "Адрес может содержать только латинские буквы, цифры, точки и дефисы."
    return None

def validate_port(value: str | int) -> str | None:
    text = str(value).strip()
    if not text:
        return "Укажите порт."
    if not text.isdigit():
        return "Порт должен быть числом."
    number = int(text)
    if not 1 <= number <= 65535:
        return "Порт должен быть в диапазоне от 1 до 65535."
    return None

def load_demo_mode(self) -> bool:
    return str(self._store.value(_KEY_DEMO, "false")).lower() == "true"

def save_demo_mode(self, demo:bool) -> None:
    self._store.setValue(_KEY_DEMO, "true" if demo else "false")
    self._store.sync()

@dataclass(frozen=True)
class ConnectionSettings:

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT

    @property
    def base_url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}"

    def url(self, path: str) -> str:
        """Полный адрес ресурса сервера по относительному пути."""
        if not path.startswith("/"):
            path = "/" + path
        return self.base_url + path


class SettingsStore:
    def __init__(self, store: QSettings | None = None) -> None:
        self._store = store if store is not None else QSettings(ORGANIZATION, APPLICATION)

    def load(self) -> ConnectionSettings:
        host = str(self._store.value(_KEY_HOST, DEFAULT_HOST))
        port = str(self._store.value(_KEY_PORT, DEFAULT_PORT))
        if validate_host(host) is not None:
            host = DEFAULT_HOST
        if validate_port(port) is not None:
            port = str(DEFAULT_PORT)
        return ConnectionSettings(host=host.strip(), port=int(port))

    def save(self, settings: ConnectionSettings) -> None:
        self._store.setValue(_KEY_HOST, settings.host)
        self._store.setValue(_KEY_PORT, settings.port)
        self._store.sync()
