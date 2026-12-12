from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from src.client.services.demo_data import MockDataProvider
from src.client.ui.dialogs.decision_dialog import (
    DEFAULT_REJECT_REASON,
    DecisionDialog,
    select_decision,
    validation_status,
)
from src.client.ui.dialogs.manual_control_dialog import (
    COL_ALL_RED,
    COL_CHECK,
    COL_GREEN,
    COL_YELLOW,
    ManualControlDialog,
)

PENDING = "AWAITING_CONFIRMATION"
SUPPORT_OBJECT = 2
CLASSIC_OBJECT = 4

def _decision_dialog(provider: MockDataProvider, object_id: int = SUPPORT_OBJECT) -> DecisionDialog:
    detail = provider.object_detail(object_id)
    return DecisionDialog(provider, detail, select_decision(detail))

def _manual_dialog(provider: MockDataProvider, object_id: int = CLASSIC_OBJECT) -> ManualControlDialog:
    assert provider.take_over(object_id).ok
    return ManualControlDialog(provider, provider.object_detail(object_id))

def _status_by_id(provider: MockDataProvider, object_id: int) -> dict[int, tuple[str, str | None]]:
    return {
        d.control_decision_id: (d.decision_status_code, d.reject_reason)
        for d in provider.object_detail(object_id).decisions
    }

def test_validation_status_icons() -> None:
    assert validation_status(True, True)[0] == "ok"
    assert validation_status(False, False)[0] == "attention"
    assert validation_status(False, True)[0] == "error"

def test_select_decision_prefers_pending(provider: MockDataProvider) -> None:
    decision = select_decision(provider.object_detail(SUPPORT_OBJECT))
    assert decision.decision_status_code == PENDING

def test_decision_dialog_tables(qapp, provider: MockDataProvider) -> None:
    dialog = _decision_dialog(provider)
    decision = select_decision(provider.object_detail(SUPPORT_OBJECT))
    assert dialog._phases_model.rowCount() == len(decision.phases)
    assert dialog._phases_model.columnCount() == 5
    assert dialog._checks_model.rowCount() == 3
    assert dialog._confirm_button.text() == "Подтвердить"
    assert dialog._reject_button.text() == "Отклонить"
    assert dialog._close_button.text() == "Закрыть"

def test_reason_field_is_above_buttons(qapp, provider: MockDataProvider) -> None:
    dialog = _decision_dialog(provider)
    dialog.show()
    qapp.processEvents()
    reason_bottom = dialog._reason_edit.mapTo(dialog, dialog._reason_edit.rect().bottomLeft()).y()
    buttons_top = min(
        button.mapTo(dialog, button.rect().topLeft()).y()
        for button in (dialog._confirm_button, dialog._reject_button, dialog._close_button)
    )
    assert reason_bottom < buttons_top
    assert dialog._reason_caption.text() == "Причина отклонения (необязательно)"
    dialog.close()

def test_reject_with_empty_reason_uses_default(qapp, provider: MockDataProvider) -> None:
    dialog = _decision_dialog(provider)
    decision_id = select_decision(provider.object_detail(SUPPORT_OBJECT)).control_decision_id
    dialog._reject_button.click()

    assert dialog.outcome == "rejected"
    status, reason = _status_by_id(provider, SUPPORT_OBJECT)[decision_id]
    assert status == "REJECTED_BY_OPERATOR"
    assert reason == DEFAULT_REJECT_REASON

def test_reject_with_reason(qapp, provider: MockDataProvider) -> None:
    dialog = _decision_dialog(provider)
    decision_id = select_decision(provider.object_detail(SUPPORT_OBJECT)).control_decision_id
    dialog._reason_edit.setText("Не соответствует обстановке")
    dialog._reject_button.click()
    assert _status_by_id(provider, SUPPORT_OBJECT)[decision_id][1] == "Не соответствует обстановке"

