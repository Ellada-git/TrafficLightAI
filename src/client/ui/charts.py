from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from src.client.services.demo_data import NetworkSnapshot, WaitSeries
from src.client.ui.theme import (
    COLOR_ACCENT,
    COLOR_BORDER,
    COLOR_SURFACE,
    COLOR_TEXT,
    COLOR_TEXT_MUTED,
    FONT_SIZE_SMALL,
    LOAD_SCALE,
)

LOAD_LEGEND = ("<20%", "20–40%", "40–60%", "60–80%", ">80%")
NODE_OUTLINE = "#52606D"
GRID_LINE = "#E4E7EB"

SERIES_COLORS = ("#1F5FA8", "#0B5D75", "#5925DC", "#93370D", "#344054")
SERIES_MARKERS = ("circle", "square", "triangle", "diamond", "circle")


def load_bucket(percent: float) -> int:
    if percent < 20:
        return 0
    if percent < 40:
        return 1
    if percent < 60:
        return 2
    if percent < 80:
        return 3
    return 4

def _text_on_bucket(bucket: int) -> QColor:
    return QColor(COLOR_TEXT if bucket <= 2 else "#FFFFFF")

def _small_font(base: QFont, bold: bool = False) -> QFont:
    font = QFont(base)
    font.setPointSizeF(FONT_SIZE_SMALL)
    font.setBold(bold)
    return font

