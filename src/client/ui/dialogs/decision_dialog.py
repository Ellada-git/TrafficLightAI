from __future__ import annotations

import sys
from collections.abc import Iterable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QStandardItemModel
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from src.client.services.demo_data import (
    ActionResult,
    ControlActions,
    ControlDecisionRead,
    MockDataProvider,
    TrafficObjectDetail,
)
from src.client.ui.screens.object_screen import (
    DECISION_STATUS,
    METHOD_LABELS,
    VALIDATION_LABELS,
)
from src.client.ui.screens.overview_screen import (
    BADGE_ROLE,
    ROW_HEIGHT,
    _item,
    _make_table,
)
from src.client.ui.theme import (
    BADGES,
    GRID,
    SPACING_L,
    SPACING_M,
    SPACING_S,
    apply_theme,
    set_badge,
    set_control_state_badge,
)

PENDING = "AWAITING_CONFIRMATION"
DEFAULT_REJECT_REASON = "Отклонено оператором"
REASON_MAX_LENGTH = 300

ARBITRATION_LABELS = {
    "DQL_WITH_ASCT_OFFSET": "Фазы DQL со сдвигами ASCT",
    "ASCT_RULES": "Правила ASCT",
    "CLASSIC_FALLBACK": "Классическая программа",
    "OPERATOR_COMMAND": "Команда оператора",
}
VALIDATION_ORDER = ("TIMING", "TOPOLOGY", "APPLICABILITY")
VALIDATION_TITLES = {
    "TIMING": "Временные параметры",
    "TOPOLOGY": "Сочетание направлений и промежуточные такты",
    "APPLICABILITY": "Эксплуатационная применимость",
}
MINUS = "−"

def validation_status(passed: bool, is_blocking: bool) -> tuple[str, str]:
    if passed:
        return "ok", "Пройдена"
    if is_blocking:
        return "error", "Не пройдена"
    return "attention", "Предупреждение"


def fill_validation_model(
    model: QStandardItemModel,
    rows: Iterable[tuple[str, bool, bool, str | None]],
) -> None:
    model.clear()
    model.setHorizontalHeaderLabels(["Этап", "Результат", "Пояснение"])
    ordered = sorted(
        rows,
        key=lambda r: VALIDATION_ORDER.index(r[0]) if r[0] in VALIDATION_ORDER else len(VALIDATION_ORDER),
    )
    if not ordered:
        result = _item("Не выполнялась")
        result.setData("neutral", BADGE_ROLE)
        model.appendRow([_item("—"), result, _item("Проверка допустимости не проводилась")])
        return
    for code, passed, is_blocking, details in ordered:
        kind, label = validation_status(passed, is_blocking)
        title = _item(VALIDATION_TITLES.get(code, VALIDATION_LABELS.get(code, code)))
        result = _item(label)
        result.setData(kind, BADGE_ROLE)
        text = details or ("Требования соблюдены" if passed else "—")
        explanation = _item(text)
        explanation.setToolTip(text)
        model.appendRow([title, result, explanation])

def setup_validation_view(view: QTableView) -> None:
    header = view.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)

def fit_table_height(view: QTableView, rows: int) -> None:
    header_height = view.horizontalHeader().sizeHint().height()
    view.setFixedHeight(ROW_HEIGHT * max(rows, 1) + header_height + 4)

def select_decision(detail: TrafficObjectDetail) -> ControlDecisionRead | None:
    pending = [d for d in detail.decisions if d.decision_status_code == PENDING]
    if pending:
        return max(pending, key=lambda d: d.created_at)
    return max(detail.decisions, key=lambda d: d.created_at, default=None)

