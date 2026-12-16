import dataclasses

import pytest

from src.server.operational.validation import (
    STAGES,
    ApplicabilityLink,
    BasePhase,
    CommandPhase,
    Finding,
    SafetyLimits,
    ValidationContext,
    ValidationLink,
    build_default_chain,
    build_report,
    run_chain,
    validate,
)
from src.shared.schemas import ControlStateCode, ValidationCheckCode

TIMING = ValidationCheckCode.TIMING
TOPOLOGY = ValidationCheckCode.TOPOLOGY
APPLICABILITY = ValidationCheckCode.APPLICABILITY

LIMITS = SafetyLimits(
    max_wait_s=120,
    min_cycle_s=40,
    max_cycle_s=120,
    max_observation_age_s=10,
    min_data_confidence=0.7,
)

# Программа 1: фазы 11 и 12 (зелёный 10-60 с, жёлтый 3 с, всеобщий красный 2 с).
BASE_PHASES = {
    11: BasePhase(11, 1, 10, 60, 3, 2),
    12: BasePhase(12, 1, 10, 60, 3, 2),
}


def _ctx(green: tuple[int, int] = (30, 24), **override) -> ValidationContext:
    values = dict(
        phases=(
            CommandPhase(1, 11, green[0]),
            CommandPhase(2, 12, green[1]),
        ),
        base_phases=BASE_PHASES,
        program_phases={1: frozenset({11, 12})},
        limits=LIMITS,
        is_controllable=True,
        has_road_controller=True,
        is_manual_command=True,
        control_state=ControlStateCode.MANUAL,
    )
    values.update(override)
    return ValidationContext(**values)

def _stage(findings: list[Finding], stage: ValidationCheckCode) -> list[Finding]:
    return [f for f in findings if f.stage is stage]

def _messages(findings: list[Finding]) -> str:
    return " | ".join(f.message for f in findings)

# Допустимая команда
def test_valid_manual_command_has_no_findings() -> None:
    assert run_chain(_ctx()) == []

def test_valid_command_report_has_three_passed_stages() -> None:
    report = validate(_ctx())
    assert [i.validation_check for i in report.items] == list(STAGES)
    assert all(i.passed and i.details is None for i in report.items)
    assert report.is_admissible
    assert not report.has_warnings

# TIMING
def test_green_below_minimum_blocks() -> None:
    findings = _stage(run_chain(_ctx(green=(5, 24))), TIMING)
    assert any(f.blocking and "меньше минимума" in f.message for f in findings)
    report = validate(_ctx(green=(5, 24)))
    assert not report.is_admissible
    timing = report.items[0]
    assert not timing.passed and timing.is_blocking

def test_green_equal_to_minimum_is_allowed() -> None:
    # зелёный ровно на минимуме не блокирует
    assert not any(f.blocking for f in run_chain(_ctx(green=(10, 10))))

def test_green_above_maximum_is_warning_only() -> None:
    findings = run_chain(_ctx(green=(70, 24)))
    assert len(findings) == 1
    assert not findings[0].blocking
    assert "выше максимума" in findings[0].message
    report = validate(_ctx(green=(70, 24)))
    assert report.is_admissible
    assert report.has_warnings

def test_cycle_below_minimum_is_warning() -> None:
    findings = run_chain(_ctx(green=(10, 10)))  # цикл 30 с при минимуме 40 с
    assert len(findings) == 1
    assert findings[0].stage is TIMING
    assert not findings[0].blocking
    assert "цикл" in findings[0].message

def test_cycle_above_maximum_is_warning() -> None:
    findings = run_chain(_ctx(green=(60, 60)))  # цикл 130 с при максимуме 120 с
    assert len(findings) == 1
    assert not findings[0].blocking
    assert "цикл" in findings[0].message

def test_long_wait_on_red_is_warning() -> None:
    limits = dataclasses.replace(LIMITS, max_wait_s=30)  # ожидание 37 с > 30 с
    findings = run_chain(_ctx(limits=limits))
    assert len(findings) == 1
    assert findings[0].stage is TIMING
    assert not findings[0].blocking
    assert "ожидание" in findings[0].message

# TOPOLOGY
def test_duplicate_phase_blocks() -> None:
    phases = (CommandPhase(1, 11, 30), CommandPhase(2, 11, 24))
    findings = _stage(run_chain(_ctx(phases=phases)), TOPOLOGY)
    assert all(f.blocking for f in findings)
    assert "повторно" in _messages(findings)

def test_duplicate_sequence_number_blocks() -> None:
    phases = (CommandPhase(1, 11, 30), CommandPhase(1, 12, 24))
    findings = _stage(run_chain(_ctx(phases=phases)), TOPOLOGY)
    assert any(f.blocking and "порядковые номера" in f.message for f in findings)

def test_unknown_phase_blocks() -> None:
    phases = (CommandPhase(1, 11, 30), CommandPhase(2, 99, 24))
    findings = _stage(run_chain(_ctx(phases=phases)), TOPOLOGY)
    assert any(f.blocking and "не найдены" in f.message for f in findings)

def test_phases_of_different_programs_block() -> None:
    base = {**BASE_PHASES, 21: BasePhase(21, 2, 10, 60, 3, 2)}
    ctx = _ctx(
        phases=(CommandPhase(1, 11, 30), CommandPhase(2, 21, 24)),
        base_phases=base,
        program_phases={1: frozenset({11, 12}), 2: frozenset({21})},
    )
    findings = _stage(run_chain(ctx), TOPOLOGY)
    assert any(f.blocking and "разным программам" in f.message for f in findings)

def test_incomplete_program_blocks() -> None:
    ctx = _ctx(phases=(CommandPhase(1, 11, 30),))
    findings = _stage(run_chain(ctx), TOPOLOGY)
    assert any(f.blocking and "нет фаз программы" in f.message for f in findings)

