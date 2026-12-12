import asyncio

import pytest

from src.server.application.control_modes import (
    ModeContext,
    Transition,
    TransitionDenied,
    ensure_decision_awaiting,
    ensure_manual_command_allowed,
    ensure_operator_decision_allowed,
    plan_release,
    plan_revoke_admission,
    plan_set_mode,
    plan_takeover,
    state_for,
)
from src.server.application.notify import (
    CHANNEL,
    CONTROL_CHANNEL,
    ControlRequestKind,
    NotifyKind,
    encode_control_payload,
    encode_payload,
    notify_control,
    parse_control_payload,
    parse_payload,
)
from src.shared.schemas import (
    ControlStateCode as S,
    DecisionStatusCode,
    StateChangeReasonCode as R,
)

FULL = ModeContext(is_controllable=True, has_active_admission=True)
NO_ADMISSION = ModeContext(is_controllable=True, has_active_admission=False)
UNCONTROLLED = ModeContext(is_controllable=False, has_active_admission=True)

ALL_STATES = list(S)
NON_MANUAL = [S.CLASSIC, S.DECISION_SUPPORT, S.AUTOMATED]

# Установка режима администратором
@pytest.mark.parametrize(
    ("current", "target", "ctx", "expected"),
    [
        (S.CLASSIC, S.DECISION_SUPPORT, NO_ADMISSION, Transition(S.DECISION_SUPPORT, R.ADMIN_SET)),
        (S.DECISION_SUPPORT, S.CLASSIC, NO_ADMISSION, Transition(S.CLASSIC, R.ADMIN_SET)),
        (S.DECISION_SUPPORT, S.AUTOMATED, FULL, Transition(S.AUTOMATED, R.ADMIN_ADMISSION)),
        (S.AUTOMATED, S.CLASSIC, NO_ADMISSION, Transition(S.CLASSIC, R.ADMIN_SET)),
        (S.AUTOMATED, S.DECISION_SUPPORT, NO_ADMISSION, Transition(S.DECISION_SUPPORT, R.ADMIN_SET)),
        # возврат к более безопасному режиму не требует управляемости
        (S.DECISION_SUPPORT, S.CLASSIC, UNCONTROLLED, Transition(S.CLASSIC, R.ADMIN_SET)),
        (S.AUTOMATED, S.DECISION_SUPPORT, UNCONTROLLED, Transition(S.DECISION_SUPPORT, R.ADMIN_SET)),
    ],
)
def test_allowed_set_mode(current, target, ctx, expected) -> None:
    assert plan_set_mode(current, target, ctx) == expected

@pytest.mark.parametrize(
    ("current", "target", "ctx"),
    [
        (S.CLASSIC, S.DECISION_SUPPORT, UNCONTROLLED),  # вне зоны покрытия
        (S.CLASSIC, S.AUTOMATED, FULL),  # минуя режим поддержки
        (S.DECISION_SUPPORT, S.AUTOMATED, NO_ADMISSION),  # нет допуска
        (S.DECISION_SUPPORT, S.AUTOMATED, UNCONTROLLED),  # вне зоны покрытия
    ],
)
def test_denied_set_mode(current, target, ctx) -> None:
    with pytest.raises(TransitionDenied):
        plan_set_mode(current, target, ctx)

@pytest.mark.parametrize("current", ALL_STATES)
def test_manual_cannot_be_set_from_any_state(current) -> None:
    with pytest.raises(TransitionDenied):
        plan_set_mode(current, S.MANUAL, FULL)

@pytest.mark.parametrize("target", NON_MANUAL)
def test_admin_cannot_leave_manual_mode(target) -> None:
    with pytest.raises(TransitionDenied):
        plan_set_mode(S.MANUAL, target, FULL)

@pytest.mark.parametrize("current", NON_MANUAL)
def test_setting_same_mode_is_denied(current) -> None:
    with pytest.raises(TransitionDenied):
        plan_set_mode(current, current, FULL)

# Перехват и возврат
@pytest.mark.parametrize("current", NON_MANUAL)
def test_takeover_allowed_from_any_non_manual_mode(current) -> None:
    assert plan_takeover(current, FULL) == Transition(
        S.MANUAL, R.OPERATOR_TAKEOVER
    )