class DecisionDialog(QDialog):
    decision_handled = Signal(str)  # "confirmed" | "rejected"

    def __init__(
        self,
        actions: ControlActions,
        detail: TrafficObjectDetail,
        decision: ControlDecisionRead,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._actions = actions
        self._detail = detail
        self._decision = decision
        self._report = decision.validation_report()
        self._is_pending = decision.decision_status_code == PENDING
        self.outcome: str | None = None

        self.setWindowTitle(f"Решение системы № {decision.control_decision_id}")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setModal(True)
        self.setMinimumWidth(GRID * 100)

        self._build_ui()
        self._fill_header()
        self._fill_phases()
        self._fill_checks()
        self._apply_availability()

    # Построение интерфейса
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        root.setSpacing(SPACING_M)

        title = QLabel(f"Решение системы № {self._decision.control_decision_id}")
        title.setObjectName("Title")
        subtitle = QLabel(self._detail.name)
        subtitle.setObjectName("Subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        root.addWidget(self._build_header_card())

        root.addWidget(self._section_title("Фазы регулирования"))
        self._phases_view, self._phases_model = _make_table()
        root.addWidget(self._phases_view)
        self._summary_label = QLabel()
        self._summary_label.setWordWrap(True)
        root.addWidget(self._summary_label)

        root.addWidget(self._section_title("Проверка допустимости"))
        self._checks_view, self._checks_model = _make_table()
        root.addWidget(self._checks_view)

        self._hint_label = QLabel()
        self._hint_label.setProperty("role", "muted")
        self._hint_label.setWordWrap(True)
        root.addWidget(self._hint_label)

        self._reason_caption = QLabel("Причина отклонения (необязательно)")
        self._reason_edit = QLineEdit()
        self._reason_edit.setMaxLength(REASON_MAX_LENGTH)
        self._reason_edit.setPlaceholderText("Например: не соответствует текущей обстановке")
        reason_box = QVBoxLayout()
        reason_box.setSpacing(SPACING_S // 2)
        reason_box.addWidget(self._reason_caption)
        reason_box.addWidget(self._reason_edit)
        root.addLayout(reason_box)

        self._error_label = QLabel()
        self._error_label.setObjectName("ErrorLabel")
        self._error_label.setWordWrap(True)
        self._error_label.hide()
        root.addWidget(self._error_label)

        self._confirm_button = QPushButton("Подтвердить")
        self._confirm_button.setProperty("variant", "primary")
        self._reject_button = QPushButton("Отклонить")
        self._reject_button.setProperty("variant", "danger")
        self._close_button = QPushButton("Закрыть")

        buttons = QHBoxLayout()
        buttons.setSpacing(SPACING_S)
        buttons.addStretch(1)
        buttons.addWidget(self._confirm_button)
        buttons.addWidget(self._reject_button)
        buttons.addWidget(self._close_button)
        root.addLayout(buttons)

        self._confirm_button.clicked.connect(self._on_confirm)
        self._reject_button.clicked.connect(self._on_reject)
        self._close_button.clicked.connect(self.reject)
        self._reason_edit.textChanged.connect(self._hide_error)
        self.setTabOrder(self._reason_edit, self._confirm_button)
        self.setTabOrder(self._confirm_button, self._reject_button)
        self.setTabOrder(self._reject_button, self._close_button)

    @staticmethod
    def _section_title(text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet("font-weight: 600;")
        return label

    def _build_header_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        grid = QGridLayout(card)
        grid.setContentsMargins(SPACING_M, SPACING_M, SPACING_M, SPACING_M)
        grid.setHorizontalSpacing(SPACING_L)
        grid.setVerticalSpacing(SPACING_S)

        self._method_value = QLabel()
        self._rule_value = QLabel()
        self._created_value = QLabel()
        self._observed_value = QLabel()
        self._state_badge = QLabel()
        self._status_badge = QLabel()
        self._note_value = QLabel()
        self._note_value.setWordWrap(True)

        fields = (
            ("Метод формирования", self._method_value, "Правило выбора", self._rule_value),
            ("Сформировано", self._created_value, "Вектор состояния на", self._observed_value),
            ("Состояние объекта", self._state_badge, "Статус решения", self._status_badge),
        )
        for row, (left_caption, left, right_caption, right) in enumerate(fields):
            for column, (caption, widget) in enumerate(((left_caption, left), (right_caption, right))):
                cell = QVBoxLayout()
                cell.setSpacing(2)
                caption_label = QLabel(caption)
                caption_label.setProperty("role", "muted")
                cell.addWidget(caption_label)
                cell.addWidget(widget, alignment=Qt.AlignmentFlag.AlignLeft)
                grid.addLayout(cell, row, column)

        note_caption = QLabel("Примечание")
        note_caption.setProperty("role", "muted")
        note_cell = QVBoxLayout()
        note_cell.setSpacing(2)
        note_cell.addWidget(note_caption)
        note_cell.addWidget(self._note_value)
        grid.addLayout(note_cell, len(fields), 0, 1, 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        return card

    # Заполнение данными
    def _fill_header(self) -> None:
        decision = self._decision
        self._method_value.setText(
            METHOD_LABELS.get(decision.control_method_code, decision.control_method_code)
        )
        self._rule_value.setText(
            ARBITRATION_LABELS.get(decision.arbitration_rule_code, decision.arbitration_rule_code)
        )
        self._created_value.setText(f"{decision.created_at:%d.%m.%Y %H:%M:%S}")
        self._observed_value.setText(
            f"{decision.observed_at:%H:%M:%S}" if decision.observed_at else "—"
        )
        set_control_state_badge(self._state_badge, self._detail.control_state_code)
        status_label, status_kind = DECISION_STATUS.get(
            decision.decision_status_code, (decision.decision_status_code, "neutral")
        )
        set_badge(self._status_badge, status_kind, status_label)
        self._note_value.setText(self._note_text())

    def _note_text(self) -> str:
        decision = self._decision
        if decision.reject_reason:
            return decision.reject_reason
        if decision.decision_status_code == PENDING:
            return "Ожидает решения оператора"
        if decision.decided_by is not None and decision.decided_at is not None:
            return f"Принято пользователем № {decision.decided_by} в {decision.decided_at:%H:%M:%S}"
        if decision.decision_status_code == "SENT":
            return "Передано без участия оператора"
        return "—"

    def _fill_phases(self) -> None:
        model = self._phases_model
        model.clear()
        model.setHorizontalHeaderLabels(
            ["Фаза", "Сейчас, с", "Предлагается, с", "Границы, с", "Изменение"]
        )
        model.setHeaderData(
            1, Qt.Orientation.Horizontal,
            "Базовая длительность зелёного по действующей программе", Qt.ItemDataRole.ToolTipRole,
        )
        program = self._detail.signal_program
        by_id = {phase.phase_id: phase for phase in program.phases}
        ordered = sorted(self._decision.phases, key=lambda p: p.sequence_no)

        for item in ordered:
            phase = by_id.get(item.phase_id)
            proposed = _item(str(item.green_s))
            proposed.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if phase is None:
                model.appendRow([_item(f"Фаза № {item.phase_id}"), _item("—"), proposed, _item("—"), _item("—")])
                continue

            name = f"Ф{phase.phase_no}" + (f" · {phase.name}" if phase.name else "")
            current = _item(str(phase.default_green_s))
            current.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

            bounds_text = f"{phase.min_green_s}–{phase.max_green_s}"
            bounds = _item(bounds_text)
            bounds.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if item.green_s < phase.min_green_s:
                bounds.setText(f"✖ {bounds_text}")
                bounds.setForeground(QBrush(QColor(BADGES["error"].fg)))
                bounds.setToolTip("Предлагаемый зелёный ниже минимума")
            elif item.green_s > phase.max_green_s:
                bounds.setText(f"⚠ {bounds_text}")
                bounds.setToolTip("Предлагаемый зелёный выше максимума")

            delta = item.green_s - phase.default_green_s
            if delta == 0:
                change_text = "● без изменений"
            elif delta > 0:
                change_text = f"▲ +{delta} с"
            else:
                change_text = f"▼ {MINUS}{abs(delta)} с"
            model.appendRow([_item(name), current, proposed, bounds, _item(change_text)])

        header = self._phases_view.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, model.columnCount()):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        fit_table_height(self._phases_view, model.rowCount())

        current_cycle = sum(p.default_green_s + p.yellow_s + p.all_red_s for p in program.phases)
        proposed_cycle = sum(
            item.green_s + by_id[item.phase_id].yellow_s + by_id[item.phase_id].all_red_s
            for item in ordered if item.phase_id in by_id
        )
        offset = (
            f"{self._decision.offset_s} с" if self._decision.offset_s is not None
            else "не задан (координация ASCT не применяется)"
        )
        self._summary_label.setText(
            f"Фазовый сдвиг: {offset}\n"
            f"Длительность цикла: сейчас {current_cycle} с, по решению {proposed_cycle} с"
        )

    def _fill_checks(self) -> None:
        rows = [
            (v.validation_check_code, v.passed, v.is_blocking, v.details)
            for v in self._decision.validations
        ]
        fill_validation_model(self._checks_model, rows)
        setup_validation_view(self._checks_view)
        fit_table_height(self._checks_view, self._checks_model.rowCount())

    def _apply_availability(self) -> None:
        admissible = self._report.is_admissible
        can_confirm = self._is_pending and admissible
        self._confirm_button.setEnabled(can_confirm)
        self._reject_button.setEnabled(self._is_pending)
        self._reason_edit.setEnabled(self._is_pending)
        self._reason_caption.setEnabled(self._is_pending)

        if not self._is_pending:
            self._hint_label.setText(
                "Решение не ожидает подтверждения: подтверждение и отклонение недоступны."
            )
        elif not admissible:
            self._hint_label.setText(
                "Решение не прошло обязательную проверку допустимости: подтвердить его нельзя, "
                "его можно только отклонить."
            )
        else:
            self._hint_label.setText(
                "Подтверждённое решение будет передано дорожному контроллеру."
            )

    # Действия
    def _set_busy(self, busy: bool) -> None:
        self._confirm_button.setEnabled(not busy and self._is_pending and self._report.is_admissible)
        self._reject_button.setEnabled(not busy and self._is_pending)
        self._reason_edit.setEnabled(not busy and self._is_pending)

    def _show_error(self, text: str) -> None:
        self._error_label.setText(text)
        self._error_label.show()

    def _hide_error(self) -> None:
        self._error_label.hide()

    def _on_confirm(self) -> None:
        self._set_busy(True)
        result = self._actions.confirm_decision(self._decision.control_decision_id, None)
        self._finish(result, "confirmed")

    def _on_reject(self) -> None:
        reason = self._reason_edit.text().strip() or DEFAULT_REJECT_REASON
        self._set_busy(True)
        result = self._actions.reject_decision(self._decision.control_decision_id, reason)
        self._finish(result, "rejected")

    def _finish(self, result: ActionResult, outcome: str) -> None:
        if result.ok:
            self.outcome = outcome
            self.decision_handled.emit(outcome)
            self.accept()
            return
        self._set_busy(False)
        self._show_error(result.message)

def _preview() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)

    object_id = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 2
    provider = MockDataProvider()
    detail = provider.object_detail(object_id)
    decision = select_decision(detail) if detail is not None else None
    if detail is None or decision is None:
        print(f"Для объекта {object_id} нет решений.")
        return 1

    dialog = DecisionDialog(provider, detail, decision)
    dialog.exec()
    print(f"Итог: {dialog.outcome or 'закрыто без действий'}")
    return 0

if __name__ == "__main__":
    sys.exit(_preview())
