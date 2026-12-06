"""A small labelled chart for the Behaviour and Limits pages: lines or grouped bars over named points."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget


class SimpleChart(QWidget):
    """series: [{"label", "color", "values": [float | None, ...]}], one value per label."""

    def __init__(self, theme, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._labels: list[str] = []
        self._series: list[dict] = []
        self._kind = "line"
        self._format: Callable[[float], str] = lambda value: f"{value:.0f}"
        self._high: float | None = None
        self._empty = "No data in this range"
        self._details: Callable[[int], list[str]] | None = None
        self._hidden: set[str] = set()
        self._legend_hits: list[tuple[QRectF, str]] = []
        self.setMinimumHeight(260)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_chart(self, labels: list[str], series: list[dict], kind: str = "line",
                  value_format: Callable[[float], str] | None = None, high: float | None = None,
                  empty: str = "No data in this range", details: Callable[[int], list[str]] | None = None) -> None:
        self._labels, self._series, self._kind = list(labels), list(series), kind
        self._format = value_format or self._format
        self._high, self._empty, self._details = high, empty, details
        self._hidden &= {item["label"] for item in self._series}
        self.update()

    def apply_theme(self) -> None:
        self.update()

    def _visible(self) -> list[dict]:
        return [item for item in self._series if item["label"] not in self._hidden]

    def _plot(self) -> QRectF:
        return QRectF(58, 34, max(40, self.width() - 72), max(40, self.height() - 66))

    def _values(self) -> list[float]:
        return [value for item in self._visible() for value in item["values"] if value is not None]

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        tokens = self._theme.tokens
        painter.fillRect(self.rect(), QColor(tokens["panel2"]))
        plot = self._plot()
        self._draw_legend(painter)
        values = self._values()
        if not self._labels or not values:
            painter.setPen(QColor(tokens["text3"]))
            painter.drawText(plot, Qt.AlignCenter, self._empty)
            return
        maximum = self._high or max(values) or 1
        painter.setPen(QPen(QColor(tokens["border"]), 1))
        for step in range(5):
            y = plot.bottom() - plot.height() * step / 4
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor(tokens["text3"]))
            painter.drawText(QRectF(0, y - 8, 52, 16), Qt.AlignRight | Qt.AlignVCenter, self._format(maximum * step / 4))
            painter.setPen(QPen(QColor(tokens["border"]), 1))
        if self._kind == "bar":
            self._draw_bars(painter, plot, maximum)
        else:
            self._draw_lines(painter, plot, maximum)
        self._draw_x_labels(painter, plot)

    def _x(self, index: int, plot: QRectF) -> float:
        if self._kind == "bar" or len(self._labels) == 1:
            slot = plot.width() / max(1, len(self._labels))
            return plot.left() + slot * (index + .5)
        return plot.left() + plot.width() * index / (len(self._labels) - 1)

    def _draw_lines(self, painter: QPainter, plot: QRectF, maximum: float) -> None:
        for item in self._visible():
            color = QColor(item["color"])
            previous = None
            for index, value in enumerate(item["values"]):
                if value is None:
                    previous = None if not item.get("bridge") else previous
                    continue
                point = QPointF(self._x(index, plot), plot.bottom() - min(1.0, value / maximum) * plot.height())
                if previous is not None:
                    painter.setPen(QPen(color, 2))
                    painter.drawLine(previous, point)
                painter.setPen(Qt.NoPen)
                painter.setBrush(color)
                painter.drawEllipse(point, 3.2, 3.2)
                previous = point

    def _draw_bars(self, painter: QPainter, plot: QRectF, maximum: float) -> None:
        visible = self._visible()
        slot = plot.width() / max(1, len(self._labels))
        width = max(2.0, min(26.0, slot * .78 / max(1, len(visible))))
        for index in range(len(self._labels)):
            left = plot.left() + slot * index + (slot - width * len(visible)) / 2
            for position, item in enumerate(visible):
                value = item["values"][index] if index < len(item["values"]) else None
                if value is None:
                    continue
                height = min(1.0, value / maximum) * plot.height()
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(item["color"]))
                painter.drawRoundedRect(QRectF(left + position * width, plot.bottom() - height, max(1.0, width - 2), height), 2, 2)

    def _draw_x_labels(self, painter: QPainter, plot: QRectF) -> None:
        painter.setPen(QColor(self._theme.tokens["text3"]))
        metrics = painter.fontMetrics()
        widest = max(metrics.horizontalAdvance(label) for label in self._labels) + 12
        step = max(1, int(len(self._labels) * widest / max(1.0, plot.width())) + 1)
        for index in range(0, len(self._labels), step):
            x = self._x(index, plot)
            left = min(max(0.0, x - widest / 2), self.width() - widest)
            painter.drawText(QRectF(left, plot.bottom() + 6, widest, 18), Qt.AlignHCenter | Qt.AlignTop,
                             self._labels[index])

    def _draw_legend(self, painter: QPainter) -> None:
        self._legend_hits = []
        if len(self._series) < 2:
            return
        x = 58.0
        metrics = painter.fontMetrics()
        for item in self._series:
            text = item["label"]
            width = metrics.horizontalAdvance(text) + 22
            if x + width > self.width() - 8:
                break
            rect = QRectF(x, 8, width, 18)
            color = QColor(item["color"])
            hidden = text in self._hidden
            if hidden:
                color.setAlpha(70)
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(x, 13, 9, 9), 2, 2)
            painter.setPen(QColor(self._theme.tokens["text3" if hidden else "text2"]))
            painter.drawText(QRectF(x + 14, 8, width - 14, 18), Qt.AlignLeft | Qt.AlignVCenter, text)
            self._legend_hits.append((rect, text))
            x += width + 10

    def mousePressEvent(self, event) -> None:
        for rect, text in self._legend_hits:
            if rect.contains(event.position()):
                self._hidden ^= {text}
                self.update()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        plot = self._plot()
        position = event.position()
        if not self._labels or not plot.adjusted(-6, -6, 6, 6).contains(position):
            QToolTip.hideText()
            return
        index = min(range(len(self._labels)), key=lambda item: abs(self._x(item, plot) - position.x()))
        lines = [self._labels[index]]
        for item in self._visible():
            value = item["values"][index] if index < len(item["values"]) else None
            lines.append(f"{item['label']}: {'—' if value is None else self._format(value)}")
        if self._details:
            lines.extend(line for line in self._details(index) if line)
        QToolTip.showText(event.globalPosition().toPoint(), "\n".join(lines), self)
