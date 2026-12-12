from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QShowEvent, QHideEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from src.client.services.demo_data import (
    ControlDecisionRead,
    LaneMeasurementRead,
    MockDataProvider,
    ObjectDetailProvider,
    TrafficObjectDetail,
)
from src.client.ui.charts import WaitTimeChart, load_bucket
from src.client.ui.object_widgets import (
    SIDE_LABELS,
    IntersectionView,
    LoadLegend,
    PhaseTimeline,
    TimelineRow,
    TimelineSegment,
)
from src.client.ui.screens.overview_screen import (
    BADGE_ROLE,
    _card,
    _item,
    _make_table,
)
from src.client.ui.theme import (
    BADGES,
    LOAD_SCALE,
    SPACING_L,
    SPACING_M,
    SPACING_S,
    apply_theme,
    clear_badge,
    set_control_state_badge,
)

REFRESH_INTERVAL_MS = 2000

METHOD_LABELS = {
    "CLASSIC": "Классическая программа",
    "ASCT": "ASCT",
    "DQL": "Deep Q-Learning",
    "MANUAL": "Команда оператора",
}
DECISION_STATUS = {
    "CREATED": ("Сформировано", "neutral"),
    "REJECTED_BY_VALIDATION": ("Отклонено проверкой", "error"),
    "AWAITING_CONFIRMATION": ("Ожидает подтверждения", "info"),
    "CONFIRMED": ("Подтверждено", "ok"),
    "REJECTED_BY_OPERATOR": ("Отклонено оператором", "warning"),
    "CANCELLED": ("Отменено", "neutral"),
    "SENT": ("Передано контроллеру", "ok"),
}
VALIDATION_LABELS = {
    "TIMING": "временные параметры",
    "TOPOLOGY": "сочетание направлений и такты",
    "APPLICABILITY": "применимость",
}
MOVEMENT_LABELS = {"STRAIGHT": "прямо", "LEFT": "налево", "RIGHT": "направо", "U_TURN": "разворот"}
MOVEMENT_ARROWS = {"STRAIGHT": "↑", "LEFT": "←", "RIGHT": "→", "U_TURN": "↶"}
LANE_TYPE_LABELS = {"GENERAL": "общая", "BUS": "автобусная", "BICYCLE": "велосипедная"}
INTERVAL_LABELS = {"GREEN": "зелёный", "YELLOW": "жёлтый", "ALL_RED": "всеобщий красный"}

PENDING = "AWAITING_CONFIRMATION"


