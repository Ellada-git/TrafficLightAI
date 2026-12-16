from __future__ import annotations

import sys
from datetime import datetime, timedelta

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QStackedWidget,
    QTabBar,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from src.client.services.demo_data import (
    DecisionLogRow,
    EventFilter,
    EventRow,
    EventsProvider,
    MockDataProvider,
    StateChangeRow,
)
from src.client.ui.screens.object_screen import DECISION_STATUS, METHOD_LABELS
from src.client.ui.screens.overview_screen import (
    BADGE_ROLE,
    OBJECT_ID_ROLE,
    _item,
    _make_table,
)
from src.client.ui.theme import (
    CONTROL_STATE_BADGE,
    CONTROL_STATE_LABELS,
    SPACING_L,
    SPACING_M,
    SPACING_S,
    apply_theme,
)

REFRESH_INTERVAL_MS = 5000
ROW_KEY_ROLE = Qt.ItemDataRole.UserRole + 3

TAB_EVENTS = 0
TAB_DECISIONS = 1
TAB_STATES = 2
TAB_TITLES = ("События", "Решения и команды", "Смены состояния")

PERIODS = (("today", "Сегодня"), ("week", "Неделя"), ("month", "Месяц"))
SEVERITIES = (
    (None, "Любая"),
    ("INFO", "Информация"),
    ("WARNING", "Предупреждение"),
    ("CRITICAL", "Критично"),
)
SEVERITY_BADGE_LABELS = {"INFO": "Информация", "WARNING": "Предупреждение", "CRITICAL": "Критично"}
COMMAND_STATUS = {
    "SENT": ("Передана", "info"),
    "EXECUTED": ("Исполнена", "ok"),
    "FAILED": ("Не исполнена", "error"),
    "EXPIRED": ("Истёк срок", "warning"),
}
STATE_REASONS = {
    "DATA_FAILURE": "Недостоверные данные",
    "LINK_LOST": "Потеря связи с контроллером",
    "OPERATOR_TAKEOVER": "Перехват оператором",
    "OPERATOR_RETURN": "Возврат оператором",
    "ADMIN_SET": "Назначено администратором",
    "ADMIN_ADMISSION": "Допуск администратора",
    "ADMIN_REVOCATION": "Отзыв допуска",
}

NO_OBJECT = "—"


def period_start(key: str, now: datetime) -> datetime:
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if key == "week":
        return midnight - timedelta(days=6)
    if key == "month":
        return midnight - timedelta(days=29)
    return midnight

def format_moment(moment: datetime) -> str:
    return f"{moment:%d.%m %H:%M}"

def _bold(items: list) -> None:
    for item in items:
        font = item.font()
        font.setBold(True)
        item.setFont(font)

