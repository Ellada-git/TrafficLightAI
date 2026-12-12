from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QHelpEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QResizeEvent,
    QTransform,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsPolygonItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QToolTip,
    QWidget,
)

from src.client.services.demo_data import ApproachRead, TrafficObjectDetail
from src.client.ui.charts import LOAD_LEGEND, load_bucket
from src.client.ui.theme import (
    COLOR_BORDER,
    COLOR_SURFACE,
    COLOR_TEXT,
    COLOR_TEXT_MUTED,
    FONT_SIZE_SMALL,
    LAMP_GREEN,
    LAMP_OFF,
    LAMP_RED,
    LAMP_YELLOW,
    LOAD_SCALE,
    SPACING_S,
)

OUTLINE = "#52606D"
ROAD_FILL = "#E4E7EB"
LANE_LINE = "#9AA5B1"
ARROW_COLOR = "#344054"

STATE_LABELS = {"GREEN": "зелёный", "YELLOW": "жёлтый", "RED": "красный"}
SIDE_LABELS = {0: "с севера", 90: "с востока", 180: "с юга", 270: "с запада"}
LAMP_COLORS = {"RED": LAMP_RED, "YELLOW": LAMP_YELLOW, "GREEN": LAMP_GREEN}

LANE_W = 18.0
ROAD_LENGTH = 240.0
SCENE_W = 310.0
SCENE_H = 262.0
LABEL_W, LABEL_H = 172.0, 40.0
Z_ROAD, Z_LINES, Z_QUEUE, Z_MARKS, Z_TOP = 0, 1, 2, 3, 4


def _pen(color: str, width: float = 1.0, style: Qt.PenStyle = Qt.PenStyle.SolidLine) -> QPen:
    pen = QPen(QColor(color), width, style)
    pen.setCosmetic(False)
    return pen