class NetworkLoadMap(QWidget):
    NODE_RADIUS = 20

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._network: NetworkSnapshot | None = None
        self._selected_id: int | None = None
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setToolTip("Загруженность перекрёстков и перегонов, %")

    def sizeHint(self) -> QSize:
        return QSize(420, 280)

    def set_network(self, network: NetworkSnapshot) -> None:
        self._network = network
        self.update()

    def set_selected(self, node_id: int | None) -> None:
        self._selected_id = node_id
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (имя задано Qt)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(_small_font(self.font()))
        metrics = painter.fontMetrics()

        legend_height = 24
        self._draw_legend(painter, metrics, legend_height)

        network = self._network
        if network is None or not network.nodes:
            painter.setPen(QColor(COLOR_TEXT_MUTED))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Нет данных")
            return

        area = QRectF(self.rect()).adjusted(40, 36, -40, -(legend_height + 44))
        points = {
            node.node_id: QPointF(
                area.left() + node.x * area.width(), area.top() + node.y * area.height()
            )
            for node in network.nodes
        }

        for link in network.links:
            self._draw_link(painter, points[link.from_id], points[link.to_id], link.load_pct)
        for link in network.links:
            self._draw_link_label(painter, metrics, points[link.from_id], points[link.to_id], link.load_pct)
        for node in network.nodes:
            self._draw_node(painter, metrics, node, points[node.node_id])

    # Отрисовка частей
    def _draw_link(self, painter: QPainter, a: QPointF, b: QPointF, pct: int) -> None:
        outer = QPen(QColor(NODE_OUTLINE), 9)
        outer.setCapStyle(Qt.PenCapStyle.RoundCap)
        inner = QPen(QColor(LOAD_SCALE[load_bucket(pct)]), 7)
        inner.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(outer)
        painter.drawLine(a, b)
        painter.setPen(inner)
        painter.drawLine(a, b)

    def _draw_link_label(
        self, painter: QPainter, metrics: QFontMetrics, a: QPointF, b: QPointF, pct: int
    ) -> None:
        text = f"{pct}%"
        mid = QPointF((a.x() + b.x()) / 2, (a.y() + b.y()) / 2)
        width = metrics.horizontalAdvance(text) + 10
        rect = QRectF(mid.x() - width / 2, mid.y() - 9, width, 18)
        painter.setPen(QPen(QColor(COLOR_BORDER), 1))
        painter.setBrush(QColor(COLOR_SURFACE))
        painter.drawRoundedRect(rect, 4, 4)
        painter.setPen(QColor(COLOR_TEXT))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.setBrush(Qt.BrushStyle.NoBrush)

    def _draw_node(self, painter: QPainter, metrics: QFontMetrics, node, center: QPointF) -> None:
        radius = self.NODE_RADIUS
        bucket = load_bucket(node.load_pct)

        if node.node_id == self._selected_id:
            painter.setPen(QPen(QColor(COLOR_ACCENT), 3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(center, radius + 5, radius + 5)

        painter.setPen(QPen(QColor(NODE_OUTLINE), 1))
        painter.setBrush(QColor(LOAD_SCALE[bucket]))
        painter.drawEllipse(center, radius, radius)

        painter.setFont(_small_font(self.font(), bold=True))
        painter.setPen(_text_on_bucket(bucket))
        painter.drawText(
            QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2),
            Qt.AlignmentFlag.AlignCenter,
            f"{node.load_pct}%",
        )

        painter.setFont(_small_font(self.font()))
        label = metrics.elidedText(node.name, Qt.TextElideMode.ElideRight, 130)
        label_width = 130.0
        top_row = node.y <= 0.5
        label_y = center.y() - radius - metrics.height() - 6 if top_row else center.y() + radius + 6
        painter.setPen(QColor(COLOR_TEXT))
        painter.drawText(
            QRectF(center.x() - label_width / 2, label_y, label_width, metrics.height() + 2),
            Qt.AlignmentFlag.AlignCenter,
            label,
        )

    def _draw_legend(self, painter: QPainter, metrics: QFontMetrics, legend_height: int) -> None:
        swatch, gap, spacing = 12, 4, 10
        widths = [swatch + gap + metrics.horizontalAdvance(text) + spacing for text in LOAD_LEGEND]
        x = max(4.0, (self.width() - sum(widths) + spacing) / 2)
        y = self.height() - legend_height + 4
        for index, text in enumerate(LOAD_LEGEND):
            painter.setPen(QPen(QColor(NODE_OUTLINE), 1))
            painter.setBrush(QColor(LOAD_SCALE[index]))
            painter.drawRect(QRectF(x, y, swatch, swatch))
            painter.setPen(QColor(COLOR_TEXT_MUTED))
            painter.drawText(
                QRectF(x + swatch + gap, y - 3, widths[index], swatch + 6),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                text,
            )
            x += widths[index]
        painter.setBrush(Qt.BrushStyle.NoBrush)


class WaitTimeChart(QWidget):
    LEFT, RIGHT, BOTTOM = 40, 24, 28

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._labels: tuple[str, ...] = ()
        self._series: tuple[WaitSeries, ...] = ()
        self.setMinimumSize(320, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def sizeHint(self) -> QSize:
        return QSize(420, 260)

    def set_data(self, labels: tuple[str, ...], series: tuple[WaitSeries, ...]) -> None:
        self._labels = labels
        self._series = series
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(_small_font(self.font()))
        metrics = painter.fontMetrics()

        if not self._series or not self._labels:
            painter.setPen(QColor(COLOR_TEXT_MUTED))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Нет данных")
            return

        legend_height = self._draw_legend(painter, metrics)
        plot = QRectF(
            self.LEFT,
            legend_height + 12,
            self.width() - self.LEFT - self.RIGHT,
            self.height() - legend_height - 12 - self.BOTTOM,
        )
        if plot.height() < 40 or plot.width() < 60:
            return

        top_value = self._draw_axes(painter, metrics, plot)
        count = len(self._labels)
        step_x = plot.width() / (count - 1) if count > 1 else 0.0

        def point(index: int, value: float) -> QPointF:
            x = plot.left() + index * step_x if count > 1 else plot.center().x()
            return QPointF(x, plot.bottom() - value / top_value * plot.height())

        for number, series in enumerate(self._series):
            color = QColor(SERIES_COLORS[number % len(SERIES_COLORS)])
            pen = QPen(color, 2)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            points = [point(i, v) for i, v in enumerate(series.values[:count])]
            for first, second in zip(points, points[1:]):
                painter.drawLine(first, second)
            marker = SERIES_MARKERS[number % len(SERIES_MARKERS)]
            for item in points:
                self._draw_marker(painter, item, marker, color)

    # Части графика
    def _draw_legend(self, painter: QPainter, metrics: QFontMetrics) -> int:
        row_height = 20
        available = self.width() - self.LEFT - self.RIGHT
        x = y = 0
        for number, series in enumerate(self._series):
            width = 26 + metrics.horizontalAdvance(series.name) + 14
            if x + width > available and x > 0:
                x = 0
                y += row_height
            color = QColor(SERIES_COLORS[number % len(SERIES_COLORS)])
            origin_x, origin_y = self.LEFT + x, 4 + y
            painter.setPen(QPen(color, 2))
            painter.drawLine(QPointF(origin_x, origin_y + 9), QPointF(origin_x + 18, origin_y + 9))
            self._draw_marker(
                painter, QPointF(origin_x + 9, origin_y + 9),
                SERIES_MARKERS[number % len(SERIES_MARKERS)], color,
            )
            painter.setPen(QColor(COLOR_TEXT))
            painter.drawText(
                QRectF(origin_x + 24, origin_y, width, 18),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                series.name,
            )
            x += width
        return y + row_height + 4

    def _draw_axes(self, painter: QPainter, metrics: QFontMetrics, plot: QRectF) -> float:
        peak = max((max(s.values) for s in self._series if s.values), default=1.0)
        step = 10 if peak <= 50 else 20 if peak <= 100 else 50
        top_value = float(max(step, math.ceil(peak / step) * step))
        ticks = int(top_value // step)

        for tick in range(ticks + 1):
            value = tick * step
            y = plot.bottom() - value / top_value * plot.height()
            painter.setPen(QPen(QColor(GRID_LINE if tick else COLOR_BORDER), 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor(COLOR_TEXT_MUTED))
            painter.drawText(
                QRectF(0, y - 9, self.LEFT - 6, 18),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                str(value),
            )

        count = len(self._labels)
        step_x = plot.width() / (count - 1) if count > 1 else 0.0
        label_width = max(metrics.horizontalAdvance(text) for text in self._labels) + 10
        every = max(1, math.ceil(label_width / step_x)) if step_x else 1
        for index, text in enumerate(self._labels):
            if (count - 1 - index) % every:
                continue
            x = plot.left() + index * step_x if count > 1 else plot.center().x()
            painter.setPen(QColor(COLOR_TEXT_MUTED))
            painter.drawText(
                QRectF(x - label_width / 2, plot.bottom() + 6, label_width, 18),
                Qt.AlignmentFlag.AlignCenter,
                text,
            )
        return top_value

    @staticmethod
    def _draw_marker(painter: QPainter, center: QPointF, kind: str, color: QColor) -> None:
        painter.setPen(QPen(color, 1))
        painter.setBrush(color)
        size = 3.5
        if kind == "square":
            painter.drawRect(QRectF(center.x() - size, center.y() - size, size * 2, size * 2))
        elif kind == "triangle":
            painter.drawPolygon(
                QPolygonF([
                    QPointF(center.x(), center.y() - size - 1),
                    QPointF(center.x() - size - 1, center.y() + size),
                    QPointF(center.x() + size + 1, center.y() + size),
                ])
            )
        elif kind == "diamond":
            painter.drawPolygon(
                QPolygonF([
                    QPointF(center.x(), center.y() - size - 1),
                    QPointF(center.x() + size + 1, center.y()),
                    QPointF(center.x(), center.y() + size + 1),
                    QPointF(center.x() - size - 1, center.y()),
                ])
            )
        else:
            painter.drawEllipse(center, size, size)
        painter.setBrush(Qt.BrushStyle.NoBrush)
