import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from src.server.operational.domain import (
    ApproachDef,
    LaneDef,
    LaneObservation,
    ObjectObservation,
    ObjectTopology,
    OperationalConfig,
    PhaseDef,
    ProgramDef,
)
from src.server.operational.state_estimator import StateEstimator, StateLayout
from src.server.operational.validation import SafetyLimits

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)

LIMITS = SafetyLimits(
    max_wait_s=120,
    min_cycle_s=40,
    max_cycle_s=120,
    max_observation_age_s=10,
    min_data_confidence=0.7,
)


def _topology(*, sumo: bool = True) -> ObjectTopology:
    """Подход 1: полосы 101 и 102; подход 2: полоса 201. Зона наблюдения 100 м."""

    def lane(lane_id, approach_id, approach_no, lane_no, sumo_id):
        return LaneDef(
            lane_id, approach_id, approach_no, lane_no,
            sumo_id if sumo else None, 100.0, 60.0,
        )

    phases = (
        PhaseDef(11, 1, 1, "Север-Юг", 10, 30, 60, 3, 2, (1,)),
        PhaseDef(12, 2, 1, "Запад-Восток", 10, 24, 60, 3, 2, (2,)),
    )
    return ObjectTopology(
        traffic_object_id=5,
        name="Тестовый перекрёсток",
        is_controllable=True,
        programs=(ProgramDef(1, "Основная", True, phases),),
        approaches=(
            ApproachDef(
                1, 1, 0, 100.0, 60.0,
                (lane(101, 1, 1, 1, "e1_0"), lane(102, 1, 1, 2, "e1_1")),
            ),
            ApproachDef(2, 2, 90, 100.0, 60.0, (lane(201, 2, 2, 1, "e2_0"),)),
        ),
        limits=LIMITS,
        sumo_tls_id="J1",
        has_road_controller=True,
    )


def _lane(
    lane_id: int,
    *,
    count: int = 4,
    queued: int = 2,
    queue_m: float = 15.0,
    speed: float | None = 9.0,
    wait: float = 10.0,
    mix: dict | None = None,
    conf: float = 1.0,
) -> LaneObservation:
    return LaneObservation(
        lane_id=lane_id,
        vehicle_count=count,
        queued_vehicles=queued,
        queue_length_m=queue_m,
        mean_speed_kmh=speed,
        mean_wait_s=wait,
        vehicle_mix={"CAR": count} if mix is None else mix,
        data_confidence=conf,
    )


def _obs(
    lanes=None,
    *,
    observed_at: datetime = NOW,
    phase: int | None = 1,
    elapsed: float | None = 7.0,
    object_id: int = 5,
) -> ObjectObservation:
    if lanes is None:
        lanes = [_lane(101), _lane(102), _lane(201)]
    return ObjectObservation(
        traffic_object_id=object_id,
        observed_at=observed_at,
        lanes=tuple(lanes),
        current_phase_no=phase,
        phase_elapsed_s=elapsed,
    )


def _estimate(obs=None, topology=None, limits=LIMITS, config=None, now=NOW):
    return StateEstimator(config).estimate(
        obs or _obs(), topology or _topology(), limits, now
    )


def _features(estimation, layout: StateLayout | None = None) -> list[float]:
    return estimation.state.as_features(layout or StateLayout())


# Качество данных
def test_complete_fresh_observation_is_reliable() -> None:
    estimation = _estimate()
    quality = estimation.quality
    assert quality.is_reliable
    assert quality.completeness == 1.0
    assert quality.confidence == pytest.approx(1.0)
    assert quality.age_s == 0.0
    assert quality.reasons == ()
    assert quality.missing_lane_ids == ()
    assert estimation.reliable_state is estimation.state
    assert estimation.state is not None


def test_old_observation_is_unreliable_but_state_is_built() -> None:
    estimation = _estimate(_obs(observed_at=NOW - timedelta(seconds=12)))
    assert not estimation.quality.is_reliable
    assert estimation.quality.age_s == pytest.approx(12.0)
    assert any("возраст" in reason for reason in estimation.quality.reasons)
    assert estimation.state is not None
    assert estimation.reliable_state is None


def test_age_equal_to_limit_is_still_reliable() -> None:
    estimation = _estimate(_obs(observed_at=NOW - timedelta(seconds=10)))
    assert estimation.quality.is_reliable


def test_observation_from_the_future_has_zero_age() -> None:
    estimation = _estimate(_obs(observed_at=NOW + timedelta(seconds=5)))
    assert estimation.quality.age_s == 0.0
    assert estimation.quality.is_reliable


def test_low_confidence_is_unreliable() -> None:
    lanes = [_lane(101, conf=0.5), _lane(102, conf=0.5), _lane(201, conf=0.5)]
    quality = _estimate(_obs(lanes)).quality
    assert quality.confidence == pytest.approx(0.5)
    assert not quality.is_reliable
    assert any("достоверность" in reason for reason in quality.reasons)


