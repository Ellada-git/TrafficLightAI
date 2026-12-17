import copy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from src.server.operational.adapters import (
    COMMAND_PROGRAM_ID,
    SUMO_CONFIDENCE,
    AdapterError,
    ProgramLayoutError,
    SumoObservationSource,
    SumoTrafficController,
)
from src.server.operational.domain import (
    ApproachDef,
    ControllerCommand,
    ControllerPhaseState,
    Interval,
    LaneDef,
    ObjectTopology,
    PhaseDef,
    ProgramDef,
)
from src.server.operational.validation import CommandPhase, SafetyLimits

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)

LIMITS = SafetyLimits(
    max_wait_s=120,
    min_cycle_s=40,
    max_cycle_s=120,
    max_observation_age_s=10,
    min_data_confidence=0.7,
)

# Программа SUMO: зелёный, жёлтый, всеобщий красный для каждой из двух фаз.
DEFAULT_PHASES = [
    (30, "GGrr"),
    (3, "yyrr"),
    (2, "rrrr"),
    (24, "rrGG"),
    (3, "rryy"),
    (2, "rrrr"),
]

def _topology(
    *,
    sumo_tls_id: str | None = "J1",
    yellow: int = 3,
    all_red: int = 2,
    programs: bool = True,
) -> ObjectTopology:
    phases = (
        PhaseDef(11, 1, 1, "Север-Юг", 10, 30, 60, yellow, all_red, (1,)),
        PhaseDef(12, 2, 1, "Запад-Восток", 10, 24, 60, yellow, all_red, (2,)),
    )
    lanes_1 = (
        LaneDef(101, 1, 1, 1, "e1_0", 100.0, 60.0),
        LaneDef(102, 1, 1, 2, "e1_1", 100.0, 60.0),
    )
    lanes_2 = (LaneDef(201, 2, 2, 1, None, 100.0, 60.0),)  # наблюдение не настроено
    return ObjectTopology(
        traffic_object_id=5,
        name="Тестовый перекрёсток",
        is_controllable=True,
        programs=(ProgramDef(1, "Основная", True, phases),) if programs else (),
        approaches=(
            ApproachDef(1, 1, 0, 100.0, 60.0, lanes_1),
            ApproachDef(2, 2, 90, 100.0, 60.0, lanes_2),
        ),
        limits=LIMITS,
        sumo_tls_id=sumo_tls_id,
        command_ttl_s=60,
        has_road_controller=True,
    )

# Фиктивный TraCI
class FakeSimulation:
    def __init__(self) -> None:
        self.time = 100.0
        self.broken = False

    def getTime(self) -> float:  # noqa: N802
        if self.broken:
            raise RuntimeError("нет связи с SUMO")
        return self.time

class FakeLane:
    def __init__(self) -> None:
        self.lanes: dict[str, dict] = {
            "e1_0": {"length": 200.0, "vehicles": []},
            "e1_1": {"length": 200.0, "vehicles": []},
        }

    def getLength(self, lane_id: str) -> float:  # noqa: N802
        return self.lanes[lane_id]["length"]

    def getLastStepVehicleIDs(self, lane_id: str) -> tuple[str, ...]:  # noqa: N802
        return tuple(self.lanes[lane_id]["vehicles"])

class FakeVehicle:
    def __init__(self) -> None:
        self.vehicles: dict[str, dict] = {}

    def getLanePosition(self, vehicle_id: str) -> float:  # noqa: N802
        return self.vehicles[vehicle_id]["position"]

    def getSpeed(self, vehicle_id: str) -> float:  # noqa: N802
        return self.vehicles[vehicle_id]["speed"]

    def getLength(self, vehicle_id: str) -> float:  # noqa: N802
        return self.vehicles[vehicle_id]["length"]

    def getVehicleClass(self, vehicle_id: str) -> str:  # noqa: N802
        return self.vehicles[vehicle_id]["vclass"]

