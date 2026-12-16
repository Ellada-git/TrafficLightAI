from __future__ import annotations

import sys
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from src.client.services.demo_data import (
    MockDataProvider,
    SafetyProvider,
    SafetyRow,
    SafetyUpdate,
)
from src.client.ui.screens.events_screen import format_moment
from src.client.ui.screens.overview_screen import OBJECT_ID_ROLE, _card, _item, _make_table
from src.client.ui.theme import SPACING_L, SPACING_M, SPACING_S, apply_theme

FORM_WIDTH = 380
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter

def _format_confidence(value: float) -> str:
    return f"{value:.2f}".replace(".", ",")

class SafetyScreen(QWidget):
    data_updated = Signal(object)
    status_message = Signal(str)
    limits_changed = Signal()

    def __init__(self, provider: SafetyProvider | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._provider: SafetyProvider = provider or MockDataProvider()
        self._rows: dict[int, SafetyRow] = {}
        self._selected_id: int | None = None

        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        root.setSpacing(SPACING_S)
        title = QLabel("Параметры и ограничения")
        title.setObjectName("Title")
        subtitle = QLabel("Ограничения безопасности управляющих воздействий по светофорным объектам")
        subtitle.setObjectName("Subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        self._table, self._model = _make_table()
        self._table.selectionModel().selectionChanged.connect(self._on_selected)
        top = QHBoxLayout()
        top.setSpacing(SPACING_M)
        top.addWidget(_card("Ограничения по объектам", self._table), 1)
        top.addWidget(self._build_form())

        self._log_view, self._log_model = _make_table()
        root.addSpacing(SPACING_S)
        root.addLayout(top, 4)
        root.addWidget(_card("Журнал изменений параметров", self._log_view), 3)

    def _build_form(self) -> QFrame:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING_S)

        self._object_label = QLabel("Выберите объект в таблице")
        self._object_label.setWordWrap(True)
        self._object_label.setStyleSheet("font-weight: 600;")
        layout.addWidget(self._object_label)

        self._wait_spin = self._make_spin(1, 3600, " с")
        self._min_cycle_spin = self._make_spin(1, 600, " с")
        self._max_cycle_spin = self._make_spin(1, 600, " с")
        self._age_spin = self._make_spin(1, 600, " с")
        self._confidence_spin = QDoubleSpinBox()
        self._confidence_spin.setRange(0.0, 1.0)
        self._confidence_spin.setDecimals(2)
        self._confidence_spin.setSingleStep(0.05)
        self._spins = (self._wait_spin, self._min_cycle_spin, self._max_cycle_spin,
                       self._age_spin, self._confidence_spin)

        for caption, widget in (
            ("Предельное время ожидания на запрещающий сигнал", self._wait_spin),
            ("Минимальная длительность цикла", self._min_cycle_spin),
            ("Максимальная длительность цикла", self._max_cycle_spin),
            ("Предельный возраст актуального наблюдения", self._age_spin),
            ("Минимальный порог достоверности данных", self._confidence_spin),
        ):
            label = QLabel(caption)
            label.setProperty("role", "muted")
            label.setWordWrap(True)
            layout.addWidget(label)
            layout.addWidget(widget)

        self._cycle_label = QLabel()
        self._cycle_label.setProperty("role", "muted")
        self._cycle_label.setWordWrap(True)
        layout.addSpacing(SPACING_S)
        layout.addWidget(self._cycle_label)

        layout.addStretch(1)
        self._error_label = QLabel()
        self._error_label.setObjectName("ErrorLabel")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        layout.addWidget(self._error_label)

        buttons = QHBoxLayout()
        buttons.setSpacing(SPACING_S)
        self._save_button = QPushButton("Сохранить")
        self._save_button.setProperty("variant", "primary")
        self._save_button.clicked.connect(self._on_save)
        self._reset_button = QPushButton("Отменить изменения")
        self._reset_button.clicked.connect(lambda: self._fill_form(self._current_row()))
        buttons.addWidget(self._save_button)
        buttons.addWidget(self._reset_button)
        layout.addLayout(buttons)

        card = _card("Ограничения объекта", content)
        card.setFixedWidth(FORM_WIDTH)
        return card

    @staticmethod
    def _make_spin(minimum: int, maximum: int, suffix: str) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setSuffix(suffix)
        return spin

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()

    def refresh(self) -> None:
        try:
            rows = self._provider.list_safety_limits()
            changes = self._provider.list_parameter_changes()
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось получить ограничения: {error}")
            return
        self._rows = {row.object_id: row for row in rows}
        if self._selected_id is None and rows:
            self._selected_id = rows[0].object_id
        self._fill_table(rows)
        self._fill_log(changes)
        self._fill_form(self._current_row())
        self.data_updated.emit(datetime.now())

    def _current_row(self) -> SafetyRow | None:
        return self._rows.get(self._selected_id) if self._selected_id is not None else None

    def _fill_table(self, rows: tuple[SafetyRow, ...]) -> None:
        model = self._model
        selection = self._table.selectionModel()
        selection.blockSignals(True)
        model.clear()
        model.setHorizontalHeaderLabels(
            ["Объект", "Макс. ожидание, с", "Цикл, с", "Возраст наблюдения, с", "Достоверность", "Цикл программы, с"]
        )
        for row in rows:
            name = _item(row.short_name)
            name.setData(row.object_id, OBJECT_ID_ROLE)
            name.setToolTip(row.name)
            cells = [name]
            for text in (str(row.max_wait_s), f"{row.min_cycle_s}–{row.max_cycle_s}",
                         str(row.max_observation_age_s), _format_confidence(row.min_data_confidence),
                         str(row.program_cycle_s)):
                cell = _item(text)
                cell.setTextAlignment(RIGHT)
                cells.append(cell)
            model.appendRow(cells)
        header = self._table.horizontalHeader()
        for column in range(model.columnCount()):
            mode = QHeaderView.ResizeMode.Stretch if column == 0 else QHeaderView.ResizeMode.ResizeToContents
            header.setSectionResizeMode(column, mode)
        for position in range(model.rowCount()):
            if model.item(position, 0).data(OBJECT_ID_ROLE) == self._selected_id:
                self._table.selectRow(position)
        selection.blockSignals(False)

    def _fill_log(self, changes) -> None:
        model = self._log_model
        model.clear()
        model.setHorizontalHeaderLabels(["Время", "Объект", "Параметр", "Было", "Стало", "Кто изменил"])
        for change in changes:
            old = _item(change.old_value)
            new = _item(change.new_value)
            for cell in (old, new):
                cell.setTextAlignment(RIGHT)
            model.appendRow([
                _item(format_moment(change.changed_at)),
                _item(change.object_name),
                _item(change.parameter_name),
                old,
                new,
                _item(change.user_name),
            ])
        header = self._log_view.horizontalHeader()
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for column in (0, 1, 3, 4, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)

    def _fill_form(self, row: SafetyRow | None) -> None:
        self._show_error(None)
        for widget in (*self._spins, self._save_button, self._reset_button):
            widget.setEnabled(row is not None)
        if row is None:
            return
        self._object_label.setText(row.name)
        self._wait_spin.setValue(row.max_wait_s)
        self._min_cycle_spin.setValue(row.min_cycle_s)
        self._max_cycle_spin.setValue(row.max_cycle_s)
        self._age_spin.setValue(row.max_observation_age_s)
        self._confidence_spin.setValue(row.min_data_confidence)
        self._cycle_label.setText(
            f"Цикл действующей программы регулирования: {row.program_cycle_s} с. "
            "Он должен укладываться в заданный диапазон цикла. Изменения фиксируются в журнале."
        )

    def _show_error(self, message: str | None) -> None:
        self._error_label.setText(message or "")
        self._error_label.setVisible(bool(message))

    def _on_selected(self, *_args) -> None:
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return
        self._selected_id = self._model.item(rows[0].row(), 0).data(OBJECT_ID_ROLE)
        self._fill_form(self._current_row())

    def _on_save(self) -> None:
        if self._selected_id is None:
            return
        update = SafetyUpdate(
            max_wait_s=self._wait_spin.value(),
            min_cycle_s=self._min_cycle_spin.value(),
            max_cycle_s=self._max_cycle_spin.value(),
            max_observation_age_s=self._age_spin.value(),
            min_data_confidence=round(self._confidence_spin.value(), 2),
        )
        if update.max_cycle_s < update.min_cycle_s:
            self._show_error("Максимальный цикл не может быть меньше минимального.")
            return
        try:
            result = self._provider.update_safety_limit(self._selected_id, update)
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось сохранить: {error}")
            return
        if not result.ok:
            self._show_error(result.message)
            return
        self.refresh()
        self.status_message.emit(result.message)
        self.limits_changed.emit()

def _preview() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)
    window = QWidget()
    window.setObjectName("Page")
    window.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    window.setWindowTitle("ГИС управления светофорами — Параметры и ограничения (проверка)")
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(SafetyScreen())
    window.resize(1240, 800)
    window.show()
    return app.exec()

if __name__ == "__main__":
    sys.exit(_preview())