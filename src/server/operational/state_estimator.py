from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar

from src.server.operational.domain import (
    LaneObservation,
    ObjectObservation,
    ObjectTopology,
    OperationalConfig,
)
from src.server.operational.validation import SafetyLimits

CONGESTION_SHARE = 0.7
VEHICLE_SPACE_M = 7.5

def _share(value: float, scale: float) -> float:
    if scale <= 0:
        return 0.0
    return min(max(value / scale, 0.0), 1.0)

# Раскладка вектора признаков для DQL
@dataclass(frozen=True)
class StateLayout:
    max_approaches: int = 4
    max_lanes_per_approach: int = 3
    max_phases: int = 4
    # Масштаб времени ожидания (обычно max_wait_s объекта), с.
    wait_scale_s: float = 120.0

    FEATURES_PER_LANE: ClassVar[int] = 4

    @property
    def lane_slots(self) -> int:
        return self.max_approaches * self.max_lanes_per_approach

    @property
    def state_dim(self) -> int:
        # признаки полос + one-hot фазы + доля прошедшего времени фазы
        return self.lane_slots * self.FEATURES_PER_LANE + self.max_phases + 1

    @classmethod
    def from_config(
        cls, config: OperationalConfig, *, wait_scale_s: float = 120.0
    ) -> StateLayout:
        return cls(
            max_approaches=config.max_approaches,
            max_lanes_per_approach=config.max_lanes_per_approach,
            max_phases=config.max_phases,
            wait_scale_s=wait_scale_s,
        )

    def ensure_fits(self, topology: ObjectTopology) -> None:
        approaches = {lane.approach_no for lane in topology.lanes}
        if len(approaches) > self.max_approaches:
            raise ValueError(
                f"Подходов {len(approaches)} больше допустимых {self.max_approaches}"
            )
        for approach_no in approaches:
            count = sum(1 for l in topology.lanes if l.approach_no == approach_no)
            if count > self.max_lanes_per_approach:
                raise ValueError(
                    f"На подходе {approach_no} полос {count} больше допустимых "
                    f"{self.max_lanes_per_approach}"
                )
        program = topology.base_program
        if program is not None and len(program.phases) > self.max_phases:
            raise ValueError(
                f"Фаз {len(program.phases)} больше допустимых {self.max_phases}"
            )

# Состояние
@dataclass(frozen=True)
class LaneState:
    lane_id: int
    approach_no: int
    lane_no: int
    approach_slot: int
    lane_slot: int
    monitored_length_m: float
    speed_limit_kmh: float
    vehicle_count: int
    queued_vehicles: int
    queue_length_m: float
    mean_speed_kmh: float | None
    mean_wait_s: float
    density_veh_km: float
    weighted_queue: float
    is_congested: bool
    data_confidence: float

    def features(self, wait_scale_s: float) -> tuple[float, float, float, float]:
        speed = (
            1.0
            if self.mean_speed_kmh is None
            else _share(self.mean_speed_kmh, self.speed_limit_kmh)
        )
        return (
            _share(self.queue_length_m, self.monitored_length_m),
            speed,
            _share(self.mean_wait_s, wait_scale_s),
            _share(self.vehicle_count, self.monitored_length_m / VEHICLE_SPACE_M),
        )