def test_changed_yellow_blocks() -> None:
    phases = (CommandPhase(1, 11, 30, yellow_s=2), CommandPhase(2, 12, 24))
    findings = _stage(run_chain(_ctx(phases=phases)), TOPOLOGY)
    assert any(f.blocking and "жёлтый" in f.message for f in findings)

def test_changed_all_red_blocks() -> None:
    phases = (CommandPhase(1, 11, 30, all_red_s=1), CommandPhase(2, 12, 24))
    findings = _stage(run_chain(_ctx(phases=phases)), TOPOLOGY)
    assert any(f.blocking and "всеобщий красный" in f.message for f in findings)

def test_intermediate_intervals_equal_to_base_are_allowed() -> None:
    phases = (
        CommandPhase(1, 11, 30, yellow_s=3, all_red_s=2),
        CommandPhase(2, 12, 24, yellow_s=3, all_red_s=2),
    )
    assert run_chain(_ctx(phases=phases)) == []

# APPLICABILITY
@pytest.mark.parametrize(
    ("override", "expected"),
    [
        ({"is_controllable": False}, "покрытия"),
        ({"has_road_controller": False}, "контроллер"),
        ({"control_state": ControlStateCode.CLASSIC}, "ручном управлении"),
        ({"limits": None}, "ограничения"),
    ],
)
def test_applicability_violations_block(override, expected) -> None:
    findings = run_chain(_ctx(**override))
    assert len(findings) == 1
    assert findings[0].stage is APPLICABILITY
    assert findings[0].blocking
    assert expected in findings[0].message

def test_old_observation_is_warning_for_automatic_decision() -> None:
    ctx = _ctx(
        is_manual_command=False,
        control_state=None,
        observation_age_s=20.0,
        data_confidence=0.9,
    )
    findings = run_chain(ctx)
    assert len(findings) == 1
    assert findings[0].stage is APPLICABILITY
    assert not findings[0].blocking
    assert "возраст данных" in findings[0].message

def test_low_confidence_is_warning_for_automatic_decision() -> None:
    ctx = _ctx(
        is_manual_command=False,
        control_state=None,
        observation_age_s=5.0,
        data_confidence=0.5,
    )
    findings = run_chain(ctx)
    assert len(findings) == 1
    assert not findings[0].blocking
    assert "достоверность" in findings[0].message

def test_unknown_observation_quality_is_warning_for_automatic_decision() -> None:
    ctx = _ctx(is_manual_command=False, control_state=None)
    findings = run_chain(ctx)
    assert len(findings) == 1
    assert not findings[0].blocking
    assert "не определены" in findings[0].message

def test_good_observation_passes_for_automatic_decision() -> None:
    ctx = _ctx(
        is_manual_command=False,
        control_state=None,
        observation_age_s=5.0,
        data_confidence=0.9,
    )
    assert run_chain(ctx) == []

def test_observation_quality_is_ignored_for_manual_command() -> None:
    ctx = _ctx(observation_age_s=999.0, data_confidence=0.0)
    assert run_chain(ctx) == []

# Цепочка
def test_chain_does_not_stop_on_first_blocking_violation() -> None:
    ctx = _ctx(phases=(CommandPhase(1, 11, 5),), is_controllable=False)
    blocking_stages = [f.stage for f in run_chain(ctx) if f.blocking]
    assert blocking_stages == [TIMING, TOPOLOGY, APPLICABILITY]

def test_set_next_returns_the_added_link() -> None:
    head = build_default_chain()
    extra = ApplicabilityLink()
    assert head.set_next(extra) is extra

def test_custom_chain_can_be_assembled() -> None:
    class AlwaysBlock(ValidationLink):
        stage = TOPOLOGY

        def check(self, ctx):
            return [Finding(self.stage, "тест", True)]

    assert run_chain(_ctx(), AlwaysBlock()) == [Finding(TOPOLOGY, "тест", True)]

    head = AlwaysBlock()
    head.set_next(ApplicabilityLink())
    stages = [f.stage for f in run_chain(_ctx(is_controllable=False), head)]
    assert stages == [TOPOLOGY, APPLICABILITY]

# Отчёт
def test_report_has_all_three_stages_in_fixed_order() -> None:
    report = build_report([Finding(APPLICABILITY, "x", True)])
    assert [i.validation_check for i in report.items] == [
        TIMING,
        TOPOLOGY,
        APPLICABILITY,
    ]

def test_warnings_only_stage_is_not_blocking() -> None:
    report = build_report([Finding(TIMING, "мелочь", False)])
    timing = report.items[0]
    assert not timing.passed
    assert not timing.is_blocking
    assert report.is_admissible
    assert report.has_warnings

def test_blocking_stage_makes_report_inadmissible() -> None:
    report = build_report([Finding(TOPOLOGY, "ошибка", True)])
    assert not report.is_admissible
    assert not report.has_warnings

def test_mixed_stage_is_blocking_and_lists_violation_first() -> None:
    report = build_report(
        [Finding(TIMING, "a", False), Finding(TIMING, "b", True)]
    )
    timing = report.items[0]
    assert timing.is_blocking
    assert timing.details is not None
    assert timing.details.startswith("Нарушение: b")
    assert "Предупреждение: a" in timing.details
    assert not report.is_admissible

def test_details_are_truncated_to_300_characters() -> None:
    findings = [Finding(TIMING, "ошибка " + "x" * 60, True) for _ in range(10)]
    details = build_report(findings).items[0].details
    assert details is not None
    assert len(details) == 300
    assert details.endswith("…")

def test_passed_stage_keeps_default_blocking_flag() -> None:
    item = build_report([]).items[0]
    assert item.passed and item.is_blocking and item.details is None