class FakeTrafficLight:
    def __init__(self, phases_spec=None) -> None:
        spec = phases_spec if phases_spec is not None else DEFAULT_PHASES
        self.programs = {
            "base": SimpleNamespace(
                programID="base",
                type=0,
                currentPhaseIndex=0,
                phases=[SimpleNamespace(duration=d, state=s) for d, s in spec],
            )
        }
        self.active = "base"
        self.phase_index = 0
        self.next_switch = 130.0
        self.calls: list[tuple] = []

    def getAllProgramLogics(self, tls_id: str):  # noqa: N802
        return [copy.deepcopy(logic) for logic in self.programs.values()]

    def getProgram(self, tls_id: str) -> str:  # noqa: N802
        return self.active

    def getPhase(self, tls_id: str) -> int:  # noqa: N802
        return self.phase_index

    def getNextSwitch(self, tls_id: str) -> float:  # noqa: N802
        return self.next_switch

    def setProgramLogic(self, tls_id: str, logic) -> None:  # noqa: N802
        self.calls.append(("setProgramLogic", tls_id))
        self.programs[logic.programID] = copy.deepcopy(logic)

    def setProgram(self, tls_id: str, program_id: str) -> None:  # noqa: N802
        self.calls.append(("setProgram", tls_id, program_id))
        self.active = program_id

    def setPhase(self, tls_id: str, index: int) -> None:  # noqa: N802
        self.calls.append(("setPhase", tls_id, index))
        self.phase_index = index

    def setPhaseDuration(self, tls_id: str, seconds: float) -> None:  # noqa: N802
        self.calls.append(("setPhaseDuration", tls_id, seconds))

def _world(phases_spec=None) -> SimpleNamespace:
    return SimpleNamespace(
        simulation=FakeSimulation(),
        lane=FakeLane(),
        vehicle=FakeVehicle(),
        trafficlight=FakeTrafficLight(phases_spec),
    )

def _place(world, lane_id, vehicle_id, position, speed, length=5.0, vclass="passenger"):
    world.vehicle.vehicles[vehicle_id] = {
        "position": position,
        "speed": speed,
        "length": length,
        "vclass": vclass,
    }
    world.lane.lanes[lane_id]["vehicles"].append(vehicle_id)

def _calls(world, name: str) -> list[tuple]:
    return [call for call in world.trafficlight.calls if call[0] == name]

# Источник наблюдений
def _source(world, **kwargs) -> SumoObservationSource:
    return SumoObservationSource(world, _topology(), clock=lambda: NOW, **kwargs)

def _queue_world() -> SimpleNamespace:
    world = _world()
    _place(world, "e1_0", "v1", 198.0, 0.0)  # у стоп-линии, стоит
    _place(world, "e1_0", "v2", 190.0, 0.0)  # зазор 3 м, стоит
    _place(world, "e1_0", "v3", 170.0, 0.0)  # зазор 15 м: вне цепочки очереди
    _place(world, "e1_0", "v4", 120.0, 10.0, length=12.0, vclass="truck")
    _place(world, "e1_0", "v5", 50.0, 8.0)  # вне зоны наблюдения
    return world

def test_observation_counts_queue_speed_and_mix() -> None:
    observation = _source(_queue_world()).observe()
    lane = observation.lanes[0]

    assert observation.traffic_object_id == 5
    assert observation.observed_at == NOW
    assert lane.lane_id == 101
    assert lane.vehicle_count == 4  # v5 за пределами зоны
    assert lane.queued_vehicles == 2
    assert lane.queue_length_m == pytest.approx(15.0)
    assert lane.mean_speed_kmh == pytest.approx(9.0)
    assert lane.vehicle_mix == {"CAR": 3, "TRUCK": 1}
    assert lane.mean_wait_s == 0.0
    assert lane.data_confidence == SUMO_CONFIDENCE

