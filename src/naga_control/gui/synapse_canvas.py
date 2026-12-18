"""Synapse 4-inspired interactive mouse canvas with leader lines and circular badges."""

from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QWidget

from naga_control.domain.actions import Action, DisabledAction
from naga_control.gui.actions_view import control_display_name, format_action_detail
from naga_control.gui.synapse_mouse_art import paint_side_mouse, paint_top_mouse
from naga_control.gui.synapse_theme import HYPERSHIFT_CYAN, RAZER_GREEN, make_dot_grid_brush

_TOP_LEFT_ORDER = (
    "scroll_up",
    "left_click",
    "middle_click",
    "scroll_down",
    "dpi_up",
    "dpi_down",
    "wheel_tilt_left",
)
_TOP_RIGHT_ORDER = (
    "right_click",
    "wheel_tilt_right",
    "top_front",
    "top_rear",
    "ring_finger",
    "profile_button",
)

_PASSTHROUGH_COLOR = QColor("#B4BCC8")
_DISABLED_COLOR = QColor("#FF4D4D")
_LEADER_COLOR = QColor("#5A626E")
_BADGE_BG = QColor("#1A1D22")
_BADGE_BORDER = QColor("#404752")

_FRIENDLY_DEFAULTS = {
    "left_click": "Left Click",
    "right_click": "Right Click",
    "middle_click": "Middle Click",
    "scroll_up": "Scroll Up",
    "scroll_down": "Scroll Down",
}


def format_synapse_binding(
    control_id: str, action: Action | None, accent: QColor
) -> tuple[str, QColor]:
    if action is None:
        return _FRIENDLY_DEFAULTS.get(control_id, "Default"), _PASSTHROUGH_COLOR
    if isinstance(action, DisabledAction):
        return "Disabled", _DISABLED_COLOR
    detail = format_action_detail(action)
    if len(detail) > 22:
        detail = detail[:21] + "..."
    return detail, accent


