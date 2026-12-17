from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.application.control_modes import Transition
from src.server.application.control_service import apply_transition, load_state_locked
from src.server.application.notify import ControlRequest, ControlRequestKind
from src.server.modeling.sumo_runtime import SumoRuntime, SumoRuntimeError
from src.server.operational import repository
from src.server.operational.adapters import (
    AdapterError,
    SumoObservationSource,
    SumoTrafficController,
)
from src.server.operational.arbiter import HybridArbiter
from src.server.operational.domain import (
    ControllerPhaseState,
    NeighborState,
    ObjectObservation,
    OperationalConfig,
)
from src.server.operational.executor import CommandExecutor
from src.server.operational.state_estimator import (
    DataQuality,
    Estimation,
    StateEstimator,
    StateLayout,
)
from src.server.operational.strategies import (
    AsctStrategy,
    ClassicStrategy,
    DecisionStrategy,
    DqlStrategy,
    StrategyContext,
    action_count,
    ordered_phases,
)
from src.server.operational.topology_loader import LoadedObject, load_objects
from src.shared.config import PROJECT_ROOT
from src.shared.db import get_async_session_factory
from src.shared.models import ControlDecision
from src.shared.schemas import (
    ControlStateCode,
    DecisionStatusCode,
    EventTypeCode,
    StateChangeReasonCode,
)

logger = logging.getLogger(__name__)

SessionFactory = Callable[[], AsyncSession]

_AUTOMATIC_STATES = (ControlStateCode.DECISION_SUPPORT, ControlStateCode.AUTOMATED)
_PENDING = (
    DecisionStatusCode.AWAITING_CONFIRMATION,
    DecisionStatusCode.CREATED,
    DecisionStatusCode.CONFIRMED,
)

@dataclass(frozen=True)
class WorkerConfig:
    poll_interval_s: float = 5.0       # опрос источников и запись измерений
    reconcile_interval_s: float = 5.0  # сверка с БД на случай потерянных уведомлений
    reload_interval_s: float = 60.0    # перечитывание топологии и ограничений
    decision_lead_s: float = 10.0      # за сколько до конца цикла формируется решение
    failure_limit: int = 3             # ненадёжных циклов опроса подряд до CLASSIC
    reconnect_max_s: float = 30.0

@dataclass
class _Unit:
    loaded: LoadedObject
    source: SumoObservationSource
    controller: SumoTrafficController
    control_state: ControlStateCode | None = None
    quality: DataQuality | None = None
    neighbor: NeighborState | None = None
    bad_polls: int = 0
    link_errors: int = 0
    decided: bool = False
    last_phase_no: int = 0
    dql: DecisionStrategy | None = field(default=None, repr=False)

    @property
    def object_id(self) -> int:
        return self.loaded.traffic_object_id

def _default_session_factory() -> AsyncSession:
    return get_async_session_factory()()

