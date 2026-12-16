from __future__ import annotations

import sys
from datetime import date, datetime

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDateEdit,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.client.services.demo_data import (
    REPORT_DECISIONS,
    REPORT_MODES,
    REPORT_QUEUES,
    MockDataProvider,
    ObjectOption,
    ReportKpi,
    ReportParams,
    ReportResult,
    ReportsProvider,
)
from src.client.ui.charts import WaitTimeChart
from src.client.ui.screens.overview_screen import _card, _item, _make_table
from src.client.ui.theme import SPACING_L, SPACING_M, SPACING_S, apply_theme

PANEL_WIDTH = 280
LETTERS = "АБВГДЕЖИКЛМН"
METRIC_TITLES = (
    (REPORT_QUEUES, "Очереди"),
    (REPORT_DECISIONS, "Решения"),
    (REPORT_MODES, "Режимы"),
)
DASH = "—"
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter

def _number(value: float | None, suffix: str = "") -> str:
    if value is None:
        return DASH
    text = f"{value:.0f}" if abs(value - round(value)) < 0.05 else f"{value:.1f}".replace(".", ",")
    return f"{text}{suffix}"

def _pair(first: int | None, second: int | None) -> str:
    if first is None or second is None:
        return DASH
    return f"{first} / {second}"

def kpi_values(kpi: ReportKpi) -> tuple[str, str, str, str]:
    return (
        _number(kpi.avg_wait_s, " с"),
        _number(kpi.max_queue_m, " м"),
        _pair(kpi.accepted, kpi.rejected),
        str(kpi.critical_events),
    )