def test_only_lanes_with_observation_are_reported() -> None:
    observation = _source(_queue_world()).observe()
    assert [lane.lane_id for lane in observation.lanes] == [101, 102]

def test_empty_lane_has_zero_counts() -> None:
    lane = _source(_queue_world()).observe().lanes[1]
    assert lane.vehicle_count == 0
    assert lane.queued_vehicles == 0
    assert lane.queue_length_m == 0.0
    assert lane.mean_speed_kmh is None
    assert lane.mean_wait_s == 0.0
    assert lane.vehicle_mix == {}

def test_wait_time_grows_while_vehicles_stand() -> None:
    world = _queue_world()
    source = _source(world)
    source.observe()
    world.simulation.time = 110.0
    assert source.observe().lanes[0].mean_wait_s == pytest.approx(10.0)

def test_wait_time_restarts_after_vehicle_moves() -> None:
    world = _queue_world()
    source = _source(world)
    source.observe()  # t=100: v1, v2, v3 стоят

    world.simulation.time = 110.0
    world.vehicle.vehicles["v1"]["speed"] = 5.0  # v1 тронулся
    moved = source.observe().lanes[0]
    assert moved.queued_vehicles == 0  # цепочка от стоп-линии прервана
    assert moved.queue_length_m == 0.0
    assert moved.mean_wait_s == pytest.approx(10.0)  # v2 и v3

    world.simulation.time = 120.0
    world.vehicle.vehicles["v1"]["speed"] = 0.0  # v1 снова встал
    again = source.observe().lanes[0]
    assert again.mean_wait_s == pytest.approx((0.0 + 20.0 + 20.0) / 3)

def test_unknown_vehicle_class_counts_as_car() -> None:
    world = _world()
    _place(world, "e1_0", "t1", 190.0, 5.0, vclass="tram")
    assert _source(world).observe().lanes[0].vehicle_mix == {"CAR": 1}

def test_phase_reader_fills_current_phase() -> None:
    state = ControllerPhaseState(2, Interval.GREEN, 4.0, 20.0, 40.0, 64.0, "base")
    observation = _source(_queue_world(), phase_reader=lambda: state).observe()
    assert observation.current_phase_no == 2
    assert observation.phase_elapsed_s == 4.0

def test_phase_is_unknown_without_phase_reader() -> None:
    observation = _source(_queue_world()).observe()
    assert observation.current_phase_no is None
    assert observation.phase_elapsed_s is None

def test_source_availability_follows_connection() -> None:
    world = _queue_world()
    source = _source(world)
    assert source.is_available()
    world.simulation.broken = True
    assert not source.is_available()

def test_traci_error_is_wrapped_in_adapter_error() -> None:
    world = _queue_world()
    del world.lane.lanes["e1_1"]
    with pytest.raises(AdapterError):
        _source(world).observe()

# Контроллер: сопоставление программы SUMO
def _controller(phases_spec=None, topology=None, world=None):
    world = world or _world(phases_spec)
    controller = SumoTrafficController(
        world, topology or _topology(), clock=lambda: NOW
    )
    return controller, world

def test_matching_program_is_accepted() -> None:
    controller, _ = _controller()
    assert not controller.active
    assert controller.is_connected()

def test_program_without_all_red_is_accepted() -> None:
    spec = [(30, "GGrr"), (3, "yyrr"), (24, "rrGG"), (3, "rryy")]
    controller, _ = _controller(spec, _topology(all_red=0))
    assert not controller.active