class EventsScreen(QWidget):
    data_updated = Signal(object)
    object_open_requested = Signal(int, str)
    events_acknowledged = Signal()
    status_message = Signal(str)

    def __init__(self, provider: EventsProvider | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._provider: EventsProvider = provider or MockDataProvider()
        self._tab = TAB_EVENTS
        self._signatures: dict[int, tuple] = {}
        self._pending_keys: dict[int, set] = {}

        self._build_ui()
        self._fill_object_combo()
        self._update_controls()

        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_INTERVAL_MS)
        self._timer.timeout.connect(self.refresh)
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        root.setSpacing(SPACING_S)

        title = QLabel("Уведомления и журнал")
        title.setObjectName("Title")
        subtitle = QLabel("События, решения системы и смены состояния светофорных объектов")
        subtitle.setObjectName("Subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        self._tab_bar = QTabBar()
        self._tab_bar.setExpanding(False)
        self._tab_bar.setDrawBase(False)
        for text in TAB_TITLES:
            self._tab_bar.addTab(text)
        self._tab_bar.currentChanged.connect(self._on_tab_changed)
        root.addSpacing(SPACING_S)
        root.addWidget(self._tab_bar)

        root.addWidget(self._build_filters())

        self._events_view, self._events_model = _make_table()
        self._events_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._decisions_view, self._decisions_model = _make_table()
        self._states_view, self._states_model = _make_table()
        self._views: tuple[QTableView, ...] = (self._events_view, self._decisions_view, self._states_view)
        self._models: tuple[QStandardItemModel, ...] = (
            self._events_model,
            self._decisions_model,
            self._states_model,
        )
        for view in self._views:
            view.selectionModel().selectionChanged.connect(self._update_controls)
            view.activated.connect(self._on_row_activated)

        self._empty_label = QLabel("За выбранный период записей нет.")
        self._empty_label.setProperty("role", "muted")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._stack = QStackedWidget()
        for view in self._views:
            self._stack.addWidget(view)
        self._stack.addWidget(self._empty_label)

        card = QFrame()
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(SPACING_M, SPACING_M, SPACING_M, SPACING_M)
        card_layout.setSpacing(SPACING_S)
        self._count_label = QLabel()
        self._count_label.setProperty("role", "muted")
        card_layout.addWidget(self._count_label)
        card_layout.addWidget(self._stack, 1)
        root.addWidget(card, 1)

        self._error_label = QLabel()
        self._error_label.setObjectName("ErrorLabel")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        root.addWidget(self._error_label)

        footer = QHBoxLayout()
        footer.setSpacing(SPACING_S)
        self._selection_label = QLabel()
        self._selection_label.setProperty("role", "muted")
        footer.addWidget(self._selection_label)
        footer.addStretch(1)
        self._open_button = QPushButton("Перейти к объекту")
        self._open_button.clicked.connect(self._on_open_clicked)
        self._ack_button = QPushButton("Принять выбранное")
        self._ack_button.setProperty("variant", "primary")
        self._ack_button.clicked.connect(self._on_acknowledge_clicked)
        footer.addWidget(self._open_button)
        footer.addWidget(self._ack_button)
        root.addLayout(footer)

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
        self._unacknowledged_box = QCheckBox("Только неподтверждённые")

        for caption, widget in (
            ("Период", self._period_combo),
            ("Объект", self._object_combo),
            ("Важность", self._severity_combo),
        ):
            label = QLabel(caption)
            label.setProperty("role", "muted")
            layout.addWidget(label)
            layout.addWidget(widget)
        layout.addWidget(self._unacknowledged_box)
        layout.addStretch(1)

        self._period_combo.currentIndexChanged.connect(self._on_filter_changed)
        self._object_combo.currentIndexChanged.connect(self._on_filter_changed)
        self._severity_combo.currentIndexChanged.connect(self._on_filter_changed)
        self._unacknowledged_box.toggled.connect(self._on_filter_changed)
        return panel

    def _fill_object_combo(self) -> None:
        self._object_combo.blockSignals(True)
        self._object_combo.clear()
        self._object_combo.addItem("Все объекты", None)
        try:
            options = self._provider.object_options()
        except Exception:  # noqa: BLE001 — ошибка отображается при обновлении таблицы
            options = ()
        for option in options:
            self._object_combo.addItem(option.name, option.object_id)
        self._object_combo.blockSignals(False)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh(force=True)
        self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def stop(self) -> None:
        self._timer.stop()

    def current_filter(self) -> EventFilter:
        period = self._period_combo.currentData() or "today"
        is_events = self._tab == TAB_EVENTS
        return EventFilter(
            date_from=period_start(period, datetime.now()),
            traffic_object_id=self._object_combo.currentData(),
            severity=self._severity_combo.currentData() if is_events else None,
            only_unacknowledged=self._unacknowledged_box.isChecked() if is_events else False,
        )

    def _on_tab_changed(self, index: int) -> None:
        self._tab = index
        self._stack.setCurrentIndex(index)
        self._update_controls()
        self.refresh(force=True)

    def _on_filter_changed(self, *_args) -> None:
        self.refresh(force=True)

    def refresh(self, force: bool = False) -> None:
        tab = self._tab
        try:
            event_filter = self.current_filter()
            if tab == TAB_EVENTS:
                rows: tuple = self._provider.list_events(event_filter)
            elif tab == TAB_DECISIONS:
                rows = self._provider.list_decision_log(event_filter)
            else:
                rows = self._provider.list_state_changes(event_filter)
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось получить данные журнала: {error}")
            return
        self._show_error(None)

        signature = tuple(rows)
        if not force and self._signatures.get(tab) == signature:
            return
        self._signatures[tab] = signature

        view, model = self._views[tab], self._models[tab]
        keep = self._selected_keys(tab) | self._pending_keys.pop(tab, set())
        scroll = view.verticalScrollBar().value()
        selection = view.selectionModel()
        selection.blockSignals(True)
        if tab == TAB_EVENTS:
            self._fill_events(rows)
        elif tab == TAB_DECISIONS:
            self._fill_decisions(rows)
        else:
            self._fill_states(rows)
        self._configure_header(tab)
        for position in range(model.rowCount()):
            if model.item(position, 0).data(ROW_KEY_ROLE) in keep:
                view.selectionModel().select(
                    model.index(position, 0),
                    selection.SelectionFlag.Select | selection.SelectionFlag.Rows,
                )
        selection.blockSignals(False)
        view.verticalScrollBar().setValue(scroll)

        self._count_label.setText(self._count_text(tab, len(rows)))
        self._stack.setCurrentIndex(tab if rows else len(self._views))
        self._update_controls()
        self.data_updated.emit(datetime.now())

    @staticmethod
    def _count_text(tab: int, count: int) -> str:
        if tab == TAB_EVENTS:
            return f"Событий: {count}"
        if tab == TAB_DECISIONS:
            return f"Решений: {count}"
        return f"Смен состояния: {count}"

    def _show_error(self, message: str | None) -> None:
        self._error_label.setVisible(bool(message))
        self._error_label.setText(message or "")

    def _selected_keys(self, tab: int) -> set:
        view, model = self._views[tab], self._models[tab]
        keys = set()
        for index in view.selectionModel().selectedRows():
            item = model.item(index.row(), 0)
            if item is not None:
                keys.add(item.data(ROW_KEY_ROLE))
        return keys

    def _configure_header(self, tab: int) -> None:
        stretch = {TAB_EVENTS: (2, 4), TAB_DECISIONS: (7,), TAB_STATES: (6,)}[tab]
        header = self._views[tab].horizontalHeader()
        for column in range(self._models[tab].columnCount()):
            mode = (
                QHeaderView.ResizeMode.Stretch
                if column in stretch
                else QHeaderView.ResizeMode.ResizeToContents
            )
            header.setSectionResizeMode(column, mode)

    def _fill_events(self, rows: tuple[EventRow, ...]) -> None:
        model = self._events_model
        model.clear()
        model.setHorizontalHeaderLabels(
            ["Время", "Важность", "Событие", "Объект", "Подробности", "Квитирование", "Принял"]
        )
        for row in rows:
            time_item = _item(format_moment(row.occurred_at))
            time_item.setData(row.event_log_id, ROW_KEY_ROLE)
            time_item.setData(row.traffic_object_id, OBJECT_ID_ROLE)

            severity = _item(SEVERITY_BADGE_LABELS.get(row.severity, row.severity))
            severity.setData(row.severity.lower(), BADGE_ROLE)

            name = _item(row.event_type_name)
            name.setToolTip(row.event_type_name)
            obj = _item(row.object_name or NO_OBJECT)
            details = _item(row.details or NO_OBJECT)
            details.setToolTip(row.details or "")

            status = _item("Принято" if row.is_acknowledged else "Не принято")
            status.setData("ok" if row.is_acknowledged else "attention", BADGE_ROLE)
            if row.is_acknowledged and row.acknowledged_at is not None:
                who = row.acknowledged_by_name or "—"
                accepted = _item(f"{who} · {format_moment(row.acknowledged_at)}")
            else:
                accepted = _item(NO_OBJECT)
            accepted.setToolTip(accepted.text())

            if not row.is_acknowledged:
                _bold([time_item, name, obj, details])
            model.appendRow([time_item, severity, name, obj, details, status, accepted])

    def _fill_decisions(self, rows: tuple[DecisionLogRow, ...]) -> None:
        model = self._decisions_model
        model.clear()
        model.setHorizontalHeaderLabels(
            [
                "Время",
                "Объект",
                "Метод",
                "Зелёный по фазам, с",
                "Статус решения",
                "Принял",
                "Команда контроллеру",
                "Примечание",
            ]
        )
        for row in rows:
            time_item = _item(format_moment(row.created_at))
            time_item.setData(row.control_decision_id, ROW_KEY_ROLE)
            time_item.setData(row.traffic_object_id, OBJECT_ID_ROLE)

            obj = _item(row.object_name)
            method = _item(METHOD_LABELS.get(row.control_method_code, row.control_method_code))
            phases = _item(row.phases_text)

            label, kind = DECISION_STATUS.get(
                row.decision_status_code, (row.decision_status_code, "neutral")
            )
            status = _item(label)
            status.setData(kind, BADGE_ROLE)

            decided = _item(row.decided_by_name)
            if row.command_status_code:
                command_label, command_kind = COMMAND_STATUS.get(
                    row.command_status_code, (row.command_status_code, "neutral")
                )
                command = _item(command_label)
                command.setData(command_kind, BADGE_ROLE)
            else:
                command = _item(NO_OBJECT)
            note = _item(row.note or NO_OBJECT)
            note.setToolTip(row.note or "")
            model.appendRow([time_item, obj, method, phases, status, decided, command, note])

    def _fill_states(self, rows: tuple[StateChangeRow, ...]) -> None:
        model = self._states_model
        model.clear()
        model.setHorizontalHeaderLabels(
            ["Время", "Объект", "Было", "Стало", "Причина", "Кто изменил", "Примечание"]
        )
        for row in rows:
            time_item = _item(format_moment(row.changed_at))
            time_item.setData(row.state_change_id, ROW_KEY_ROLE)
            time_item.setData(row.traffic_object_id, OBJECT_ID_ROLE)

            obj = _item(row.object_name)
            before = _item(CONTROL_STATE_LABELS.get(row.from_state_code, row.from_state_code))
            before.setData(CONTROL_STATE_BADGE.get(row.from_state_code, "neutral"), BADGE_ROLE)
            after = _item(CONTROL_STATE_LABELS.get(row.to_state_code, row.to_state_code))
            after.setData(CONTROL_STATE_BADGE.get(row.to_state_code, "neutral"), BADGE_ROLE)

            reason = _item(STATE_REASONS.get(row.reason_code, row.reason_code))
            author = _item(row.user_name)
            note = _item(row.note or NO_OBJECT)
            note.setToolTip(row.note or "")
            model.appendRow([time_item, obj, before, after, reason, author, note])

    def _selected_rows(self) -> list[int]:
        view = self._views[self._tab]
        return sorted(index.row() for index in view.selectionModel().selectedRows())

    def _selected_unacknowledged_ids(self) -> list[int]:
        if self._tab != TAB_EVENTS:
            return []
        ids = []
        for position in self._selected_rows():
            key_item = self._events_model.item(position, 0)
            status_item = self._events_model.item(position, 5)
            if key_item is None or status_item is None:
                continue
            if status_item.data(BADGE_ROLE) == "attention":
                ids.append(int(key_item.data(ROW_KEY_ROLE)))
        return ids

    def _selected_object(self) -> tuple[int, str] | None:
        rows = self._selected_rows()
        if not rows:
            return None
        model = self._models[self._tab]
        item = model.item(rows[0], 0)
        object_id = item.data(OBJECT_ID_ROLE) if item is not None else None
        if object_id is None:
            return None
        name_column = 3 if self._tab == TAB_EVENTS else 1
        name_item = model.item(rows[0], name_column)
        return int(object_id), name_item.text() if name_item is not None else ""

    def _update_controls(self, *_args) -> None:
        is_events = self._tab == TAB_EVENTS
        self._severity_combo.setEnabled(is_events)
        self._unacknowledged_box.setEnabled(is_events)

        selected = len(self._selected_rows())
        self._selection_label.setText(f"Выбрано строк: {selected}" if selected else "")
        self._ack_button.setVisible(is_events)
        self._ack_button.setEnabled(bool(self._selected_unacknowledged_ids()))
        self._open_button.setEnabled(self._selected_object() is not None)

    def _on_acknowledge_clicked(self) -> None:
        ids = self._selected_unacknowledged_ids()
        if not ids:
            return
        try:
            result = self._provider.acknowledge_events(tuple(ids))
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось принять события: {error}")
            return
        if not result.ok:
            self._show_error(result.message)
            return
        self._show_error(None)
        self._pending_keys[TAB_EVENTS] = set(ids)
        self.status_message.emit(result.message)
        self.refresh(force=True)
        self.events_acknowledged.emit()

    def _on_open_clicked(self) -> None:
        target = self._selected_object()
        if target is not None:
            self.object_open_requested.emit(*target)

    def _on_row_activated(self, _index) -> None:
        self._on_open_clicked()

def _preview() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)

    window = QWidget()
    window.setObjectName("Page")
    window.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    window.setWindowTitle("ГИС управления светофорами — Уведомления и журнал (проверка)")
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    screen = EventsScreen()
    screen.object_open_requested.connect(lambda object_id, name: print("Открыть объект:", object_id, name))
    layout.addWidget(screen)
    window.resize(1180, 720)
    window.show()
    return app.exec()

if __name__ == "__main__":
    sys.exit(_preview())