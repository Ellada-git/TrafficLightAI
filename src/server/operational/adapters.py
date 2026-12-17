from __future__ import annotations

import copy
import logging
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from src.server.operational.domain import (
    DEFAULT_VEHICLE_CODE,
    VEHICLE_CODE_BY_VCLASS,
    CommandResult,
    ControllerCommand,
    ControllerPhaseState,
    Interval,
    LaneDef,
    LaneObservation,
    ObjectObservation,
    ObjectTopology,
    OperationalConfig,
    PhaseDef,
)

logger = logging.getLogger(__name__)

SUMO_CONFIDENCE = 1.0

COMMAND_PROGRAM_ID = "tlai_cmd"

class AdapterError(Exception):
    """Сбой внешней среды (потеря соединения, неверная программа и т.п.)."""


class ProgramLayoutError(AdapterError):
    """Программа TLS не соответствует программе регулирования из БД."""

# Интерфейсы
class ObservationSource(ABC):
    traffic_object_id: int

    @abstractmethod
    def observe(self) -> ObjectObservation: ...

    @abstractmethod
    def is_available(self) -> bool: ...

class TrafficController(ABC):
    traffic_object_id: int

    @abstractmethod
    def is_connected(self) -> bool: ...

    @abstractmethod
    def read_phase(self) -> ControllerPhaseState: ...

    @abstractmethod
    def apply(self, command: ControllerCommand) -> CommandResult:
        """Применяет команду; при отказе возвращает ok=False, не бросая исключений."""

    @abstractmethod
    def tick(self) -> None:
        """Периодическая обработка: срок действия команды, отложенный сдвиг."""

    @abstractmethod
    def release(self) -> None:
        """Возврат контроллера к собственной программе."""

# Источник наблюдений SUMO
@dataclass(frozen=True)
class _Vehicle:
    vehicle_id: str
    front_m: float
    length_m: float
    speed_ms: float
    vclass: str