class ReportsScreen(QWidget):
    data_updated = Signal(object)
    status_message = Signal(str)

    def __init__(self, provider: ReportsProvider | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._provider: ReportsProvider = provider or MockDataProvider()
        self._options: tuple[ObjectOption, ...] = ()
        self._object_boxes: dict[int, QCheckBox] = {}
        self._metric_boxes: dict[str, QCheckBox] = {}
        self._kpi_labels: list[QLabel] = []

        self._build_ui()
        self._load_options()
        self.build_report()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        root.setSpacing(SPACING_S)
        title = QLabel("Отчёты")
        title.setObjectName("Title")
        subtitle = QLabel("Сводные показатели работы светофорных объектов за период")
        subtitle.setObjectName("Subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        body = QHBoxLayout()
        body.setSpacing(SPACING_M)
        body.addWidget(self._build_params_panel())
        body.addLayout(self._build_results(), 1)
        root.addSpacing(SPACING_S)
        root.addLayout(body, 1)

    def _build_params_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("Card")
        panel.setFixedWidth(PANEL_WIDTH)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(SPACING_M, SPACING_M, SPACING_M, SPACING_M)
        layout.setSpacing(SPACING_S)

        heading = QLabel("Параметры отчёта")
        heading.setStyleSheet("font-weight: 600;")
        layout.addWidget(heading)

        today = QDate.currentDate()
        self._from_edit = self._make_date_edit(today)
        self._to_edit = self._make_date_edit(today)
        for caption, edit in (("Период с", self._from_edit), ("по", self._to_edit)):
            row = QHBoxLayout()
            label = QLabel(caption)
            label.setProperty("role", "muted")
            label.setFixedWidth(64)
            row.addWidget(label)
            row.addWidget(edit, 1)
            layout.addLayout(row)

        layout.addSpacing(SPACING_S)
        objects_title = QLabel("Объекты")
        objects_title.setStyleSheet("font-weight: 600;")
        layout.addWidget(objects_title)
        self._objects_layout = QVBoxLayout()
        self._objects_layout.setSpacing(SPACING_S)
        layout.addLayout(self._objects_layout)

        layout.addSpacing(SPACING_S)
        metrics_title = QLabel("Показатели")
        metrics_title.setStyleSheet("font-weight: 600;")
        layout.addWidget(metrics_title)
        for code, text in METRIC_TITLES:
            box = QCheckBox(text)
            box.setChecked(True)
            layout.addWidget(box)
            self._metric_boxes[code] = box

        layout.addStretch(1)
        self._error_label = QLabel()
        self._error_label.setObjectName("ErrorLabel")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        layout.addWidget(self._error_label)

        self._build_button = QPushButton("Сформировать отчёт")
        self._build_button.setProperty("variant", "primary")
        self._build_button.clicked.connect(self.build_report)
        layout.addWidget(self._build_button)
        return panel

    @staticmethod
    def _make_date_edit(value: QDate) -> QDateEdit:
        edit = QDateEdit(value)
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("dd.MM.yyyy")
        edit.setMaximumDate(value)
        return edit

    def _build_results(self) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(SPACING_M)

        cards = QHBoxLayout()
        cards.setSpacing(SPACING_M)
        for caption in (
            "Среднее время ожидания",
            "Максимальная очередь",
            "Решений принято / отклонено",
            "Критичных событий",
        ):
            frame = QFrame()
            frame.setObjectName("Card")
            inner = QVBoxLayout(frame)
            inner.setContentsMargins(SPACING_M, SPACING_S, SPACING_M, SPACING_S)
            inner.setSpacing(0)
            caption_label = QLabel(caption)
            caption_label.setProperty("role", "muted")
            value_label = QLabel(DASH)
            value_label.setStyleSheet("font-size: 20pt; font-weight: 600;")
            inner.addWidget(caption_label)
            inner.addWidget(value_label)
            cards.addWidget(frame, 1)
            self._kpi_labels.append(value_label)
        column.addLayout(cards)

        self._chart = WaitTimeChart()
        self._chart_card = _card("Среднее время ожидания по часам", self._chart, subtitle="с, по часам суток")
        self._table_view, self._table_model = _make_table()
        self._table_card = _card("По объектам", self._table_view)
        grid = QGridLayout()
        grid.setVerticalSpacing(SPACING_M)
        grid.addWidget(self._chart_card, 0, 0)
        grid.addWidget(self._table_card, 1, 0)
        grid.setRowStretch(0, 5)
        grid.setRowStretch(1, 4)
        column.addLayout(grid, 1)
        return column

    def _load_options(self) -> None:
        try:
            self._options = self._provider.object_options()
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось получить список объектов: {error}")
            return
        for index, option in enumerate(self._options):
            letter = LETTERS[index] if index < len(LETTERS) else str(index + 1)
            box = QCheckBox(f"{letter} — {option.short_name}")
            box.setToolTip(option.name)
            box.setChecked(True)
            self._objects_layout.addWidget(box)
            self._object_boxes[option.object_id] = box

    def _show_error(self, message: str | None) -> None:
        self._error_label.setText(message or "")
        self._error_label.setVisible(bool(message))

    def current_params(self) -> ReportParams:
        return ReportParams(
            date_from=self._from_edit.date().toPython(),
            date_to=self._to_edit.date().toPython(),
            object_ids=tuple(oid for oid, box in self._object_boxes.items() if box.isChecked()),
            metrics=tuple(code for code, box in self._metric_boxes.items() if box.isChecked()),
        )

    def validate(self, params: ReportParams) -> str | None:
        if params.date_from > params.date_to:
            return "Дата начала периода позднее даты окончания."
        if params.date_to > date.today():
            return "Период не может заканчиваться в будущем."
        if not params.object_ids:
            return "Выберите хотя бы один объект."
        if not params.metrics:
            return "Выберите хотя бы один показатель."
        return None

    def build_report(self) -> None:
        params = self.current_params()
        problem = self.validate(params)
        if problem:
            self._show_error(problem)
            return
        try:
            result = self._provider.build_report(params)
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось сформировать отчёт: {error}")
            return
        self._show_error(None)
        self._show_result(result)
        self.status_message.emit(f"Отчёт сформирован в {result.generated_at:%H:%M:%S}")
        self.data_updated.emit(datetime.now())

    def _show_result(self, result: ReportResult) -> None:
        for label, text in zip(self._kpi_labels, kpi_values(result.kpi)):
            label.setText(text)
        self._chart.set_data(result.hour_labels, result.wait_series)
        self._fill_table(result)

    def _fill_table(self, result: ReportResult) -> None:
        metrics = set(result.params.metrics)
        columns: list[tuple[str, callable]] = [("Объект", lambda r: r.short_name)]
        columns.append(("Среднее ожидание, с", lambda r: _number(r.avg_wait_s)))
        if REPORT_QUEUES in metrics:
            columns.append(("Макс. очередь, м", lambda r: _number(r.max_queue_m)))
        if REPORT_DECISIONS in metrics:
            columns.append(("Принято", lambda r: _number(r.accepted)))
            columns.append(("Отклонено", lambda r: _number(r.rejected)))
        if REPORT_MODES in metrics:
            columns.append(("Доля автоматизации, %", lambda r: _number(r.auto_share_pct)))

        model = self._table_model
        model.clear()
        model.setHorizontalHeaderLabels([title for title, _ in columns])
        for row in result.rows:
            items = []
            for position, (_title, getter) in enumerate(columns):
                item = _item(getter(row))
                if position == 0:
                    item.setToolTip(row.name)
                else:
                    item.setTextAlignment(RIGHT)
                items.append(item)
            model.appendRow(items)

        header = self._table_view.horizontalHeader()
        for column in range(model.columnCount()):
            last = column == model.columnCount() - 1
            mode = QHeaderView.ResizeMode.Stretch if last else QHeaderView.ResizeMode.ResizeToContents
            header.setSectionResizeMode(column, mode)

def _preview() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)
    window = QWidget()
    window.setObjectName("Page")
    window.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    window.setWindowTitle("ГИС управления светофорами — Отчёты (проверка)")
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(ReportsScreen())
    window.resize(1180, 720)
    window.show()
    return app.exec()

if __name__ == "__main__":
    sys.exit(_preview())