from __future__ import annotations

import dataclasses

from src.client.services.demo_data import (
    DecisionPhaseInput,
    ManualCommandRequest,
    MockDataProvider,
)

PENDING = "AWAITING_CONFIRMATION"
CLASSIC_OBJECT = 4
SUPPORT_OBJECT = 2
AUTOMATED_OBJECT = 1

def _command(provider: MockDataProvider, object_id: int, **changes) -> ManualCommandRequest:
    detail = provider.object_detail(object_id)
    phases = tuple(
        DecisionPhaseInput(i + 1, p.phase_id, p.default_green_s)
        for i, p in enumerate(sorted(detail.signal_program.phases, key=lambda p: p.phase_no))
    )
    return dataclasses.replace(ManualCommandRequest(object_id, phases), **changes)

def _with_green(request: ManualCommandRequest, index: int, green_s: int) -> ManualCommandRequest:
    phases = list(request.phases)
    phases[index] = dataclasses.replace(phases[index], green_s=green_s)
    return dataclasses.replace(request, phases=tuple(phases))

def test_takeover_allowed_from_any_mode(provider: MockDataProvider) -> None:
    for object_id in (CLASSIC_OBJECT, SUPPORT_OBJECT, AUTOMATED_OBJECT):
        before = provider.object_detail(object_id).control_state_code
        assert before != "MANUAL"
        result = provider.take_over(object_id)
        assert result.ok, (object_id, before, result.message)
        assert provider.object_detail(object_id).control_state_code == "MANUAL"

def test_takeover_refused_for_uncontrollable_object(provider: MockDataProvider, monkeypatch) -> None:
    original = provider.object_detail
    monkeypatch.setattr(
        provider, "object_detail",
        lambda oid: dataclasses.replace(original(oid), is_controllable=False),
    )
    result = provider.take_over(CLASSIC_OBJECT)
    assert not result.ok

def test_takeover_cancels_pending_decisions(provider: MockDataProvider) -> None:
    assert any(d.decision_status_code == PENDING for d in provider.object_detail(SUPPORT_OBJECT).decisions)
    provider.take_over(SUPPORT_OBJECT)
    detail = provider.object_detail(SUPPORT_OBJECT)
    assert not any(d.decision_status_code == PENDING for d in detail.decisions)

def test_release_returns_to_decision_support(provider: MockDataProvider) -> None:
    provider.take_over(CLASSIC_OBJECT)
    assert provider.release_manual(CLASSIC_OBJECT).ok
    assert provider.object_detail(CLASSIC_OBJECT).control_state_code == "DECISION_SUPPORT"

def test_release_requires_manual_mode(provider: MockDataProvider) -> None:
    assert not provider.release_manual(SUPPORT_OBJECT).ok

def test_default_manual_command_is_admissible(provider: MockDataProvider) -> None:
    provider.take_over(CLASSIC_OBJECT)
    report = provider.preview_manual(_command(provider, CLASSIC_OBJECT))
    assert report.is_admissible and not report.has_warnings
    assert [i.validation_check for i in report.items] == ["TIMING", "TOPOLOGY", "APPLICABILITY"]

def test_preview_not_applicable_without_takeover(provider: MockDataProvider) -> None:
    report = provider.preview_manual(_command(provider, CLASSIC_OBJECT))
    assert not report.is_admissible
    failed = [i.validation_check for i in report.items if not i.passed]
    assert "APPLICABILITY" in failed

def test_green_out_of_bounds_gives_warning_only(provider: MockDataProvider) -> None:
    provider.take_over(CLASSIC_OBJECT)
    phase = provider.object_detail(CLASSIC_OBJECT).signal_program.phases[0]
    command = _with_green(_command(provider, CLASSIC_OBJECT), 0, phase.max_green_s + 20)
    report = provider.preview_manual(command)
    assert report.is_admissible
    assert report.has_warnings

def test_duplicate_phase_is_blocking(provider: MockDataProvider) -> None:
    provider.take_over(CLASSIC_OBJECT)
    command = _command(provider, CLASSIC_OBJECT)
    duplicated = dataclasses.replace(
        command, phases=(command.phases[0], dataclasses.replace(command.phases[0], sequence_no=2))
    )
    assert not provider.preview_manual(duplicated).is_admissible
    assert not provider.send_manual(duplicated).ok

def test_send_with_warnings_requires_confirmation(provider: MockDataProvider) -> None:
    provider.take_over(CLASSIC_OBJECT)
    phase = provider.object_detail(CLASSIC_OBJECT).signal_program.phases[0]
    command = _with_green(_command(provider, CLASSIC_OBJECT), 0, phase.max_green_s + 20)

    assert not provider.send_manual(command).ok
    assert provider.send_manual(dataclasses.replace(command, confirm_warnings=True)).ok

def test_send_adds_manual_decision_to_history(provider: MockDataProvider) -> None:
    provider.take_over(CLASSIC_OBJECT)
    before = len(provider.object_detail(CLASSIC_OBJECT).decisions)
    assert provider.send_manual(_command(provider, CLASSIC_OBJECT, note="Тест")).ok

    detail = provider.object_detail(CLASSIC_OBJECT)
    assert len(detail.decisions) == before + 1
    latest = max(detail.decisions, key=lambda d: d.created_at)
    assert latest.control_method_code == "MANUAL"
    assert latest.arbitration_rule_code == "OPERATOR_COMMAND"
    assert latest.decision_status_code == "SENT"

def test_confirm_pending_decision(provider: MockDataProvider) -> None:
    decision = next(
        d for d in provider.object_detail(SUPPORT_OBJECT).decisions if d.decision_status_code == PENDING
    )
    assert decision.validation_report().is_admissible
    assert provider.confirm_decision(decision.control_decision_id).ok
    statuses = {d.control_decision_id: d.decision_status_code for d in provider.object_detail(SUPPORT_OBJECT).decisions}
    assert statuses[decision.control_decision_id] == "SENT"

def test_reject_pending_decision_keeps_reason(provider: MockDataProvider) -> None:
    decision = next(
        d for d in provider.object_detail(SUPPORT_OBJECT).decisions if d.decision_status_code == PENDING
    )
    assert provider.reject_decision(decision.control_decision_id, "Не подходит").ok
    updated = next(
        d for d in provider.object_detail(SUPPORT_OBJECT).decisions
        if d.control_decision_id == decision.control_decision_id
    )
    assert updated.decision_status_code == "REJECTED_BY_OPERATOR"
    assert updated.reject_reason == "Не подходит"

def test_decision_cannot_be_handled_twice(provider: MockDataProvider) -> None:
    decision = next(
        d for d in provider.object_detail(SUPPORT_OBJECT).decisions if d.decision_status_code == PENDING
    )
    assert provider.reject_decision(decision.control_decision_id, "Первое").ok
    assert not provider.reject_decision(decision.control_decision_id, "Второе").ok
    assert not provider.confirm_decision(decision.control_decision_id).ok