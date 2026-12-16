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
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from src.client.services.demo_data import WaitSeries
from src.client.services.research_data import (
    CURVE_POINTS,
    RUN_KINDS,
    RUN_QUEUED,
    RUN_RUNNING,
    RUN_STATUSES,
    RUN_TRAINING,
    EpisodeRow,
    ResearchMockProvider,
    RunDetail,
    RunRequest,
    RunRow,
    RunsProvider,
)
from src.client.ui.charts import WaitTimeChart
from src.client.ui.screens.events_screen import format_moment
from src.client.ui.screens.object_screen import METHOD_LABELS
from src.client.ui.screens.overview_screen import BADGE_ROLE, OBJECT_ID_ROLE, _card, _item, _make_table
from src.client.ui.theme import SPACING_L, SPACING_M, SPACING_S, apply_theme

REFRESH_INTERVAL_MS = 2000
FORM_WIDTH = 340
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
DASH = "—"
SMOOTH_WINDOW = 10

def curve_series(episodes: tuple[EpisodeRow, ...]) -> tuple[tuple[str, ...], tuple[WaitSeries, ...]]:
    if len(episodes) < 2:
        return (), ()
    count = len(episodes)
    indexes = sorted({round(i * (count - 1) / (CURVE_POINTS - 1)) for i in range(CURVE_POINTS)}) if count > CURVE_POINTS \
        else list(range(count))
    waits = [e.avg_wait_s for e in episodes]
    smooth = [sum(waits[max(0, i - SMOOTH_WINDOW + 1): i + 1]) / len(waits[max(0, i - SMOOTH_WINDOW + 1): i + 1])
              for i in range(count)]
    labels = tuple(str(episodes[i].episode_no) for i in indexes)
    return labels, (
        WaitSeries("Среднее ожидание за эпизод, с", tuple(waits[i] for i in indexes)),
        WaitSeries(f"Скользящее среднее ({SMOOTH_WINDOW} эп.), с", tuple(round(smooth[i], 1) for i in indexes)),
    )