def test_confidence_is_mean_of_lane_confidences() -> None:
    lanes = [_lane(101, conf=1.0), _lane(102, conf=0.8), _lane(201, conf=0.6)]
    quality = _estimate(_obs(lanes)).quality
    assert quality.confidence == pytest.approx(0.8)
    assert quality.is_reliable


def test_missing_lane_lowers_completeness_and_confidence() -> None:
    quality = _estimate(_obs([_lane(101), _lane(102)])).quality
    assert quality.completeness == pytest.approx(2 / 3)
    assert quality.confidence == pytest.approx(2 / 3)
    assert quality.missing_lane_ids == (201,)
    assert not quality.is_reliable
    reasons = " | ".join(quality.reasons)
    assert "полнота" in reasons
    assert "нет данных по полосам" in reasons


def test_lower_completeness_can_be_allowed_by_configuration() -> None:
    limits = dataclasses.replace(LIMITS, min_data_confidence=0.6)
    estimation = _estimate(
        _obs([_lane(101), _lane(102)]),
        limits=limits,
        config=OperationalConfig(min_completeness=0.5),
    )
    assert estimation.quality.is_reliable
    # Полоса, которой нет, не попадает в состояние, но слот остальных не меняется.
    assert {lane.lane_id for lane in estimation.state.lanes} == {101, 102}


def test_lanes_unknown_to_topology_are_ignored() -> None:
    lanes = [_lane(101), _lane(102), _lane(201), _lane(999)]
    estimation = _estimate(_obs(lanes))
    assert estimation.quality.completeness == 1.0
    assert estimation.state.lane(999) is None


@pytest.mark.parametrize(
    "bad",
    [
        {"count": -1},
        {"queued": 9},
        {"queue_m": -1.0},
        {"wait": -1.0},
        {"speed": -1.0},
        {"conf": 1.5},
        {"wait": float("nan")},
        {"conf": float("nan")},
        {"speed": float("inf")},
    ],
)
def test_invalid_lane_data_is_treated_as_missing(bad) -> None:
    lanes = [_lane(101, **bad), _lane(102), _lane(201)]
    estimation = _estimate(_obs(lanes))
    quality = estimation.quality
    assert quality.missing_lane_ids == (101,)
    assert not quality.is_reliable
    assert any("некорректные" in reason for reason in quality.reasons)
    assert estimation.state.lane(101) is None


def test_topology_without_observation_sources_is_unreliable() -> None:
    estimation = _estimate(topology=_topology(sumo=False))
    assert estimation.quality.completeness == 0.0
    assert not estimation.quality.is_reliable
    assert any("источников" in reason for reason in estimation.quality.reasons)
    assert estimation.state is None


def test_empty_observation_gives_no_state() -> None:
    estimation = _estimate(_obs([]))
    assert estimation.state is None
    assert estimation.reliable_state is None
    assert estimation.quality.completeness == 0.0
    assert estimation.quality.confidence == 0.0
    assert not estimation.quality.is_reliable
    assert estimation.quality.missing_lane_ids == (101, 102, 201)


def test_missing_safety_limits_make_data_unreliable() -> None:
    estimation = _estimate(limits=None)
    assert not estimation.quality.is_reliable
    assert any(
        "ограничения безопасности" in reason for reason in estimation.quality.reasons
    )
    assert estimation.state is not None


def test_observation_of_another_object_is_rejected() -> None:
    with pytest.raises(ValueError):
        _estimate(_obs(object_id=6))


# Состояние полос
def test_lane_state_derived_values() -> None:
    mix = {"CAR": 3, "TRUCK": 1}
    lanes = [_lane(101, mix=mix), _lane(102), _lane(201)]
    lane = _estimate(_obs(lanes)).state.lane(101)
    assert lane.vehicle_count == 4
    assert lane.queued_vehicles == 2
    assert lane.density_veh_km == pytest.approx(40.0)  # 4 ТС на 100 м
    assert lane.weighted_queue == pytest.approx(2.5)  # 2 * (3*1 + 1*2) / 4
    assert lane.monitored_length_m == 100.0
    assert lane.speed_limit_kmh == 60.0
    assert not lane.is_congested


def test_weights_come_from_configuration() -> None:
    config = OperationalConfig(pcu_weights={"CAR": 1.0, "TRUCK": 3.0})
    lanes = [_lane(101, mix={"CAR": 3, "TRUCK": 1}), _lane(102), _lane(201)]
    lane = _estimate(_obs(lanes), config=config).state.lane(101)
    assert lane.weighted_queue == pytest.approx(3.0)  # 2 * (3*1 + 1*3) / 4


def test_weighted_queue_without_known_mix_counts_each_vehicle_once() -> None:
    lanes = [_lane(101, queued=3, mix={}), _lane(102, queued=0), _lane(201)]
    state = _estimate(_obs(lanes)).state
    assert state.lane(101).weighted_queue == pytest.approx(3.0)
    assert state.lane(102).weighted_queue == 0.0


