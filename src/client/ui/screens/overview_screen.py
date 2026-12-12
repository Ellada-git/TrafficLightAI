from __future__ import annotations

import sys
from datetime import datetime

from PySide6.QtCore import QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QStyle,
    QStyleOptionViewItem,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from src.client.services.demo_data import (
    MockDataProvider,
    NotificationRow,
    ObjectRow,
    OverviewProvider,
)
from src.client.ui.charts import NetworkLoadMap, WaitTimeChart
from src.client.ui.theme import (
    BADGES,
    CONTROL_STATE_BADGE,
    CONTROL_STATE_LABELS,
    FONT_SIZE_SMALL,
    GRID,
    SPACING_L,
    SPACING_M,
    SPACING_S,
    SelectionStripeDelegate,
    apply_theme,
)

REFRESH_INTERVAL_MS = 5000
ROW_HEIGHT = GRID * 4

BADGE_ROLE = Qt.ItemDataRole.UserRole + 1
OBJECT_ID_ROLE = Qt.ItemDataRole.UserRole + 2

SEVERITY_LABELS = {"info": "Инфо", "warning": "Внимание", "critical": "Критично"}


class BadgeDelegate(SelectionStripeDelegate):
    PADDING_X = 8

    def _badge_font(self, base: QFont) -> QFont:
        font = QFont(base)
        font.setPointSizeF(FONT_SIZE_SMALL)
        font.setBold(True)
        return font

    def _badge_text(self, kind: str, index) -> str:
        return f"{BADGES[kind].icon} {index.data(Qt.ItemDataRole.DisplayRole)}"

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        size = super().sizeHint(option, index)
        kind = index.data(BADGE_ROLE)
        if kind in BADGES:
            metrics = QFontMetrics(self._badge_font(option.font))
            width = metrics.horizontalAdvance(self._badge_text(kind, index)) + 2 * self.PADDING_X
            size.setWidth(width + 2 * SPACING_S + 4)
        size.setHeight(max(size.height(), ROW_HEIGHT))
        return size

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        kind = index.data(BADGE_ROLE)
        if kind not in BADGES:
            super().paint(painter, option, index)
            return

        options = QStyleOptionViewItem(option)
        self.initStyleOption(options, index)
        options.text = ""
        widget = option.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, options, painter, widget)

        badge = BADGES[kind]
        font = self._badge_font(option.font)
        metrics = QFontMetrics(font)
        available = option.rect.width() - 2 * SPACING_S - 2 * self.PADDING_X
        text = metrics.elidedText(self._badge_text(kind, index), Qt.TextElideMode.ElideRight, max(available, 10))
        width = metrics.horizontalAdvance(text) + 2 * self.PADDING_X
        height = metrics.height() + 6
        rect = QRectF(
            option.rect.left() + SPACING_S,
            option.rect.top() + (option.rect.height() - height) / 2,
            width,
            height,
        )

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(badge.border), 1))
        painter.setBrush(QColor(badge.bg))
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
        painter.setPen(QColor(badge.fg))
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

def _item(text: str) -> QStandardItem:
    item = QStandardItem(text)
    item.setEditable(False)
    return item

def _make_table() -> tuple[QTableView, QStandardItemModel]:
    model = QStandardItemModel()
    view = QTableView()
    view.setModel(model)
    view.setItemDelegate(BadgeDelegate(view))
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    view.setShowGrid(False)
    view.setWordWrap(False)
    view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    view.verticalHeader().setVisible(False)
    view.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
    view.horizontalHeader().setHighlightSections(False)
    view.horizontalHeader().setStretchLastSection(False)
    view.setStyleSheet("QTableView { border: none; }")
    return view, model

