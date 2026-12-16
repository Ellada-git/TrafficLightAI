from __future__ import annotations

import dataclasses
import logging
from collections.abc import Iterator
from dataclasses import dataclass

from src.server.operational.strategies import (
    AsctStrategy,
    DecisionStrategy,
    Plan,
    StrategyContext,
    reliable_state,
    validation_context_for,
)
from src.server.operational.validation import validate
from src.shared.schemas import (
    ArbitrationRuleCode,
    ControlStateCode,
    ValidationReport,
)

logger = logging.getLogger(__name__)

@dataclass(frozen=True)
class ArbiterDecision:
    plan: Plan | None
    rule: ArbitrationRuleCode | None
    report: ValidationReport | None
    reason: str
    # True: прекратить автоматические команды и перевести объект в классический режим.
    fallback_to_classic: bool = False
    notes: tuple[str, ...] = ()

def _no_decision(reason: str) -> ArbiterDecision:
    return ArbiterDecision(plan=None, rule=None, report=None, reason=reason)

def _accepted(report: ValidationReport, *, allow_warnings: bool) -> bool:
    return report.is_admissible and (allow_warnings or not report.has_warnings)

def _rejection_details(report: ValidationReport) -> str:
    details = [
        item.details for item in report.items if not item.passed and item.details
    ]
    return "; ".join(details) if details else "не прошло проверку допустимости"

class HybridArbiter:
    def __init__(
        self,
        classic: DecisionStrategy,
        asct: AsctStrategy,
        dql: DecisionStrategy | None = None,
    ) -> None:
        self._classic = classic
        self._asct = asct
        self._dql = dql

    def choose(
        self,
        ctx: StrategyContext,
        *,
        control_state: ControlStateCode,
        has_active_admission: bool,
        allow_warnings: bool = False,
    ) -> ArbiterDecision:
        if not ctx.topology.is_controllable:
            return _no_decision("объект вне зоны покрытия системы")
        if control_state is ControlStateCode.CLASSIC:
            return _no_decision("объект работает в классическом режиме")
        if control_state is ControlStateCode.MANUAL:
            return _no_decision("объект на ручном управлении")
        if control_state is ControlStateCode.AUTOMATED and not has_active_admission:
            return _no_decision("нет активного допуска к автоматизированному режиму")

        ctx = dataclasses.replace(ctx, allow_warnings=allow_warnings)
        if reliable_state(ctx) is None:
            return self._data_fallback(ctx)

        notes: list[str] = []
        for rule, label, strategy, with_offset in self._candidates():
            plan = self._run(strategy, ctx, label, notes)
            if plan is None:
                continue
            if with_offset:
                offset = self._asct_offset(ctx, plan, notes)
                plan = dataclasses.replace(plan, offset_s=offset)
            report = validate(validation_context_for(ctx, plan.phases))
            if _accepted(report, allow_warnings=allow_warnings):
                return ArbiterDecision(
                    plan=plan,
                    rule=rule,
                    report=report,
                    reason=f"выбрано решение: {label}",
                    notes=tuple(notes),
                )
            notes.append(f"{label}: {_rejection_details(report)}")

        return self._classic_decision(ctx, notes)

    def _candidates(
        self,
    ) -> Iterator[tuple[ArbitrationRuleCode, str, DecisionStrategy, bool]]:
        if self._dql is not None:
            yield (
                ArbitrationRuleCode.DQL_WITH_ASCT_OFFSET,
                "DQL со сдвигом ASCT",
                self._dql,
                True,
            )
        yield ArbitrationRuleCode.ASCT_RULES, "ASCT", self._asct, False

    @staticmethod
    def _run(
        strategy: DecisionStrategy,
        ctx: StrategyContext,
        label: str,
        notes: list[str],
    ) -> Plan | None:
        try:
            plan = strategy.propose(ctx)
        except Exception:  # noqa: BLE001
            logger.exception("Стратегия %s завершилась ошибкой", label)
            notes.append(f"{label}: ошибка стратегии")
            return None
        if plan is None:
            notes.append(f"{label}: {strategy.last_note or 'решение не сформировано'}")
        return plan

    def _asct_offset(
        self, ctx: StrategyContext, plan: Plan, notes: list[str]
    ) -> int | None:
        try:
            return self._asct.coordination_offset(ctx, plan)
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось рассчитать координационный сдвиг")
            notes.append("ASCT: сдвиг не рассчитан")
            return None

    def _data_fallback(self, ctx: StrategyContext) -> ArbiterDecision:
        quality = ctx.quality
        if ctx.state is None or quality is None:
            cause = "нет данных наблюдения"
        else:
            cause = "; ".join(quality.reasons) or "данные ненадёжны"
        notes: list[str] = []
        plan = self._run(self._classic, ctx, "Классика", notes)
        report = (
            validate(validation_context_for(ctx, plan.phases))
            if plan is not None
            else None
        )
        return ArbiterDecision(
            plan=plan,
            rule=ArbitrationRuleCode.CLASSIC_FALLBACK if plan is not None else None,
            report=report,
            reason=f"данные ненадёжны: {cause}",
            fallback_to_classic=True,
            notes=tuple(notes),
        )

    def _classic_decision(
        self, ctx: StrategyContext, notes: list[str]
    ) -> ArbiterDecision:
        plan = self._run(self._classic, ctx, "Классика", notes)
        if plan is None:
            return ArbiterDecision(
                plan=None,
                rule=None,
                report=None,
                reason="классическая программа недоступна",
                fallback_to_classic=True,
                notes=tuple(notes),
            )
        report = validate(validation_context_for(ctx, plan.phases))
        if not report.is_admissible:
            notes.append(f"Классика: {_rejection_details(report)}")
            return ArbiterDecision(
                plan=None,
                rule=None,
                report=report,
                reason="классическая программа не прошла проверку допустимости",
                fallback_to_classic=True,
                notes=tuple(notes),
            )
        return ArbiterDecision(
            plan=plan,
            rule=ArbitrationRuleCode.CLASSIC_FALLBACK,
            report=report,
            reason="решения DQL и ASCT недоступны: применяется базовая программа",
            notes=tuple(notes),
        )