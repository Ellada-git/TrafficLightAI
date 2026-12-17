from __future__ import annotations

import importlib.util
import itertools
import logging
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.server.operational.adapters import AdapterError

logger = logging.getLogger(__name__)

_START_RETRIES = 20
_labels = itertools.count(1)

class SumoRuntimeError(AdapterError):
    """SUMO не запустился, завершился или перестал отвечать."""

@dataclass(frozen=True)
class SumoSettings:
    config_file: Path
    gui: bool = False
    binary: str | None = None
    seed: int | None = None

def find_sumo_binary(gui: bool = False) -> str | None:
    name = "sumo-gui" if gui else "sumo"
    filename = f"{name}.exe" if os.name == "nt" else name
    sumo_home = os.environ.get("SUMO_HOME")
    if sumo_home and (Path(sumo_home) / "bin" / filename).is_file():
        return str(Path(sumo_home) / "bin" / filename)
    spec = importlib.util.find_spec("sumo")
    if spec is not None and spec.origin:
        candidate = Path(spec.origin).parent / "bin" / filename
        if candidate.is_file():
            return str(candidate)
    return shutil.which(name)

class SumoRuntime:
    def __init__(self, settings: SumoSettings) -> None:
        self._settings = settings
        self._connection: Any | None = None
        self._step_length_s = 1.0
        self._generation = 0

    @property
    def connected(self) -> bool:
        return self._connection is not None

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def step_length_s(self) -> float:
        return self._step_length_s

    @property
    def connection(self) -> Any:
        if self._connection is None:
            raise SumoRuntimeError("Нет соединения с SUMO")
        return self._connection

    def start(self) -> None:
        if self._connection is not None:
            return
        config = self._settings.config_file.resolve()
        if not config.is_file():
            raise SumoRuntimeError(f"Нет файла конфигурации SUMO: {config}")
        binary = self._settings.binary or find_sumo_binary(self._settings.gui)
        if binary is None:
            raise SumoRuntimeError(
                "Не найден SUMO: установите его или выполните pip install eclipse-sumo"
            )
        try:
            import traci
        except ImportError as exc:
            raise SumoRuntimeError(
                "Не установлен пакет traci: pip install traci"
            ) from exc

        home = Path(binary).resolve().parent.parent
        if (home / "data").is_dir():
            os.environ.setdefault("SUMO_HOME", str(home))

        command = [binary, "-c", str(config)]
        if self._settings.seed is not None:
            command += ["--seed", str(self._settings.seed)]
        if self._settings.gui:
            command += ["--start", "--quit-on-end"]

        label = f"tlai-{next(_labels)}"
        try:
            traci.start(command, numRetries=_START_RETRIES, label=label)
            connection = traci.getConnection(label)
            self._step_length_s = float(connection.simulation.getDeltaT())
        except Exception as exc:  # noqa: BLE001
            raise SumoRuntimeError(f"Не удалось запустить SUMO: {exc}") from exc
        self._connection = connection
        self._generation += 1
        logger.info("SUMO запущен: %s, шаг %.2f с", config.name, self._step_length_s)

    def step(self) -> float:
        connection = self.connection
        try:
            connection.simulationStep()
            return float(connection.simulation.getTime())
        except Exception as exc:  # noqa: BLE001
            self.close()
            raise SumoRuntimeError(f"Потеряна связь с SUMO: {exc}") from exc

    def restart(self) -> None:
        self.close()
        self.start()

    def close(self) -> None:
        connection, self._connection = self._connection, None
        if connection is None:
            return
        try:
            connection.close()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Ошибка при закрытии соединения с SUMO: %s", exc)

    def __enter__(self) -> SumoRuntime:
        self.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()