class IntersectionView(QGraphicsView):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self._scene.setSceneRect(-SCENE_W, -SCENE_H, SCENE_W * 2, SCENE_H * 2)
        self.setScene(self._scene)

        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setBackgroundBrush(QBrush(QColor(COLOR_SURFACE)))
        self.setMinimumSize(380, 320)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setInteractive(True)

    def sizeHint(self) -> QSize:
        return QSize(520, 460)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        self.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def set_detail(self, detail: TrafficObjectDetail | None) -> None:
        self._scene.clear()
        if detail is None or not detail.approaches:
            self._draw_empty("Нет данных об объекте")
            self._fit()
            return

        lane_count = max(len(a.lanes) for a in detail.approaches)
        half = lane_count * LANE_W
        measurements = {m.lane_id: m for m in detail.measurements}
        states = {s.signal_group_id: s.state for s in detail.signal_states}

        self._add(QGraphicsRectItem(QRectF(-half, -half, half * 2, half * 2)),
                  brush=ROAD_FILL, z=Z_ROAD)
        for approach in detail.approaches:
            self._draw_approach(approach, half, lane_count, measurements)
        for approach in detail.approaches:
            self._draw_lamp(approach, half, lane_count, detail, states)
            self._draw_label(approach, half, lane_count, measurements)
        self._draw_center(half, detail)
        if not measurements:
            self._draw_notice("Данные наблюдения недоступны")
        self._fit()

    def _add(self, item: QGraphicsItem, pen: QPen | str | None = None,
             brush: str | None = None, z: int = 0, rotation: float = 0.0) -> QGraphicsItem:
        if hasattr(item, "setPen"):
            if pen is None:
                item.setPen(QPen(Qt.PenStyle.NoPen))
            else:
                item.setPen(_pen(pen) if isinstance(pen, str) else pen)
        if brush is not None and hasattr(item, "setBrush"):
            item.setBrush(QBrush(QColor(brush)))
        item.setZValue(z)
        item.setRotation(rotation)
        self._scene.addItem(item)
        return item

    def _draw_empty(self, text: str) -> None:
        label = QGraphicsSimpleTextItem(text)
        label.setBrush(QBrush(QColor(COLOR_TEXT_MUTED)))
        font = QFont(self.font())
        font.setPointSizeF(11)
        label.setFont(font)
        rect = label.boundingRect()
        label.setPos(-rect.width() / 2, -rect.height() / 2)
        self._scene.addItem(label)

    def _draw_notice(self, text: str) -> None:
        label = QGraphicsSimpleTextItem(text)
        label.setBrush(QBrush(QColor(OUTLINE)))
        font = QFont(self.font())
        font.setPointSizeF(10)
        font.setBold(True)
        label.setFont(font)
        rect = label.boundingRect()
        label.setPos(-rect.width() / 2, SCENE_H - rect.height() - 4)
        label.setZValue(Z_TOP)
        self._scene.addItem(label)

    def _draw_approach(self, approach: ApproachRead, half: float, lane_count: int,
                       measurements: dict) -> None:
        rotation = float(approach.heading_deg)
        top = -ROAD_LENGTH
        # Дорога: встречные и попутные полосы подхода.
        self._add(QGraphicsRectItem(QRectF(-half, top, half * 2, ROAD_LENGTH - half)),
                  brush=ROAD_FILL, z=Z_ROAD, rotation=rotation)

        # Границы полос (пунктир) и осевая линия.
        for k in range(1, lane_count):
            for x in (-k * LANE_W, k * LANE_W):
                line = QPainterPath(QPointF(x, top))
                line.lineTo(x, -half)
                self._add(QGraphicsPathItem(line),
                          pen=_pen(LANE_LINE, 1.0, Qt.PenStyle.DashLine), z=Z_LINES, rotation=rotation)
        center = QPainterPath(QPointF(0, top))
        center.lineTo(0, -half)
        self._add(QGraphicsPathItem(center), pen=_pen(OUTLINE, 2.0), z=Z_LINES, rotation=rotation)

        # Очереди по полосам: длина — доля контролируемой зоны, цвет — шкала загруженности.
        for lane in approach.lanes:
            measurement = measurements.get(lane.lane_id)
            if measurement is None or measurement.queue_length_m <= 0:
                continue
            share = min(measurement.queue_length_m / approach.monitored_length_m, 1.0)
            length = max(share * (ROAD_LENGTH - half - 4), 4.0)
            x = -lane.lane_no * LANE_W
            bar = QGraphicsRectItem(QRectF(x + 2, -half - length, LANE_W - 4, length))
            self._add(bar, pen=_pen(OUTLINE), brush=LOAD_SCALE[load_bucket(share * 100)],
                      z=Z_QUEUE, rotation=rotation)
            bar.setToolTip(
                f"Подход {approach.approach_no}, полоса {lane.lane_no}: очередь "
                f"{measurement.queue_length_m:.0f} м, загрузка зоны {share * 100:.0f}%"
            )

        # Стоп-линия.
        stop = QPainterPath(QPointF(-lane_count * LANE_W, -half))
        stop.lineTo(0, -half)
        self._add(QGraphicsPathItem(stop), pen=_pen(COLOR_TEXT, 4.0), z=Z_MARKS, rotation=rotation)

        # Стрелки направлений по полосам.
        for lane in approach.lanes:
            self._draw_arrows(lane, half, rotation)

    def _draw_arrows(self, lane, half: float, rotation: float) -> None:
        x = -(lane.lane_no - 0.5) * LANE_W
        y0 = -half - 46.0
        for movement in lane.movements:
            code = movement.movement_type_code
            path = QPainterPath()
            head = QPolygonF()
            if code == "STRAIGHT":
                path.moveTo(x, y0)
                path.lineTo(x, y0 + 28)
                head = QPolygonF([QPointF(x, y0 + 35), QPointF(x - 4.5, y0 + 26), QPointF(x + 4.5, y0 + 26)])
            elif code in ("LEFT", "RIGHT"):
                sign = 1.0 if code == "LEFT" else -1.0
                path.moveTo(x, y0)
                path.lineTo(x, y0 + 22)
                path.lineTo(x + sign * 5, y0 + 22)
                tip = x + sign * 12
                head = QPolygonF([QPointF(tip, y0 + 22), QPointF(tip - sign * 7, y0 + 17.5),
                                  QPointF(tip - sign * 7, y0 + 26.5)])
            else:
                continue
            self._add(QGraphicsPathItem(path), pen=_pen(ARROW_COLOR, 2.0), z=Z_TOP, rotation=rotation)
            self._add(QGraphicsPolygonItem(head), pen=_pen(ARROW_COLOR, 1.0), brush=ARROW_COLOR,
                      z=Z_TOP, rotation=rotation)

    def _map(self, point: QPointF, heading: int) -> QPointF:
        return QTransform().rotate(float(heading)).map(point)

    def _draw_lamp(self, approach: ApproachRead, half: float, lane_count: int,
                   detail: TrafficObjectDetail, states: dict) -> None:
        group_id = next((m.signal_group_id for lane in approach.lanes for m in lane.movements), None)
        state = states.get(group_id, "RED")
        center = self._map(QPointF(-lane_count * LANE_W - 28, -half - 4), approach.heading_deg)

        width, height = 18.0, 50.0
        housing = QPainterPath()
        housing.addRoundedRect(QRectF(-width / 2, -height / 2, width, height), 5, 5)
        box = QGraphicsPathItem(housing)
        box.setPos(center)
        group = next((g for g in detail.signal_groups if g.signal_group_id == group_id), None)
        box.setToolTip(
            f"Подход {approach.approach_no}"
            + (f", группа {group.code}" if group else "")
            + f": {STATE_LABELS.get(state, state)}"
        )
        self._add(box, pen=_pen(OUTLINE, 1.5), brush=COLOR_SURFACE, z=Z_TOP)

        for offset, name in ((-15.0, "RED"), (0.0, "YELLOW"), (15.0, "GREEN")):
            path = QPainterPath()
            path.addEllipse(QRectF(-6, -6, 12, 12))
            lamp_item = QGraphicsPathItem(path)
            lamp_item.setPos(center.x(), center.y() + offset)
            self._add(lamp_item, pen=_pen(OUTLINE, 1.0),
                      brush=LAMP_COLORS[name] if name == state else LAMP_OFF, z=Z_TOP + 1)

    def _draw_label(self, approach: ApproachRead, half: float, lane_count: int,
                    measurements: dict) -> None:
        local = QPointF(-lane_count * LANE_W - 8 - LABEL_W / 2, -ROAD_LENGTH + LABEL_H / 2 + 4)
        center = self._map(local, approach.heading_deg)
        rect = QRectF(center.x() - LABEL_W / 2, center.y() - LABEL_H / 2, LABEL_W, LABEL_H)

        path = QPainterPath()
        path.addRoundedRect(rect, 4, 4)
        self._add(QGraphicsPathItem(path), pen=_pen(COLOR_BORDER), brush=COLOR_SURFACE, z=Z_TOP)

        lengths = [measurements[lane.lane_id].queue_length_m
                   for lane in approach.lanes if lane.lane_id in measurements]
        queue_text = f"{max(lengths):.0f} м" if lengths else "нет данных"

        title_font = QFont(self.font())
        title_font.setPointSizeF(FONT_SIZE_SMALL + 0.5)
        title_font.setBold(True)
        plain_font = QFont(self.font())
        plain_font.setPointSizeF(FONT_SIZE_SMALL)
        street = QFontMetrics(plain_font).elidedText(
            approach.street_name or "", Qt.TextElideMode.ElideRight, int(LABEL_W - 12)
        )
        for text, font, color, dy in (
            (f"Подход {approach.approach_no} · {queue_text}", title_font, COLOR_TEXT, 3.0),
            (street, plain_font, COLOR_TEXT_MUTED, 21.0),
        ):
            item = QGraphicsSimpleTextItem(text)
            item.setFont(font)
            item.setBrush(QBrush(QColor(color)))
            item.setPos(rect.left() + 6, rect.top() + dy)
            item.setZValue(Z_TOP + 1)
            self._scene.addItem(item)

    def _draw_center(self, half: float, detail: TrafficObjectDetail) -> None:
        text = f"Фаза {detail.current_phase_no}"
        item = QGraphicsSimpleTextItem(text)
        font = QFont(self.font())
        font.setPointSizeF(11)
        font.setBold(True)
        item.setFont(font)
        item.setBrush(QBrush(QColor(COLOR_TEXT)))
        rect = item.boundingRect()
        item.setPos(-rect.width() / 2, -rect.height() / 2)
        item.setZValue(Z_TOP)
        self._scene.addItem(item)