@pytest.mark.parametrize("current", NON_MANUAL)
def test_takeover_denied_for_uncontrolled_object(current) -> None:
    with pytest.raises(TransitionDenied):
        plan_takeover(current, UNCONTROLLED)

def test_takeover_denied_when_already_manual() -> None:
    with pytest.raises(TransitionDenied):
        plan_takeover(S.MANUAL, FULL)

def test_release_returns_to_decision_support() -> None:
    assert plan_release(S.MANUAL) == Transition(
        S.DECISION_SUPPORT, R.OPERATOR_RETURN
    )

@pytest.mark.parametrize("current", NON_MANUAL)
def test_release_denied_outside_manual_mode(current) -> None:
    with pytest.raises(TransitionDenied):
        plan_release(current)

# Отзыв допуска
def test_revoking_admission_drops_automated_to_decision_support() -> None:
    assert plan_revoke_admission(S.AUTOMATED) == Transition(
        S.DECISION_SUPPORT, R.ADMIN_REVOCATION
    )

@pytest.mark.parametrize("current", [S.CLASSIC, S.DECISION_SUPPORT, S.MANUAL])
def test_revoking_admission_keeps_other_states(current) -> None:
    assert plan_revoke_admission(current) is None

# Допустимость действий оператора
@pytest.mark.parametrize("current", ALL_STATES)
def test_operator_decisions_only_in_decision_support(current) -> None:
    if current is S.DECISION_SUPPORT:
        ensure_operator_decision_allowed(current)
    else:
        with pytest.raises(TransitionDenied):
            ensure_operator_decision_allowed(current)

@pytest.mark.parametrize("current", ALL_STATES)
def test_manual_commands_only_in_manual_mode(current) -> None:
    if current is S.MANUAL:
        ensure_manual_command_allowed(current)
    else:
        with pytest.raises(TransitionDenied):
            ensure_manual_command_allowed(current)

def test_only_awaiting_decision_can_be_confirmed() -> None:
    ensure_decision_awaiting(DecisionStatusCode.AWAITING_CONFIRMATION.value)
    for status in DecisionStatusCode:
        if status is DecisionStatusCode.AWAITING_CONFIRMATION:
            continue
        with pytest.raises(TransitionDenied):
            ensure_decision_awaiting(status.value)

def test_registry_covers_every_state() -> None:
    for code in ALL_STATES:
        assert state_for(code).code is code

# Контракт канала tlai_control
def test_control_payload_is_compact_json() -> None:
    assert (
        encode_control_payload(ControlRequestKind.STATE_CHANGED, 5)
        == '{"kind":"state_changed","id":5}'
    )

@pytest.mark.parametrize("kind", list(ControlRequestKind))
def test_control_payload_roundtrip(kind: ControlRequestKind) -> None:
    request = parse_control_payload(encode_control_payload(kind, 31))
    assert request is not None
    assert request.kind is kind
    assert request.key == 31

@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "мусор",
        "[]",
        '{"kind":"state_changed"}',
        '{"kind":"unknown","id":1}',
        '{"kind":"state_changed","id":0}',
        '{"kind":"state_changed","id":true}',
        '{"kind":"state_changed","id":"1"}',
        '{"kind":1,"id":1}',
    ],
)
def test_malformed_control_payload_is_rejected(raw: str | None) -> None:
    assert parse_control_payload(raw) is None

def test_channels_do_not_accept_each_others_payloads() -> None:
    assert CHANNEL != CONTROL_CHANNEL
    assert parse_control_payload(encode_payload(NotifyKind.EVENT, 1)) is None
    assert (
        parse_payload(
            encode_control_payload(ControlRequestKind.MANUAL_COMMAND, 1)
        )
        is None
    )

def test_notify_control_uses_control_channel() -> None:
    calls: list[tuple[str, dict[str, str]]] = []

    class RecordingSession:
        async def execute(self, statement: object, params: dict[str, str]):
            calls.append((str(statement), params))

    asyncio.run(
        notify_control(  # type: ignore[arg-type]
            RecordingSession(), ControlRequestKind.DECISION_CONFIRMED, 9
        )
    )
    ((sql, params),) = calls
    assert "pg_notify" in sql
    assert params == {
        "channel": CONTROL_CHANNEL,
        "payload": '{"kind":"decision_confirmed","id":9}',
    }