@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        (DEFAULT_PHASES[:4], "тактов"),
        (
            [(30, "GGrr"), (4, "yyrr")] + DEFAULT_PHASES[2:],
            "жёлтый",
        ),
        (
            DEFAULT_PHASES[:2] + [(3, "rrrr")] + DEFAULT_PHASES[3:],
            "всеобщий красный",
        ),
        ([(30, "rrrr")] + DEFAULT_PHASES[1:], "зелёном такте"),
        (DEFAULT_PHASES[:1] + [(3, "GGrr")] + DEFAULT_PHASES[2:], "жёлтом такте"),
        (
            DEFAULT_PHASES[:2] + [(2, "GGrr")] + DEFAULT_PHASES[3:],
            "всеобщем красном",
        ),
    ],
)
def test_mismatching_program_is_rejected(spec, expected) -> None:
    with pytest.raises(ProgramLayoutError, match=expected):
        _controller(spec)

def test_controller_requires_tls_id_and_program() -> None:
    with pytest.raises(AdapterError):
        _controller(topology=_topology(sumo_tls_id=None))
    with pytest.raises(AdapterError):
        _controller(topology=_topology(programs=False))

# Контроллер: чтение фазы
def test_read_phase_in_yellow_interval() -> None:
    controller, world = _controller()
    world.trafficlight.phase_index = 1  # жёлтый первой фазы (3 с)
    world.trafficlight.next_switch = 102.0  # осталось 2 с при времени 100 с

    state = controller.read_phase()
    assert state.phase_no == 1
    assert state.interval is Interval.YELLOW
    assert state.remaining_s == pytest.approx(2.0)
    assert state.elapsed_s == pytest.approx(1.0)
    assert state.cycle_position_s == pytest.approx(31.0)
    assert state.cycle_s == pytest.approx(64.0)
    assert state.program_id == "base"

def test_read_phase_reports_unknown_for_foreign_index() -> None:
    controller, world = _controller()
    world.trafficlight.phase_index = 99
    state = controller.read_phase()
    assert state.phase_no is None
    assert state.interval is Interval.UNKNOWN

# Контроллер: применение команды
def _command(g1=35, g2=20, *, ttl=60, offset=None, order=(11, 12)) -> ControllerCommand:
    greens = {11: g1, 12: g2}
    return ControllerCommand(
        phases=tuple(
            CommandPhase(index + 1, phase_id, greens[phase_id])
            for index, phase_id in enumerate(order)
        ),
        ttl_s=ttl,
        offset_s=offset,
    )

def test_apply_changes_only_green_durations() -> None:
    controller, world = _controller()
    result = controller.apply(_command())

    assert result.ok
    assert result.applied_at == NOW
    assert result.valid_until == NOW + timedelta(seconds=60)
    assert controller.active
    assert world.trafficlight.active == COMMAND_PROGRAM_ID

    command = world.trafficlight.programs[COMMAND_PROGRAM_ID]
    assert [p.duration for p in command.phases] == [35.0, 3.0, 2.0, 20.0, 3.0, 2.0]
    # Базовая программа осталась прежней.
    base = world.trafficlight.programs["base"]
    assert [p.duration for p in base.phases] == [30, 3, 2, 24, 3, 2]

def test_apply_keeps_current_phase_index() -> None:
    controller, world = _controller()
    world.trafficlight.phase_index = 3
    controller.apply(_command())
    assert world.trafficlight.programs[COMMAND_PROGRAM_ID].currentPhaseIndex == 3

@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (_command(ttl=0), "положительным"),
        (
            ControllerCommand(phases=(CommandPhase(1, 11, 35),), ttl_s=60),
            "полный набор",
        ),
        (
            ControllerCommand(
                phases=(CommandPhase(1, 11, 35), CommandPhase(2, 11, 20)), ttl_s=60
            ),
            "повторяющиеся",
        ),
        (
            ControllerCommand(
                phases=(CommandPhase(1, 11, 35), CommandPhase(2, 99, 20)), ttl_s=60
            ),
            "полный набор",
        ),
        (_command(order=(12, 11)), "Порядок"),
    ],
)
def test_invalid_commands_are_rejected_without_changes(command, expected) -> None:
    controller, world = _controller()
    result = controller.apply(command)
    assert not result.ok
    assert expected in result.message
    assert not controller.active
    assert _calls(world, "setProgramLogic") == []
    assert _calls(world, "setProgram") == []