class LoadLegend(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING_S)

        caption = QLabel("Загрузка зоны наблюдения:")
        caption.setProperty("role", "muted")
        layout.addWidget(caption)
        for color, text in zip(LOAD_SCALE, LOAD_LEGEND):
            swatch = QFrame()
            swatch.setFixedSize(12, 12)
            swatch.setStyleSheet(f"background: {color}; border: 1px solid {OUTLINE};")
            layout.addWidget(swatch)
            label = QLabel(text)
            label.setProperty("role", "muted")
            layout.addWidget(label)
            layout.addSpacing(4)
        layout.addStretch(1)


@dataclass(frozen=True)
class TimelineSegment:
    kind: str          # green | yellow | all_red
    seconds: float
    caption: str       # подпись внутри такта (может быть пустой)
    tooltip: str


@dataclass(frozen=True)
class TimelineRow:
    title: str
    segments: tuple[TimelineSegment, ...]
    marker_s: float | None = None
    marker_caption: str = ""


class PhaseTimeline(QWidget):
    PAD_X = 4
    PAD_R = 22
    BAR_H = 30
    TITLE_H = 28
    ROW_GAP = 14
    AXIS_H = 22
    LEGEND_H = 24

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: tuple[TimelineRow, ...] = ()
        self._hits: list[tuple[QRectF, str]] = []
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._update_height()

    def set_rows(self, rows: tuple[TimelineRow, ...]) -> None:
        self._rows = rows
        self._update_height()
        self.update()

    def _update_height(self) -> None:
        count = max(len(self._rows), 1)
        height = 8 + count * (self.TITLE_H + self.BAR_H + self.ROW_GAP) + self.AXIS_H + self.LEGEND_H
        self.setMinimumHeight(height)

    def sizeHint(self) -> QSize:
        return QSize(420, self.minimumHeight())

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        small = QFont(self.font())
        small.setPointSizeF(FONT_SIZE_SMALL)
        painter.setFont(small)
        self._hits = []

        if not self._rows:
            painter.setPen(QColor(COLOR_TEXT_MUTED))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Нет данных о программе")
            return

        longest = max(sum(s.seconds for s in row.segments) for row in self._rows) or 1.0
        width = self.width() - self.PAD_X - self.PAD_R
        scale = width / longest

        y = 4.0
        for row in self._rows:
            self._draw_row(painter, row, y, scale, small)
            y += self.TITLE_H + self.BAR_H + self.ROW_GAP

        self._draw_axis(painter, y - self.ROW_GAP + 4, longest, scale)
        self._draw_legend(painter, self.height() - self.LEGEND_H + 4)

    def _draw_row(self, painter: QPainter, row: TimelineRow, y: float, scale: float, font: QFont) -> None:
        bold = QFont(font)
        bold.setBold(True)
        painter.setFont(bold)
        painter.setPen(QColor(COLOR_TEXT))
        title_w = self.width() * 0.55
        painter.drawText(QRectF(self.PAD_X, y, title_w, self.TITLE_H - 10),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         QFontMetrics(bold).elidedText(row.title, Qt.TextElideMode.ElideRight, int(title_w)))
        if row.marker_s is not None and row.marker_caption:
            painter.drawText(QRectF(self.width() * 0.45, y, self.width() * 0.55 - self.PAD_X, self.TITLE_H - 10),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, row.marker_caption)
        painter.setFont(font)

        bar_top = y + self.TITLE_H
        x = float(self.PAD_X)
        for segment in row.segments:
            rect = QRectF(x, bar_top, segment.seconds * scale, self.BAR_H)
            self._draw_segment(painter, rect, segment, font)
            self._hits.append((rect, segment.tooltip))
            x += rect.width()

        if row.marker_s is not None:
            mx = self.PAD_X + row.marker_s * scale
            painter.setPen(QPen(QColor(COLOR_TEXT), 2))
            painter.drawLine(QPointF(mx, bar_top - 4), QPointF(mx, bar_top + self.BAR_H + 4))
            painter.setBrush(QColor(COLOR_TEXT))
            painter.drawPolygon(QPolygonF([QPointF(mx - 5, bar_top - 9), QPointF(mx + 5, bar_top - 9),
                                           QPointF(mx, bar_top - 2)]))
            painter.setBrush(Qt.BrushStyle.NoBrush)

    @staticmethod
    def _segment_style(kind: str) -> tuple[QBrush, str]:
        if kind == "green":
            return QBrush(QColor(LAMP_GREEN)), COLOR_TEXT
        if kind == "yellow":
            return QBrush(QColor(LAMP_YELLOW)), COLOR_TEXT
        return QBrush(QColor(LAMP_RED), Qt.BrushStyle.BDiagPattern), COLOR_TEXT

    def _draw_segment(self, painter: QPainter, rect: QRectF, segment: TimelineSegment, font: QFont) -> None:
        brush, text_color = self._segment_style(segment.kind)
        if segment.kind == "all_red":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLOR_SURFACE))
            painter.drawRect(rect)
        painter.setPen(QPen(QColor(OUTLINE), 1))
        painter.setBrush(brush)
        painter.drawRect(rect)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if segment.caption and rect.width() > QFontMetrics(font).horizontalAdvance(segment.caption) + 8:
            bold = QFont(font)
            bold.setBold(True)
            painter.setFont(bold)
            painter.setPen(QColor(text_color))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, segment.caption)
            painter.setFont(font)

    def _draw_axis(self, painter: QPainter, y: float, longest: float, scale: float) -> None:
        painter.setPen(QColor(COLOR_TEXT_MUTED))
        step = 10 if longest <= 120 else 20
        value = 0
        while value <= longest + 0.01:
            x = self.PAD_X + value * scale
            painter.setPen(QPen(QColor(COLOR_BORDER), 1))
            painter.drawLine(QPointF(x, y), QPointF(x, y + 4))
            painter.setPen(QColor(COLOR_TEXT_MUTED))
            painter.drawText(QRectF(x - 16, y + 4, 32, 14), Qt.AlignmentFlag.AlignCenter, f"{value}")
            value += step
        painter.drawText(QRectF(self.width() - self.PAD_R, y + 4, self.PAD_R, 14),
                         Qt.AlignmentFlag.AlignCenter, "с")

    def _draw_legend(self, painter: QPainter, y: float) -> None:
        x = float(self.PAD_X)
        metrics = painter.fontMetrics()
        for kind, text in (("green", "Зелёный"), ("yellow", "Жёлтый"), ("all_red", "Всеобщий красный")):
            brush, _color = self._segment_style(kind)
            rect = QRectF(x, y + 2, 14, 12)
            if kind == "all_red":
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(COLOR_SURFACE))
                painter.drawRect(rect)
            painter.setPen(QPen(QColor(OUTLINE), 1))
            painter.setBrush(brush)
            painter.drawRect(rect)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor(COLOR_TEXT_MUTED))
            painter.drawText(QRectF(x + 20, y, 140, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
            x += 20 + metrics.horizontalAdvance(text) + 18
        painter.setPen(QColor(COLOR_TEXT_MUTED))

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            assert isinstance(event, QHelpEvent)
            pos = QPointF(event.pos())
            for rect, tip in self._hits:
                if rect.contains(pos) and tip:
                    QToolTip.showText(event.globalPos(), tip, self)
                    break
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)