class ObjectScreen(QWidget):
    back_requested = Signal()
    manual_control_requested = Signal(int)
    decision_requested = Signal(int)
    data_updated = Signal(object)

    def __init__(self, provider: ObjectDetailProvider | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._provider: ObjectDetailProvider = provider or MockDataProvider()
        self._object_id: int | None = None
        self._object_name = ""
        self._decisions_signature: tuple = ()

        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_INTERVAL_MS)
        self._timer.timeout.connect(self.refresh)

        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)

        page = QWidget()
        page.setAutoFillBackground(False)
        scroll.setWidget(page)

        root = QVBoxLayout(page)
        root.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        root.setSpacing(SPACING_M)
        root.addWidget(self._build_header())

        # Мнемосхема
        self._mnemonic = IntersectionView()
        mnemonic_box = QWidget()
        mnemonic_layout = QVBoxLayout(mnemonic_box)
        mnemonic_layout.setContentsMargins(0, 0, 0, 0)
        mnemonic_layout.setSpacing(SPACING_S)
        mnemonic_layout.addWidget(self._mnemonic, 1)
        mnemonic_layout.addWidget(LoadLegend())

        # Программа и фазы
        self._program_label = QLabel()
        self._program_label.setWordWrap(True)
        self._timeline = PhaseTimeline()
        self._limits_label = QLabel()
        self._limits_label.setProperty("role", "muted")
        self._limits_label.setWordWrap(True)
        program_box = QWidget()
        program_layout = QVBoxLayout(program_box)
        program_layout.setContentsMargins(0, 0, 0, 0)
        program_layout.setSpacing(SPACING_M)
        program_layout.addWidget(self._program_label)
        program_layout.addWidget(self._timeline)
        program_layout.addWidget(self._limits_label)
        program_layout.addStretch(1)

        # Очереди по полосам
        self._lanes_view, self._lanes_model = _make_table()

        # График очередей
        self._chart = WaitTimeChart()

        # История решений
        self._decisions_view, self._decisions_model = _make_table()

        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACING_M)
        grid.setVerticalSpacing(SPACING_M)
        grid.addWidget(_card("Мнемосхема", mnemonic_box), 0, 0)
        grid.addWidget(_card("Текущая программа и фазы", program_box), 0, 1)
        grid.addWidget(_card("Очереди по полосам", self._lanes_view), 1, 0)
        grid.addWidget(_card("Длина очереди по подходам", self._chart, subtitle="за последний час, м"), 1, 1)
        grid.addWidget(_card("История решений", self._decisions_view), 2, 0, 1, 2)
        grid.setColumnStretch(0, 6)
        grid.setColumnStretch(1, 4)
        grid.setRowMinimumHeight(0, 440)
        grid.setRowMinimumHeight(1, 340)
        grid.setRowMinimumHeight(2, 280)
        root.addLayout(grid)
        root.addStretch(1)

    def _build_header(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        layout = QHBoxLayout(card)
        layout.setContentsMargins(SPACING_M, SPACING_M, SPACING_M, SPACING_M)
        layout.setSpacing(SPACING_M)

        left = QVBoxLayout()
        left.setSpacing(SPACING_S)

        back = QPushButton("← К обстановке")
        back.setProperty("variant", "link")
        back.setCursor(Qt.CursorShape.PointingHandCursor)
        back.clicked.connect(self.back_requested.emit)
        left.addWidget(back, alignment=Qt.AlignmentFlag.AlignLeft)

        title_row = QHBoxLayout()
        title_row.setSpacing(SPACING_M)
        self._title = QLabel("Объект")
        self._title.setObjectName("Title")
        self._state_badge = QLabel()
        title_row.addWidget(self._title)
        title_row.addWidget(self._state_badge)
        title_row.addStretch(1)
        left.addLayout(title_row)

        self._subtitle = QLabel()
        self._subtitle.setObjectName("Subtitle")
        left.addWidget(self._subtitle)
        layout.addLayout(left, 1)

        self._manual_button = QPushButton("Ручное управление")
        self._manual_button.setToolTip("Перехватить управление светофорным объектом")
        self._manual_button.clicked.connect(self._on_manual_clicked)
        self._decision_button = QPushButton("Решение системы (0)")
        self._decision_button.setToolTip("Просмотреть решения системы по объекту")
        self._decision_button.clicked.connect(self._on_decision_clicked)
        layout.addWidget(self._manual_button, alignment=Qt.AlignmentFlag.AlignBottom)
        layout.addWidget(self._decision_button, alignment=Qt.AlignmentFlag.AlignBottom)
        return card

    def set_object(self, object_id: int, name: str) -> None:
        self._object_id = object_id
        self._object_name = name
        self._decisions_signature = ()
        self._title.setText(name)
        self.refresh()

    def refresh(self) -> None:
        if self._object_id is None:
            return
        detail = self._provider.object_detail(self._object_id)
        if detail is None:
            self._show_empty()
            return
        self._apply(detail)
        self.data_updated.emit(detail.updated_at)

    def stop(self) -> None:
        self._timer.stop()

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        if self._object_id is not None:
            self.refresh()
        self._timer.start()

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def _on_manual_clicked(self) -> None:
        if self._object_id is not None:
            self.manual_control_requested.emit(self._object_id)

    def _on_decision_clicked(self) -> None:
        if self._object_id is not None:
            self.decision_requested.emit(self._object_id)

    def _show_empty(self) -> None:
        self._title.setText(self._object_name or "Объект")
        clear_badge(self._state_badge)
        self._subtitle.setText("Данные по объекту не получены.")
        self._decision_button.setText("Решение системы (0)")
        self._mnemonic.set_detail(None)
        self._timeline.set_rows(())
        self._program_label.setText("Нет данных о программе регулирования.")
        self._limits_label.setText("")
        self._chart.set_data((), ())
        self._lanes_model.clear()
        self._decisions_model.clear()
        self._decisions_signature = ()

    def _apply(self, detail: TrafficObjectDetail) -> None:
        pending = [d for d in detail.decisions if d.decision_status_code == PENDING]

        self._title.setText(detail.name)
        set_control_state_badge(self._state_badge, detail.control_state_code)
        complex_text = detail.traffic_complex_name or "вне комплекса"
        self._subtitle.setText(
            f"Сеть: {detail.road_network_name} · Комплекс: {complex_text} · "
            f"Состояние с {detail.state_changed_at:%H:%M}"
        )
        self._decision_button.setText(f"Решение системы ({len(pending)})")
        self._decision_button.setProperty("variant", "primary" if pending else "")
        self._decision_button.style().unpolish(self._decision_button)
        self._decision_button.style().polish(self._decision_button)

        self._mnemonic.set_detail(detail)
        self._apply_program(detail, pending)
        self._fill_lanes(detail)
        self._chart.set_data(detail.queue_history_labels, detail.queue_history)
        self._fill_decisions(detail)

    def _apply_program(self, detail: TrafficObjectDetail, pending: list[ControlDecisionRead]) -> None:
        program = detail.signal_program
        phases = {p.phase_id: p for p in program.phases}
        cycle = sum(p.default_green_s + p.yellow_s + p.all_red_s for p in program.phases)
        current = next((p for p in program.phases if p.phase_no == detail.current_phase_no), None)
        phase_name = f" «{current.name}»" if current and current.name else ""
        self._program_label.setText(
            f"Программа: {program.name} · цикл {cycle} с\n"
            f"Сейчас: фаза {detail.current_phase_no}{phase_name}, "
            f"{INTERVAL_LABELS.get(detail.current_interval, detail.current_interval)}, "
            f"{detail.interval_elapsed_s:.0f} с"
        )

        active: list[TimelineSegment] = []
        for phase in program.phases:
            active += self._phase_segments(phase.phase_no, phase.default_green_s, phase.yellow_s,
                                           phase.all_red_s, phase.name)
        rows = [TimelineRow(
            title=f"Действует: {program.name}",
            segments=tuple(active),
            marker_s=detail.cycle_position_s,
            marker_caption=f"Сейчас: Ф{detail.current_phase_no} · "
                           f"{INTERVAL_LABELS.get(detail.current_interval, '')} · "
                           f"{detail.interval_elapsed_s:.0f} с",
        )]

        if pending:
            decision = pending[0]
            proposed: list[TimelineSegment] = []
            for item in sorted(decision.phases, key=lambda p: p.sequence_no):
                phase = phases.get(item.phase_id)
                if phase is not None:
                    proposed += self._phase_segments(phase.phase_no, item.green_s, phase.yellow_s,
                                                     phase.all_red_s, phase.name)
            rows.append(TimelineRow(
                title=f"Предложение системы: решение № {decision.control_decision_id}",
                segments=tuple(proposed),
            ))
        self._timeline.set_rows(tuple(rows))

        limit = detail.safety_limit
        self._limits_label.setText(
            f"Ограничения безопасности: предельное ожидание {limit.max_wait_s} с, "
            f"цикл от {limit.min_cycle_s} до {limit.max_cycle_s} с, "
            f"минимальная достоверность данных {limit.min_data_confidence * 100:.0f}%."
        )

    @staticmethod
    def _phase_segments(number: int, green_s: float, yellow_s: float, all_red_s: float,
                        name: str | None) -> list[TimelineSegment]:
        label = f"Фаза {number}" + (f" «{name}»" if name else "")
        return [
            TimelineSegment("green", green_s, f"Ф{number} · {green_s:g} с", f"{label}: зелёный {green_s:g} с"),
            TimelineSegment("yellow", yellow_s, "", f"{label}: жёлтый {yellow_s:g} с"),
            TimelineSegment("all_red", all_red_s, "", f"{label}: всеобщий красный {all_red_s:g} с"),
        ]

    def _fill_lanes(self, detail: TrafficObjectDetail) -> None:
        model = self._lanes_model
        model.clear()
        model.setHorizontalHeaderLabels(
            ["Подход", "Полоса", "Движение", "Очер., м", "Ожид., с", "Загрузка", "Данные"]
        )
        for column, tip in ((3, "Длина очереди, м"), (4, "Среднее время ожидания, с"), (5, "Доля контролируемой зоны, занятая очередью"),
                            (6, "Достоверность данных наблюдения")):
            model.setHeaderData(column, Qt.Orientation.Horizontal, tip, Qt.ItemDataRole.ToolTipRole)
        measurements: dict[int, LaneMeasurementRead] = {m.lane_id: m for m in detail.measurements}

        for approach in sorted(detail.approaches, key=lambda a: a.approach_no):
            side = SIDE_LABELS.get(approach.heading_deg, "")
            approach_text = f"{approach.approach_no} · {approach.street_name or '—'}" + (f" ({side})" if side else "")
            short_text = f"{approach.approach_no} · {side}" if side else str(approach.approach_no)
            for lane in sorted(approach.lanes, key=lambda l: l.lane_no):
                m = measurements.get(lane.lane_id)
                codes = [mv.movement_type_code for mv in lane.movements]
                movements = ", ".join(MOVEMENT_LABELS.get(c, c) for c in codes)
                arrows = " ".join(MOVEMENT_ARROWS.get(c, "?") for c in codes)
                name = _item(short_text)
                name.setToolTip(approach_text)
                lane_type = LANE_TYPE_LABELS.get(lane.lane_type_code, lane.lane_type_code)
                lane_cell = _item(str(lane.lane_no) if lane.lane_type_code == "GENERAL"
                                  else f"{lane.lane_no} · {lane_type}")
                lane_cell.setToolTip(f"Полоса {lane.lane_no}: {lane_type}")
                moves = _item(arrows)
                moves.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                moves.setToolTip(movements)
                cells = [name, lane_cell, moves]

                if m is None:
                    cells += [_item("—"), _item("—"), _item("нет данных"), _item("—")]
                else:
                    share = min(m.queue_length_m / approach.monitored_length_m, 1.0) * 100
                    queue = _item(f"{m.queue_length_m:.0f}")
                    queue.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    wait = _item(f"{m.mean_wait_s:.0f}")
                    wait.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    bucket = load_bucket(share)
                    load = _item(("▲ " if m.is_congested else "") + f"{share:.0f}%")
                    load.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    load.setBackground(QBrush(QColor(LOAD_SCALE[bucket])))
                    load.setForeground(QBrush(QColor("#FFFFFF" if bucket >= 3 else "#1F2933")))
                    load.setToolTip("Затор на полосе" if m.is_congested else "Доля контролируемой зоны, занятая очередью")
                    confidence = _item(f"{m.data_confidence * 100:.0f}%")
                    confidence.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    cells += [queue, wait, load, confidence]
                model.appendRow(cells)

        header = self._lanes_view.horizontalHeader()
        for column in range(model.columnCount()):
            mode = QHeaderView.ResizeMode.Stretch if column == 6 else QHeaderView.ResizeMode.ResizeToContents
            header.setSectionResizeMode(column, mode)

    def _fill_decisions(self, detail: TrafficObjectDetail) -> None:
        signature = tuple((d.control_decision_id, d.decision_status_code) for d in detail.decisions)
        if signature == self._decisions_signature:
            return
        self._decisions_signature = signature

        view = self._decisions_view
        scroll_value = view.verticalScrollBar().value()
        model = self._decisions_model
        model.clear()
        model.setHorizontalHeaderLabels(
            ["Время", "Метод", "Статус", "Зелёный по фазам, с", "Проверка", "Примечание"]
        )
        numbers = {p.phase_id: p.phase_no for p in detail.signal_program.phases}

        for decision in detail.decisions:
            status_label, badge = DECISION_STATUS.get(
                decision.decision_status_code, (decision.decision_status_code, "neutral")
            )
            time_item = _item(f"{decision.created_at:%H:%M:%S}")
            method = _item(METHOD_LABELS.get(decision.control_method_code, decision.control_method_code))
            status = _item(status_label)
            status.setData(badge, BADGE_ROLE)

            greens = " · ".join(
                f"Ф{numbers.get(p.phase_id, p.sequence_no)} {p.green_s}"
                for p in sorted(decision.phases, key=lambda p: p.sequence_no)
            )
            phases_item = _item(greens or "—")

            failed = [v for v in decision.validations if not v.passed]
            if failed:
                names = ", ".join(VALIDATION_LABELS.get(v.validation_check_code, v.validation_check_code)
                                  for v in failed)
                check = _item(f"✖ Не пройдена: {names}")
                check.setForeground(QBrush(QColor(BADGES["error"].fg)))
                check.setToolTip("\n".join(v.details for v in failed if v.details))
            elif decision.validations:
                check = _item("✔ Пройдена")
            else:
                check = _item("—")

            note = _item(self._decision_note(decision))
            note.setToolTip(note.text())
            row = [time_item, method, status, phases_item, check, note]
            if decision.decision_status_code == PENDING:
                for cell in row:
                    font = cell.font()
                    font.setBold(True)
                    cell.setFont(font)
            model.appendRow(row)

        header = view.horizontalHeader()
        for column in range(model.columnCount()):
            mode = QHeaderView.ResizeMode.Stretch if column == 5 else QHeaderView.ResizeMode.ResizeToContents
            header.setSectionResizeMode(column, mode)
        view.verticalScrollBar().setValue(scroll_value)

    @staticmethod
    def _decision_note(decision: ControlDecisionRead) -> str:
        if decision.reject_reason:
            return decision.reject_reason
        if decision.decision_status_code == PENDING:
            return "Ожидает решения оператора"
        if decision.decided_by is not None:
            return f"Принято пользователем № {decision.decided_by}"
        if decision.decision_status_code == "SENT":
            return "Передано без участия оператора"
        return "—"


def _preview() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)

    object_id = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 2
    screen = ObjectScreen()
    screen.set_object(object_id, f"Объект № {object_id}")
    screen.back_requested.connect(app.quit)
    screen.manual_control_requested.connect(lambda i: print(f"Запрошено ручное управление объектом {i}"))
    screen.decision_requested.connect(lambda i: print(f"Запрошен просмотр решений объекта {i}"))

    window = QWidget()
    window.setObjectName("Page")
    window.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    window.setWindowTitle("ГИС управления светофорами — Объект (проверка)")
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(screen)
    window.resize(1166, 760)
    window.show()
    return app.exec()

if __name__ == "__main__":
    sys.exit(_preview())