class RunsScreen(QWidget):
    data_updated = Signal(object)
    status_message = Signal(str)

    def __init__(self, provider: RunsProvider | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._provider: RunsProvider = provider or ResearchMockProvider()
        self._runs: dict[int, RunRow] = {}
        self._selected_id: int | None = None
        self._signature: tuple = ()

        self._build_ui()
        self._load_choices()
        self.refresh()
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_INTERVAL_MS)
        self._timer.timeout.connect(self.refresh)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        root.setSpacing(SPACING_S)
        title = QLabel("Запуски и обучение")
        title.setObjectName("Title")
        subtitle = QLabel("Очередь запусков моделирования в SUMO, обучение и оценка методов управления")
        subtitle.setObjectName("Subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        self._table, self._model = _make_table()
        self._table.selectionModel().selectionChanged.connect(self._on_selected)
        top = QHBoxLayout()
        top.setSpacing(SPACING_M)
        top.addWidget(_card("Запуски", self._table), 1)
        top.addWidget(self._build_form())

        self._chart = WaitTimeChart()
        self._chart_card = _card("Кривая обучения Deep Q-Learning", self._chart, subtitle="по эпизодам")
        self._info_label = QLabel()
        self._info_label.setWordWrap(True)
        self._info_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._metrics_view, self._metrics_model = _make_table()
        result = QWidget()
        result_layout = QVBoxLayout(result)
        result_layout.setContentsMargins(0, 0, 0, 0)
        result_layout.setSpacing(SPACING_S)
        result_layout.addWidget(self._info_label)
        result_layout.addWidget(self._metrics_view, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(SPACING_M)
        bottom.addWidget(self._chart_card, 3)
        bottom.addWidget(_card("Результаты запуска", result), 2)

        root.addSpacing(SPACING_S)
        root.addLayout(top, 4)
        root.addLayout(bottom, 4)

    def _build_form(self) -> QFrame:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING_S)

        self._scenario_combo = QComboBox()
        self._kind_combo = QComboBox()
        for code, text in RUN_KINDS.items():
            self._kind_combo.addItem(text, code)
        self._method_combo = QComboBox()
        for code in ("DQL", "ASCT", "CLASSIC"):
            self._method_combo.addItem(METHOD_LABELS[code], code)
        self._model_combo = QComboBox()
        self._seed_spin = QSpinBox()
        self._seed_spin.setRange(0, 999_999)
        self._seed_spin.setValue(42)

        for caption, widget in (
            ("Сценарий", self._scenario_combo),
            ("Вид запуска", self._kind_combo),
            ("Метод управления", self._method_combo),
            ("Модель Deep Q-Learning", self._model_combo),
            ("Зерно генератора", self._seed_spin),
        ):
            label = QLabel(caption)
            label.setProperty("role", "muted")
            layout.addWidget(label)
            layout.addWidget(widget)
        self._method_combo.currentIndexChanged.connect(self._update_form_state)
        self._kind_combo.currentIndexChanged.connect(self._update_form_state)
        layout.addStretch(1)

        self._error_label = QLabel()
        self._error_label.setObjectName("ErrorLabel")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        layout.addWidget(self._error_label)

        self._queue_button = QPushButton("Поставить в очередь")
        self._queue_button.setProperty("variant", "primary")
        self._queue_button.clicked.connect(self._on_queue)
        self._cancel_button = QPushButton("Отменить выбранный запуск")
        self._cancel_button.setProperty("variant", "danger")
        self._cancel_button.clicked.connect(self._on_cancel)
        layout.addWidget(self._queue_button)
        layout.addWidget(self._cancel_button)

        card = _card("Новый запуск", content)
        card.setFixedWidth(FORM_WIDTH)
        return card

    def _load_choices(self) -> None:
        try:
            scenarios = self._provider.list_scenarios()
            models = self._provider.list_models()
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось получить справочники: {error}")
            return
        self._scenario_combo.clear()
        for scenario in scenarios:
            self._scenario_combo.addItem(scenario.name, scenario.sumo_scenario_id)
        self._model_combo.clear()
        for model in models:
            self._model_combo.addItem(model.label, model.ml_model_id)
        self._model_combo.setCurrentIndex(max(0, self._model_combo.count() - 1))
        self._update_form_state()

    def _update_form_state(self, *_args) -> None:
        is_dql = self._method_combo.currentData() == "DQL"
        is_training = self._kind_combo.currentData() == RUN_TRAINING
        self._model_combo.setEnabled(is_dql and not is_training)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._load_choices_if_changed()
        self.refresh()
        self._timer.start()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def stop(self) -> None:
        self._timer.stop()

    def _load_choices_if_changed(self) -> None:
        try:
            if self._scenario_combo.count() != len(self._provider.list_scenarios()):
                current = self._scenario_combo.currentData()
                self._load_choices()
                self._scenario_combo.setCurrentIndex(max(0, self._scenario_combo.findData(current)))
        except Exception:
            pass

    def refresh(self) -> None:
        try:
            rows = self._provider.list_runs()
        except Exception as error:
            self._show_error(f"Не удалось получить запуски: {error}")
            return
        self._runs = {row.experiment_run_id: row for row in rows}
        if self._selected_id not in self._runs:
            self._selected_id = rows[0].experiment_run_id if rows else None
        signature = (rows, self._selected_id)
        if signature != self._signature:
            self._signature = signature
            self._fill_table(rows)
            self._fill_details()
        self._update_buttons()
        self.data_updated.emit(datetime.now())

    def _fill_table(self, rows: tuple[RunRow, ...]) -> None:
        model = self._model
        selection = self._table.selectionModel()
        selection.blockSignals(True)
        scroll = self._table.verticalScrollBar().value()
        model.clear()
        model.setHorizontalHeaderLabels(
            ["№", "Сценарий", "Вид", "Метод", "Модель", "Статус", "Готово", "Поставлен", "Завершён"]
        )
        for row in rows:
            number = _item(str(row.experiment_run_id))
            number.setData(row.experiment_run_id, OBJECT_ID_ROLE)
            label, kind = RUN_STATUSES.get(row.run_status_code, (row.run_status_code, "neutral"))
            status = _item(label)
            status.setData(kind, BADGE_ROLE)
            progress = _item(f"{row.progress_pct} %" if row.progress_pct is not None else DASH)
            progress.setTextAlignment(RIGHT)
            model.appendRow([
                number,
                _item(row.scenario_name),
                _item(RUN_KINDS.get(row.run_kind_code, row.run_kind_code)),
                _item(METHOD_LABELS.get(row.control_method_code, row.control_method_code)),
                _item(row.model_label or DASH),
                status,
                progress,
                _item(format_moment(row.queued_at)),
                _item(format_moment(row.finished_at) if row.finished_at else DASH),
            ])
        header = self._table.horizontalHeader()
        for column in range(model.columnCount()):
            mode = QHeaderView.ResizeMode.Stretch if column == 1 else QHeaderView.ResizeMode.ResizeToContents
            header.setSectionResizeMode(column, mode)
        for position in range(model.rowCount()):
            if model.item(position, 0).data(OBJECT_ID_ROLE) == self._selected_id:
                self._table.selectRow(position)
        selection.blockSignals(False)
        self._table.verticalScrollBar().setValue(scroll)

    def _fill_details(self) -> None:
        detail: RunDetail | None = None
        if self._selected_id is not None:
            try:
                detail = self._provider.get_run_detail(self._selected_id)
            except Exception as error:  # noqa: BLE001
                self._show_error(f"Не удалось получить результаты запуска: {error}")
        model = self._metrics_model
        model.clear()
        model.setHorizontalHeaderLabels(["Показатель", "Значение", "Ед. изм."])
        if detail is None:
            self._chart.set_data((), ())
            self._info_label.setText("Выберите запуск в таблице.")
            return
        run = detail.run
        label, _kind = RUN_STATUSES.get(run.run_status_code, (run.run_status_code, "neutral"))
        lines = [f"Запуск № {run.experiment_run_id} · {run.scenario_name} · {label}"]
        if run.error_message:
            lines.append(f"Ошибка: {run.error_message}")
        if run.run_kind_code == RUN_TRAINING and detail.episodes_total:
            lines.append(f"Эпизодов: {len(detail.episodes)} из {detail.episodes_total}")
        elif run.run_kind_code != RUN_TRAINING:
            lines.append("Кривая обучения строится только для запусков обучения.")
        self._info_label.setText("\n".join(lines))
        labels, series = curve_series(detail.episodes)
        self._chart.set_data(labels, series)
        for metric in detail.metrics:
            value = _item(f"{metric.value:.0f}" if metric.value == int(metric.value) else f"{metric.value:.1f}".replace(".", ","))
            value.setTextAlignment(RIGHT)
            model.appendRow([_item(metric.name), value, _item(metric.unit or DASH)])
        header = self._metrics_view.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

    def _update_buttons(self) -> None:
        run = self._runs.get(self._selected_id) if self._selected_id is not None else None
        self._cancel_button.setEnabled(run is not None and run.run_status_code in (RUN_QUEUED, RUN_RUNNING))

    def _show_error(self, message: str | None) -> None:
        self._error_label.setText(message or "")
        self._error_label.setVisible(bool(message))

    def _on_selected(self, *_args) -> None:
        rows = self._table.selectionModel().selectedRows()
        if rows:
            self._selected_id = self._model.item(rows[0].row(), 0).data(OBJECT_ID_ROLE)
            self._signature = ()
            self.refresh()

    def _on_queue(self) -> None:
        scenario_id = self._scenario_combo.currentData()
        if scenario_id is None:
            self._show_error("Выберите сценарий моделирования.")
            return
        is_dql = self._method_combo.currentData() == "DQL"
        request = RunRequest(
            sumo_scenario_id=scenario_id,
            run_kind_code=self._kind_combo.currentData(),
            control_method_code=self._method_combo.currentData(),
            ml_model_id=self._model_combo.currentData() if is_dql else None,
            random_seed=self._seed_spin.value(),
        )
        self._submit(lambda: self._provider.queue_run(request), select_new=True)

    def _on_cancel(self) -> None:
        if self._selected_id is not None:
            run_id = self._selected_id
            self._submit(lambda: self._provider.cancel_run(run_id), select_new=False)

    def _submit(self, action, select_new: bool) -> None:
        try:
            result = action()
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось выполнить действие: {error}")
            return
        if not result.ok:
            self._show_error(result.message)
            return
        self._show_error(None)
        if select_new:
            self._selected_id = max(row.experiment_run_id for row in self._provider.list_runs())
        self._signature = ()
        self.refresh()
        self.status_message.emit(result.message)

def _preview() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)
    window = QWidget()
    window.setObjectName("Page")
    window.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    window.setWindowTitle("ГИС управления светофорами — Запуски и обучение (проверка)")
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(RunsScreen())
    window.resize(1280, 820)
    window.show()
    return app.exec()

if __name__ == "__main__":
    sys.exit(_preview())