def _card(title: str, content: QWidget, subtitle: str | None = None,
          footer: QWidget | None = None) -> QFrame:
    card = QFrame()
    card.setObjectName("Card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(SPACING_M, SPACING_M, SPACING_M, SPACING_M)
    layout.setSpacing(SPACING_S)

    header = QHBoxLayout()
    header.setSpacing(SPACING_S)
    title_label = QLabel(title)
    title_label.setStyleSheet("font-weight: 600;")
    header.addWidget(title_label)
    if subtitle:
        subtitle_label = QLabel(subtitle)
        subtitle_label.setProperty("role", "muted")
        header.addWidget(subtitle_label)
    header.addStretch(1)

    layout.addLayout(header)
    layout.addWidget(content, 1)
    if footer is not None:
        layout.addWidget(footer)
    return card

class OverviewScreen(QWidget):
    data_updated = Signal(object)
    unread_changed = Signal(int)
    open_notifications_requested = Signal()
    object_open_requested = Signal(int, str)

    def __init__(self, provider: OverviewProvider | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._provider: OverviewProvider = provider or MockDataProvider()
        self._selected_object_id: int | None = None

        self._build_ui()

        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_INTERVAL_MS)
        self._timer.timeout.connect(self.refresh)
        self.refresh()
        self._timer.start()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        root.setSpacing(SPACING_S)

        title = QLabel("Обстановка")
        title.setObjectName("Title")
        subtitle = QLabel("Светофорные объекты зоны ответственности оператора")
        subtitle.setObjectName("Subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        self._objects_view, self._objects_model = _make_table()
        self._objects_view.selectionModel().selectionChanged.connect(self._on_object_selected)
        self._objects_view.activated.connect(self._on_object_activated)

        self._network_map = NetworkLoadMap()

        self._notifications_view, self._notifications_model = _make_table()
        all_button = QPushButton("Все уведомления →")
        all_button.clicked.connect(self.open_notifications_requested.emit)
        footer = QWidget()
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.addStretch(1)
        footer_layout.addWidget(all_button)

        self._wait_chart = WaitTimeChart()

        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACING_M)
        grid.setVerticalSpacing(SPACING_M)
        grid.addWidget(_card("Светофорные объекты", self._objects_view), 0, 0)
        grid.addWidget(_card("Загруженность сети", self._network_map), 0, 1)
        grid.addWidget(_card("Уведомления", self._notifications_view, footer=footer), 1, 0)
        grid.addWidget(
            _card("Среднее время ожидания", self._wait_chart, subtitle="за последние 6 часов, с"),
            1, 1,
        )
        grid.setColumnStretch(0, 5)
        grid.setColumnStretch(1, 3)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)

        root.addSpacing(SPACING_S)
        root.addLayout(grid, 1)

    def refresh(self) -> None:
        snapshot = self._provider.snapshot()
        self._fill_objects(snapshot.objects)
        self._network_map.set_network(snapshot.network)
        self._network_map.set_selected(self._selected_object_id)
        self._fill_notifications(snapshot.notifications)
        self._wait_chart.set_data(snapshot.wait_labels, snapshot.wait_series)
        self.unread_changed.emit(snapshot.unread_count)
        self.data_updated.emit(snapshot.updated_at)

    def stop(self) -> None:
        self._timer.stop()

    def _fill_objects(self, rows: tuple[ObjectRow, ...]) -> None:
        if self._selected_object_id is None and rows:
            self._selected_object_id = rows[0].object_id

        model = self._objects_model
        model.clear()
        model.setHorizontalHeaderLabels(
            ["Объект", "Состояние", "Данные", "Очередь, м", "Статус решения"]
        )
        for row in rows:
            name = _item(row.name)
            name.setData(row.object_id, OBJECT_ID_ROLE)
            name.setToolTip(row.name)

            state = _item(CONTROL_STATE_LABELS.get(row.control_state, row.control_state))
            state.setData(CONTROL_STATE_BADGE.get(row.control_state, "neutral"), BADGE_ROLE)

            badge = BADGES["ok" if row.data_ok else "error"]
            data = _item("✔" if row.data_ok else "✖")
            data.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            data.setForeground(QBrush(QColor(badge.fg)))
            data.setToolTip("Данные достоверны" if row.data_ok else "Данные недостоверны или отсутствуют")

            queue = _item("—" if row.queue_m is None else f"{row.queue_m:.0f}")
            queue.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

            decision = _item(row.decision_status)
            decision.setToolTip(row.decision_status)
            model.appendRow([name, state, data, queue, decision])

        header = self._objects_view.horizontalHeader()
        for column in range(model.columnCount()):
            stretch = column in (0, 4)
            header.setSectionResizeMode(
                column,
                QHeaderView.ResizeMode.Stretch if stretch else QHeaderView.ResizeMode.ResizeToContents,
            )

        selection = self._objects_view.selectionModel()
        selection.blockSignals(True)
        for position in range(model.rowCount()):
            if model.item(position, 0).data(OBJECT_ID_ROLE) == self._selected_object_id:
                self._objects_view.selectRow(position)
                break
        selection.blockSignals(False)

    def _fill_notifications(self, rows: tuple[NotificationRow, ...]) -> None:
        model = self._notifications_model
        model.clear()
        model.setHorizontalHeaderLabels(["Время", "Важность", "Событие", "Объект"])
        for row in rows:
            time_item = _item(f"{row.occurred_at:%H:%M}")
            severity = _item(SEVERITY_LABELS.get(row.severity, row.severity))
            severity.setData(row.severity, BADGE_ROLE)
            event = _item(row.event)
            obj = _item(row.object_name)
            if not row.is_read:
                for item in (time_item, event, obj):
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
            model.appendRow([time_item, severity, event, obj])

        header = self._notifications_view.horizontalHeader()
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for column in (0, 1, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)

    def _on_object_activated(self, index) -> None:
        item = self._objects_model.item(index.row(), 0)
        if item is None:
            return
        object_id = item.data(OBJECT_ID_ROLE)
        if object_id is not None:
            self.object_open_requested.emit(int(object_id), item.text())

    def _on_object_selected(self, *_args) -> None:
        indexes = self._objects_view.selectionModel().selectedRows()
        if not indexes:
            return
        item = self._objects_model.item(indexes[0].row(), 0)
        self._selected_object_id = item.data(OBJECT_ID_ROLE)
        self._network_map.set_selected(self._selected_object_id)

def _preview() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)

    window = QWidget()
    window.setObjectName("Page")
    window.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    window.setWindowTitle("ГИС управления светофорами — Обстановка (проверка)")
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(OverviewScreen())
    window.resize(1100, 720)
    window.show()
    return app.exec()

if __name__ == "__main__":
    sys.exit(_preview())