class OperationalWorker:
    def __init__(
        self,
        runtime: SumoRuntime,
        queue: asyncio.Queue,
        *,
        config: WorkerConfig | None = None,
        operational: OperationalConfig | None = None,
        session_factory: SessionFactory = _default_session_factory,
    ) -> None:
        self._runtime = runtime
        self._queue = queue
        self._config = config or WorkerConfig()
        self._operational = operational or OperationalConfig()
        self._session_factory = session_factory
        self._estimator = StateEstimator(self._operational)
        self._asct = AsctStrategy(self._operational)
        self._units: dict[int, _Unit] = {}
        self._refs: repository.References | None = None
        self._executor: CommandExecutor | None = None
        self._generation = 0
        self._link_lost = False
        self._partition_day: date | None = None
        self._stop: asyncio.Event | None = None

    # Основной цикл
    async def run(self, stop: asyncio.Event) -> None:
        async with self._session_factory() as session:
            self._refs = await repository.load_references(session)
        self._executor = CommandExecutor(self._refs, self._session_factory)
        self._stop = stop

        loop = asyncio.get_running_loop()
        next_step = next_poll = next_reconcile = next_reload = next_connect = loop.time()
        backoff = 1.0
        try:
            while not stop.is_set():
                now = loop.time()
                if not self._runtime.connected and now >= next_connect:
                    try:
                        self._runtime.start()
                        backoff = 1.0
                    except SumoRuntimeError as exc:
                        logger.error("%s. Повтор через %.0f с", exc, backoff)
                        next_connect = now + backoff
                        backoff = min(backoff * 2, self._config.reconnect_max_s)
                if self._runtime.connected:
                    if self._runtime.generation != self._generation:
                        await self._safely("подключение объектов", self._rebuild())
                        next_reload = now + self._config.reload_interval_s
                    await self._step()

                if now >= next_reload:
                    next_reload = now + self._config.reload_interval_s
                    if self._runtime.connected:
                        await self._safely("перечитывание топологии", self._reload())
                await self._safely("разделы измерений", self._ensure_partitions())
                if now >= next_reconcile:
                    next_reconcile = now + self._config.reconcile_interval_s
                    await self._safely("сверка с БД", self._reconcile())
                if self._runtime.connected and now >= next_poll:
                    next_poll = now + self._config.poll_interval_s
                    for unit in list(self._units.values()):
                        await self._safely(f"опрос объекта {unit.object_id}", self._poll(unit))
                if self._runtime.connected:
                    for unit in list(self._units.values()):
                        await self._safely(f"решение объекта {unit.object_id}", self._decide(unit))

                # Темп реального времени: срок действия команды совпадает с valid_until.
                next_step += self._runtime.step_length_s
                if loop.time() - next_step > self._runtime.step_length_s:
                    next_step = loop.time()
                await self._serve_requests(stop, next_step)
        finally:
            self._release_all()
            self._runtime.close()

    async def _serve_requests(self, stop: asyncio.Event, deadline: float) -> None:
        loop = asyncio.get_running_loop()
        while not stop.is_set():
            delay = deadline - loop.time()
            if delay <= 0 and self._queue.empty():
                return
            try:
                request = await asyncio.wait_for(self._queue.get(), max(delay, 0.01))
            except TimeoutError:
                return
            await self._safely("запрос управления", self._handle(request))
            if loop.time() >= deadline:
                return

    async def _safely(self, title: str, action) -> None:
        try:
            await action
        except Exception:  # noqa: BLE001
            logger.exception("Ошибка: %s", title)

    # Объекты и адаптеры
    async def _rebuild(self) -> None:
        self._units.clear()
        await self._reload()
        self._generation = self._runtime.generation
        self._link_lost = False

    async def _reload(self) -> None:
        async with self._session_factory() as session:
            objects = await load_objects(session)
        for object_id in list(self._units):
            if object_id not in objects:
                self._release(self._units.pop(object_id))
        for object_id, loaded in objects.items():
            unit = self._units.get(object_id)
            if unit is not None and unit.loaded.topology == loaded.topology:
                unit.loaded = loaded  # мог измениться только список слепых полос
                continue
            if unit is not None:
                self._release(unit)
                del self._units[object_id]
            problems = loaded.problems()
            if problems:
                logger.warning("Объект %s пропущен: %s", object_id, "; ".join(problems))
                continue
            try:
                unit = self._build_unit(loaded)
            except Exception as exc:  # noqa: BLE001
                logger.error("Объект %s не подключён к SUMO: %s", object_id, exc)
                continue
            unit.dql = await self._load_dql(loaded)
            self._units[object_id] = unit
            await self._sync_state(unit)
            logger.info("Объект %s подключён: %s", object_id, loaded.topology.name)

    def _build_unit(self, loaded: LoadedObject) -> _Unit:
        connection = self._runtime.connection
        controller = SumoTrafficController(connection, loaded.topology, self._operational)
        source = SumoObservationSource(
            connection, loaded.topology, self._operational, phase_reader=controller.read_phase
        )
        return _Unit(loaded=loaded, source=source, controller=controller)

    async def _load_dql(self, loaded: LoadedObject) -> DecisionStrategy | None:
        from src.shared.models.simulation import MlModel
        from src.shared.models.reference import IntersectionType

        topology = loaded.topology
        limits = topology.limits
        layout = StateLayout.from_config(self._operational, wait_scale_s=limits.max_wait_s)
        async with self._session_factory() as session:
            row = await session.scalar(
                select(MlModel)
                .join(
                    IntersectionType,
                    IntersectionType.intersection_type_id == MlModel.intersection_type_id,
                )
                .where(
                    IntersectionType.code == topology.intersection_type_code,
                    MlModel.state_dim == layout.state_dim,
                    MlModel.action_dim == action_count(len(ordered_phases(topology))),
                )
                .order_by(MlModel.ml_model_id.desc())
                .limit(1)
            )
        if row is None:
            return None
        try:
            # torch нужен только при наличии обученной модели
            from src.server.operational.dql_network import load_model

            path = Path(row.file_path)
            model = load_model(path if path.is_absolute() else PROJECT_ROOT / path)
            return DqlStrategy(model, layout, self._operational)
        except Exception as exc:  # noqa: BLE001
            logger.error("Модель DQL %s не загружена: %s", row.ml_model_id, exc)
            return None

    def _release(self, unit: _Unit) -> None:
        try:
            unit.controller.release()
        except AdapterError as exc:
            logger.warning("Объект %s: %s", unit.object_id, exc)

    def _release_all(self) -> None:
        if not self._runtime.connected:
            return
        for unit in self._units.values():
            self._release(unit)

    # Шаг моделирования
    async def _step(self) -> None:
        try:
            self._runtime.step()
        except SumoRuntimeError as exc:
            # Ctrl+C получает и процесс SUMO: это остановка стенда, а не отказ.
            await asyncio.sleep(0.5)
            if self._stop is not None and self._stop.is_set():
                return
            logger.error("%s", exc)
            await self._safely("потеря связи", self._all_links_lost(str(exc)))
            return
        for unit in list(self._units.values()):
            try:
                unit.controller.tick()
                phase = unit.controller.read_phase()
            except AdapterError as exc:
                unit.link_errors += 1
                logger.warning("Объект %s: %s", unit.object_id, exc)
                if unit.link_errors == self._config.failure_limit:
                    await self._safely("потеря связи", self._link_failure(unit, str(exc)))
                continue
            unit.link_errors = 0
            # Новый цикл - переход к фазе с меньшим номером. По положению в цикле
            # судить нельзя: оно смещается при смене длительностей.
            if phase.phase_no is not None:
                if phase.phase_no < unit.last_phase_no:
                    unit.decided = False
                unit.last_phase_no = phase.phase_no

    # Опрос и оценка
    def _estimate(self, unit: _Unit) -> tuple[ObjectObservation | None, Estimation]:
        topology = unit.loaded.topology
        try:
            observation = unit.source.observe()
        except AdapterError as exc:
            quality = DataQuality(0.0, 0.0, 0.0, False, (str(exc),))
            return None, Estimation(None, quality)
        blind = unit.loaded.blind_lane_ids
        observation = dataclasses.replace(
            observation,
            lanes=tuple(x for x in observation.lanes if x.lane_id not in blind),
        )
        estimation = self._estimator.estimate(
            observation, topology, topology.limits, datetime.now(UTC)
        )
        return observation, estimation

    async def _poll(self, unit: _Unit) -> None:
        observation, estimation = self._estimate(unit)
        unit.quality = estimation.quality
        self._update_neighbor(unit, estimation)
        if estimation.state is not None:
            async with self._session_factory() as session, session.begin():
                await repository.save_measurements(
                    session, self._refs, estimation.state, observation
                )
        if estimation.quality.is_reliable:
            unit.bad_polls = 0
            return
        unit.bad_polls += 1
        if unit.bad_polls == 1:
            await self._on_unreliable(unit, estimation.quality)
        if unit.bad_polls >= self._config.failure_limit and unit.control_state in _AUTOMATIC_STATES:
            await self._fallback(
                unit, StateChangeReasonCode.DATA_FAILURE,
                "; ".join(estimation.quality.reasons),
            )

    async def _on_unreliable(self, unit: _Unit, quality: DataQuality) -> None:
        if unit.control_state is not ControlStateCode.MANUAL:
            self._release(unit)
        details = "; ".join(quality.reasons) or "данные ненадёжны"
        async with self._session_factory() as session, session.begin():
            await repository.cancel_decisions(
                session, self._refs, unit.object_id,
                "Отменено: данные наблюдения ненадёжны", _PENDING,
            )
            await repository.record_event(
                session, self._refs, EventTypeCode.DATA_UNRELIABLE, details,
                object_id=unit.object_id,
            )
            if unit.loaded.blind_lane_ids:
                await repository.record_event(
                    session, self._refs, EventTypeCode.SOURCE_FAILURE,
                    "Нет работающего источника наблюдений для полос: "
                    + ", ".join(str(i) for i in sorted(unit.loaded.blind_lane_ids)),
                    object_id=unit.object_id,
                )

    def _update_neighbor(self, unit: _Unit, estimation: Estimation) -> None:
        try:
            phase: ControllerPhaseState = unit.controller.read_phase()
        except AdapterError:
            unit.neighbor = None
            return
        state = estimation.state
        load = None
        if state is not None and estimation.quality.is_reliable:
            total = sum(x.monitored_length_m for x in state.lanes)
            load = sum(x.queue_length_m for x in state.lanes) / total if total else None
        unit.neighbor = NeighborState(
            traffic_object_id=unit.object_id,
            observed_at=datetime.now(UTC),
            cycle_s=phase.cycle_s,
            cycle_position_s=phase.cycle_position_s,
            current_phase_no=phase.phase_no,
            load=load,
        )

    # Решения
    async def _decide(self, unit: _Unit) -> None:
        state = unit.control_state
        if unit.decided or unit.bad_polls or state not in _AUTOMATIC_STATES:
            return
        phase = unit.controller.read_phase()
        if phase.cycle_s is None or phase.cycle_position_s is None:
            return
        last_phase_no = ordered_phases(unit.loaded.topology)[-1].phase_no
        if (
            phase.phase_no != last_phase_no
            or phase.cycle_s - phase.cycle_position_s > self._config.decision_lead_s
        ):
            return

        observation, estimation = self._estimate(unit)
        unit.quality = estimation.quality
        if observation is None or not estimation.quality.is_reliable:
            return  # отказ посчитает очередной опрос
        unit.decided = True

        now = datetime.now(UTC)
        context = StrategyContext(
            topology=unit.loaded.topology,
            state=estimation.state,
            quality=estimation.quality,
            now=now,
            neighbors={
                other.object_id: other.neighbor
                for other in self._units.values()
                if other is not unit and other.neighbor is not None
            },
            own_phase=phase,
        )
        async with self._session_factory() as session:
            admitted = await repository.has_active_admission(session, unit.object_id)
        arbiter = HybridArbiter(ClassicStrategy(), self._asct, unit.dql)
        choice = arbiter.choose(context, control_state=state, has_active_admission=admitted)
        if choice.fallback_to_classic:
            await self._fallback(unit, StateChangeReasonCode.DATA_FAILURE, choice.reason)
            return
        async with self._session_factory() as session, session.begin():
            decision_id = await repository.save_decision(
                session, self._refs, unit.object_id, observation.observed_at, choice, state
            )
        if decision_id is None:
            logger.info("Объект %s: решения нет (%s)", unit.object_id, choice.reason)
            return
        logger.info(
            "Объект %s: решение %s, %s, зелёные %s, сдвиг %s",
            unit.object_id, decision_id, choice.reason,
            [p.green_s for p in choice.plan.phases], choice.plan.offset_s,
        )
        if state is ControlStateCode.AUTOMATED:
            await self._execute(unit, decision_id)

    async def _execute(self, unit: _Unit, decision_id: int) -> None:
        if await self._executor.execute(decision_id, unit.loaded, unit.controller, unit.quality):
            logger.info("Объект %s: решение %s исполнено", unit.object_id, decision_id)

    # Запросы из tlai_control и сверка с БД
    async def _handle(self, request: ControlRequest | None) -> None:
        if request is None:
            await self._reconcile()
            return
        if request.kind is ControlRequestKind.STATE_CHANGED:
            unit = self._units.get(request.key)
            if unit is not None:
                await self._sync_state(unit)
            return
        # DECISION_CONFIRMED и MANUAL_COMMAND: ключ - решение
        async with self._session_factory() as session:
            object_id = await session.scalar(
                select(ControlDecision.traffic_object_id).where(
                    ControlDecision.control_decision_id == request.key
                )
            )
        unit = self._units.get(object_id)
        if unit is None:
            logger.warning("Решение %s: объект не подключён к контуру", request.key)
            return
        # Сначала режим: иначе смена режима позже отменила бы только что поданную команду.
        await self._sync_state(unit)
        if unit.quality is None:
            unit.quality = self._estimate(unit)[1].quality
        await self._execute(unit, request.key)

    async def _sync_state(self, unit: _Unit) -> None:
        async with self._session_factory() as session:
            state = await repository.read_control_state(session, unit.object_id)
        previous, unit.control_state = unit.control_state, state
        if previous is None or previous is state:
            return
        # Команда прежнего режима (автоматическая или ручная) прекращается.
        self._release(unit)
        unit.bad_polls = 0
        unit.decided = False
        logger.info("Объект %s: режим %s -> %s", unit.object_id, previous.value, state.value)

    async def _reconcile(self) -> None:
        async with self._session_factory() as session, session.begin():
            await repository.expire_commands(session, self._refs)
        if not self._runtime.connected or not self._units:
            return
        for unit in list(self._units.values()):
            await self._sync_state(unit)
        async with self._session_factory() as session:
            pending = await repository.pending_decision_ids(
                session, self._refs, list(self._units)
            )
        for decision_id, object_id in pending:
            unit = self._units[object_id]
            if unit.quality is not None:
                await self._execute(unit, decision_id)

    async def _ensure_partitions(self) -> None:
        today = datetime.now(UTC).date()
        if self._partition_day == today:
            return
        self._partition_day = today  # при ошибке повторим только завтра
        async with self._session_factory() as session, session.begin():
            await repository.ensure_partitions(session, today)

    # Аварийные переходы
    async def _fallback(self, unit: _Unit, reason: StateChangeReasonCode, note: str) -> None:
        self._release(unit)
        async with self._session_factory() as session, session.begin():
            row, current = await load_state_locked(session, unit.object_id)
            if current not in _AUTOMATIC_STATES:
                unit.control_state = current
                return
            await apply_transition(
                session, row, current,
                Transition(ControlStateCode.CLASSIC, reason),
                user_id=None, note=note[:300],
            )
            await repository.cancel_decisions(
                session, self._refs, unit.object_id,
                f"Отменено: переход в классический режим ({reason.value})", _PENDING,
            )
            await repository.record_event(
                session, self._refs, EventTypeCode.FALLBACK_TO_CLASSIC,
                f"Объект переведён в классический режим: {note}",
                object_id=unit.object_id,
            )
        unit.control_state = ControlStateCode.CLASSIC
        logger.error("Объект %s переведён в CLASSIC: %s", unit.object_id, note)

    async def _link_failure(self, unit: _Unit, cause: str) -> None:
        async with self._session_factory() as session, session.begin():
            await repository.record_event(
                session, self._refs, EventTypeCode.CONTROLLER_LINK_LOST, cause,
                object_id=unit.object_id,
            )
        await self._fallback(unit, StateChangeReasonCode.LINK_LOST, cause)

    async def _all_links_lost(self, cause: str) -> None:
        if self._link_lost:
            return
        self._link_lost = True
        units, self._units = list(self._units.values()), {}
        for unit in units:
            await self._safely("аварийный переход", self._link_failure(unit, cause))