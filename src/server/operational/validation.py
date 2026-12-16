from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass

from src.shared.schemas import (
    ControlStateCode,
    ValidationCheckCode,
    ValidationItem,
    ValidationReport,
)

STAGES: tuple[ValidationCheckCode, ...] = (
    ValidationCheckCode.TIMING,
    ValidationCheckCode.TOPOLOGY,
    ValidationCheckCode.APPLICABILITY,
)
DETAILS_MAX = 300

# Исходные данные проверки
@dataclass(frozen=True)
class BasePhase:
    phase_id: int
    signal_program_id: int
    min_green_s: int
    max_green_s: int
    yellow_s: int
    all_red_s: int

@dataclass(frozen=True)
class SafetyLimits:
    max_wait_s: int
    min_cycle_s: int
    max_cycle_s: int
    max_observation_age_s: int
    min_data_confidence: float

@dataclass(frozen=True)
class CommandPhase:
    sequence_no: int
    phase_id: int
    green_s: int
    yellow_s: int | None = None
    all_red_s: int | None = None

@dataclass(frozen=True)
class ValidationContext:
    phases: tuple[CommandPhase, ...]
    # Все фазы программ регулирования ЭТОГО объекта: phase_id -> фаза.
    base_phases: Mapping[int, BasePhase]
    # signal_program_id -> множество phase_id программы.
    program_phases: Mapping[int, frozenset[int]]
    limits: SafetyLimits | None
    is_controllable: bool
    has_road_controller: bool
    is_manual_command: bool = False
    control_state: ControlStateCode | None = None
    observation_age_s: float | None = None
    data_confidence: float | None = None

@dataclass(frozen=True)
class Finding:
    stage: ValidationCheckCode
    message: str
    blocking: bool

def _block(stage: ValidationCheckCode, message: str) -> Finding:
    return Finding(stage, message, blocking=True)

def _warn(stage: ValidationCheckCode, message: str) -> Finding:
    return Finding(stage, message, blocking=False)

# Цепочка
class ValidationLink(ABC):
    stage: ValidationCheckCode

    def __init__(self) -> None:
        self._next: ValidationLink | None = None

    def set_next(self, link: ValidationLink) -> ValidationLink:
        self._next = link
        return link

    def handle(self, ctx: ValidationContext, findings: list[Finding]) -> None:
        findings.extend(self.check(ctx))
        if self._next is not None:
            self._next.handle(ctx, findings)

    @abstractmethod
    def check(self, ctx: ValidationContext) -> list[Finding]: ...

class TimingLink(ValidationLink):
    stage = ValidationCheckCode.TIMING

    def check(self, ctx: ValidationContext) -> list[Finding]:
        findings: list[Finding] = []
        known: list[tuple[CommandPhase, BasePhase]] = []
        for item in ctx.phases:
            base = ctx.base_phases.get(item.phase_id)
            if base is None:
                continue  # неизвестную фазу отклонит этап TOPOLOGY
            known.append((item, base))
            if item.green_s < base.min_green_s:
                findings.append(
                    _block(
                        self.stage,
                        f"фаза {item.phase_id}: зелёный {item.green_s} с "
                        f"меньше минимума {base.min_green_s} с",
                    )
                )
            elif item.green_s > base.max_green_s:
                findings.append(
                    _warn(
                        self.stage,
                        f"фаза {item.phase_id}: зелёный {item.green_s} с "
                        f"выше максимума {base.max_green_s} с",
                    )
                )

        limits = ctx.limits
        if limits is None or not known or len(known) != len(ctx.phases):
            return findings

        cycle = sum(
            item.green_s + base.yellow_s + base.all_red_s for item, base in known
        )
        if cycle < limits.min_cycle_s or cycle > limits.max_cycle_s:
            findings.append(
                _warn(
                    self.stage,
                    f"цикл {cycle} с вне диапазона "
                    f"{limits.min_cycle_s}-{limits.max_cycle_s} с",
                )
            )
        longest_red = max(
            cycle - item.green_s - base.yellow_s for item, base in known
        )
        if longest_red > limits.max_wait_s:
            findings.append(
                _warn(
                    self.stage,
                    f"ожидание на запрещающий сигнал {longest_red} с "
                    f"превышает предел {limits.max_wait_s} с",
                )
            )
        return findings


