from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from src.client.services.demo_data import (
    ActionResult,
    ControlActions,
    DecisionPhaseInput,
    ManualCommandRequest,
    MockDataProvider,
    PhaseRead,
    TrafficObjectDetail,
    ValidationReport,
)
from src.client.ui.dialogs.decision_dialog import (
    fill_validation_model,
    fit_table_height,
    setup_validation_view,
)
from src.client.ui.screens.overview_screen import ROW_HEIGHT, _item, _make_table
from src.client.ui.theme import (
    BADGES,
    COLOR_TEXT_MUTED,
    GRID,
    RADIUS_CARD,
    SPACING_L,
    SPACING_M,
    SPACING_S,
    apply_theme,
    set_control_state_badge,
)

NOTE_MAX_LENGTH = 300
PREVIEW_DELAY_MS = 300
GREEN_SPIN_MAX = 300
OFFSET_SPIN_MAX = 600
OFFSET_NOT_SET = "Не задан"

COL_PHASE, COL_MIN, COL_MAX, COL_GREEN, COL_YELLOW, COL_ALL_RED, COL_CHECK = range(7)

BANNER_TEXT = (
    "Ручное управление останавливает автоматику: режимы поддержки принятия решений "
    "и автоматизированный для этого объекта прерываются, новые решения системы "
    "не формируются. Команда оператора передаётся контроллеру напрямую после проверки допустимости."
)


