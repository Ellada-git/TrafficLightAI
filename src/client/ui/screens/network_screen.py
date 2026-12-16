from __future__ import annotations

import sys
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from src.client.services.demo_data import (
    DEVICE_KINDS,
    MockDataProvider,
    NetworkConfigProvider,
    NetworkObjectRow,
    NetworkObjectUpdate,
)
from src.client.ui.screens.object_screen import LANE_TYPE_LABELS, MOVEMENT_LABELS
from src.client.ui.screens.overview_screen import OBJECT_ID_ROLE, _card, _item, _make_table
from src.client.ui.theme import BADGES, SPACING_L, SPACING_M, SPACING_S, apply_theme, set_invalid

FORM_WIDTH = 380
NO_COMPLEX = "Без комплекса"
CENTER = Qt.AlignmentFlag.AlignCenter

class NetworkScreen(QWidget):
    data_updated = Signal(object)
    status_message = Signal(str)
    configuration_changed = Signal()

    def __init__(self, provider: NetworkConfigProvider | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._provider: NetworkConfigProvider = provider or MockDataProvider()
        self._rows: dict[int, NetworkObjectRow] = {}
        self._selected_id: int | None = None
        self._source_boxes: list[QCheckBox] = []

        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        root.setSpacing(SPACING_S)
        title = QLabel("Конфигурация сети")
        title.setObjectName("Title")
        subtitle = QLabel("Светофорные объекты, контроллеры, источники наблюдений, подходы и фазы")
        subtitle.setObjectName("Subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        self._table, self._model = _make_table()
        self._table.selectionModel().selectionChanged.connect(self._on_selected)
        top = QHBoxLayout()
        top.setSpacing(SPACING_M)
        top.addWidget(_card("Светофорные объекты", self._table), 1)
        top.addWidget(self._build_form())

        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["Подход / полоса", "Тип", "Направления"])
        self._tree.setFrameShape(QFrame.Shape.NoFrame)
        self._tree.setRootIsDecorated(True)
        self._tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._phases_view, self._phases_model = _make_table()

        bottom = QHBoxLayout()
        bottom.setSpacing(SPACING_M)
        bottom.addWidget(_card("Подходы и полосы", self._tree), 2)
        bottom.addWidget(_card("Фазы регулирования", self._phases_view, subtitle="длительности, с"), 3)

        root.addSpacing(SPACING_S)
        root.addLayout(top, 5)
        root.addLayout(bottom, 4)

    def _build_form(self) -> QFrame:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING_S)

        self._name_edit = QLineEdit()
        self._name_edit.setMaxLength(100)
        self._complex_combo = QComboBox()
        self._controllable_box = QCheckBox("Управляется системой (в зоне покрытия)")
        self._kind_label = QLabel()
        self._endpoint_edit = QLineEdit()
        self._endpoint_edit.setMaxLength(200)
        self._ttl_spin = QSpinBox()
        self._ttl_spin.setRange(1, 3600)
        self._ttl_spin.setSuffix(" с")

        for caption, widget in (
            ("Название объекта", self._name_edit),
            ("Светофорный комплекс", self._complex_combo),
        ):
            label = QLabel(caption)
            label.setProperty("role", "muted")
            layout.addWidget(label)
            layout.addWidget(widget)
        layout.addWidget(self._controllable_box)

        controller_title = QLabel("Дорожный контроллер")
        controller_title.setProperty("role", "muted")
        layout.addSpacing(SPACING_S)
        layout.addWidget(controller_title)
        layout.addWidget(self._kind_label)
        layout.addWidget(self._endpoint_edit)
        ttl_row = QHBoxLayout()
        ttl_label = QLabel("Срок действия команды")
        ttl_label.setProperty("role", "muted")
        ttl_row.addWidget(ttl_label, 1)
        ttl_row.addWidget(self._ttl_spin)
        layout.addLayout(ttl_row)

        sources_title = QLabel("Источники наблюдений (активные)")
        sources_title.setProperty("role", "muted")
        layout.addSpacing(SPACING_S)
        layout.addWidget(sources_title)
        self._sources_layout = QVBoxLayout()
        self._sources_layout.setSpacing(SPACING_S)
        layout.addLayout(self._sources_layout)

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

        self._name_edit.textChanged.connect(lambda _t: set_invalid(self._name_edit, False))
        card = _card("Светофорный объект", content)
        card.setFixedWidth(FORM_WIDTH)
        return card

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()

    def refresh(self) -> None:
        try:
            rows = self._provider.list_network_objects()
            complexes = self._provider.complex_names()
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось получить конфигурацию сети: {error}")
            return
        self._rows = {row.object_id: row for row in rows}
        if self._selected_id is None and rows:
            self._selected_id = rows[0].object_id
        self._complex_combo.blockSignals(True)
        self._complex_combo.clear()
        self._complex_combo.addItem(NO_COMPLEX, None)
        for name in complexes:
            self._complex_combo.addItem(name, name)
        self._complex_combo.blockSignals(False)
        self._fill_table(rows)
        self._fill_form(self._current_row())
        self.data_updated.emit(datetime.now())

    def _current_row(self) -> NetworkObjectRow | None:
        return self._rows.get(self._selected_id) if self._selected_id is not None else None

    def _fill_table(self, rows: tuple[NetworkObjectRow, ...]) -> None:
        model = self._model
        selection = self._table.selectionModel()
        selection.blockSignals(True)
        model.clear()
        model.setHorizontalHeaderLabels(["Объект", "Комплекс", "Покрытие", "Контроллер", "Источники"])
        for row in rows:
            name = _item(row.name)
            name.setData(row.object_id, OBJECT_ID_ROLE)
            name.setToolTip(row.name)
            cover = _item("✔" if row.is_controllable else "✖")
            cover.setTextAlignment(CENTER)
            cover.setForeground(QBrush(QColor(BADGES["ok" if row.is_controllable else "error"].fg)))
            active = sum(1 for src in row.sources if src.is_active)
            sources = _item(f"{active} из {len(row.sources)}")
            model.appendRow([
                name,
                _item(row.complex_name or "—"),
                cover,
                _item(DEVICE_KINDS.get(row.controller_kind_code, row.controller_kind_code)),
                sources,
            ])
        header = self._table.horizontalHeader()
        for column in range(model.columnCount()):
            mode = QHeaderView.ResizeMode.Stretch if column == 0 else QHeaderView.ResizeMode.ResizeToContents
            header.setSectionResizeMode(column, mode)
        for position in range(model.rowCount()):
            if model.item(position, 0).data(OBJECT_ID_ROLE) == self._selected_id:
                self._table.selectRow(position)
        selection.blockSignals(False)

    def _fill_form(self, row: NetworkObjectRow | None) -> None:
        self._show_error(None)
        set_invalid(self._name_edit, False)
        for widget in (self._name_edit, self._complex_combo, self._controllable_box,
                       self._endpoint_edit, self._ttl_spin, self._save_button, self._reset_button):
            widget.setEnabled(row is not None)
        while self._sources_layout.count():
            item = self._sources_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._source_boxes = []
        if row is None:
            return
        self._name_edit.setText(row.name)
        self._complex_combo.setCurrentIndex(max(self._complex_combo.findData(row.complex_name), 0))
        self._controllable_box.setChecked(row.is_controllable)
        self._kind_label.setText(DEVICE_KINDS.get(row.controller_kind_code, row.controller_kind_code))
        self._endpoint_edit.setText(row.controller_endpoint)
        self._ttl_spin.setValue(row.command_ttl_s)
        for source in row.sources:
            box = QCheckBox(f"{source.name} · {DEVICE_KINDS.get(source.kind_code, source.kind_code)}")
            box.setProperty("source_name", source.name)
            box.setChecked(source.is_active)
            self._sources_layout.addWidget(box)
            self._source_boxes.append(box)
        self._fill_structure(row.object_id)

    def _fill_structure(self, object_id: int) -> None:
        detail = self._provider.object_detail(object_id)
        self._tree.clear()
        model = self._phases_model
        model.clear()
        model.setHorizontalHeaderLabels(
            ["№", "Фаза", "Мин. зелёный", "Базовый зелёный", "Макс. зелёный", "Жёлтый", "Всеобщий красный"]
        )
        if detail is None:
            return
        for approach in sorted(detail.approaches, key=lambda a: a.approach_no):
            street = approach.street_name or "—"
            parent = QTreeWidgetItem([f"Подход {approach.approach_no} · {street}", "",
                                      f"{approach.heading_deg}°, {approach.speed_limit_kmh} км/ч"])
            self._tree.addTopLevelItem(parent)
            for lane in sorted(approach.lanes, key=lambda l: l.lane_no):
                moves = ", ".join(MOVEMENT_LABELS.get(m.movement_type_code, m.movement_type_code)
                                  for m in lane.movements)
                parent.addChild(QTreeWidgetItem([
                    f"Полоса {lane.lane_no}",
                    LANE_TYPE_LABELS.get(lane.lane_type_code, lane.lane_type_code),
                    moves,
                ]))
            parent.setExpanded(True)
        for phase in sorted(detail.signal_program.phases, key=lambda p: p.phase_no):
            cells = [_item(str(phase.phase_no)), _item(phase.name or "—")]
            for value in (phase.min_green_s, phase.default_green_s, phase.max_green_s,
                          phase.yellow_s, phase.all_red_s):
                cell = _item(str(value))
                cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                cells.append(cell)
            model.appendRow(cells)
        header = self._phases_view.horizontalHeader()
        for column in range(model.columnCount()):
            last = column == model.columnCount() - 1
            mode = QHeaderView.ResizeMode.Stretch if last else QHeaderView.ResizeMode.ResizeToContents
            header.setSectionResizeMode(column, mode)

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
        if not self._name_edit.text().strip():
            set_invalid(self._name_edit, True)
            self._show_error("Укажите название объекта.")
            return
        update = NetworkObjectUpdate(
            name=self._name_edit.text().strip(),
            complex_name=self._complex_combo.currentData(),
            is_controllable=self._controllable_box.isChecked(),
            controller_endpoint=self._endpoint_edit.text().strip(),
            command_ttl_s=self._ttl_spin.value(),
            active_sources=tuple(
                box.property("source_name") for box in self._source_boxes if box.isChecked()
            ),
        )
        try:
            result = self._provider.update_network_object(self._selected_id, update)
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось сохранить: {error}")
            return
        if not result.ok:
            self._show_error(result.message)
            return
        self.refresh()
        self.status_message.emit(result.message)
        self.configuration_changed.emit()

def _preview() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)
    window = QWidget()
    window.setObjectName("Page")
    window.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    window.setWindowTitle("ГИС управления светофорами — Конфигурация сети (проверка)")
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(NetworkScreen())
    window.resize(1240, 800)
    window.show()
    return app.exec()

if __name__ == "__main__":
    sys.exit(_preview())