def test_confirm_sends_decision(qapp, provider: MockDataProvider) -> None:
    dialog = _decision_dialog(provider)
    decision_id = select_decision(provider.object_detail(SUPPORT_OBJECT)).control_decision_id
    assert dialog._confirm_button.isEnabled()
    dialog._confirm_button.click()
    assert dialog.outcome == "confirmed"
    assert _status_by_id(provider, SUPPORT_OBJECT)[decision_id][0] == "SENT"

def test_handled_decision_has_no_actions(qapp, provider: MockDataProvider) -> None:
    detail = provider.object_detail(SUPPORT_OBJECT)
    handled = next(d for d in detail.decisions if d.decision_status_code != PENDING)
    dialog = DecisionDialog(provider, detail, handled)
    assert not dialog._confirm_button.isEnabled()
    assert not dialog._reject_button.isEnabled()
    assert dialog._close_button.isEnabled()

def test_manual_dialog_columns_and_read_only_cells(qapp, provider: MockDataProvider) -> None:
    dialog = _manual_dialog(provider)
    phases = provider.object_detail(CLASSIC_OBJECT).signal_program.phases
    model = dialog._phases_model
    assert model.rowCount() == len(phases)
    assert len(dialog._spins) == len(phases)
    for row in range(model.rowCount()):
        for column in (COL_YELLOW, COL_ALL_RED):
            assert not model.item(row, column).isEditable()
        assert dialog._phases_view.indexWidget(model.index(row, COL_GREEN)) is dialog._spins[row]

def test_manual_dialog_highlights_violations(qapp, provider: MockDataProvider) -> None:
    dialog = _manual_dialog(provider)
    phase = sorted(provider.object_detail(CLASSIC_OBJECT).signal_program.phases, key=lambda p: p.phase_no)[0]
    check = dialog._phases_model.item(0, COL_CHECK)

    assert check.text().startswith("✔")
    dialog._spins[0].setValue(phase.max_green_s + 5)
    assert check.text().startswith("⚠")
    dialog._spins[0].setValue(max(phase.min_green_s - 1, 0))
    assert check.text().startswith("✖")
    dialog._spins[0].setValue(phase.default_green_s)
    assert check.text().startswith("✔")

def test_manual_send_requires_confirmation_for_warnings(qapp, provider: MockDataProvider) -> None:
    dialog = _manual_dialog(provider)
    phase = sorted(provider.object_detail(CLASSIC_OBJECT).signal_program.phases, key=lambda p: p.phase_no)[0]

    dialog._refresh_validation()
    assert dialog._send_button.isEnabled()
    assert not dialog._confirm_check.isEnabled()

    dialog._spins[0].setValue(phase.max_green_s + 20)
    dialog._refresh_validation()
    assert dialog._confirm_check.isEnabled()
    assert not dialog._send_button.isEnabled()

    dialog._confirm_check.setChecked(True)
    assert dialog._send_button.isEnabled()

def test_manual_send_command(qapp, provider: MockDataProvider) -> None:
    dialog = _manual_dialog(provider)
    before = len(provider.object_detail(CLASSIC_OBJECT).decisions)
    dialog._refresh_validation()
    dialog._send_button.click()

    assert dialog.outcome == "sent"
    detail = provider.object_detail(CLASSIC_OBJECT)
    assert len(detail.decisions) == before + 1
    assert detail.control_state_code == "MANUAL"

def test_manual_release_returns_decision_support(qapp, provider: MockDataProvider) -> None:
    dialog = _manual_dialog(provider)
    dialog._release_button.click()
    assert dialog.outcome == "released"
    assert provider.object_detail(CLASSIC_OBJECT).control_state_code == "DECISION_SUPPORT"

def test_manual_buttons_are_below_confirmation(qapp, provider: MockDataProvider) -> None:
    dialog = _manual_dialog(provider)
    dialog.show()
    qapp.processEvents()
    check_bottom = dialog._confirm_check.mapTo(dialog, dialog._confirm_check.rect().bottomLeft()).y()
    buttons_top = min(
        button.mapTo(dialog, button.rect().topLeft()).y()
        for button in (dialog._send_button, dialog._release_button, dialog._close_button)
    )
    assert check_bottom < buttons_top
    dialog.close()