@dataclass(frozen=True)
class StateVector:
    traffic_object_id: int
    observed_at: datetime
    lanes: tuple[LaneState, ...]
    current_phase_no: int | None = None
    phase_elapsed_s: float | None = None
    # Опорная длина текущей фазы (зелёный по умолчанию + жёлтый + красный), с.
    phase_length_s: float | None = None

    def lane(self, lane_id: int) -> LaneState | None:
        for item in self.lanes:
            if item.lane_id == lane_id:
                return item
        return None

    @property
    def total_queued(self) -> int:
        return sum(lane.queued_vehicles for lane in self.lanes)

    @property
    def max_queue_length_m(self) -> float:
        return max((lane.queue_length_m for lane in self.lanes), default=0.0)

    def as_features(self, layout: StateLayout) -> list[float]:
        features = [0.0] * layout.state_dim
        per_lane = layout.FEATURES_PER_LANE
        for lane in self.lanes:
            if (
                lane.approach_slot >= layout.max_approaches
                or lane.lane_slot >= layout.max_lanes_per_approach
            ):
                raise ValueError(
                    f"Полоса {lane.lane_id} выходит за пределы раскладки "
                    f"вектора состояния"
                )
            start = (
                lane.approach_slot * layout.max_lanes_per_approach + lane.lane_slot
            ) * per_lane
            features[start : start + per_lane] = lane.features(layout.wait_scale_s)

        phase_offset = layout.lane_slots * per_lane
        phase_no = self.current_phase_no
        if phase_no is not None and 1 <= phase_no <= layout.max_phases:
            features[phase_offset + phase_no - 1] = 1.0
        if self.phase_elapsed_s is not None and self.phase_length_s:
            features[-1] = _share(self.phase_elapsed_s, self.phase_length_s)
        return features

@dataclass(frozen=True)
class DataQuality:
    completeness: float
    confidence: float
    age_s: float
    is_reliable: bool
    reasons: tuple[str, ...] = ()
    # Наблюдаемые полосы, по которым нет корректных данных.
    missing_lane_ids: tuple[int, ...] = ()

@dataclass(frozen=True)
class Estimation:
    state: StateVector | None
    quality: DataQuality

    @property
    def reliable_state(self) -> StateVector | None:
        return self.state if self.quality.is_reliable else None

# Оценка
def _weighted_queue(
    queued: int, mix: Mapping[str, int], weights: Mapping[str, float]
) -> float:
    if queued <= 0:
        return 0.0
    total = sum(mix.values())
    if total <= 0:
        return float(queued)
    average = sum(n * weights.get(code, 1.0) for code, n in mix.items()) / total
    return queued * average

def _lane_problem(obs: LaneObservation) -> str | None:
    numbers = [obs.queue_length_m, obs.mean_wait_s, obs.data_confidence]
    if obs.mean_speed_kmh is not None:
        numbers.append(obs.mean_speed_kmh)
    if not all(math.isfinite(value) for value in numbers):
        return "нечисловые значения"
    if obs.vehicle_count < 0 or obs.queued_vehicles < 0:
        return "отрицательное число ТС"
    if obs.queued_vehicles > obs.vehicle_count:
        return "очередь больше числа ТС"
    if (
        obs.queue_length_m < 0
        or obs.mean_wait_s < 0
        or (obs.mean_speed_kmh is not None and obs.mean_speed_kmh < 0)
    ):
        return "отрицательные значения"
    if not 0.0 <= obs.data_confidence <= 1.0:
        return "достоверность вне диапазона [0; 1]"
    return None

def _slots(topology: ObjectTopology) -> dict[int, tuple[int, int]]:
    slots: dict[int, tuple[int, int]] = {}
    approach_nos = sorted({lane.approach_no for lane in topology.lanes})
    for approach_slot, approach_no in enumerate(approach_nos):
        lanes = sorted(
            (l for l in topology.lanes if l.approach_no == approach_no),
            key=lambda l: l.lane_no,
        )
        for lane_slot, lane in enumerate(lanes):
            slots[lane.lane_id] = (approach_slot, lane_slot)
    return slots

