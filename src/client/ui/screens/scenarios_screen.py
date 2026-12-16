from __future__ import annotations

import sys
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDoubleSpinBox,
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

from src.client.services.research_data import (
    ResearchMockProvider,
    ScenarioCreate,
    ScenarioProvider,
    ScenarioRow,
)
from src.client.ui.screens.events_screen import format_moment
from src.client.ui.screens.overview_screen import OBJECT_ID_ROLE, _card, _item, _make_table
from src.client.ui.theme import SPACING_L, SPACING_M, SPACING_S, apply_theme, set_invalid

FORM_WIDTH = 360
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter

class ScenariosScreen(QWidget):
    data_updated = Signal(object)
    status_message = Signal(str)
    scenarios_changed = Signal()

    def __init__(self, provider: ScenarioProvider | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._provider: ScenarioProvider = provider or ResearchMockProvider()
        self._rows: dict[int, ScenarioRow] = {}
        self._selected_id: int | None = None

        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        root.setSpacing(SPACING_S)
        title = QLabel("Сценарии моделирования")
        title.setObjectName("Title")
        subtitle = QLabel("Сценарии транспортной нагрузки для запуска в среде SUMO")
        subtitle.setObjectName("Subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        self._table, self._model = _make_table()
        self._table.selectionModel().selectionChanged.connect(self._on_selected)
        top = QHBoxLayout()
        top.setSpacing(SPACING_M)
        top.addWidget(_card("Сценарии", self._table), 1)
        top.addWidget(self._build_form())

        self._flows_view, self._flows_model = _make_table()
        self._dist_view, self._dist_model = _make_table()
        bottom = QHBoxLayout()
        bottom.setSpacing(SPACING_M)
        self._flows_card = _card("Транспортные потоки", self._flows_view)
        self._dist_card = _card("Возмущения (инциденты)", self._dist_view)
        bottom.addWidget(self._flows_card, 3)
        bottom.addWidget(self._dist_card, 2)

        root.addSpacing(SPACING_S)
        root.addLayout(top, 4)
        root.addLayout(bottom, 3)

    def _build_form(self) -> QFrame:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING_S)

        self._name_edit = QLineEdit()
        self._name_edit.setMaxLength(100)
        self._name_edit.textChanged.connect(lambda _t: set_invalid(self._name_edit, False))
        self._desc_edit = QLineEdit()
        self._duration_spin = QSpinBox()
        self._duration_spin.setRange(60, 86400)
        self._duration_spin.setSingleStep(300)
        self._duration_spin.setValue(3600)
        self._duration_spin.setSuffix(" с")
        self._step_spin = QDoubleSpinBox()
        self._step_spin.setRange(0.1, 1.0)
        self._step_spin.setSingleStep(0.1)
        self._step_spin.setDecimals(2)
        self._step_spin.setValue(1.0)
        self._step_spin.setSuffix(" с")
        self._seed_spin = QSpinBox()
        self._seed_spin.setRange(0, 999_999)
        self._seed_spin.setValue(42)
        self._vph_spin = QSpinBox()
        self._vph_spin.setRange(50, 3000)
        self._vph_spin.setSingleStep(20)
        self._vph_spin.setValue(400)
        self._vph_spin.setSuffix(" ТС/ч")
        self._incident_box = QCheckBox("Добавить ДТП на подходе 1")

        for caption, widget in (
            ("Название", self._name_edit),
            ("Описание", self._desc_edit),
            ("Длительность моделирования", self._duration_spin),
            ("Шаг дискретизации", self._step_spin),
            ("Зерно генератора случайных чисел", self._seed_spin),
            ("Интенсивность на основных подходах", self._vph_spin),
        ):
            label = QLabel(caption)
            label.setProperty("role", "muted")
            layout.addWidget(label)
            layout.addWidget(widget)
        layout.addWidget(self._incident_box)
        layout.addStretch(1)

        self._error_label = QLabel()
        self._error_label.setObjectName("ErrorLabel")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        layout.addWidget(self._error_label)
        create = QPushButton("Создать сценарий")
        create.setProperty("variant", "primary")
        create.clicked.connect(self._on_create)
        layout.addWidget(create)

        card = _card("Новый сценарий", content)
        card.setFixedWidth(FORM_WIDTH)
        return card

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()

    def refresh(self) -> None:
        try:
            rows = self._provider.list_scenarios()
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось получить сценарии: {error}")
            return
        self._rows = {row.sumo_scenario_id: row for row in rows}
        if self._selected_id not in self._rows:
            self._selected_id = rows[0].sumo_scenario_id if rows else None
        model = self._model
        selection = self._table.selectionModel()
        selection.blockSignals(True)
        model.clear()
        model.setHorizontalHeaderLabels(
            ["Сценарий", "Длительность, с", "Шаг, с", "Интенсивность, ТС/ч", "Потоков", "Возмущений", "Автор", "Создан"]
        )
        for row in rows:
            name = _item(row.name)
            name.setData(row.sumo_scenario_id, OBJECT_ID_ROLE)
            name.setToolTip(row.description)
            cells = [name]
            for text in (str(row.duration_s), f"{row.step_length_s:.1f}".replace(".", ","),
                         str(row.total_vph), str(len(row.flows)), str(len(row.disturbances))):
                cell = _item(text)
                cell.setTextAlignment(RIGHT)
                cells.append(cell)
            cells += [_item(row.created_by_name), _item(format_moment(row.created_at))]
            model.appendRow(cells)
        header = self._table.horizontalHeader()
        for column in range(model.columnCount()):
            mode = QHeaderView.ResizeMode.Stretch if column == 0 else QHeaderView.ResizeMode.ResizeToContents
            header.setSectionResizeMode(column, mode)
        for position in range(model.rowCount()):
            if model.item(position, 0).data(OBJECT_ID_ROLE) == self._selected_id:
                self._table.selectRow(position)
        selection.blockSignals(False)
        self._fill_details()
        self.data_updated.emit(datetime.now())

    def _fill_details(self) -> None:
        row = self._rows.get(self._selected_id) if self._selected_id is not None else None
        flows, dist = self._flows_model, self._dist_model
        flows.clear()
        flows.setHorizontalHeaderLabels(["Маршрут", "Тип ТС", "Начало, с", "Конец, с", "Интенсивность, ТС/ч"])
        dist.clear()
        dist.setHorizontalHeaderLabels(["Место", "Тип", "Начало, с", "Конец, с"])
        if row is None:
            return
        for flow in row.flows:
            cells = [_item(flow.route), _item(flow.vehicle_type)]
            for value in (flow.begin_s, flow.end_s, flow.vehicles_per_hour):
                cell = _item(str(value))
                cell.setTextAlignment(RIGHT)
                cells.append(cell)
            flows.appendRow(cells)
        for item in row.disturbances:
            cells = [_item(item.place), _item(item.incident)]
            for value in (item.begin_s, item.end_s):
                cell = _item(str(value))
                cell.setTextAlignment(RIGHT)
                cells.append(cell)
            dist.appendRow(cells)
        for view, model, stretch in ((self._flows_view, flows, 0), (self._dist_view, dist, 0)):
            header = view.horizontalHeader()
            for column in range(model.columnCount()):
                mode = QHeaderView.ResizeMode.Stretch if column == stretch else QHeaderView.ResizeMode.ResizeToContents
                header.setSectionResizeMode(column, mode)

    def _show_error(self, message: str | None) -> None:
        self._error_label.setText(message or "")
        self._error_label.setVisible(bool(message))

    def _on_selected(self, *_args) -> None:
        rows = self._table.selectionModel().selectedRows()
        if rows:
            self._selected_id = self._model.item(rows[0].row(), 0).data(OBJECT_ID_ROLE)
            self._fill_details()

    def _on_create(self) -> None:
        if not self._name_edit.text().strip():
            set_invalid(self._name_edit, True)
            self._show_error("Укажите название сценария.")
            return
        request = ScenarioCreate(
            name=self._name_edit.text().strip(),
            description=self._desc_edit.text().strip(),
            duration_s=self._duration_spin.value(),
            step_length_s=round(self._step_spin.value(), 2),
            random_seed=self._seed_spin.value(),
            base_vph=self._vph_spin.value(),
            with_incident=self._incident_box.isChecked(),
        )
        try:
            result = self._provider.create_scenario(request)
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось создать сценарий: {error}")
            return
        if not result.ok:
            self._show_error(result.message)
            return
        self._show_error(None)
        self._name_edit.clear()
        self._desc_edit.clear()
        self._incident_box.setChecked(False)
        self._selected_id = max(row.sumo_scenario_id for row in self._provider.list_scenarios())
        self.refresh()
        self.status_message.emit(result.message)
        self.scenarios_changed.emit()

def _preview() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)
    window = QWidget()
    window.setObjectName("Page")
    window.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    window.setWindowTitle("ГИС управления светофорами — Сценарии моделирования (проверка)")
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(ScenariosScreen())
    window.resize(1240, 800)
    window.show()
    return app.exec()

if __name__ == "__main__":
    sys.exit(_preview())