class ManualControlDialog(QDialog):
    command_sent = Signal()
    mode_returned = Signal()

    def __init__(
        self,
        actions: ControlActions,
        detail: TrafficObjectDetail,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._actions = actions
        self._detail = detail
        self._phases: tuple[PhaseRead, ...] = tuple(
            sorted(detail.signal_program.phases, key=lambda p: p.phase_no)
        )
        self._spins: list[QSpinBox] = []
        self._check_items: list = []
        self._report: ValidationReport | None = None
        self.outcome: str | None = None

        self.setWindowTitle("Ручное управление")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setModal(True)
        self.setMinimumWidth(GRID * 104)

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(PREVIEW_DELAY_MS)
        self._preview_timer.timeout.connect(self._refresh_validation)

        self._build_ui()
        self._fill_phases()
        self._update_cycle_label()
        self._refresh_validation()

    # Построение интерфейса
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        root.setSpacing(SPACING_M)

        title = QLabel("Ручное управление")
        title.setObjectName("Title")
        root.addWidget(title)

        subtitle_row = QHBoxLayout()
        subtitle_row.setSpacing(SPACING_S)
        subtitle = QLabel(self._detail.name)
        subtitle.setObjectName("Subtitle")
        self._state_badge = QLabel()
        set_control_state_badge(self._state_badge, self._detail.control_state_code)
        subtitle_row.addWidget(subtitle)
        subtitle_row.addWidget(self._state_badge)
        subtitle_row.addStretch(1)
        root.addLayout(subtitle_row)

        root.addWidget(self._build_banner())

        phases_title = QLabel("Длительности фаз")
        phases_title.setStyleSheet("font-weight: 600;")
        root.addWidget(phases_title)
        self._phases_view, self._phases_model = _make_table()
        root.addWidget(self._phases_view)

        self._cycle_label = QLabel()
        self._cycle_label.setWordWrap(True)
        root.addWidget(self._cycle_label)

        params = QHBoxLayout()
        params.setSpacing(SPACING_M)
        offset_box = QVBoxLayout()
        offset_box.setSpacing(2)
        offset_box.addWidget(QLabel("Фазовый сдвиг, с"))
        self._offset_spin = QSpinBox()
        self._offset_spin.setRange(0, OFFSET_SPIN_MAX)
        self._offset_spin.setSpecialValueText(OFFSET_NOT_SET)
        self._offset_spin.setValue(0)
        self._offset_spin.setSuffix(" с")
        self._offset_spin.setFixedWidth(GRID * 16)
        offset_box.addWidget(self._offset_spin)
        note_box = QVBoxLayout()
        note_box.setSpacing(2)
        note_box.addWidget(QLabel("Примечание (необязательно)"))
        self._note_edit = QLineEdit()
        self._note_edit.setMaxLength(NOTE_MAX_LENGTH)
        self._note_edit.setPlaceholderText("Например: перекрыта левая полоса, ремонт покрытия")
        note_box.addWidget(self._note_edit)
        params.addLayout(offset_box)
        params.addLayout(note_box, 1)
        root.addLayout(params)

        checks_title = QLabel("Проверка допустимости")
        checks_title.setStyleSheet("font-weight: 600;")
        root.addWidget(checks_title)
        self._checks_view, self._checks_model = _make_table()
        root.addWidget(self._checks_view)

        self._confirm_check = QCheckBox("Подтверждаю передачу команды с предупреждениями")
        root.addWidget(self._confirm_check)

        self._hint_label = QLabel()
        self._hint_label.setProperty("role", "muted")
        self._hint_label.setWordWrap(True)
        root.addWidget(self._hint_label)

        self._error_label = QLabel()
        self._error_label.setObjectName("ErrorLabel")
        self._error_label.setWordWrap(True)
        self._error_label.hide()
        root.addWidget(self._error_label)

        self._send_button = QPushButton("Передать команду")
        self._send_button.setProperty("variant", "primary")
        self._release_button = QPushButton("Вернуть режим поддержки принятия решений")
        self._close_button = QPushButton("Закрыть")

        buttons = QHBoxLayout()
        buttons.setSpacing(SPACING_S)
        buttons.addStretch(1)
        buttons.addWidget(self._send_button)
        buttons.addWidget(self._release_button)
        buttons.addWidget(self._close_button)
        root.addLayout(buttons)

        self._send_button.clicked.connect(self._on_send)
        self._release_button.clicked.connect(self._on_release)
        self._close_button.clicked.connect(self.reject)
        self._confirm_check.toggled.connect(self._on_confirm_toggled)
        self._offset_spin.valueChanged.connect(self._schedule_preview)
        self._note_edit.textChanged.connect(self._hide_error)

    def _build_banner(self) -> QFrame:
        style = BADGES["warning"]
        banner = QFrame()
        banner.setObjectName("ManualBanner")
        banner.setStyleSheet(
            f"QFrame#ManualBanner {{ background: {style.bg}; border: 1px solid {style.border}; "
            f"border-radius: {RADIUS_CARD}px; }}"
            f"QFrame#ManualBanner QLabel {{ color: {style.fg}; background: transparent; border: none; }}"
        )
        layout = QHBoxLayout(banner)
        layout.setContentsMargins(SPACING_M, SPACING_S + 4, SPACING_M, SPACING_S + 4)
        layout.setSpacing(SPACING_S)
        icon = QLabel(style.icon)
        icon.setStyleSheet(f"color: {style.fg}; font-weight: 700; font-size: 14pt;")
        icon.setAlignment(Qt.AlignmentFlag.AlignTop)
        text = QLabel(f"<b>Внимание.</b> {BANNER_TEXT}")
        text.setWordWrap(True)
        text.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(text, 1)
        return banner

    # Таблица длительностей
    def _fill_phases(self) -> None:
        model = self._phases_model
        model.clear()
        model.setHorizontalHeaderLabels(
            ["Фаза", "Мин., с", "Макс., с", "Зелёный, с", "Жёлтый, с", "Всекрасный, с", "Контроль"]
        )
        model.setHeaderData(
            COL_YELLOW, Qt.Orientation.Horizontal,
            "Жёлтый и всекрасный заданы программой и изменению не подлежат", Qt.ItemDataRole.ToolTipRole,
        )
        center = Qt.AlignmentFlag.AlignCenter
        for row, phase in enumerate(self._phases):
            name = f"Ф{phase.phase_no}" + (f" · {phase.name}" if phase.name else "")
            cells = [
                _item(name),
                _item(str(phase.min_green_s)),
                _item(str(phase.max_green_s)),
                _item(""),
                _item(str(phase.yellow_s)),
                _item(str(phase.all_red_s)),
                _item(""),
            ]
            for column in (COL_MIN, COL_MAX, COL_YELLOW, COL_ALL_RED):
                cells[column].setTextAlignment(center)
            for column in (COL_YELLOW, COL_ALL_RED):
                cells[column].setForeground(QBrush(QColor(COLOR_TEXT_MUTED)))
                cells[column].setToolTip("Только для чтения")
            model.appendRow(cells)

            spin = QSpinBox()
            spin.setRange(0, GREEN_SPIN_MAX)
            spin.setSuffix(" с")
            spin.setValue(phase.default_green_s)
            spin.setAlignment(center)
            spin.setFixedHeight(ROW_HEIGHT - 4)
            spin.setStyleSheet("QSpinBox { min-height: 0px; padding: 0px 4px; }")
            spin.setToolTip(f"Допустимо {phase.min_green_s}–{phase.max_green_s} с")
            spin.valueChanged.connect(self._on_green_changed)
            self._phases_view.setIndexWidget(model.index(row, COL_GREEN), spin)
            self._spins.append(spin)
            self._update_check_cell(row)

        header = self._phases_view.horizontalHeader()
        header.setSectionResizeMode(COL_PHASE, QHeaderView.ResizeMode.Stretch)
        for column in range(1, model.columnCount()):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(COL_GREEN, QHeaderView.ResizeMode.Fixed)
        self._phases_view.setColumnWidth(COL_GREEN, GRID * 15)
        fit_table_height(self._phases_view, model.rowCount())

    def _update_check_cell(self, row: int) -> None:
        phase = self._phases[row]
        value = self._spins[row].value()
        item = self._phases_model.item(row, COL_CHECK)
        if value < phase.min_green_s:
            item.setText(f"✖ ниже мин. ({phase.min_green_s})")
            item.setForeground(QBrush(QColor(BADGES["error"].fg)))
            item.setToolTip("Зелёный ниже минимально допустимого")
        elif value > phase.max_green_s:
            item.setText(f"⚠ выше макс. ({phase.max_green_s})")
            item.setForeground(QBrush(QColor(BADGES["warning"].fg)))
            item.setToolTip("Зелёный выше максимально допустимого")
        else:
            item.setText("✔ в границах")
            item.setForeground(QBrush(QColor(BADGES["ok"].fg)))
            item.setToolTip("")

    def _update_cycle_label(self) -> None:
        limit = self._detail.safety_limit
        cycle = sum(
            spin.value() + phase.yellow_s + phase.all_red_s
            for spin, phase in zip(self._spins, self._phases)
        )
        self._cycle_label.setText(
            f"Длительность цикла: {cycle} с (допустимо {limit.min_cycle_s}–{limit.max_cycle_s} с)"
        )

    # Проверка допустимости
    def _on_green_changed(self, _value: int) -> None:
        for row in range(len(self._spins)):
            self._update_check_cell(row)
        self._update_cycle_label()
        self._schedule_preview()

    def _schedule_preview(self, *_args) -> None:
        self._hide_error()
        self._preview_timer.start()

    def _build_request(self) -> ManualCommandRequest:
        phases = tuple(
            DecisionPhaseInput(sequence_no=index + 1, phase_id=phase.phase_id, green_s=spin.value())
            for index, (phase, spin) in enumerate(zip(self._phases, self._spins))
        )
        offset = self._offset_spin.value()
        note = self._note_edit.text().strip() or None
        return ManualCommandRequest(
            traffic_object_id=self._detail.traffic_object_id,
            phases=phases,
            offset_s=offset if offset > 0 else None,
            note=note,
            confirm_warnings=self._confirm_check.isChecked() and self._confirm_check.isEnabled(),
        )

    def _refresh_validation(self) -> None:
        self._preview_timer.stop()
        report = self._actions.preview_manual(self._build_request())
        self._report = report
        rows = [(i.validation_check, i.passed, i.is_blocking, i.details) for i in report.items]
        fill_validation_model(self._checks_model, rows)
        setup_validation_view(self._checks_view)
        fit_table_height(self._checks_view, self._checks_model.rowCount())

        has_warnings = report.has_warnings
        self._confirm_check.setEnabled(has_warnings and report.is_admissible)
        if not has_warnings:
            self._confirm_check.blockSignals(True)
            self._confirm_check.setChecked(False)
            self._confirm_check.blockSignals(False)
        self._update_send_state()

    def _on_confirm_toggled(self, _checked: bool) -> None:
        self._hide_error()
        self._update_send_state()

    def _update_send_state(self) -> None:
        report = self._report
        if report is None or self._preview_timer.isActive():
            self._send_button.setEnabled(False)
            return
        if not report.is_admissible:
            self._send_button.setEnabled(False)
            self._hint_label.setText(
                "Команда не прошла обязательную проверку допустимости: передать её нельзя. "
                "Измените длительности фаз."
            )
        elif report.has_warnings:
            confirmed = self._confirm_check.isChecked()
            self._send_button.setEnabled(confirmed)
            self._hint_label.setText(
                "Команда нарушает ограничения, но может быть передана. "
                + ("" if confirmed else "Отметьте подтверждение, чтобы передать её с предупреждениями.")
            )
        else:
            self._send_button.setEnabled(True)
            self._hint_label.setText("Команда допустима и будет передана дорожному контроллеру.")

    # Действия
    def _set_busy(self, busy: bool) -> None:
        self._send_button.setEnabled(False if busy else self._send_button.isEnabled())
        self._release_button.setEnabled(not busy)
        if not busy:
            self._update_send_state()

    def _show_error(self, text: str) -> None:
        self._error_label.setText(text)
        self._error_label.show()

    def _hide_error(self, *_args) -> None:
        self._error_label.hide()

    def _on_send(self) -> None:
        # Перед отправкой проверка актуализируется, чтобы не передать устаревший результат.
        self._refresh_validation()
        if not self._send_button.isEnabled():
            return
        self._set_busy(True)
        result = self._actions.send_manual(self._build_request())
        self._finish(result, "sent", self.command_sent)

    def _on_release(self) -> None:
        self._set_busy(True)
        result = self._actions.release_manual(self._detail.traffic_object_id, None)
        self._finish(result, "released", self.mode_returned)

    def _finish(self, result: ActionResult, outcome: str, signal: Signal) -> None:
        if result.ok:
            self.outcome = outcome
            self.result_message = result.message
            signal.emit()
            self.accept()
            return
        self._set_busy(False)
        self._show_error(result.message)

    result_message: str = ""

def _preview() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)

    object_id = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 2
    provider = MockDataProvider()
    answer = provider.take_over(object_id, None)
    print(answer.message)
    detail = provider.object_detail(object_id)
    if detail is None:
        print(f"Объект {object_id} не найден.")
        return 1
    dialog = ManualControlDialog(provider, detail)
    dialog.exec()
    print(f"Итог: {dialog.outcome or 'закрыто без действий'}")
    return 0

if __name__ == "__main__":
    sys.exit(_preview())