class TopologyLink(ValidationLink):
    stage = ValidationCheckCode.TOPOLOGY

    def check(self, ctx: ValidationContext) -> list[Finding]:
        findings: list[Finding] = []
        phases = ctx.phases

        phase_ids = [p.phase_id for p in phases]
        duplicates = sorted({i for i in phase_ids if phase_ids.count(i) > 1})
        if duplicates:
            findings.append(
                _block(
                    self.stage,
                    "фазы указаны повторно: "
                    + ", ".join(str(i) for i in duplicates),
                )
            )
        numbers = [p.sequence_no for p in phases]
        if len(set(numbers)) != len(numbers):
            findings.append(
                _block(self.stage, "порядковые номера фаз не уникальны")
            )

        unknown = sorted({i for i in phase_ids if i not in ctx.base_phases})
        if unknown:
            findings.append(
                _block(
                    self.stage,
                    "фазы не найдены среди программ объекта: "
                    + ", ".join(str(i) for i in unknown),
                )
            )

        known = [p for p in phases if p.phase_id in ctx.base_phases]
        programs = sorted(
            {ctx.base_phases[p.phase_id].signal_program_id for p in known}
        )
        if len(programs) > 1:
            findings.append(
                _block(
                    self.stage,
                    "фазы относятся к разным программам: "
                    + ", ".join(str(i) for i in programs),
                )
            )
        elif len(programs) == 1:
            required = ctx.program_phases.get(programs[0], frozenset())
            missing = sorted(required - set(phase_ids))
            if missing:
                findings.append(
                    _block(
                        self.stage,
                        f"в команде нет фаз программы {programs[0]}: "
                        + ", ".join(str(i) for i in missing),
                    )
                )

        for item in known:
            base = ctx.base_phases[item.phase_id]
            if item.yellow_s is not None and item.yellow_s != base.yellow_s:
                findings.append(
                    _block(
                        self.stage,
                        f"фаза {item.phase_id}: жёлтый {item.yellow_s} с "
                        f"изменён (в программе {base.yellow_s} с)",
                    )
                )
            if item.all_red_s is not None and item.all_red_s != base.all_red_s:
                findings.append(
                    _block(
                        self.stage,
                        f"фаза {item.phase_id}: всеобщий красный "
                        f"{item.all_red_s} с изменён "
                        f"(в программе {base.all_red_s} с)",
                    )
                )
        return findings

class ApplicabilityLink(ValidationLink):
    stage = ValidationCheckCode.APPLICABILITY

    def check(self, ctx: ValidationContext) -> list[Finding]:
        findings: list[Finding] = []
        if not ctx.is_controllable:
            findings.append(
                _block(self.stage, "объект вне зоны покрытия (не управляется системой)")
            )
        if not ctx.has_road_controller:
            findings.append(
                _block(self.stage, "для объекта не настроен дорожный контроллер")
            )
        if ctx.is_manual_command and ctx.control_state is not ControlStateCode.MANUAL:
            findings.append(
                _block(
                    self.stage,
                    "ручная команда допустима только при ручном управлении",
                )
            )
        limits = ctx.limits
        if limits is None:
            findings.append(
                _block(self.stage, "не заданы ограничения безопасности объекта")
            )
            return findings

        if not ctx.is_manual_command:
            if ctx.observation_age_s is None or ctx.data_confidence is None:
                findings.append(
                    _warn(
                        self.stage,
                        "не определены возраст или достоверность данных наблюдения",
                    )
                )
            if (
                ctx.observation_age_s is not None
                and ctx.observation_age_s > limits.max_observation_age_s
            ):
                findings.append(
                    _warn(
                        self.stage,
                        f"возраст данных {ctx.observation_age_s:g} с превышает "
                        f"{limits.max_observation_age_s} с",
                    )
                )
            if (
                ctx.data_confidence is not None
                and ctx.data_confidence < limits.min_data_confidence
            ):
                findings.append(
                    _warn(
                        self.stage,
                        f"достоверность данных {ctx.data_confidence:.2f} ниже "
                        f"порога {limits.min_data_confidence:.2f}",
                    )
                )
        return findings

def build_default_chain() -> ValidationLink:
    head = TimingLink()
    head.set_next(TopologyLink()).set_next(ApplicabilityLink())
    return head

# Отчёт
def run_chain(
    ctx: ValidationContext, chain: ValidationLink | None = None
) -> list[Finding]:
    findings: list[Finding] = []
    (chain or build_default_chain()).handle(ctx, findings)
    return findings

def _stage_details(findings: list[Finding]) -> str | None:
    if not findings:
        return None
    ordered = sorted(findings, key=lambda f: not f.blocking)
    text = "; ".join(
        f"{'Нарушение' if f.blocking else 'Предупреждение'}: {f.message}"
        for f in ordered
    )
    if len(text) > DETAILS_MAX:
        text = text[: DETAILS_MAX - 1] + "…"
    return text

def build_report(findings: list[Finding]) -> ValidationReport:
    items: list[ValidationItem] = []
    for stage in STAGES:
        stage_findings = [f for f in findings if f.stage is stage]
        items.append(
            ValidationItem(
                validation_check=stage,
                passed=not stage_findings,
                is_blocking=(
                    any(f.blocking for f in stage_findings)
                    if stage_findings
                    else True
                ),
                details=_stage_details(stage_findings),
            )
        )
    return ValidationReport(items=items)

def validate(
    ctx: ValidationContext, chain: ValidationLink | None = None
) -> ValidationReport:
    return build_report(run_chain(ctx, chain))