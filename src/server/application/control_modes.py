from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from src.shared.schemas.reference import (
    ControlStateCode,
    DecisionStatusCode,
    StateChangeReasonCode,
)

class TransitionDenied(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message

@dataclass(frozen=True)
class ModeContext:
    is_controllable: bool
    has_active_admission: bool = False

@dataclass(frozen=True)
class Transition:
    target: ControlStateCode
    reason: StateChangeReasonCode

def _require_controllable(ctx: ModeContext) -> None:
    if not ctx.is_controllable:
        raise TransitionDenied(
            "Светофорный объект не управляется системой (вне зоны покрытия)"
        )

class ModeState(ABC):
    code: ControlStateCode
    accepts_operator_decisions: bool = False
    accepts_manual_commands: bool = False

    def set_mode(
        self, target: ControlStateCode, ctx: ModeContext
    ) -> Transition:
        if target is ControlStateCode.MANUAL:
            raise TransitionDenied(
                "Ручное управление включается перехватом оператора, "
                "а не установкой режима"
            )
        if target is self.code:
            raise TransitionDenied("Объект уже находится в этом режиме")
        return self._set_mode(target, ctx)

    @abstractmethod
    def _set_mode(
        self, target: ControlStateCode, ctx: ModeContext
    ) -> Transition: ...

    def takeover(self, ctx: ModeContext) -> Transition:
        _require_controllable(ctx)
        return Transition(
            ControlStateCode.MANUAL, StateChangeReasonCode.OPERATOR_TAKEOVER
        )

    def release(self) -> Transition:
        raise TransitionDenied("Объект не находится под ручным управлением")

    def revoke_admission(self) -> Transition | None:
        return None

class ClassicMode(ModeState):
    code = ControlStateCode.CLASSIC

    def _set_mode(
        self, target: ControlStateCode, ctx: ModeContext
    ) -> Transition:
        if target is ControlStateCode.DECISION_SUPPORT:
            _require_controllable(ctx)
            return Transition(target, StateChangeReasonCode.ADMIN_SET)
        raise TransitionDenied(
            "Автоматизированный режим включается только "
            "из режима поддержки принятия решений"
        )

class DecisionSupportMode(ModeState):
    code = ControlStateCode.DECISION_SUPPORT
    accepts_operator_decisions = True

    def _set_mode(
        self, target: ControlStateCode, ctx: ModeContext
    ) -> Transition:
        if target is ControlStateCode.CLASSIC:
            return Transition(target, StateChangeReasonCode.ADMIN_SET)
        if target is ControlStateCode.AUTOMATED:
            _require_controllable(ctx)
            if not ctx.has_active_admission:
                raise TransitionDenied(
                    "Для автоматизированного режима нет активного допуска"
                )
            return Transition(target, StateChangeReasonCode.ADMIN_ADMISSION)
        raise TransitionDenied("Переход в запрошенный режим недопустим")

class AutomatedMode(ModeState):
    code = ControlStateCode.AUTOMATED

    def _set_mode(
        self, target: ControlStateCode, ctx: ModeContext
    ) -> Transition:
        if target in (
            ControlStateCode.CLASSIC,
            ControlStateCode.DECISION_SUPPORT,
        ):
            return Transition(target, StateChangeReasonCode.ADMIN_SET)
        raise TransitionDenied("Переход в запрошенный режим недопустим")

    def revoke_admission(self) -> Transition | None:
        return Transition(
            ControlStateCode.DECISION_SUPPORT,
            StateChangeReasonCode.ADMIN_REVOCATION,
        )

class ManualMode(ModeState):
    code = ControlStateCode.MANUAL
    accepts_manual_commands = True

    def _set_mode(
        self, target: ControlStateCode, ctx: ModeContext
    ) -> Transition:
        raise TransitionDenied(
            "Объект находится под ручным управлением: "
            "вернуть режим поддержки решений может оператор"
        )

    def takeover(self, ctx: ModeContext) -> Transition:
        raise TransitionDenied("Объект уже находится под ручным управлением")

    def release(self) -> Transition:
        return Transition(
            ControlStateCode.DECISION_SUPPORT,
            StateChangeReasonCode.OPERATOR_RETURN,
        )

_STATES: dict[ControlStateCode, ModeState] = {
    state.code: state
    for state in (
        ClassicMode(),
        DecisionSupportMode(),
        AutomatedMode(),
        ManualMode(),
    )
}

def state_for(code: ControlStateCode) -> ModeState:
    return _STATES[code]

def plan_set_mode(
    current: ControlStateCode, target: ControlStateCode, ctx: ModeContext
) -> Transition:
    return state_for(current).set_mode(target, ctx)

def plan_takeover(current: ControlStateCode, ctx: ModeContext) -> Transition:
    return state_for(current).takeover(ctx)

def plan_release(current: ControlStateCode) -> Transition:
    return state_for(current).release()

def plan_revoke_admission(current: ControlStateCode) -> Transition | None:
    return state_for(current).revoke_admission()

def ensure_operator_decision_allowed(current: ControlStateCode) -> None:
    if not state_for(current).accepts_operator_decisions:
        raise TransitionDenied(
            "Подтверждать и отклонять решения можно только "
            "в режиме поддержки принятия решений"
        )

def ensure_manual_command_allowed(current: ControlStateCode) -> None:
    if not state_for(current).accepts_manual_commands:
        raise TransitionDenied(
            "Ручная команда возможна только при ручном управлении объектом"
        )

def ensure_decision_awaiting(status_code: str) -> None:
    if status_code != DecisionStatusCode.AWAITING_CONFIRMATION.value:
        raise TransitionDenied("Решение не ожидает подтверждения оператором")