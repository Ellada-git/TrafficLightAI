from __future__ import annotations

import sys
from datetime import datetime, timedelta

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.client.services.demo_data import (
    AdmissionRow,
    AdmissionsProvider,
    EventFilter,
    MockDataProvider,
)
from src.client.ui.screens.events_screen import STATE_REASONS, format_moment
from src.client.ui.screens.overview_screen import BADGE_ROLE, OBJECT_ID_ROLE, _card, _item, _make_table
from src.client.ui.screens.users_screen import confirm_action
from src.client.ui.theme import (
    BADGES,
    CONTROL_STATE_BADGE,
    CONTROL_STATE_LABELS,
    SPACING_L,
    SPACING_M,
    SPACING_S,
    apply_theme,
    set_control_state_badge,
)

REFRESH_INTERVAL_MS = 10000
PANEL_WIDTH = 380
CENTER = Qt.AlignmentFlag.AlignCenter

def admission_badge(row: AdmissionRow) -> tuple[str, str]:
    if row.is_active:
        return "Допущен", "ok"
    if row.revoked_at is not None:
        return "Допуск отозван", "warning"
    return "Не допущен", "neutral"

class AdmissionsScreen(QWidget):
    data_updated = Signal(object)
    status_message = Signal(str)
    state_changed = Signal()

    def __init__(self, provider: AdmissionsProvider | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._provider: AdmissionsProvider = provider or MockDataProvider()
        self._rows: dict[int, AdmissionRow] = {}
        self._selected_id: int | None = None

        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        root.setSpacing(SPACING_S)
        title = QLabel("Режимы и допуск")
        title.setObjectName("Title")
        subtitle = QLabel("Допуск светофорных объектов к автоматизированному режиму управления")
        subtitle.setObjectName("Subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        self._table, self._model = _make_table()
        self._table.selectionModel().selectionChanged.connect(self._on_selected)
        top = QHBoxLayout()
        top.setSpacing(SPACING_M)
        top.addWidget(_card("Светофорные объекты", self._table), 1)
        top.addWidget(self._build_panel())

        self._changes_view, self._changes_model = _make_table()
        root.addSpacing(SPACING_S)
        root.addLayout(top, 3)
        root.addWidget(_card("Смены состояния", self._changes_view), 2)

    def _build_panel(self) -> QFrame:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING_S)

        self._object_label = QLabel("Выберите объект в таблице")
        self._object_label.setWordWrap(True)
        self._object_label.setStyleSheet("font-weight: 600;")
        self._state_label = QLabel()
        layout.addWidget(self._object_label)
        layout.addWidget(self._state_label, 0, Qt.AlignmentFlag.AlignLeft)

        criteria_title = QLabel("Критерии готовности")
        criteria_title.setProperty("role", "muted")
        layout.addSpacing(SPACING_S)
        layout.addWidget(criteria_title)
        self._coverage_label = QLabel()
        self._run_label = QLabel()
        self._admission_label = QLabel()
        for label in (self._coverage_label, self._run_label, self._admission_label):
            label.setWordWrap(True)
            layout.addWidget(label)

        layout.addStretch(1)
        self._error_label = QLabel()
        self._error_label.setObjectName("ErrorLabel")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        layout.addWidget(self._error_label)

        self._admit_button = QPushButton("Допустить к автоматизированному режиму")
        self._admit_button.setProperty("variant", "primary")
        self._admit_button.clicked.connect(self._on_admit)
        self._revoke_button = QPushButton("Отозвать допуск")
        self._revoke_button.setProperty("variant", "danger")
        self._revoke_button.clicked.connect(self._on_revoke)
        self._support_button = QPushButton("Установить режим поддержки решений")
        self._support_button.clicked.connect(self._on_set_support)
        for button in (self._admit_button, self._revoke_button, self._support_button):
            layout.addWidget(button)

        card = _card("Допуск", content)
        card.setFixedWidth(PANEL_WIDTH)
        return card

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()

    def refresh(self) -> None:
        try:
            rows = self._provider.list_admissions()
            changes = self._provider.list_state_changes(
                EventFilter(date_from=datetime.now() - timedelta(days=30), limit=50)
            )
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось получить данные: {error}")
            return
        self._rows = {row.object_id: row for row in rows}
        if self._selected_id is None and rows:
            self._selected_id = rows[0].object_id
        self._fill_objects(rows)
        self._fill_changes(changes)
        self._update_panel()
        self.data_updated.emit(datetime.now())

    def _fill_objects(self, rows: tuple[AdmissionRow, ...]) -> None:
        model = self._model
        selection = self._table.selectionModel()
        selection.blockSignals(True)
        model.clear()
        model.setHorizontalHeaderLabels(["Объект", "Состояние", "Покрытие", "Допуск"])
        for row in rows:
            name = _item(row.name)
            name.setData(row.object_id, OBJECT_ID_ROLE)
            name.setToolTip(row.name)
            state = _item(CONTROL_STATE_LABELS.get(row.control_state, row.control_state))
            state.setData(CONTROL_STATE_BADGE.get(row.control_state, "neutral"), BADGE_ROLE)
            cover = _item("✔" if row.is_covered else "✖")
            cover.setTextAlignment(CENTER)
            cover.setForeground(QBrush(QColor(BADGES["ok" if row.is_covered else "error"].fg)))
            cover.setToolTip("Объект в зоне покрытия" if row.is_covered else "Объект вне зоны покрытия системы")
            label, kind = admission_badge(row)
            admission = _item(label)
            admission.setData(kind, BADGE_ROLE)
            model.appendRow([name, state, cover, admission])
        header = self._table.horizontalHeader()
        for column in range(model.columnCount()):
            mode = QHeaderView.ResizeMode.Stretch if column == 0 else QHeaderView.ResizeMode.ResizeToContents
            header.setSectionResizeMode(column, mode)
        for position in range(model.rowCount()):
            if model.item(position, 0).data(OBJECT_ID_ROLE) == self._selected_id:
                self._table.selectRow(position)
        selection.blockSignals(False)

    def _fill_changes(self, changes) -> None:
        model = self._changes_model
        model.clear()
        model.setHorizontalHeaderLabels(["Время", "Объект", "Переход", "Причина"])
        for change in changes:
            before = CONTROL_STATE_LABELS.get(change.from_state_code, change.from_state_code)
            after = CONTROL_STATE_LABELS.get(change.to_state_code, change.to_state_code)
            reason = STATE_REASONS.get(change.reason_code, change.reason_code)
            model.appendRow([
                _item(format_moment(change.changed_at)),
                _item(change.object_name),
                _item(f"{before} → {after}"),
                _item(reason),
            ])
        header = self._changes_view.horizontalHeader()
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for column in (0, 1, 2):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)

    def _show_error(self, message: str | None) -> None:
        self._error_label.setText(message or "")
        self._error_label.setVisible(bool(message))

    @staticmethod
    def _criterion(ok: bool, text: str) -> str:
        return f"{'✔' if ok else '✖'}  {text}"

    def _update_panel(self) -> None:
        row = self._rows.get(self._selected_id) if self._selected_id is not None else None
        for button in (self._admit_button, self._revoke_button, self._support_button):
            button.setEnabled(row is not None)
        if row is None:
            return
        self._object_label.setText(row.name)
        set_control_state_badge(
            self._state_label, row.control_state, CONTROL_STATE_LABELS.get(row.control_state)
        )
        self._coverage_label.setText(self._criterion(
            row.is_covered, "Объект управляем (в зоне покрытия системы)" if row.is_covered
            else "Объект вне зоны покрытия системы",
        ))
        self._run_label.setText(self._criterion(
            row.run_id is not None,
            f"Завершён запуск оценки в SUMO № {row.run_id} от {format_moment(row.run_finished_at)}"
            if row.run_id is not None else "Нет завершённого запуска оценки в SUMO",
        ))
        label, _kind = admission_badge(row)
        if row.is_active:
            text = f"{label}: {row.admitted_by_name}, {format_moment(row.admitted_at)}"
        elif row.revoked_at is not None:
            text = f"{label}: {format_moment(row.revoked_at)}"
        else:
            text = label
        self._admission_label.setText(f"Допуск: {text}")
        self._admit_button.setEnabled(row.is_ready and not row.is_active)
        self._revoke_button.setEnabled(row.is_active)
        self._support_button.setEnabled(row.is_covered and row.control_state != "DECISION_SUPPORT")

    def _on_selected(self, *_args) -> None:
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return
        self._selected_id = self._model.item(rows[0].row(), 0).data(OBJECT_ID_ROLE)
        self._show_error(None)
        self._update_panel()

    def _run(self, action) -> None:
        if self._selected_id is None:
            return
        try:
            result = action(self._selected_id)
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось выполнить действие: {error}")
            return
        if not result.ok:
            self._show_error(result.message)
            self.refresh()
            return
        self._show_error(None)
        self.refresh()
        self.status_message.emit(result.message)
        self.state_changed.emit()

    def _selected_name(self) -> str:
        row = self._rows.get(self._selected_id) if self._selected_id is not None else None
        return row.name if row else ""

    def _on_admit(self) -> None:
        if confirm_action(
            self, "Допуск к автоматизированному режиму",
            f"Допустить объект «{self._selected_name()}» к автоматизированному режиму?\n\n"
            "Система будет передавать решения контроллеру без подтверждения оператора.",
            "Допустить",
        ):
            self._run(self._provider.admit_object)

    def _on_revoke(self) -> None:
        if confirm_action(
            self, "Отзыв допуска",
            f"Отозвать допуск объекта «{self._selected_name()}»?\n\n"
            "Объект вернётся в режим поддержки принятия решений.",
            "Отозвать",
        ):
            self._run(self._provider.revoke_admission)

    def _on_set_support(self) -> None:
        self._run(self._provider.set_decision_support)

def _preview() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)
    window = QWidget()
    window.setObjectName("Page")
    window.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    window.setWindowTitle("ГИС управления светофорами — Режимы и допуск (проверка)")
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(AdmissionsScreen())
    window.resize(1180, 760)
    window.show()
    return app.exec()

if __name__ == "__main__":
    sys.exit(_preview())