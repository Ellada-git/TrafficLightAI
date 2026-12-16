from __future__ import annotations

import sys
from datetime import datetime

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from src.client.services.demo_data import EventFilter
from src.client.services.research_data import (
    AUDIT_ENTITIES,
    AuditFilter,
    AuditProvider,
    ResearchMockProvider,
)
from src.client.ui.screens.events_screen import (
    PERIODS,
    SEVERITIES,
    SEVERITY_BADGE_LABELS,
    format_moment,
    period_start,
)
from src.client.ui.screens.overview_screen import BADGE_ROLE, _card, _item, _make_table
from src.client.ui.theme import SPACING_L, SPACING_M, SPACING_S, apply_theme

REFRESH_INTERVAL_MS = 10000
TAB_EVENTS, TAB_AUDIT = 0, 1
DASH = "—"

class AuditScreen(QWidget):
    data_updated = Signal(object)

    def __init__(self, provider: AuditProvider | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._provider: AuditProvider = provider or ResearchMockProvider()
        self._tab = TAB_EVENTS

        self._build_ui()
        self._fill_object_combo()
        self._update_filters()
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_INTERVAL_MS)
        self._timer.timeout.connect(self.refresh)
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        root.setSpacing(SPACING_S)
        title = QLabel("Журнал и аудит")
        title.setObjectName("Title")
        subtitle = QLabel("Журнал событий системы и история изменений параметров, учётных записей и допусков")
        subtitle.setObjectName("Subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        self._tab_bar = QTabBar()
        self._tab_bar.setExpanding(False)
        self._tab_bar.setDrawBase(False)
        self._tab_bar.addTab("Журнал событий")
        self._tab_bar.addTab("История аудита")
        self._tab_bar.currentChanged.connect(self._on_tab_changed)
        root.addSpacing(SPACING_S)
        root.addWidget(self._tab_bar)
        root.addWidget(self._build_filters())

        self._events_view, self._events_model = _make_table()
        self._audit_view, self._audit_model = _make_table()
        self._stack = QStackedWidget()
        self._stack.addWidget(self._events_view)
        self._stack.addWidget(self._audit_view)
        self._empty_label = QLabel("За выбранный период записей нет.")
        self._empty_label.setProperty("role", "muted")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._stack.addWidget(self._empty_label)

        self._count_label = QLabel()
        self._count_label.setProperty("role", "muted")
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(SPACING_S)
        body_layout.addWidget(self._count_label)
        body_layout.addWidget(self._stack, 1)
        root.addWidget(_card("Записи", body), 1)

        self._error_label = QLabel()
        self._error_label.setObjectName("ErrorLabel")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        root.addWidget(self._error_label)

    def _build_filters(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("Card")
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(SPACING_M, SPACING_S, SPACING_M, SPACING_S)
        layout.setSpacing(SPACING_M)

        self._period_combo = QComboBox()
        for key, text in PERIODS:
            self._period_combo.addItem(text, key)
        self._object_combo = QComboBox()
        self._severity_combo = QComboBox()
        for code, text in SEVERITIES:
            self._severity_combo.addItem(text, code)
        self._entity_combo = QComboBox()
        self._entity_combo.addItem("Все разделы", None)
        for code, text in AUDIT_ENTITIES.items():
            self._entity_combo.addItem(text, code)

        self._captions: dict[QComboBox, QLabel] = {}
        for caption, combo in (
            ("Период", self._period_combo),
            ("Объект", self._object_combo),
            ("Важность", self._severity_combo),
            ("Раздел", self._entity_combo),
        ):
            label = QLabel(caption)
            label.setProperty("role", "muted")
            layout.addWidget(label)
            layout.addWidget(combo)
            self._captions[combo] = label
            combo.currentIndexChanged.connect(self._on_filter_changed)
        layout.addStretch(1)
        return panel

    def _fill_object_combo(self) -> None:
        self._object_combo.blockSignals(True)
        self._object_combo.clear()
        self._object_combo.addItem("Все объекты", None)
        try:
            options = self._provider.object_options()
        except Exception:  # noqa: BLE001
            options = ()
        for option in options:
            self._object_combo.addItem(option.name, option.object_id)
        self._object_combo.blockSignals(False)

    def _update_filters(self) -> None:
        is_events = self._tab == TAB_EVENTS
        for combo in (self._object_combo, self._severity_combo):
            combo.setVisible(is_events)
            self._captions[combo].setVisible(is_events)
        self._entity_combo.setVisible(not is_events)
        self._captions[self._entity_combo].setVisible(not is_events)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()
        self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def stop(self) -> None:
        self._timer.stop()

    def _on_tab_changed(self, index: int) -> None:
        self._tab = index
        self._update_filters()
        self.refresh()

    def _on_filter_changed(self, *_args) -> None:
        self.refresh()

    def refresh(self) -> None:
        since = period_start(self._period_combo.currentData() or "today", datetime.now())
        try:
            if self._tab == TAB_EVENTS:
                rows = self._provider.list_events(EventFilter(
                    date_from=since,
                    traffic_object_id=self._object_combo.currentData(),
                    severity=self._severity_combo.currentData(),
                ))
            else:
                rows = self._provider.list_audit(AuditFilter(date_from=since, entity_name=self._entity_combo.currentData()))
        except Exception as error:  # noqa: BLE001
            self._error_label.setText(f"Не удалось получить данные журнала: {error}")
            self._error_label.setVisible(True)
            return
        self._error_label.setVisible(False)
        if self._tab == TAB_EVENTS:
            self._fill_events(rows)
            self._count_label.setText(f"Событий: {len(rows)}")
        else:
            self._fill_audit(rows)
            self._count_label.setText(f"Записей аудита: {len(rows)}")
        self._stack.setCurrentIndex(self._tab if rows else 2)
        self.data_updated.emit(datetime.now())

    def _fill_events(self, rows) -> None:
        model = self._events_model
        scroll = self._events_view.verticalScrollBar().value()
        model.clear()
        model.setHorizontalHeaderLabels(["Время", "Важность", "Событие", "Объект", "Подробности"])
        for row in rows:
            severity = _item(SEVERITY_BADGE_LABELS.get(row.severity, row.severity))
            severity.setData(row.severity.lower(), BADGE_ROLE)
            details = _item(row.details or DASH)
            details.setToolTip(row.details or "")
            model.appendRow([
                _item(format_moment(row.occurred_at)), severity, _item(row.event_type_name),
                _item(row.object_name or DASH), details,
            ])
        header = self._events_view.horizontalHeader()
        for column in range(model.columnCount()):
            mode = QHeaderView.ResizeMode.Stretch if column == 4 else QHeaderView.ResizeMode.ResizeToContents
            header.setSectionResizeMode(column, mode)
        self._events_view.verticalScrollBar().setValue(scroll)

    def _fill_audit(self, rows) -> None:
        model = self._audit_model
        scroll = self._audit_view.verticalScrollBar().value()
        model.clear()
        model.setHorizontalHeaderLabels(["Время", "Пользователь", "Раздел", "Объект", "Параметр", "Было", "Стало"])
        for row in rows:
            cells = [
                _item(format_moment(row.changed_at)),
                _item(row.user_name),
                _item(AUDIT_ENTITIES.get(row.entity_name, row.entity_name)),
                _item(row.entity_key),
                _item(row.attribute_name),
                _item(row.old_value or DASH),
                _item(row.new_value or DASH),
            ]
            for cell in cells[5:]:
                cell.setToolTip(cell.text())
            model.appendRow(cells)
        header = self._audit_view.horizontalHeader()
        for column in range(model.columnCount()):
            mode = QHeaderView.ResizeMode.Stretch if column == 4 else QHeaderView.ResizeMode.ResizeToContents
            header.setSectionResizeMode(column, mode)
        self._audit_view.verticalScrollBar().setValue(scroll)

def _preview() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)
    window = QWidget()
    window.setObjectName("Page")
    window.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    window.setWindowTitle("ГИС управления светофорами — Журнал и аудит (проверка)")
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(AuditScreen())
    window.resize(1180, 720)
    window.show()
    return app.exec()

if __name__ == "__main__":
    sys.exit(_preview())