from __future__ import annotations

import dataclasses
import logging
import math
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from src.server.operational.domain import (
    ControllerPhaseState,
    NeighborLink,
    NeighborState,
    ObjectTopology,
    OperationalConfig,
    PhaseDef,
)
from src.server.operational.state_estimator import (
    DataQuality,
    StateLayout,
    StateVector,
)
from src.server.operational.validation import (
    BasePhase,
    CommandPhase,
    ValidationContext,
    run_chain,
)
from src.shared.schemas import ControlMethodCode

logger = logging.getLogger(__name__)

# Допуск при сравнении положения циклов, с.
COORDINATION_TOLERANCE_S = 2.0
# Запас, который не позволяет делить на ноль при нулевом спросе.
_EPSILON = 1e-9

# Общие структуры
@dataclass(frozen=True)
class Plan:
    method: ControlMethodCode
    phases: tuple[CommandPhase, ...]
    offset_s: int | None = None

@dataclass(frozen=True)
class StrategyContext:
    topology: ObjectTopology
    state: StateVector | None
    quality: DataQuality | None
    now: datetime
    neighbors: Mapping[int, NeighborState] = field(default_factory=dict)
    own_phase: ControllerPhaseState | None = None
    allow_warnings: bool = False

class DecisionStrategy(ABC):
    method: ControlMethodCode
    last_note: str | None = None

    @abstractmethod
    def propose(self, ctx: StrategyContext) -> Plan | None: ...

class CoordinationProvider(Protocol):
    def coordination_offset(self, ctx: StrategyContext, plan: Plan) -> int | None: ...

def ordered_phases(topology: ObjectTopology) -> tuple[PhaseDef, ...]:
    program = topology.base_program
    if program is None:
        return ()
    return tuple(sorted(program.phases, key=lambda p: p.phase_no))

def reliable_state(ctx: StrategyContext) -> StateVector | None:
    if ctx.state is None or ctx.quality is None or not ctx.quality.is_reliable:
        return None
    return ctx.state

def plan_from_greens(
    method: ControlMethodCode,
    phases: Sequence[PhaseDef],
    greens: Sequence[int],
    offset_s: int | None = None,
) -> Plan:
    return Plan(
        method=method,
        phases=tuple(
            CommandPhase(sequence_no=index + 1, phase_id=phase.phase_id, green_s=green)
            for index, (phase, green) in enumerate(zip(phases, greens, strict=True))
        ),
        offset_s=offset_s,
    )

def validation_context_for(
    ctx: StrategyContext, phases: Sequence[CommandPhase] = ()
) -> ValidationContext:
    topology = ctx.topology
    base: dict[int, BasePhase] = {}
    members: dict[int, frozenset[int]] = {}
    for program in topology.programs:
        for phase in program.phases:
            base[phase.phase_id] = BasePhase(
                phase_id=phase.phase_id,
                signal_program_id=phase.signal_program_id,
                min_green_s=phase.min_green_s,
                max_green_s=phase.max_green_s,
                yellow_s=phase.yellow_s,
                all_red_s=phase.all_red_s,
            )
        members[program.signal_program_id] = frozenset(
            phase.phase_id for phase in program.phases
        )
    quality = ctx.quality
    return ValidationContext(
        phases=tuple(phases),
        base_phases=base,
        program_phases=members,
        limits=topology.limits,
        is_controllable=topology.is_controllable,
        has_road_controller=topology.has_road_controller,
        is_manual_command=False,
        control_state=None,
        observation_age_s=quality.age_s if quality is not None else None,
        data_confidence=quality.confidence if quality is not None else None,
    )

# Классическая стратегия
class ClassicStrategy(DecisionStrategy):
    method = ControlMethodCode.CLASSIC

    def propose(self, ctx: StrategyContext) -> Plan | None:
        self.last_note = None
        phases = ordered_phases(ctx.topology)
        if not phases:
            self.last_note = "у объекта нет программы регулирования"
            return None
        return plan_from_greens(
            self.method, phases, [phase.default_green_s for phase in phases]
        )