class SumoObservationSource(ObservationSource):
    def __init__(
        self,
        connection: Any,
        topology: ObjectTopology,
        config: OperationalConfig | None = None,
        *,
        phase_reader: Callable[[], ControllerPhaseState] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._conn = connection
        self._topology = topology
        self._config = config or OperationalConfig()
        self._phase_reader = phase_reader
        self._clock = clock or (lambda: datetime.now(UTC))
        # Когда ТС впервые замечено стоящим (по времени моделирования).
        self._halted_since: dict[str, float] = {}
        self.traffic_object_id = topology.traffic_object_id

    def is_available(self) -> bool:
        try:
            self._conn.simulation.getTime()
        except Exception:  # noqa: BLE001
            return False
        return True

    def observe(self) -> ObjectObservation:
        try:
            sim_time = float(self._conn.simulation.getTime())
            seen_halted: set[str] = set()
            lanes = tuple(
                self._observe_lane(lane, sim_time, seen_halted)
                for lane in self._topology.observed_lanes
            )
            phase = self._phase_reader() if self._phase_reader else None
        except AdapterError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise AdapterError(
                f"Не удалось получить наблюдение объекта "
                f"{self.traffic_object_id}: {exc}"
            ) from exc
        # История ожидания хранится только для ТС, которые стоят сейчас.
        self._halted_since = {
            vid: since
            for vid, since in self._halted_since.items()
            if vid in seen_halted
        }
        return ObjectObservation(
            traffic_object_id=self.traffic_object_id,
            observed_at=self._clock(),
            lanes=lanes,
            current_phase_no=phase.phase_no if phase else None,
            phase_elapsed_s=phase.elapsed_s if phase else None,
        )

    def _observe_lane(
        self, lane: LaneDef, sim_time: float, seen_halted: set[str]
    ) -> LaneObservation:
        conn = self._conn
        config = self._config
        lane_length = float(conn.lane.getLength(lane.sumo_lane_id))

        vehicles: list[_Vehicle] = []
        for vehicle_id in conn.lane.getLastStepVehicleIDs(lane.sumo_lane_id):
            front = max(
                lane_length - float(conn.vehicle.getLanePosition(vehicle_id)), 0.0
            )
            if front > lane.monitored_length_m:
                continue  # вне зоны наблюдения камеры
            vehicles.append(
                _Vehicle(
                    vehicle_id=vehicle_id,
                    front_m=front,
                    length_m=float(conn.vehicle.getLength(vehicle_id)),
                    speed_ms=float(conn.vehicle.getSpeed(vehicle_id)),
                    vclass=str(conn.vehicle.getVehicleClass(vehicle_id)),
                )
            )
        vehicles.sort(key=lambda v: v.front_m)

        # Очередь: непрерывная цепочка стоящих ТС от стоп-линии.
        chain: list[_Vehicle] = []
        tail_rear_m = 0.0
        for vehicle in vehicles:
            if vehicle.speed_ms >= config.halting_speed_ms:
                break
            if vehicle.front_m - tail_rear_m > config.queue_gap_m:
                break
            chain.append(vehicle)
            tail_rear_m = vehicle.front_m + vehicle.length_m
        queue_length = tail_rear_m if chain else 0.0

        # Ожидание: время непрерывного стояния, которое отслеживает адаптер.
        waits: list[float] = []
        for vehicle in vehicles:
            if vehicle.speed_ms < config.halting_speed_ms:
                since = self._halted_since.setdefault(vehicle.vehicle_id, sim_time)
                seen_halted.add(vehicle.vehicle_id)
                waits.append(sim_time - since)

        mix = Counter(
            VEHICLE_CODE_BY_VCLASS.get(v.vclass, DEFAULT_VEHICLE_CODE)
            for v in vehicles
        )
        mean_speed = (
            sum(v.speed_ms for v in vehicles) / len(vehicles) * 3.6
            if vehicles
            else None
        )
        return LaneObservation(
            lane_id=lane.lane_id,
            vehicle_count=len(vehicles),
            queued_vehicles=len(chain),
            queue_length_m=queue_length,
            mean_speed_kmh=mean_speed,
            mean_wait_s=sum(waits) / len(waits) if waits else 0.0,
            vehicle_mix=dict(mix),
            data_confidence=SUMO_CONFIDENCE,
        )

# Контроллер SUMO
@dataclass(frozen=True)
class _Slot:
    index: int
    phase_no: int
    phase_id: int
    interval: Interval
    base_duration_s: float

def _has(state: str, symbols: str) -> bool:
    return any(char in symbols for char in state)

def build_layout(logic_phases: Sequence[Any], phases: Sequence[PhaseDef]) -> list[_Slot]:
    ordered = sorted(phases, key=lambda p: p.phase_no)
    expected = sum(2 + (1 if p.all_red_s > 0 else 0) for p in ordered)
    if len(logic_phases) != expected:
        raise ProgramLayoutError(
            f"Программа SUMO содержит {len(logic_phases)} тактов, "
            f"по программе регулирования ожидается {expected}"
        )

    slots: list[_Slot] = []
    index = 0

    def take(phase: PhaseDef, interval: Interval) -> Any:
        nonlocal index
        entry = logic_phases[index]
        slots.append(
            _Slot(index, phase.phase_no, phase.phase_id, interval, float(entry.duration))
        )
        index += 1
        return entry

    for phase in ordered:
        green = take(phase, Interval.GREEN)
        if not _has(green.state, "Gg"):
            raise ProgramLayoutError(
                f"Фаза {phase.phase_no}: в зелёном такте нет разрешающих сигналов"
            )
        yellow = take(phase, Interval.YELLOW)
        if not _has(yellow.state, "yY"):
            raise ProgramLayoutError(
                f"Фаза {phase.phase_no}: в жёлтом такте нет жёлтых сигналов"
            )
        if round(float(yellow.duration)) != phase.yellow_s:
            raise ProgramLayoutError(
                f"Фаза {phase.phase_no}: жёлтый {yellow.duration} с в SUMO, "
                f"{phase.yellow_s} с в программе регулирования"
            )
        if phase.all_red_s > 0:
            red = take(phase, Interval.ALL_RED)
            if _has(red.state, "GgyY"):
                raise ProgramLayoutError(
                    f"Фаза {phase.phase_no}: во всеобщем красном есть "
                    "разрешающие или жёлтые сигналы"
                )
            if round(float(red.duration)) != phase.all_red_s:
                raise ProgramLayoutError(
                    f"Фаза {phase.phase_no}: всеобщий красный {red.duration} с "
                    f"в SUMO, {phase.all_red_s} с в программе регулирования"
                )
    return slots


class SumoTrafficController(TrafficController):
    def __init__(
        self,
        connection: Any,
        topology: ObjectTopology,
        config: OperationalConfig | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if not topology.sumo_tls_id:
            raise AdapterError("У светофорного объекта не задан sumo_tls_id")
        program = topology.base_program
        if program is None:
            raise AdapterError("У светофорного объекта нет программы регулирования")

        self._conn = connection
        self._tls = topology.sumo_tls_id
        self._config = config or OperationalConfig()
        self._clock = clock or (lambda: datetime.now(UTC))
        self.traffic_object_id = topology.traffic_object_id
        self._phases = tuple(sorted(program.phases, key=lambda p: p.phase_no))
        self._phase_by_no = {p.phase_no: p for p in self._phases}

        trafficlight = connection.trafficlight
        active_id = trafficlight.getProgram(self._tls)
        logics = list(trafficlight.getAllProgramLogics(self._tls))
        base = next((x for x in logics if x.programID == active_id), None)
        if base is None:
            raise AdapterError(f"Программа TLS {active_id!r} не найдена в SUMO")
        self._base_logic = copy.deepcopy(base)
        self._base_program_id = str(base.programID)
        self._slots = build_layout(self._base_logic.phases, self._phases)
        self._base_durations = [float(p.duration) for p in self._base_logic.phases]

        self._durations = list(self._base_durations)
        self._active = False
        self._valid_until_sim = 0.0
        self._pending_offset_s = 0.0
        self._ext_index = -1
        self._ext_applied_s = 0.0
        self._ext_until_sim = 0.0

    @property
    def active(self) -> bool:
        return self._active

    def is_connected(self) -> bool:
        try:
            self._conn.simulation.getTime()
        except Exception:  # noqa: BLE001
            return False
        return True

    def read_phase(self) -> ControllerPhaseState:
        try:
            trafficlight = self._conn.trafficlight
            sim_time = float(self._conn.simulation.getTime())
            index = int(trafficlight.getPhase(self._tls))
            remaining = max(float(trafficlight.getNextSwitch(self._tls)) - sim_time, 0.0)
            program_id = str(trafficlight.getProgram(self._tls))
        except Exception as exc:  # noqa: BLE001
            raise AdapterError(f"Не удалось прочитать фазу TLS {self._tls}: {exc}") from exc

        if index != self._ext_index or sim_time > self._ext_until_sim:
            self._ext_index = -1
            self._ext_applied_s = 0.0
        slot = self._slots[index] if 0 <= index < len(self._slots) else None
        if slot is None:
            return ControllerPhaseState(
                phase_no=None,
                interval=Interval.UNKNOWN,
                elapsed_s=0.0,
                remaining_s=remaining,
                cycle_position_s=None,
                cycle_s=None,
                program_id=program_id,
            )
        total = self._durations[index] + (
            self._ext_applied_s if self._ext_index == index else 0.0
        )
        elapsed = max(total - remaining, 0.0)
        return ControllerPhaseState(
            phase_no=slot.phase_no,
            interval=slot.interval,
            elapsed_s=elapsed,
            remaining_s=remaining,
            cycle_position_s=sum(self._durations[:index]) + elapsed,
            cycle_s=sum(self._durations),
            program_id=program_id,
        )

    def apply(self, command: ControllerCommand) -> CommandResult:
        try:
            return self._apply(command)
        except AdapterError as exc:
            return CommandResult(False, str(exc))
        except Exception as exc:  # noqa: BLE001
            return CommandResult(False, f"Ошибка TraCI: {exc}")

    def _apply(self, command: ControllerCommand) -> CommandResult:
        if command.ttl_s <= 0:
            raise AdapterError("Срок действия команды должен быть положительным")

        ordered = sorted(command.phases, key=lambda p: p.sequence_no)
        ids = [p.phase_id for p in ordered]
        if len(set(ids)) != len(ids):
            raise AdapterError("В команде есть повторяющиеся фазы")
        expected = [p.phase_id for p in self._phases]
        if sorted(ids) != sorted(expected):
            raise AdapterError("Команда должна содержать полный набор фаз программы")
        if ids != expected:
            raise AdapterError(
                "Порядок фаз в команде отличается от порядка программы: "
                "перестановка фаз не поддерживается"
            )
        green_by_phase = {p.phase_id: p.green_s for p in ordered}

        current = self.read_phase()  # до переключения программы
        trafficlight = self._conn.trafficlight
        logic = copy.deepcopy(self._base_logic)
        logic.programID = COMMAND_PROGRAM_ID
        logic.currentPhaseIndex = int(trafficlight.getPhase(self._tls))
        for slot in self._slots:
            if slot.interval is Interval.GREEN:
                logic.phases[slot.index].duration = float(green_by_phase[slot.phase_id])

        trafficlight.setProgramLogic(self._tls, logic)
        trafficlight.setProgram(self._tls, COMMAND_PROGRAM_ID)

        sim_time = float(self._conn.simulation.getTime())
        self._durations = [float(p.duration) for p in logic.phases]
        self._active = True
        self._valid_until_sim = sim_time + command.ttl_s
        self._pending_offset_s = float(command.offset_s or 0)
        self._resume(logic.currentPhaseIndex, current.elapsed_s)
        self._apply_pending_offset()

        now = self._clock()
        return CommandResult(
            True,
            "Команда применена",
            applied_at=now,
            valid_until=now + timedelta(seconds=command.ttl_s),
        )

    def tick(self) -> None:
        if not self._active:
            return
        try:
            sim_time = float(self._conn.simulation.getTime())
        except Exception as exc:  # noqa: BLE001
            raise AdapterError(f"Нет связи с SUMO: {exc}") from exc
        if sim_time >= self._valid_until_sim:
            self.release()
            return
        if self._pending_offset_s > 0:
            self._apply_pending_offset()

    def release(self) -> None:
        if not self._active:
            return
        current = self.read_phase()
        try:
            index = int(self._conn.trafficlight.getPhase(self._tls))
            self._conn.trafficlight.setProgram(self._tls, self._base_program_id)
            self._durations = list(self._base_durations)
            self._resume(index, current.elapsed_s)
        except Exception as exc:  # noqa: BLE001
            raise AdapterError(
                f"Не удалось вернуть программу TLS {self._tls}: {exc}"
            ) from exc
        self._active = False
        self._pending_offset_s = 0.0

    def _resume(self, index: int, elapsed_s: float) -> None:
        self._ext_index = -1
        self._ext_applied_s = 0.0
        if not 0 <= index < len(self._slots):
            return
        slot = self._slots[index]
        duration = self._durations[index]
        remaining = duration - elapsed_s
        if slot.interval is Interval.GREEN:
            remaining = max(remaining, self._phase_by_no[slot.phase_no].min_green_s - elapsed_s)
        remaining = max(remaining, 0.0)
        trafficlight = self._conn.trafficlight
        trafficlight.setPhase(self._tls, index)
        trafficlight.setPhaseDuration(self._tls, remaining)
        self._ext_index = index
        self._ext_applied_s = elapsed_s + remaining - duration
        self._ext_until_sim = float(self._conn.simulation.getTime()) + remaining

    def _apply_pending_offset(self) -> None:
        if self._pending_offset_s <= 0:
            return
        trafficlight = self._conn.trafficlight
        sim_time = float(self._conn.simulation.getTime())
        index = int(trafficlight.getPhase(self._tls))
        slot = self._slots[index] if 0 <= index < len(self._slots) else None
        if slot is None or slot.interval is not Interval.GREEN:
            return  # жёлтый и всеобщий красный не продлеваются: сдвиг ждёт зелёного

        if self._ext_index != index or sim_time > self._ext_until_sim:
            self._ext_index = index
            self._ext_applied_s = 0.0
        max_green = self._phase_by_no[slot.phase_no].max_green_s
        room = max_green - (self._durations[index] + self._ext_applied_s)
        extension = min(self._pending_offset_s, max(room, 0.0))
        if extension <= 0:
            return
        remaining = max(float(trafficlight.getNextSwitch(self._tls)) - sim_time, 0.0)
        trafficlight.setPhaseDuration(self._tls, remaining + extension)
        self._ext_until_sim = sim_time + remaining + extension
        self._ext_applied_s += extension
        self._pending_offset_s -= extension