class StateEstimator:
    def __init__(self, config: OperationalConfig | None = None) -> None:
        self._config = config or OperationalConfig()

    def estimate(
        self,
        observation: ObjectObservation,
        topology: ObjectTopology,
        limits: SafetyLimits | None,
        now: datetime,
    ) -> Estimation:
        if observation.traffic_object_id != topology.traffic_object_id:
            raise ValueError(
                "Наблюдение относится к другому светофорному объекту: "
                f"{observation.traffic_object_id} вместо "
                f"{topology.traffic_object_id}"
            )
        config = self._config
        expected = {lane.lane_id: lane for lane in topology.observed_lanes}

        received = {
            item.lane_id: item
            for item in observation.lanes
            if item.lane_id in expected
        }
        valid: dict[int, LaneObservation] = {}
        invalid_ids: list[int] = []
        for lane_id, item in received.items():
            if _lane_problem(item) is None:
                valid[lane_id] = item
            else:
                invalid_ids.append(lane_id)
        absent_ids = [i for i in expected if i not in received]
        missing = tuple(sorted(absent_ids + invalid_ids))

        completeness = len(valid) / len(expected) if expected else 0.0
        confidence = (
            sum(item.data_confidence for item in valid.values())
            / len(valid)
            * completeness
            if valid
            else 0.0
        )
        age_s = max((now - observation.observed_at).total_seconds(), 0.0)

        reasons: list[str] = []
        if not expected:
            reasons.append("нет настроенных источников наблюдений")
        if limits is None:
            reasons.append("не заданы ограничения безопасности объекта")
        else:
            if age_s > limits.max_observation_age_s:
                reasons.append(
                    f"возраст данных {age_s:.1f} с превышает "
                    f"{limits.max_observation_age_s} с"
                )
            if confidence < limits.min_data_confidence:
                reasons.append(
                    f"достоверность данных {confidence:.2f} ниже порога "
                    f"{limits.min_data_confidence:.2f}"
                )
        if expected and completeness < config.min_completeness:
            reasons.append(
                f"полнота наблюдений {completeness:.0%} ниже требуемой "
                f"{config.min_completeness:.0%}"
            )
            if absent_ids:
                reasons.append(
                    "нет данных по полосам: "
                    + ", ".join(str(i) for i in sorted(absent_ids))
                )
            if invalid_ids:
                reasons.append(
                    "некорректные данные по полосам: "
                    + ", ".join(str(i) for i in sorted(invalid_ids))
                )

        quality = DataQuality(
            completeness=completeness,
            confidence=confidence,
            age_s=age_s,
            is_reliable=not reasons,
            reasons=tuple(reasons),
            missing_lane_ids=missing,
        )
        return Estimation(
            state=self._build_state(observation, topology, valid) if valid else None,
            quality=quality,
        )

    def _build_state(
        self,
        observation: ObjectObservation,
        topology: ObjectTopology,
        valid: Mapping[int, LaneObservation],
    ) -> StateVector:
        slots = _slots(topology)
        weights = self._config.pcu_weights
        lanes: list[LaneState] = []
        for lane in topology.lanes:
            item = valid.get(lane.lane_id)
            if item is None:
                continue
            approach_slot, lane_slot = slots[lane.lane_id]
            lanes.append(
                LaneState(
                    lane_id=lane.lane_id,
                    approach_no=lane.approach_no,
                    lane_no=lane.lane_no,
                    approach_slot=approach_slot,
                    lane_slot=lane_slot,
                    monitored_length_m=lane.monitored_length_m,
                    speed_limit_kmh=lane.speed_limit_kmh,
                    vehicle_count=item.vehicle_count,
                    queued_vehicles=item.queued_vehicles,
                    queue_length_m=item.queue_length_m,
                    mean_speed_kmh=item.mean_speed_kmh,
                    mean_wait_s=item.mean_wait_s,
                    density_veh_km=(
                        item.vehicle_count / (lane.monitored_length_m / 1000.0)
                        if lane.monitored_length_m > 0
                        else 0.0
                    ),
                    weighted_queue=_weighted_queue(
                        item.queued_vehicles, item.vehicle_mix, weights
                    ),
                    is_congested=(
                        lane.monitored_length_m > 0
                        and item.queue_length_m
                        >= CONGESTION_SHARE * lane.monitored_length_m
                    ),
                    data_confidence=item.data_confidence,
                )
            )

        phase_length: float | None = None
        program = topology.base_program
        if program is not None and observation.current_phase_no is not None:
            for phase in program.phases:
                if phase.phase_no == observation.current_phase_no:
                    phase_length = float(
                        phase.default_green_s + phase.yellow_s + phase.all_red_s
                    )
        return StateVector(
            traffic_object_id=observation.traffic_object_id,
            observed_at=observation.observed_at,
            lanes=tuple(lanes),
            current_phase_no=observation.current_phase_no,
            phase_elapsed_s=observation.phase_elapsed_s,
            phase_length_s=phase_length,
        )