class SynapseMouseCanvas(QWidget):
    """Dot-grid interactive Naga canvas matching Razer Synapse 4's Customize layout."""

    control_selected = Signal(str)
    control_hovered = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setMouseTracking(True)
        self.setMinimumSize(480, 320)
        self._dot_brush = make_dot_grid_brush()
        self._view_mode = "top"
        self._layer = "standard"
        self._actions: dict[str, Action | None] = {}
        self._selected_id: str | None = None
        self._hovered_id: str | None = None
        self._hit_rects: list[tuple[str, QRectF]] = []

    def view_mode(self) -> str:
        return self._view_mode

    def layer(self) -> str:
        return self._layer

    def selected_control(self) -> str | None:
        return self._selected_id

    def labels(self) -> dict[str, str]:
        accent = self._accent()
        return {
            cid: format_synapse_binding(cid, action, accent)[0]
            for cid, action in self._actions.items()
        }

    def set_view_mode(self, mode: str) -> None:
        if mode not in {"top", "plate_12", "plate_6", "plate_2"}:
            return
        self._view_mode = mode
        self.update()

    def set_layer(self, layer: str) -> None:
        self._layer = "hypershift" if layer == "hypershift" else "standard"
        self.update()

    def set_actions(self, actions: Mapping[str, Action | None]) -> None:
        self._actions = dict(actions)
        self.update()

    def set_selected(self, control_id: str | None) -> None:
        self._selected_id = control_id
        self.update()

    def set_hovered(self, control_id: str | None) -> None:
        if control_id != self._hovered_id:
            self._hovered_id = control_id
            self.update()

    def _accent(self) -> QColor:
        return QColor(HYPERSHIFT_CYAN if self._layer == "hypershift" else RAZER_GREEN)

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), self._dot_brush)

        self._hit_rects = []
        w, h = float(self.width()), float(self.height())
        accent = self._accent()

        if self._view_mode == "top":
            mouse_w = min(w * 0.34, h * 0.56)
            mouse_rect = QRectF((w - mouse_w) / 2.0, h * 0.06, mouse_w, h * 0.88)
            anchors, mouse_hits = paint_top_mouse(
                painter,
                mouse_rect,
                hovered_id=self._hovered_id,
                selected_id=self._selected_id,
                accent=accent,
            )
            for cid, r in mouse_hits.items():
                self._hit_rects.append((cid, r))
            self._paint_top_callouts(painter, w, h, mouse_rect, anchors, accent)
        else:
            plate = {"plate_12": 12, "plate_6": 6, "plate_2": 2}[self._view_mode]
            plate_w = min(w * 0.28, h * 0.42)
            mouse_rect = QRectF((w - plate_w) / 2.0, h * 0.06, plate_w, h * 0.88)
            mouse_hits = paint_side_mouse(
                painter,
                mouse_rect,
                plate,
                hovered_id=self._hovered_id,
                selected_id=self._selected_id,
                accent=accent,
            )
            for cid, r in mouse_hits.items():
                self._hit_rects.append((cid, r))
            self._paint_plate_callouts(painter, w, h, mouse_rect, plate, accent)

    def _paint_top_callouts(
        self,
        painter: QPainter,
        w: float,
        h: float,
        mouse_rect: QRectF,
        anchors: dict[str, QPointF],
        accent: QColor,
    ) -> None:
        left_x = max(16.0, mouse_rect.left() - 210.0)
        right_x = min(w - 200.0, mouse_rect.right() + 26.0)
        call_w, call_h = 184.0, 38.0
        for col, x, is_left in (
            (_TOP_LEFT_ORDER, left_x, True),
            (_TOP_RIGHT_ORDER, right_x, False),
        ):
            top_y = h * 0.12
            step_y = min(92.0, (h * 0.78) / max(len(col), 1))
            for idx, cid in enumerate(col):
                rect = QRectF(x, top_y + idx * step_y, call_w, call_h)
                self._hit_rects.append((cid, rect))
                anchor = anchors.get(cid, rect.center())
                self._draw_leader_callout(
                    painter, cid, rect, anchor, is_left=is_left, accent=accent
                )

    def _draw_leader_callout(
        self,
        painter: QPainter,
        cid: str,
        rect: QRectF,
        anchor: QPointF,
        *,
        is_left: bool,
        accent: QColor,
    ) -> None:
        active = cid in {self._selected_id, self._hovered_id}
        edge_x = rect.right() if is_left else rect.left()
        edge_y = rect.center().y()
        elbow_x = edge_x + (26.0 if is_left else -26.0)

        path = QPainterPath(anchor)
        path.lineTo(elbow_x, edge_y)
        path.lineTo(edge_x, edge_y)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(accent if active else _LEADER_COLOR, 1.8 if active else 1.1))
        painter.drawPath(path)

        painter.setBrush(QBrush(accent if active else _LEADER_COLOR))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(anchor, 3.2, 3.2)
        painter.drawEllipse(QPointF(edge_x, edge_y), 2.5, 2.5)

        if active:
            painter.setBrush(QBrush(QColor(accent.red(), accent.green(), accent.blue(), 22)))
            painter.setPen(QPen(accent, 1.4))
            painter.drawRoundedRect(rect, 5, 5)

        name_font = QFont()
        name_font.setPixelSize(11)
        painter.setFont(name_font)
        painter.setPen(QColor("#8E97A4"))
        align = Qt.AlignmentFlag.AlignRight if is_left else Qt.AlignmentFlag.AlignLeft
        name_rect = QRectF(rect.left() + 8, rect.top() + 2, rect.width() - 16, 15)
        painter.drawText(
            name_rect, align | Qt.AlignmentFlag.AlignVCenter, control_display_name(cid)
        )

        bind_text, bind_color = format_synapse_binding(cid, self._actions.get(cid), accent)
        bind_font = QFont()
        bind_font.setPixelSize(13)
        bind_font.setWeight(QFont.Weight.Bold)
        painter.setFont(bind_font)
        painter.setPen(bind_color)
        bind_rect = QRectF(rect.left() + 8, rect.top() + 17, rect.width() - 16, 19)
        painter.drawText(bind_rect, align | Qt.AlignmentFlag.AlignVCenter, bind_text)

    def _paint_plate_callouts(
        self,
        painter: QPainter,
        w: float,
        h: float,
        mouse_rect: QRectF,
        plate: int,
        accent: QColor,
    ) -> None:
        if plate == 12:
            left_ids = [f"side_12_{i}" for i in range(1, 7)]
            right_ids = [f"side_12_{i}" for i in range(7, 13)]
        elif plate == 6:
            left_ids = [f"side_6_{i}" for i in range(1, 4)]
            right_ids = [f"side_6_{i}" for i in range(4, 7)]
        else:
            left_ids = ["side_2_front"]
            right_ids = ["side_2_rear"]

        row_w, row_h = 190.0, 34.0
        left_x = max(18.0, mouse_rect.left() - row_w - 30.0)
        right_x = min(w - row_w - 18.0, mouse_rect.right() + 30.0)
        for group, x, is_left, offset in (
            (left_ids, left_x, True, 1),
            (right_ids, right_x, False, len(left_ids) + 1),
        ):
            top_y = h * 0.14 if len(group) > 3 else h * 0.28
            step_y = min(76.0, (h * 0.74) / max(len(group), 1))
            for idx, cid in enumerate(group):
                rect = QRectF(x, top_y + idx * step_y, row_w, row_h)
                self._hit_rects.append((cid, rect))
                self._draw_plate_row(
                    painter, cid, str(offset + idx), rect, is_left=is_left, accent=accent
                )

    def _draw_plate_row(
        self,
        painter: QPainter,
        cid: str,
        badge_num: str,
        rect: QRectF,
        *,
        is_left: bool,
        accent: QColor,
    ) -> None:
        active = cid in {self._selected_id, self._hovered_id}
        if active:
            painter.setBrush(QBrush(QColor(accent.red(), accent.green(), accent.blue(), 22)))
            painter.setPen(QPen(accent, 1.4))
            painter.drawRoundedRect(rect, 5, 5)

        badge_d = 26.0
        bx = rect.right() - badge_d - 4.0 if is_left else rect.left() + 4.0
        by = rect.center().y() - badge_d / 2.0
        badge_rect = QRectF(bx, by, badge_d, badge_d)
        painter.setBrush(QBrush(accent if active else _BADGE_BG))
        painter.setPen(QPen(accent if active else _BADGE_BORDER, 1.5))
        painter.drawEllipse(badge_rect)

        b_font = QFont()
        b_font.setPixelSize(12)
        b_font.setWeight(QFont.Weight.Bold)
        painter.setFont(b_font)
        painter.setPen(QColor("#0B0B0B") if active else QColor("#E2E8F0"))
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_num)

        bind_text, bind_color = format_synapse_binding(cid, self._actions.get(cid), accent)
        t_font = QFont()
        t_font.setPixelSize(13)
        t_font.setWeight(QFont.Weight.Bold)
        painter.setFont(t_font)
        painter.setPen(bind_color)
        if is_left:
            t_rect = QRectF(rect.left() + 6, rect.top(), bx - rect.left() - 16, rect.height())
            align = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        else:
            t_rect = QRectF(
                bx + badge_d + 10, rect.top(), rect.right() - (bx + badge_d + 16), rect.height()
            )
            align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        painter.drawText(t_rect, align, bind_text)

    def _control_at(self, pos: QPointF) -> str | None:
        for cid, rect in reversed(self._hit_rects):
            if rect.contains(pos):
                return cid
        return None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        cid = self._control_at(event.position())
        self.setCursor(Qt.CursorShape.PointingHandCursor if cid else Qt.CursorShape.ArrowCursor)
        if cid != self._hovered_id:
            self._hovered_id = cid
            self.control_hovered.emit(cid or "")
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: object) -> None:
        del event
        if self._hovered_id is not None:
            self._hovered_id = None
            self.control_hovered.emit("")
            self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            cid = self._control_at(event.position())
            if cid is not None:
                self._selected_id = cid
                self.control_selected.emit(cid)
                self.update()
        super().mousePressEvent(event)