# ASCT
def phase_demands(
    ctx: StrategyContext, phases: Sequence[PhaseDef], state: StateVector
) -> list[float]:
    lanes_by_id = {lane.lane_id: lane for lane in ctx.topology.lanes}
    limits = ctx.topology.limits
    wait_scale = float(limits.max_wait_s) if limits is not None else 120.0
    group_sets = [set(phase.signal_group_ids) for phase in phases]
    demands = [0.0] * len(phases)
    for lane_state in state.lanes:
        lane = lanes_by_id.get(lane_state.lane_id)
        if lane is None or not lane.signal_group_ids:
            continue
        groups = set(lane.signal_group_ids)
        serving = [i for i, phase_groups in enumerate(group_sets) if groups & phase_groups]
        if not serving:
            continue
        pressure = lane_state.weighted_queue * (
            1.0 + min(lane_state.mean_wait_s / wait_scale, 1.0)
        )
        for index in serving:
            demands[index] += pressure / len(serving)
    return demands


def _water_fill(
    lowers: Sequence[int],
    uppers: Sequence[int],
    total: float,
    weights: Sequence[float],
) -> list[float]:
    count = len(lowers)
    values = [float(x) for x in lowers]
    remaining = total - sum(values)
    active = [i for i in range(count) if values[i] < uppers[i]]
    for _ in range(count + 2):
        if remaining <= _EPSILON or not active:
            break
        weight_sum = sum(weights[i] for i in active)
        for i in active:
            fraction = weights[i] / weight_sum if weight_sum > 0 else 1.0 / len(active)
            values[i] += min(remaining * fraction, uppers[i] - values[i])
        remaining = total - sum(values)
        active = [i for i in active if values[i] < uppers[i] - _EPSILON]
    return values

def _round_preserving_total(values: Sequence[float], uppers: Sequence[int]) -> list[int]:
    floors = [int(math.floor(v + _EPSILON)) for v in values]
    leftover = int(round(sum(values))) - sum(floors)
    order = sorted(range(len(values)), key=lambda i: values[i] - floors[i], reverse=True)
    for i in order:
        if leftover <= 0:
            break
        if floors[i] + 1 <= uppers[i]:
            floors[i] += 1
            leftover -= 1
    return floors


