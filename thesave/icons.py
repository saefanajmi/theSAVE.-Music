"""Ikon vektor yang digambar lewat QPainter."""

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

from .theme import T


def round_pixmap(source: QPixmap, size: int, radius: int = 10) -> QPixmap:
    """Memotong persegi dari tengah & membulatkan sudut."""
    scaled = source
    if source.width() != size or source.height() != size:
        scaled = source.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    x_off = (scaled.width() - size) // 2
    y_off = (scaled.height() - size) // 2
    cropped = scaled.copy(x_off, y_off, size, size)

    result = QPixmap(size, size)
    result.fill(Qt.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, cropped)
    painter.setClipping(False)
    painter.setPen(QColor(255, 255, 255, 26))
    painter.drawRoundedRect(QRectF(0.5, 0.5, size - 1, size - 1), radius, radius)
    painter.end()
    return result


# =========================================================
# IKON VEKTOR
# =========================================================
def draw_vector_icon(painter: QPainter, icon_type: str, cx: float, cy: float, s: float, color: QColor):
    half = s / 2.0
    painter.setPen(QPen(color, max(1.7, s * 0.115), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.setBrush(Qt.NoBrush)

    if icon_type == "play":
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        offset = s * 0.08
        poly = QPainterPath()
        poly.moveTo(cx - half * 0.65 + offset, cy - half * 0.85)
        poly.lineTo(cx + half * 0.85 + offset, cy)
        poly.lineTo(cx - half * 0.65 + offset, cy + half * 0.85)
        poly.closeSubpath()
        painter.drawPath(poly)

    elif icon_type == "pause":
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        bar_w, bar_h, gap = s * 0.24, s * 0.82, s * 0.16
        painter.drawRoundedRect(QRectF(cx - gap - bar_w, cy - bar_h / 2, bar_w, bar_h), 1.5, 1.5)
        painter.drawRoundedRect(QRectF(cx + gap, cy - bar_h / 2, bar_w, bar_h), 1.5, 1.5)

    elif icon_type == "next":
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        poly = QPainterPath()
        poly.moveTo(cx - half * 0.75, cy - half * 0.72)
        poly.lineTo(cx + half * 0.35, cy)
        poly.lineTo(cx - half * 0.75, cy + half * 0.72)
        poly.closeSubpath()
        painter.drawPath(poly)
        painter.drawRoundedRect(QRectF(cx + half * 0.48, cy - half * 0.72, s * 0.14, s * 0.72), 1.2, 1.2)

    elif icon_type == "prev":
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        poly = QPainterPath()
        poly.moveTo(cx + half * 0.75, cy - half * 0.72)
        poly.lineTo(cx - half * 0.35, cy)
        poly.lineTo(cx + half * 0.75, cy + half * 0.72)
        poly.closeSubpath()
        painter.drawPath(poly)
        painter.drawRoundedRect(QRectF(cx - half * 0.76, cy - half * 0.72, s * 0.14, s * 0.72), 1.2, 1.2)

    elif icon_type == "shuffle":
        p1 = QPainterPath()
        p1.moveTo(cx - half * 0.85, cy - half * 0.45)
        p1.lineTo(cx - half * 0.25, cy - half * 0.45)
        p1.lineTo(cx + half * 0.35, cy + half * 0.45)
        p1.lineTo(cx + half * 0.80, cy + half * 0.45)
        painter.drawPath(p1)
        p2 = QPainterPath()
        p2.moveTo(cx - half * 0.85, cy + half * 0.45)
        p2.lineTo(cx - half * 0.25, cy + half * 0.45)
        p2.lineTo(cx + half * 0.35, cy - half * 0.45)
        p2.lineTo(cx + half * 0.80, cy - half * 0.45)
        painter.drawPath(p2)
        painter.drawLine(QPointF(cx + half * 0.55, cy - half * 0.70), QPointF(cx + half * 0.85, cy - half * 0.45))
        painter.drawLine(QPointF(cx + half * 0.55, cy - half * 0.20), QPointF(cx + half * 0.85, cy - half * 0.45))
        painter.drawLine(QPointF(cx + half * 0.55, cy + half * 0.20), QPointF(cx + half * 0.85, cy + half * 0.45))
        painter.drawLine(QPointF(cx + half * 0.55, cy + half * 0.70), QPointF(cx + half * 0.85, cy + half * 0.45))

    elif icon_type == "repeat":
        w, t, a = half * 0.80, half * 0.38, half * 0.28
        top = QPainterPath()
        top.moveTo(cx - w, cy)
        top.lineTo(cx - w, cy - t)
        top.lineTo(cx + w, cy - t)
        painter.drawPath(top)
        painter.drawLine(QPointF(cx + w, cy - t), QPointF(cx + w - a, cy - t - a))
        painter.drawLine(QPointF(cx + w, cy - t), QPointF(cx + w - a, cy - t + a))
        bottom = QPainterPath()
        bottom.moveTo(cx + w, cy)
        bottom.lineTo(cx + w, cy + t)
        bottom.lineTo(cx - w, cy + t)
        painter.drawPath(bottom)
        painter.drawLine(QPointF(cx - w, cy + t), QPointF(cx - w + a, cy + t - a))
        painter.drawLine(QPointF(cx - w, cy + t), QPointF(cx - w + a, cy + t + a))

    elif icon_type == "back":
        painter.drawLine(QPointF(cx + half * 0.70, cy), QPointF(cx - half * 0.65, cy))
        painter.drawLine(QPointF(cx - half * 0.15, cy - half * 0.55), QPointF(cx - half * 0.68, cy))
        painter.drawLine(QPointF(cx - half * 0.15, cy + half * 0.55), QPointF(cx - half * 0.68, cy))

    elif icon_type == "folder":
        f_path = QPainterPath()
        f_path.moveTo(cx - half * 0.82, cy - half * 0.55)
        f_path.lineTo(cx - half * 0.22, cy - half * 0.55)
        f_path.lineTo(cx - half * 0.05, cy - half * 0.32)
        f_path.lineTo(cx + half * 0.82, cy - half * 0.32)
        f_path.lineTo(cx + half * 0.82, cy + half * 0.60)
        f_path.lineTo(cx - half * 0.82, cy + half * 0.60)
        f_path.closeSubpath()
        painter.drawPath(f_path)

    elif icon_type == "plus":
        painter.drawLine(QPointF(cx - half * 0.65, cy), QPointF(cx + half * 0.65, cy))
        painter.drawLine(QPointF(cx, cy - half * 0.65), QPointF(cx, cy + half * 0.65))

    elif icon_type in ("volume", "mute"):
        painter.setBrush(color)
        speaker = QPainterPath()
        speaker.moveTo(cx - half * 0.85, cy - half * 0.28)
        speaker.lineTo(cx - half * 0.45, cy - half * 0.28)
        speaker.lineTo(cx + half * 0.02, cy - half * 0.68)
        speaker.lineTo(cx + half * 0.02, cy + half * 0.68)
        speaker.lineTo(cx - half * 0.45, cy + half * 0.28)
        speaker.lineTo(cx - half * 0.85, cy + half * 0.28)
        speaker.closeSubpath()
        painter.drawPath(speaker)
        painter.setBrush(Qt.NoBrush)
        if icon_type == "volume":
            painter.drawArc(QRectF(cx - half * 0.15, cy - half * 0.40, half * 0.70, half * 0.80), -55 * 16, 110 * 16)
            painter.drawArc(QRectF(cx - half * 0.30, cy - half * 0.75, half * 1.10, half * 1.50), -55 * 16, 110 * 16)
        else:
            painter.drawLine(QPointF(cx + half * 0.30, cy - half * 0.32), QPointF(cx + half * 0.88, cy + half * 0.32))
            painter.drawLine(QPointF(cx + half * 0.30, cy + half * 0.32), QPointF(cx + half * 0.88, cy - half * 0.32))

    elif icon_type == "clock":
        painter.drawEllipse(QPointF(cx, cy), half * 0.85, half * 0.85)
        painter.drawLine(QPointF(cx, cy), QPointF(cx, cy - half * 0.50))
        painter.drawLine(QPointF(cx, cy), QPointF(cx + half * 0.38, cy + half * 0.22))

    elif icon_type == "album":
        painter.drawEllipse(QPointF(cx, cy), half * 0.85, half * 0.85)
        painter.drawEllipse(QPointF(cx, cy), half * 0.22, half * 0.22)

    elif icon_type == "note":
        painter.setBrush(color)
        painter.drawEllipse(QPointF(cx - half * 0.32, cy + half * 0.52), half * 0.34, half * 0.27)
        painter.setBrush(Qt.NoBrush)
        stem_x = cx - half * 0.32 + half * 0.32
        painter.drawLine(QPointF(stem_x, cy + half * 0.52), QPointF(stem_x, cy - half * 0.72))
        painter.drawLine(QPointF(stem_x, cy - half * 0.72), QPointF(cx + half * 0.62, cy - half * 0.40))

    elif icon_type == "artist":
        painter.drawEllipse(QPointF(cx, cy - half * 0.32), half * 0.36, half * 0.36)
        painter.drawArc(QRectF(cx - half * 0.72, cy + half * 0.14, half * 1.44, half * 1.30), 0, 180 * 16)

    elif icon_type == "genre":
        sq = half * 0.72
        gap = half * 0.14
        for dx in (-1, 1):
            for dy in (-1, 1):
                x = cx + (gap if dx > 0 else -gap - sq)
                y = cy + (gap if dy > 0 else -gap - sq)
                painter.drawRoundedRect(QRectF(x, y, sq, sq), 2.0, 2.0)

    elif icon_type in ("heart", "heart_filled"):
        heart = QPainterPath()
        heart.moveTo(cx, cy + half * 0.72)
        heart.cubicTo(
            cx - half * 1.15, cy + half * 0.05,
            cx - half * 0.85, cy - half * 0.85,
            cx, cy - half * 0.32
        )
        heart.cubicTo(
            cx + half * 0.85, cy - half * 0.85,
            cx + half * 1.15, cy + half * 0.05,
            cx, cy + half * 0.72
        )
        if icon_type == "heart_filled":
            painter.setBrush(color)
        painter.drawPath(heart)

    elif icon_type == "queue":
        painter.drawLine(QPointF(cx - half * 0.80, cy - half * 0.50), QPointF(cx + half * 0.80, cy - half * 0.50))
        painter.drawLine(QPointF(cx - half * 0.80, cy), QPointF(cx + half * 0.80, cy))
        painter.drawLine(QPointF(cx - half * 0.80, cy + half * 0.50), QPointF(cx + half * 0.25, cy + half * 0.50))

    elif icon_type == "lyrics":
        painter.drawRoundedRect(QRectF(cx - half * 0.75, cy - half * 0.75, s * 0.75, s * 0.75), 3.0, 3.0)
        painter.drawLine(QPointF(cx - half * 0.42, cy - half * 0.30), QPointF(cx + half * 0.42, cy - half * 0.30))
        painter.drawLine(QPointF(cx - half * 0.42, cy), QPointF(cx + half * 0.42, cy))
        painter.drawLine(QPointF(cx - half * 0.42, cy + half * 0.30), QPointF(cx + half * 0.15, cy + half * 0.30))

    elif icon_type == "mini":
        painter.drawRoundedRect(QRectF(cx - half * 0.80, cy - half * 0.65, s * 0.80, s * 0.65), 2.5, 2.5)
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(cx - half * 0.05, cy - half * 0.02, s * 0.34, s * 0.26), 1.5, 1.5)

    elif icon_type == "playlist":
        painter.drawLine(QPointF(cx - half * 0.80, cy - half * 0.48), QPointF(cx + half * 0.45, cy - half * 0.48))
        painter.drawLine(QPointF(cx - half * 0.80, cy), QPointF(cx + half * 0.45, cy))
        painter.drawLine(QPointF(cx - half * 0.80, cy + half * 0.48), QPointF(cx + half * 0.10, cy + half * 0.48))
        painter.drawLine(QPointF(cx + half * 0.55, cy + half * 0.25), QPointF(cx + half * 0.55, cy + half * 0.75))
        painter.drawLine(QPointF(cx + half * 0.30, cy + half * 0.50), QPointF(cx + half * 0.80, cy + half * 0.50))

    elif icon_type == "search":
        painter.drawEllipse(QPointF(cx - half * 0.12, cy - half * 0.12), half * 0.56, half * 0.56)
        painter.drawLine(QPointF(cx + half * 0.30, cy + half * 0.30), QPointF(cx + half * 0.82, cy + half * 0.82))

    elif icon_type == "edit":
        pen_path = QPainterPath()
        pen_path.moveTo(cx - half * 0.75, cy + half * 0.75)
        pen_path.lineTo(cx - half * 0.62, cy + half * 0.22)
        pen_path.lineTo(cx + half * 0.35, cy - half * 0.75)
        pen_path.lineTo(cx + half * 0.75, cy - half * 0.35)
        pen_path.lineTo(cx - half * 0.22, cy + half * 0.62)
        pen_path.closeSubpath()
        painter.drawPath(pen_path)
        painter.drawLine(QPointF(cx + half * 0.14, cy - half * 0.54), QPointF(cx + half * 0.54, cy - half * 0.14))

    elif icon_type == "trash":
        painter.drawLine(QPointF(cx - half * 0.72, cy - half * 0.45), QPointF(cx + half * 0.72, cy - half * 0.45))
        painter.drawLine(QPointF(cx - half * 0.25, cy - half * 0.45), QPointF(cx - half * 0.18, cy - half * 0.72))
        painter.drawLine(QPointF(cx + half * 0.25, cy - half * 0.45), QPointF(cx + half * 0.18, cy - half * 0.72))
        painter.drawLine(QPointF(cx - half * 0.18, cy - half * 0.72), QPointF(cx + half * 0.18, cy - half * 0.72))
        body = QPainterPath()
        body.moveTo(cx - half * 0.54, cy - half * 0.45)
        body.lineTo(cx - half * 0.44, cy + half * 0.72)
        body.lineTo(cx + half * 0.44, cy + half * 0.72)
        body.lineTo(cx + half * 0.54, cy - half * 0.45)
        painter.drawPath(body)
        painter.drawLine(QPointF(cx - half * 0.18, cy - half * 0.12), QPointF(cx - half * 0.15, cy + half * 0.42))
        painter.drawLine(QPointF(cx + half * 0.18, cy - half * 0.12), QPointF(cx + half * 0.15, cy + half * 0.42))

    elif icon_type == "image":
        painter.drawRoundedRect(QRectF(cx - half * 0.78, cy - half * 0.65, s * 0.78, s * 0.65), 2.5, 2.5)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(cx - half * 0.34, cy - half * 0.24), half * 0.14, half * 0.14)
        painter.setBrush(Qt.NoBrush)
        mountain = QPainterPath()
        mountain.moveTo(cx - half * 0.65, cy + half * 0.52)
        mountain.lineTo(cx - half * 0.18, cy + half * 0.05)
        mountain.lineTo(cx + half * 0.15, cy + half * 0.32)
        mountain.lineTo(cx + half * 0.45, cy - half * 0.05)
        mountain.lineTo(cx + half * 0.72, cy + half * 0.52)
        painter.drawPath(mountain)

    elif icon_type == "win_min":
        painter.drawLine(QPointF(cx - half * 0.65, cy), QPointF(cx + half * 0.65, cy))

    elif icon_type == "win_max":
        sq = s * 0.68
        painter.drawRoundedRect(QRectF(cx - sq / 2.0, cy - sq / 2.0, sq, sq), 1.5, 1.5)

    elif icon_type == "win_restore":
        sq = s * 0.54
        off = s * 0.16
        painter.drawRoundedRect(QRectF(cx - sq / 2.0 + off, cy - sq / 2.0 - off, sq, sq), 1.2, 1.2)
        painter.setBrush(QColor(T.BG))
        painter.drawRoundedRect(QRectF(cx - sq / 2.0 - off, cy - sq / 2.0 + off, sq, sq), 1.2, 1.2)

    elif icon_type == "win_close":
        d = half * 0.62
        painter.drawLine(QPointF(cx - d, cy - d), QPointF(cx + d, cy + d))
        painter.drawLine(QPointF(cx + d, cy - d), QPointF(cx - d, cy + d))

    elif icon_type == "settings":
        outer_r = half * 0.68
        inner_r = half * 0.30
        tooth_len = half * 0.22
        painter.drawEllipse(QPointF(cx, cy), inner_r, inner_r)
        painter.drawEllipse(QPointF(cx, cy), outer_r, outer_r)
        for i in range(8):
            ang = math.radians(i * 45)
            x1 = cx + math.cos(ang) * outer_r
            y1 = cy + math.sin(ang) * outer_r
            x2 = cx + math.cos(ang) * (outer_r + tooth_len)
            y2 = cy + math.sin(ang) * (outer_r + tooth_len)
            painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    elif icon_type == "eq":
        offsets = (-0.55, 0.0, 0.55)
        knobs = (-0.22, 0.25, -0.10)
        for ox, ky in zip(offsets, knobs):
            x = cx + half * ox
            painter.drawLine(QPointF(x, cy - half * 0.72), QPointF(x, cy + half * 0.72))
            painter.setBrush(color)
            painter.drawEllipse(QPointF(x, cy + half * ky), half * 0.16, half * 0.16)
            painter.setBrush(Qt.NoBrush)


def make_icon(icon_type: str, size: int, color: str) -> QIcon:
    """Membuat QIcon dari ikon vektor (resolusi ganda agar tajam di layar HiDPI)."""
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    draw_vector_icon(painter, icon_type, size, size, size * 1.0, QColor(color))
    painter.end()
    pix.setDevicePixelRatio(2.0)
    return QIcon(pix)