def test_long_queue_is_congestion() -> None:
    lanes = [_lane(101, queue_m=75.0), _lane(102, queue_m=60.0), _lane(201)]
    state = _estimate(_obs(lanes)).state
    assert state.lane(101).is_congested
    assert not state.lane(102).is_congested


def test_slots_follow_topology_and_survive_missing_lanes() -> None:
    state = _estimate(_obs([_lane(102), _lane(201)])).state
    assert (state.lane(102).approach_slot, state.lane(102).lane_slot) == (0, 1)
    assert (state.lane(201).approach_slot, state.lane(201).lane_slot) == (1, 0)


def test_state_aggregates() -> None:
    state = _estimate(
        _obs([_lane(101, queue_m=15.0), _lane(102, queue_m=30.0), _lane(201)])
    ).state
    assert state.total_queued == 6
    assert state.max_queue_length_m == pytest.approx(30.0)


# Фаза
def test_phase_length_comes_from_base_program() -> None:
    assert _estimate(_obs(phase=1)).state.phase_length_s == pytest.approx(35.0)
    assert _estimate(_obs(phase=2)).state.phase_length_s == pytest.approx(29.0)
    assert _estimate(_obs(phase=5)).state.phase_length_s is None
    assert _estimate(_obs(phase=None, elapsed=None)).state.phase_length_s is None


# Вектор признаков
def test_layout_dimension() -> None:
    assert StateLayout().state_dim == 53
    assert StateLayout(max_approaches=2, max_lanes_per_approach=2, max_phases=3).state_dim == 20


def test_layout_from_config() -> None:
    config = OperationalConfig(max_approaches=3, max_lanes_per_approach=2, max_phases=2)
    layout = StateLayout.from_config(config, wait_scale_s=90.0)
    assert (layout.max_approaches, layout.max_lanes_per_approach) == (3, 2)
    assert layout.max_phases == 2
    assert layout.wait_scale_s == 90.0
    assert layout.state_dim == 3 * 2 * 4 + 2 + 1


def test_features_have_fixed_length_and_lane_positions() -> None:
    features = _features(_estimate())
    assert len(features) == 53
    # полоса 101: очередь 15/100, скорость 9/60, ожидание 10/120, ТС 4/(100/7.5)
    assert features[0:4] == pytest.approx([0.15, 0.15, 10 / 120, 0.3])
    assert features[4:8] == pytest.approx([0.15, 0.15, 10 / 120, 0.3])  # полоса 102
    assert features[12:16] == pytest.approx([0.15, 0.15, 10 / 120, 0.3])  # полоса 201
    # отсутствующие полосы заполнены нулями
    assert features[8:12] == [0.0] * 4
    assert features[16:48] == [0.0] * 32


def test_phase_is_one_hot_and_elapsed_is_a_fraction_of_phase_length() -> None:
    features = _features(_estimate(_obs(phase=1, elapsed=7.0)))
    assert features[48:52] == [1.0, 0.0, 0.0, 0.0]
    assert features[52] == pytest.approx(0.2)  # 7 / 35

    features = _features(_estimate(_obs(phase=2, elapsed=29.0)))
    assert features[48:52] == [0.0, 1.0, 0.0, 0.0]
    assert features[52] == pytest.approx(1.0)


def test_unknown_phase_leaves_phase_features_empty() -> None:
    features = _features(_estimate(_obs(phase=None, elapsed=None)))
    assert features[48:] == [0.0] * 5


def test_empty_lane_is_free_flowing_not_padding() -> None:
    lanes = [
        _lane(101, count=0, queued=0, queue_m=0.0, speed=None, wait=0.0),
        _lane(102),
        _lane(201),
    ]
    assert _features(_estimate(_obs(lanes)))[0:4] == [0.0, 1.0, 0.0, 0.0]


def test_features_are_clipped_to_unit_interval() -> None:
    lanes = [
        _lane(101, count=40, queued=10, queue_m=150.0, speed=90.0, wait=500.0),
        _lane(102),
        _lane(201),
    ]
    assert _features(_estimate(_obs(lanes)))[0:4] == [1.0, 1.0, 1.0, 1.0]


def test_features_reject_layout_that_does_not_fit() -> None:
    estimation = _estimate()
    with pytest.raises(ValueError):
        estimation.state.as_features(StateLayout(max_approaches=1))
    with pytest.raises(ValueError):
        estimation.state.as_features(StateLayout(max_lanes_per_approach=1))


def test_layout_fit_check_against_topology() -> None:
    topology = _topology()
    StateLayout().ensure_fits(topology)
    with pytest.raises(ValueError):
        StateLayout(max_approaches=1).ensure_fits(topology)
    with pytest.raises(ValueError):
        StateLayout(max_lanes_per_approach=1).ensure_fits(topology)
    with pytest.raises(ValueError):
        StateLayout(max_phases=1).ensure_fits(topology)