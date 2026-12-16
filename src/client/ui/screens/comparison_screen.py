from __future__ import annotations

import sys
from datetime import datetime

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

from src.client.services.research_data import (
    ComparisonProvider,
    ComparisonResult,
    ComparisonRow,
    ResearchMockProvider,
)
from src.client.ui.charts import WaitTimeChart
from src.client.ui.screens.object_screen import METHOD_LABELS
from src.client.ui.screens.overview_screen import _card, _item, _make_table
from src.client.ui.theme import SPACING_L, SPACING_M, SPACING_S, apply_theme

REFRESH_INTERVAL_MS = 10_000
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
DASH = "—"
BEST_MARK = "✔ "

# (атрибут, заголовок, формат, меньше — лучше)
COLUMNS = (
    ("avg_wait_s", "Ожидание, с", "{:.1f}", True),
    ("max_queue_m", "Макс. очередь, м", "{:.0f}", True),
    ("mean_speed_kmh", "Скорость, км/ч", "{:.1f}", False),
    ("throughput_vph", "Пропускная способность, ТС/ч", "{:.0f}", False),
)


def best_methods(rows: tuple[ComparisonRow, ...]) -> dict[str, str]:
    result: dict[str, str] = {}
    if len(rows) < 2:
        return result
    for attr, _title, _fmt, lower_is_better in COLUMNS:
        values = [(getattr(r, attr), r.control_method_code) for r in rows if getattr(r, attr) is not None]
        if len(values) >= 2:
            pick = min(values) if lower_is_better else max(values)
            result[attr] = pick[1]
    return result

def format_delta(value: float | None) -> str:
    if value is None:
        return DASH
    return f"{value:+.1f} %".replace(".", ",").replace("-", "−")

class ComparisonScreen(QWidget):
    data_updated = Signal(object)

    def __init__(self, provider: ComparisonProvider | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._provider: ComparisonProvider = provider or ResearchMockProvider()
        self._build_ui()
        self._load_scenarios()
        self.refresh()
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_INTERVAL_MS)
        self._timer.timeout.connect(self.refresh)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        root.setSpacing(SPACING_S)
        title = QLabel("Сравнение методов")
        title.setObjectName("Title")
        subtitle = QLabel("Классическая программа, ASCT и Deep Q-Learning на одном сценарии (по запускам оценки)")
        subtitle.setObjectName("Subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        bar = QHBoxLayout()
        bar.setSpacing(SPACING_M)
        caption = QLabel("Сценарий")
        caption.setProperty("role", "muted")
        self._scenario_combo = QComboBox()
        self._scenario_combo.setMinimumWidth(320)
        self._scenario_combo.currentIndexChanged.connect(self.refresh)
        bar.addWidget(caption)
        bar.addWidget(self._scenario_combo)
        bar.addStretch(1)
        root.addLayout(bar)

        self._table, self._model = _make_table()
        self._chart = WaitTimeChart()
        self._empty = QLabel("Для выбранного сценария нет завершённых запусков оценки.\n"
                             "Поставьте их в очередь на экране «Запуски и обучение».")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setProperty("role", "muted")

        self._content = QWidget()
        self._stack = QStackedLayout(self._content)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(SPACING_M)
        note = QLabel("✔ — лучшее значение по показателю; изменение ожидания "
                      "считается относительно классической программы")
        note.setProperty("role", "muted")
        body_layout.addWidget(_card("Итоги по методам", self._table, footer=note), 2)
        body_layout.addWidget(_card("Ожидание во времени", self._chart, subtitle="по минутам моделирования"), 3)
        self._stack.addWidget(body)
        self._stack.addWidget(self._empty)
        root.addWidget(self._content, 1)

    def _load_scenarios(self) -> None:
        try:
            scenarios = self._provider.list_scenarios()
        except Exception:
            scenarios = ()
        current = self._scenario_combo.currentData()
        self._scenario_combo.blockSignals(True)
        self._scenario_combo.clear()
        for scenario in scenarios:
            self._scenario_combo.addItem(scenario.name, scenario.sumo_scenario_id)
        index = self._scenario_combo.findData(current)
        self._scenario_combo.setCurrentIndex(max(0, index))
        self._scenario_combo.blockSignals(False)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._load_scenarios()
        self.refresh()
        self._timer.start()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def stop(self) -> None:
        self._timer.stop()

    def refresh(self, *_args) -> None:
        scenario_id = self._scenario_combo.currentData()
        result: ComparisonResult | None = None
        if scenario_id is not None:
            try:
                result = self._provider.compare_methods(scenario_id)
            except Exception:
                result = None
        if result is None or not result.rows:
            self._stack.setCurrentIndex(1)
            self._model.clear()
            self._chart.set_data((), ())
        else:
            self._stack.setCurrentIndex(0)
            self._fill(result)
            self._chart.set_data(result.time_labels, result.series)
        self.data_updated.emit(datetime.now())

    def _fill(self, result: ComparisonResult) -> None:
        model = self._model
        model.clear()
        model.setHorizontalHeaderLabels(
            ["Метод", "Запуск №"] + [title for _a, title, _f, _l in COLUMNS] + ["Δ ожидания к классической"]
        )
        best = best_methods(result.rows)
        for row in result.rows:
            cells = [
                _item(METHOD_LABELS.get(row.control_method_code, row.control_method_code)),
                _item(str(row.experiment_run_id) if row.experiment_run_id is not None else DASH),
            ]
            for attr, _title, fmt, _lower in COLUMNS:
                value = getattr(row, attr)
                text = fmt.format(value).replace(".", ",") if value is not None else DASH
                is_best = best.get(attr) == row.control_method_code
                item = _item((BEST_MARK if is_best else "") + text)
                item.setTextAlignment(RIGHT)
                if is_best:
                    font = QFont(item.font())
                    font.setBold(True)
                    item.setFont(font)
                cells.append(item)
            delta = _item(format_delta(row.wait_delta_pct))
            delta.setTextAlignment(RIGHT)
            cells.append(delta)
            model.appendRow(cells)
        header = self._table.horizontalHeader()
        for column in range(model.columnCount()):
            mode = QHeaderView.ResizeMode.Stretch if column == 0 else QHeaderView.ResizeMode.ResizeToContents
            header.setSectionResizeMode(column, mode)

def _preview() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)
    window = QWidget()
    window.setObjectName("Page")
    window.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    window.setWindowTitle("ГИС управления светофорами — Сравнение методов (проверка)")
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(ComparisonScreen())
    window.resize(1180, 780)
    window.show()
    return app.exec()

if __name__ == "__main__":
    sys.exit(_preview())