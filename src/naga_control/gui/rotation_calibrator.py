"""Interactive drag-strip widget for host-side sensor rotation calibration."""

from __future__ import annotations

import math
from collections.abc import Callable

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QFrame


def compute_calibrated_angle(base_angle: int, dx: float, dy: float) -> int | None:
    """Compute a clamped -44..+44 rotation angle from a left-to-right drag vector."""
    if dx < 30.0:
        return None
    delta = round(-math.degrees(math.atan2(dy, dx)))
    return max(-44, min(44, base_angle + delta))


class RotationCalibrationStrip(QFrame):
    """Compact drag pad: drag left-to-right naturally to calibrate sensor angle."""

    angle_calibrated = Signal(int)

    def __init__(self, base_angle: Callable[[], int]) -> None:
        super().__init__()
        self._base_angle = base_angle
        self._start: QPointF | None = None
        self._current: QPointF | None = None
        self.setFixedHeight(46)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setStyleSheet(
            "RotationCalibrationStrip { background-color: #14171C; "
            "border: 1px solid #2C313A; border-radius: 6px; }"
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = event.position()
            self._current = event.position()
            self.update()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._start is not None:
            self._current = event.position()
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._start is not None:
            end = event.position()
            dx = end.x() - self._start.x()
            dy = end.y() - self._start.y()
            self._start = None
            self._current = None
            self.update()
            angle = compute_calibrated_angle(self._base_angle(), dx, dy)
            if angle is not None:
                self.angle_calibrated.emit(angle)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cy = self.height() / 2.0
        guide_pen = QPen(QColor("#2E3440"), 1.0, Qt.PenStyle.DashLine)
        painter.setPen(guide_pen)
        painter.drawLine(QPointF(10.0, cy), QPointF(self.width() - 10.0, cy))
        if self._start is not None and self._current is not None:
            painter.setPen(QPen(QColor("#44D62C"), 2.0))
            painter.drawLine(self._start, self._current)
        else:
            painter.setPen(QColor("#8B94A3"))
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "Drag left → right naturally to calibrate angle",
            )
        painter.end()
