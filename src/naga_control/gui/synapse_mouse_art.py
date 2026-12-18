"""High-DPI vector renderer for Razer Naga V3 Pro top view, side plates, and thumbnails."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)

_RAZER_GREEN = QColor("#44D62C")


def paint_top_mouse(
    painter: QPainter,
    bounds: QRectF,
    *,
    hovered_id: str | None,
    selected_id: str | None,
    accent: QColor,
) -> tuple[dict[str, QPointF], dict[str, QRectF]]:
    """Draw a sculpted top-down Naga V3 Pro and return (anchors, hit_rects)."""
    w = min(bounds.width(), bounds.height() * 0.64)
    h = w / 0.64
    cx, cy = bounds.center().x(), bounds.center().y()
    left, top = cx - w / 2.0, cy - h / 2.0

    def pt(nx: float, ny: float) -> QPointF:
        return QPointF(left + nx * w, top + ny * h)

    def rc(nx: float, ny: float, nw: float, nh: float) -> QRectF:
        return QRectF(left + nx * w, top + ny * h, nw * w, nh * h)

    # Soft ambient shadow
    shadow = QRadialGradient(cx, cy + h * 0.04, w * 0.65)
    shadow.setColorAt(0.0, QColor(0, 0, 0, 150))
    shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(shadow))
    painter.drawEllipse(QRectF(left - w * 0.08, top + h * 0.02, w * 1.16, h * 0.98))

    # Ergonomic Naga palm/body silhouette
    body = QPainterPath()
    body.moveTo(pt(0.24, 0.08))
    body.cubicTo(pt(0.36, 0.03), pt(0.64, 0.03), pt(0.76, 0.08))
    body.cubicTo(pt(0.84, 0.16), pt(0.86, 0.34), pt(0.92, 0.45))
    body.cubicTo(pt(0.95, 0.56), pt(0.88, 0.72), pt(0.82, 0.85))
    body.cubicTo(pt(0.74, 0.96), pt(0.58, 0.98), pt(0.48, 0.98))
    body.cubicTo(pt(0.32, 0.98), pt(0.18, 0.89), pt(0.14, 0.74))
    body.cubicTo(pt(0.10, 0.58), pt(0.12, 0.34), pt(0.16, 0.18))
    body.closeSubpath()

    grad = QLinearGradient(pt(0.15, 0.05), pt(0.85, 0.95))
    grad.setColorAt(0.0, QColor("#2B2F36"))
    grad.setColorAt(0.45, QColor("#1D2025"))
    grad.setColorAt(1.0, QColor("#141619"))
    painter.setBrush(QBrush(grad))
    painter.setPen(QPen(QColor("#3A404A"), 1.6))
    painter.drawPath(body)

    # Subtle glowing palm triple-serpent emblem
    palm_glow = QRadialGradient(pt(0.49, 0.74), w * 0.12)
    palm_glow.setColorAt(0.0, QColor(68, 214, 44, 95))
    palm_glow.setColorAt(1.0, QColor(68, 214, 44, 0))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(palm_glow))
    painter.drawEllipse(pt(0.49, 0.74), w * 0.12, w * 0.12)
    painter.setPen(QPen(_RAZER_GREEN, 1.8))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(pt(0.49, 0.74), w * 0.045, w * 0.045)

    # Interactive control hit rects
    rects: dict[str, QRectF] = {
        "left_click": rc(0.25, 0.07, 0.19, 0.25),
        "right_click": rc(0.56, 0.07, 0.19, 0.25),
        "dpi_up": rc(0.165, 0.13, 0.065, 0.085),
        "dpi_down": rc(0.165, 0.23, 0.065, 0.085),
        "scroll_up": rc(0.472, 0.048, 0.056, 0.048),
        "middle_click": rc(0.465, 0.11, 0.07, 0.155),
        "scroll_down": rc(0.472, 0.268, 0.056, 0.048),
        "wheel_tilt_left": rc(0.43, 0.145, 0.032, 0.085),
        "wheel_tilt_right": rc(0.538, 0.145, 0.032, 0.085),
        "top_front": rc(0.455, 0.305, 0.09, 0.052),
        "top_rear": rc(0.455, 0.372, 0.09, 0.052),
        "ring_finger": rc(0.81, 0.36, 0.09, 0.16),
        "profile_button": rc(0.455, 0.855, 0.09, 0.052),
    }

    for cid, r in rects.items():
        is_sel = cid == selected_id
        is_hov = cid == hovered_id
        _draw_top_button(painter, cid, r, selected=is_sel, hovered=is_hov, accent=accent)

    anchors = {cid: r.center() for cid, r in rects.items()}
    return anchors, rects


def _draw_top_button(
    painter: QPainter,
    cid: str,
    rect: QRectF,
    *,
    selected: bool,
    hovered: bool,
    accent: QColor,
) -> None:
    if selected:
        fill = QColor(accent.red(), accent.green(), accent.blue(), 75)
        pen = QPen(accent, 2.0)
    elif hovered:
        fill = QColor(accent.red(), accent.green(), accent.blue(), 45)
        pen = QPen(accent, 1.5)
    elif cid in {"left_click", "right_click"}:
        fill = QColor("#22262C")
        pen = QPen(QColor("#383E48"), 1.1)
    elif cid == "middle_click":
        fill = QColor("#15181C")
        pen = QPen(QColor("#48505C"), 1.3)
    else:
        fill = QColor("#292E36")
        pen = QPen(QColor("#444C58"), 1.2)

    painter.setBrush(QBrush(fill))
    painter.setPen(pen)
    radius = 6.0 if cid in {"left_click", "right_click", "ring_finger"} else 4.0
    painter.drawRoundedRect(rect, radius, radius)

    if cid == "middle_click":
        painter.setPen(QPen(accent if (selected or hovered) else QColor("#3B424D"), 1.2))
        for i in range(1, 5):
            y = rect.top() + rect.height() * i / 5.0
            painter.drawLine(QPointF(rect.left() + 3, y), QPointF(rect.right() - 3, y))
    elif cid in {"wheel_tilt_left", "wheel_tilt_right"}:
        painter.setPen(QPen(accent if (selected or hovered) else QColor("#7E8794"), 1.4))
        cx, cy = rect.center().x(), rect.center().y()
        dx = -3.0 if cid == "wheel_tilt_left" else 3.0
        painter.drawLine(QPointF(cx - dx, cy - 4), QPointF(cx + dx, cy))
        painter.drawLine(QPointF(cx + dx, cy), QPointF(cx - dx, cy + 4))
    elif cid in {"scroll_up", "scroll_down"}:
        painter.setPen(QPen(accent if (selected or hovered) else QColor("#7E8794"), 1.4))
        cx, cy = rect.center().x(), rect.center().y()
        dy = -2.5 if cid == "scroll_up" else 2.5
        painter.drawLine(QPointF(cx - 4, cy - dy), QPointF(cx, cy + dy))
        painter.drawLine(QPointF(cx, cy + dy), QPointF(cx + 4, cy - dy))


def paint_side_mouse(
    painter: QPainter,
    bounds: QRectF,
    plate: int,
    *,
    hovered_id: str | None,
    selected_id: str | None,
    accent: QColor,
) -> dict[str, QRectF]:
    """Draw a vertical side-profile Naga with backlit keycaps for 12, 6, or 2-button plate."""
    h = min(bounds.height() * 0.86, bounds.width() * 1.45)
    w = h * 0.46
    cx, cy = bounds.center().x(), bounds.center().y()
    left, top = cx - w / 2.0, cy - h / 2.0

    def pt(nx: float, ny: float) -> QPointF:
        return QPointF(left + nx * w, top + ny * h)

    # Vertical side-profile mouse silhouette (matching Synapse 4 screenshot 2)
    profile = QPainterPath()
    profile.moveTo(pt(0.28, 0.04))
    profile.cubicTo(pt(0.54, 0.04), pt(0.84, 0.22), pt(0.92, 0.52))
    profile.cubicTo(pt(0.96, 0.72), pt(0.76, 0.94), pt(0.50, 0.96))
    profile.cubicTo(pt(0.26, 0.96), pt(0.14, 0.82), pt(0.14, 0.56))
    profile.cubicTo(pt(0.14, 0.28), pt(0.16, 0.12), pt(0.28, 0.04))
    profile.closeSubpath()

    grad = QLinearGradient(pt(0.15, 0.1), pt(0.90, 0.9))
    grad.setColorAt(0.0, QColor("#252930"))
    grad.setColorAt(0.5, QColor("#191C21"))
    grad.setColorAt(1.0, QColor("#121418"))
    painter.setBrush(QBrush(grad))
    painter.setPen(QPen(QColor("#3B414B"), 1.6))
    painter.drawPath(profile)

    # Scroll wheel sliver visible at top-right profile
    painter.setBrush(QBrush(_RAZER_GREEN))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(QRectF(left + 0.69 * w, top + 0.17 * h, 0.07 * w, 0.10 * h), 3, 3)

    # Side-plate recess
    recess = QRectF(left + 0.20 * w, top + 0.34 * h, 0.56 * w, 0.34 * h)
    painter.setBrush(QBrush(QColor("#111316")))
    painter.setPen(QPen(QColor("#2F343D"), 1.2))
    painter.drawRoundedRect(recess, 8, 8)

    hit_rects: dict[str, QRectF] = {}
    pad_x, pad_y = recess.width() * 0.08, recess.height() * 0.09
    inner = recess.adjusted(pad_x, pad_y, -pad_x, -pad_y)
    gap = 4.0

    if plate == 12:
        cols, rows = 3, 4
        cw = (inner.width() - gap * (cols - 1)) / cols
        ch = (inner.height() - gap * (rows - 1)) / rows
        for idx in range(12):
            c = idx % cols
            r = idx // cols
            cid = f"side_12_{idx + 1}"
            hit_rects[cid] = QRectF(
                inner.left() + c * (cw + gap),
                inner.top() + r * (ch + gap),
                cw,
                ch,
            )
    elif plate == 6:
        cols, rows = 2, 3
        cw = (inner.width() - gap * (cols - 1)) / cols
        ch = (inner.height() - gap * (rows - 1)) / rows
        for idx in range(6):
            c = idx % cols
            r = idx // cols
            cid = f"side_6_{idx + 1}"
            hit_rects[cid] = QRectF(
                inner.left() + c * (cw + gap),
                inner.top() + r * (ch + gap),
                cw,
                ch,
            )
    else:
        ch = (inner.height() - gap) / 2.0
        hit_rects["side_2_front"] = QRectF(inner.left(), inner.top(), inner.width(), ch)
        hit_rects["side_2_rear"] = QRectF(inner.left(), inner.top() + ch + gap, inner.width(), ch)

    font = QFont()
    font.setPixelSize(max(9, int(recess.width() * 0.14)))
    font.setWeight(QFont.Weight.Bold)
    painter.setFont(font)

    for idx, (cid, r) in enumerate(hit_rects.items(), start=1):
        is_sel = cid == selected_id
        is_hov = cid == hovered_id
        if is_sel or is_hov:
            painter.setBrush(QBrush(accent))
            painter.setPen(QPen(QColor("#FFFFFF"), 1.4))
            text_color = QColor("#0B0B0B")
        else:
            painter.setBrush(QBrush(QColor("#233D1E")))
            painter.setPen(QPen(_RAZER_GREEN, 1.1))
            text_color = _RAZER_GREEN
        painter.drawRoundedRect(r, 4, 4)
        painter.setPen(text_color)
        painter.drawText(r, Qt.AlignmentFlag.AlignCenter, str(idx))

    return hit_rects


def render_view_thumbnail(
    mode: str, *, active_plate: bool, attached_plate: bool = False
) -> QPixmap:
    """Render a crisp 52x52 Synapse-style view thumbnail card icon."""
    size = 52
    pix = QPixmap(size, size)
    pix.fill(QColor("#17191D"))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = QRectF(4, 4, size - 8, size - 8)
    if mode == "top":
        paint_top_mouse(painter, rect, hovered_id=None, selected_id=None, accent=_RAZER_GREEN)
    else:
        plate = {"plate_12": 12, "plate_6": 6, "plate_2": 2}.get(mode, 12)
        paint_side_mouse(
            painter, rect, plate, hovered_id=None, selected_id=None, accent=_RAZER_GREEN
        )
    if attached_plate:
        painter.setBrush(QBrush(QColor("#38BDF8")))
        painter.setPen(QPen(QColor("#0B0B0B"), 1.0))
        painter.drawEllipse(QRectF(size - 13, 4, 9, 9))
    if active_plate:
        badge = QRectF(size - 16, size - 16, 13, 13)
        painter.setBrush(QBrush(_RAZER_GREEN))
        painter.setPen(QPen(QColor("#0B0B0B"), 1.0))
        painter.drawEllipse(badge)
        painter.setPen(QPen(QColor("#0B0B0B"), 1.8))
        painter.drawLine(QPointF(size - 12.5, size - 9.5), QPointF(size - 10.2, size - 7.3))
        painter.drawLine(QPointF(size - 10.2, size - 7.3), QPointF(size - 6.3, size - 11.8))
    painter.end()
    return pix