def test_traci_failure_on_apply_gives_failed_result() -> None:
    controller, world = _controller()

    def boom(*_args):
        raise RuntimeError("сбой")

    world.trafficlight.setProgramLogic = boom
    result = controller.apply(_command())
    assert not result.ok
    assert result.message.startswith("Ошибка TraCI")
    assert not controller.active

# Контроллер: срок действия
def test_command_expires_and_base_program_returns() -> None:
    controller, world = _controller()
    controller.apply(_command(ttl=60))  # время 100 с, действует до 160 с

    world.simulation.time = 159.9
    controller.tick()
    assert controller.active
    assert _calls(world, "setProgram") == [("setProgram", "J1", COMMAND_PROGRAM_ID)]

    world.simulation.time = 160.0
    controller.tick()
    assert not controller.active
    assert world.trafficlight.active == "base"
    assert _calls(world, "setProgram")[-1] == ("setProgram", "J1", "base")
    world.trafficlight.phase_index = 0
    assert controller.read_phase().cycle_s == pytest.approx(64.0)

def test_release_is_idempotent_when_not_active() -> None:
    controller, world = _controller()
    controller.release()
    controller.tick()
    assert world.trafficlight.calls == []

def test_explicit_release_returns_base_program() -> None:
    controller, world = _controller()
    controller.apply(_command())
    controller.release()
    assert not controller.active
    assert world.trafficlight.active == "base"

def test_tick_reports_lost_connection() -> None:
    controller, world = _controller()
    controller.apply(_command())
    world.simulation.broken = True
    with pytest.raises(AdapterError):
        controller.tick()

# Контроллер: сдвиг offset_s
def test_offset_extends_current_green_immediately() -> None:
    controller, world = _controller()
    world.trafficlight.phase_index = 0
    world.trafficlight.next_switch = 110.0  # осталось 10 с
    assert controller.apply(_command(offset=8)).ok
    assert _calls(world, "setPhaseDuration")[-1] == ("setPhaseDuration", "J1", 18.0)

    controller.tick()  # сдвиг уже внесён целиком
    assert len(_calls(world, "setPhaseDuration")) == 2

@pytest.mark.parametrize("index", [1, 2, 4, 5])
def test_offset_never_extends_yellow_or_all_red(index: int) -> None:
    controller, world = _controller()
    world.trafficlight.phase_index = index
    controller.apply(_command(offset=8))
    controller.tick()
    assert len(_calls(world, "setPhaseDuration")) == 1  # только восстановление такта

def test_offset_waits_for_next_green() -> None:
    controller, world = _controller()
    world.trafficlight.phase_index = 1  # жёлтый
    controller.apply(_command(offset=8))
    assert len(_calls(world, "setPhaseDuration")) == 1

    world.trafficlight.phase_index = 3  # зелёный второй фазы
    world.trafficlight.next_switch = 106.0  # осталось 6 с
    controller.tick()
    assert _calls(world, "setPhaseDuration")[-1] == ("setPhaseDuration", "J1", 14.0)

def test_offset_is_limited_by_max_green_and_carried_over() -> None:
    controller, world = _controller()
    world.trafficlight.phase_index = 0
    world.trafficlight.next_switch = 110.0
    controller.apply(_command(g1=55, offset=8))  # запас до 60 с - 5 с
    assert _calls(world, "setPhaseDuration")[-1] == ("setPhaseDuration", "J1", 15.0)

    controller.tick()  # в той же фазе запаса больше нет
    assert len(_calls(world, "setPhaseDuration")) == 2

    world.trafficlight.phase_index = 3
    world.trafficlight.next_switch = 106.0
    controller.tick()  # остаток 3 с вносится в следующий зелёный
    assert _calls(world, "setPhaseDuration")[-1] == ("setPhaseDuration", "J1", 9.0)