class AsctStrategy(DecisionStrategy):
    method = ControlMethodCode.ASCT

    def __init__(
        self,
        config: OperationalConfig | None = None,
        *,
        coordinated_phase_no: Mapping[int, int] | None = None,
        max_cycle_mismatch_s: float = 2.0,
    ) -> None:
        self._config = config or OperationalConfig()
        # traffic_object_id -> номер координируемой фазы (переопределение).
        self._coordinated = dict(coordinated_phase_no or {})
        self._max_cycle_mismatch_s = max_cycle_mismatch_s

    def propose(self, ctx: StrategyContext) -> Plan | None:
        self.last_note = None
        phases = ordered_phases(ctx.topology)
        if not phases:
            self.last_note = "у объекта нет программы регулирования"
            return None
        state = reliable_state(ctx)
        if state is None:
            self.last_note = "данные наблюдения отсутствуют или ненадёжны"
            return None

        greens = self._split(ctx, phases, state)
        if greens is None:
            return None
        plan = plan_from_greens(self.method, phases, greens)
        return dataclasses.replace(plan, offset_s=self.coordination_offset(ctx, plan))

    def _split(
        self,
        ctx: StrategyContext,
        phases: Sequence[PhaseDef],
        state: StateVector,
    ) -> list[int] | None:
        limits = ctx.topology.limits
        lost = sum(p.yellow_s + p.all_red_s for p in phases)
        cycle = sum(p.default_green_s for p in phases) + lost
        if limits is not None:
            cycle = min(max(cycle, limits.min_cycle_s), limits.max_cycle_s)
        cycle = max(cycle, sum(p.min_green_s for p in phases) + lost)
        if limits is not None and cycle > limits.max_cycle_s:
            self.last_note = "минимальные зелёные не умещаются в максимальный цикл"
            return None
        total_green = cycle - lost

        lowers: list[int] = []
        uppers: list[int] = []
        for phase in phases:
            lower = phase.min_green_s
            if limits is not None:
                # красный этой фазы = цикл - зелёный - жёлтый <= max_wait_s
                lower = max(lower, cycle - phase.yellow_s - limits.max_wait_s)
            if lower > phase.max_green_s:
                self.last_note = (
                    f"фаза {phase.phase_no}: предельное ожидание недостижимо "
                    "при допустимом зелёном"
                )
                return None
            lowers.append(lower)
            uppers.append(phase.max_green_s)
        if sum(lowers) > total_green:
            self.last_note = "нижние границы зелёных не умещаются в цикл"
            return None

        demands = phase_demands(ctx, phases, state)
        if sum(demands) > _EPSILON:
            weights = [demand + _EPSILON for demand in demands]
        else:
            # без спроса зелёные делятся так же, как в базовой программе
            weights = [
                max(phase.default_green_s - lower, 0) + _EPSILON
                for phase, lower in zip(phases, lowers, strict=True)
            ]
        values = _water_fill(lowers, uppers, float(total_green), weights)
        return _round_preserving_total(values, uppers)

    # Координация
    def coordination_offset(self, ctx: StrategyContext, plan: Plan) -> int | None:
        own = ctx.own_phase
        phases = ordered_phases(ctx.topology)
        if own is None or own.cycle_position_s is None or not phases:
            return None
        greens = {item.phase_id: item.green_s for item in plan.phases}
        if set(greens) != {phase.phase_id for phase in phases}:
            return None
        durations = [
            greens[p.phase_id] + p.yellow_s + p.all_red_s for p in phases
        ]
        cycle = float(sum(durations))
        if cycle <= 0:
            return None

        picked = self._pick_upstream(ctx)
        if picked is None:
            return None
        link, neighbor = picked
        if abs(float(neighbor.cycle_s) - cycle) > self._max_cycle_mismatch_s:
            return None  # циклы различаются: согласовать сдвиг нельзя

        coordinated_index = self._coordinated_index(ctx, phases)
        phase_start = float(sum(durations[:coordinated_index]))
        travel = link.length_m / (link.free_flow_speed_kmh / 3.6)

        aged = max((ctx.now - neighbor.observed_at).total_seconds(), 0.0)
        upstream_position = (neighbor.cycle_position_s + aged) % float(neighbor.cycle_s)
        own_position = own.cycle_position_s % cycle
        # через сколько секунд после начала цикла соседа начался наш цикл
        lag_now = (upstream_position - own_position) % cycle
        lag_wanted = (travel - phase_start) % cycle
        delay = (lag_wanted - lag_now) % cycle
        if delay <= COORDINATION_TOLERANCE_S or delay >= cycle - COORDINATION_TOLERANCE_S:
            return 0
        return int(round(delay))

    def _pick_upstream(
        self, ctx: StrategyContext
    ) -> tuple[NeighborLink, NeighborState] | None:
        own_id = ctx.topology.traffic_object_id
        candidates: list[tuple[NeighborLink, NeighborState]] = []
        for link in ctx.topology.links:
            if link.to_object_id != own_id:
                continue
            if link.length_m <= 0 or link.free_flow_speed_kmh <= 0:
                continue
            neighbor = ctx.neighbors.get(link.from_object_id)
            if (
                neighbor is None
                or neighbor.cycle_s is None
                or neighbor.cycle_s <= 0
                or neighbor.cycle_position_s is None
            ):
                continue
            candidates.append((link, neighbor))
        if not candidates:
            return None

        def key(item: tuple[NeighborLink, NeighborState]) -> tuple[float, float]:
            link, neighbor = item
            travel = link.length_m / (link.free_flow_speed_kmh / 3.6)
            return (neighbor.load if neighbor.load is not None else -1.0, -travel)

        return max(candidates, key=key)

    def _coordinated_index(
        self, ctx: StrategyContext, phases: Sequence[PhaseDef]
    ) -> int:
        override = self._coordinated.get(ctx.topology.traffic_object_id)
        if override is not None:
            for index, phase in enumerate(phases):
                if phase.phase_no == override:
                    return index
        state = ctx.state
        if state is None:
            return 0
        demands = phase_demands(ctx, phases, state)
        return max(range(len(phases)), key=lambda i: (demands[i], -i))


# DQL
class QValueModel(Protocol):
    state_dim: int
    action_dim: int

    def q_values(self, features: Sequence[float]) -> Sequence[float]: ...

LEVELS = 3

def action_count(phase_count: int) -> int:
    return LEVELS**phase_count

def decode_action(action: int, phase_count: int) -> tuple[int, ...]:
    levels: list[int] = []
    for _ in range(phase_count):
        levels.append(action % LEVELS - 1)
        action //= LEVELS
    return tuple(levels)

def candidate_greens(
    phases: Sequence[PhaseDef], action: int, delta_s: int
) -> list[int]:
    levels = decode_action(action, len(phases))
    return [
        min(max(phase.default_green_s + level * delta_s, phase.min_green_s), phase.max_green_s)
        for phase, level in zip(phases, levels, strict=True)
    ]

class DqlStrategy(DecisionStrategy):
    method = ControlMethodCode.DQL

    def __init__(
        self,
        model: QValueModel,
        layout: StateLayout,
        config: OperationalConfig | None = None,
    ) -> None:
        if model.state_dim != layout.state_dim:
            raise ValueError(
                f"Размерность состояния модели {model.state_dim} не совпадает "
                f"с раскладкой {layout.state_dim}"
            )
        self._model = model
        self._layout = layout
        self._delta_s = (config or OperationalConfig()).delta_s
        self.last_action: int | None = None
        self.last_masked: int = 0

    def propose(self, ctx: StrategyContext) -> Plan | None:
        self.last_note = None
        self.last_action = None
        self.last_masked = 0

        state = reliable_state(ctx)
        if state is None:
            self.last_note = "данные наблюдения отсутствуют или ненадёжны"
            return None
        phases = ordered_phases(ctx.topology)
        if not phases:
            self.last_note = "у объекта нет программы регулирования"
            return None
        actions = action_count(len(phases))
        if self._model.action_dim != actions:
            self.last_note = (
                f"число действий модели {self._model.action_dim} не соответствует "
                f"{actions} для {len(phases)} фаз"
            )
            return None

        try:
            self._layout.ensure_fits(ctx.topology)
            features = state.as_features(self._layout)
            q_values = [float(v) for v in self._model.q_values(features)]
        except Exception as exc:  # noqa: BLE001
            logger.exception("DQL: не удалось получить оценки действий")
            self.last_note = f"ошибка модели: {exc}"
            return None
        if len(q_values) != actions:
            self.last_note = "модель вернула неверное число оценок"
            return None

        base = validation_context_for(ctx)
        best_action: int | None = None
        best_q = -math.inf
        for action in range(actions):
            if not math.isfinite(q_values[action]):
                self.last_masked += 1
                continue
            greens = candidate_greens(phases, action, self._delta_s)
            plan = plan_from_greens(self.method, phases, greens)
            findings = run_chain(dataclasses.replace(base, phases=plan.phases))
            blocked = any(f.blocking for f in findings)
            if blocked or (findings and not ctx.allow_warnings):
                self.last_masked += 1
                continue
            if q_values[action] > best_q:
                best_q = q_values[action]
                best_action = action

        if best_action is None:
            self.last_note = "все действия недопустимы"
            return None
        self.last_action = best_action
        return plan_from_greens(
            self.method, phases, candidate_greens(phases, best_action, self._delta_s)
        )