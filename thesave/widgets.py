"""Widget kecil, delegasi tabel, dan bar judul kustom."""

import random

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPointF, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import (
    QAction, QBrush, QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPalette,
    QPen, QPixmap
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFrame, QHBoxLayout, QHeaderView, QLabel, QListWidget, QMenu,
    QPushButton, QSizePolicy, QSlider, QStyle, QStyledItemDelegate, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget
)

from .animations import ColorFade, Motion, Tween, clamp01, lerp, lerp_color
from .i18n import tr
from .icons import draw_vector_icon, make_icon
from .media_utils import format_time
from .theme import T


def multi_select_held() -> bool:
    """True bila Ctrl atau Shift sedang ditahan: klik berarti MEMILIH (bukan memutar/membuka)."""
    return bool(QApplication.keyboardModifiers() & (Qt.ControlModifier | Qt.ShiftModifier))


# =========================================================
# DIALOG EDIT METADATA, PENGATURAN STUDIO (EQ/AUDIO/FOLDER), & KONFIRMASI
# =========================================================
class SpectrumBarWidget(QWidget):
    """Tampilan spektrum frekuensi 10-band real-time di dalam dialog Studio Equalizer."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(58)
        self._bands = [0.1] * 10

    def set_bands(self, bands: list[float]):
        if len(bands) >= 10:
            for i in range(10):
                self._bands[i] = self._bands[i] * 0.45 + bands[i] * 0.55
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bg_path = QPainterPath()
        bg_path.addRoundedRect(QRectF(0, 0, self.width(), self.height()), 10, 10)
        p.fillPath(bg_path, QColor(T.BG))
        p.setPen(QColor(T.BORDER))
        p.drawPath(bg_path)

        cols = 10
        pad_x = 16.0
        pad_y = 8.0
        usable_w = max(40.0, self.width() - pad_x * 2)
        usable_h = max(12.0, self.height() - pad_y * 2)
        slot_w = usable_w / cols
        bar_w = min(22.0, slot_w * 0.56)

        grad = QLinearGradient(0, self.height() - pad_y, 0, pad_y)
        grad.setColorAt(0.0, QColor(T.ACCENT_LO))
        grad.setColorAt(0.65, QColor(T.ACCENT))
        grad.setColorAt(1.0, QColor("#ff8596"))

        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(grad))
        for i in range(cols):
            val = max(0.06, min(1.0, self._bands[i]))
            bh = usable_h * val
            bx = pad_x + i * slot_w + (slot_w - bar_w) / 2.0
            by = self.height() - pad_y - bh
            p.drawRoundedRect(QRectF(bx, by, bar_w, bh), 3.0, 3.0)


# =========================================================
# WIDGET KUSTOM & STUDIO PANELS
# =========================================================
class MiniEqualizer(QWidget):
    """Visualizer batang equalizer studio yang merespons spektrum frekuensi FFT real-time."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(22, 18)
        self._playing = False
        self._bars = [0.22, 0.22, 0.22, 0.22]
        self._targets = [0.22, 0.22, 0.22, 0.22]
        self._live_ticks = 0
        self._timer = QTimer(self)
        self._timer.setInterval(70)
        self._timer.timeout.connect(self._tick)

    def set_playing(self, playing: bool):
        self._playing = playing
        if playing:
            self._timer.start()
        else:
            self._timer.stop()
            self._bars = [0.22, 0.22, 0.22, 0.22]
            self._targets = [0.22, 0.22, 0.22, 0.22]
            self.update()

    def push_spectrum(self, bands10: list[float]):
        """Menerima 10 pita FFT real-time dan memetakannya ke 4 batang equalizer."""
        if len(bands10) >= 10:
            self._targets = [
                max(0.18, min(1.0, (bands10[0] + bands10[1]) * 0.55)),
                max(0.18, min(1.0, (bands10[2] + bands10[3] + bands10[4]) * 0.38)),
                max(0.18, min(1.0, (bands10[5] + bands10[6] + bands10[7]) * 0.42)),
                max(0.18, min(1.0, (bands10[8] + bands10[9]) * 0.65)),
            ]
            self._live_ticks = 6

    def _tick(self):
        if self._live_ticks > 0:
            self._live_ticks -= 1
        else:
            # Fallback halus jika backend codec tidak mengirim PCM buffer
            for i in range(4):
                if abs(self._bars[i] - self._targets[i]) < 0.14:
                    self._targets[i] = random.uniform(0.22, 0.92)

        for i in range(4):
            self._bars[i] += (self._targets[i] - self._bars[i]) * 0.48
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bar_w = 3.2
        gap = 2.2
        total_w = 4 * bar_w + 3 * gap
        start_x = (self.width() - total_w) / 2.0
        color = QColor(T.ACCENT if self._playing else T.TEXT_3)
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        for i, h_ratio in enumerate(self._bars):
            bh = max(3.0, (self.height() - 2) * h_ratio)
            x = start_x + i * (bar_w + gap)
            y = self.height() - bh - 1.0
            p.drawRoundedRect(QRectF(x, y, bar_w, bh), 1.5, 1.5)


# Peran data khusus (= Qt.UserRole + 1) yang menandai baris antrean yang sedang diputar.
QUEUE_ACTIVE_ROLE = 0x0101


class QueueItemDelegate(QStyledItemDelegate):
    """Mewarnai teks lagu yang sedang diputar dengan merah aksen, juga saat barisnya terpilih/disorot."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.data(QUEUE_ACTIVE_ROLE):
            brush = QBrush(QColor(T.ACCENT))
            option.palette.setBrush(QPalette.Text, brush)
            option.palette.setBrush(QPalette.HighlightedText, brush)


class QueueListWidget(QListWidget):
    """Daftar antrean dengan dukungan drag-and-drop pengurutan ulang lagu."""
    order_changed = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setItemDelegate(QueueItemDelegate(self))
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFrameShape(QFrame.NoFrame)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)

    def dropEvent(self, event):
        super().dropEvent(event)
        new_paths = []
        for i in range(self.count()):
            p = self.item(i).data(Qt.UserRole)
            if p:
                new_paths.append(p)
        self.order_changed.emit(new_paths)


class VectorIconButton(QPushButton):
    """Tombol dengan ikon vektor kustom yang dirender halus menggunakan QPainter."""
    def __init__(
        self,
        icon_type: str,
        size: int = 38,
        icon_size: int = 16,
        variant: str = "ghost",
        text_label: str = "",
        tooltip: str = "",
        parent=None
    ):
        super().__init__(parent)
        self.icon_type = icon_type
        self.icon_size = icon_size
        self.variant = variant
        self.text_label = text_label
        self.is_active = False
        self._hovered = False
        self._pressed = False
        self.badge_text = ""
        # Animasi: perpindahan warna hover/tekan/aktif, skala ikon saat ditekan, dan efek "pop" saat ikon/aktif berganti
        self._fade = ColorFade(self, 140, on_change=self.update)
        self._press = Tween(self, 90, on_change=self.update)
        self._pop = Tween(self, 320, easing=QEasingCurve.Type.OutBack, initial=1.0, on_change=self.update)
        self._fade.snap(self._target_colors())

        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        if tooltip:
            self.setToolTip(tooltip)
        if text_label:
            self.setMinimumHeight(size)
            self.setMinimumWidth(size + len(text_label) * 8 + 24)
        else:
            self.setFixedSize(size, size)

    def _target_colors(self) -> tuple[QColor, QColor, QColor]:
        """Warna tujuan (latar, ikon/teks, garis tepi) untuk keadaan saat ini. Garis tepi alpha 0 = tanpa garis."""
        none = QColor(0, 0, 0, 0)
        if self.variant == "primary":
            bg = QColor(T.ACCENT_LO if self._pressed else (T.ACCENT_HI if self._hovered else T.ACCENT))
            return bg, QColor("#ffffff"), none
        if self.variant == "white_circle":
            if self._pressed:
                return QColor("#d4d4d8"), QColor("#0d0d10"), none
            if self._hovered:
                return QColor(T.ACCENT), QColor("#ffffff"), none
            return QColor("#ffffff"), QColor("#0d0d10"), none
        if self.variant == "glass":
            return QColor(255, 255, 255, 40 if self._hovered else 22), QColor("#ffffff"), QColor(255, 255, 255, 34)
        if self.variant == "win_control":
            bg = QColor(255, 255, 255, 32 if self._pressed else (20 if self._hovered else 0))
            return bg, QColor("#ffffff" if self._hovered else T.TEXT_2), none
        if self.variant == "win_close":
            if self._pressed:
                bg = QColor("#c42b1c")
            elif self._hovered:
                bg = QColor("#e81123")
            else:
                bg = QColor(0, 0, 0, 0)
            return bg, QColor("#ffffff" if self._hovered else T.TEXT_2), none
        if self.is_active:
            return QColor(250, 36, 60, 38 if self._hovered else 26), QColor(T.ACCENT), none
        return (QColor(255, 255, 255, 22 if self._hovered else 0),
                QColor("#ffffff" if self._hovered else T.TEXT_2), none)

    def _sync_colors(self, duration: int | None = None):
        self._fade.set_target(self._target_colors(), duration, animate=self.isVisible())

    def pop(self):
        """Efek membal singkat pada ikon (dipakai saat ikon berganti atau tombol baru aktif)."""
        if not Motion.enabled or not self.isVisible():
            return
        self._pop.jump(0.55, notify=False)
        self._pop.go(1.0, 320, scale_duration=False)

    def set_icon_type(self, icon_type: str):
        changed = icon_type != self.icon_type
        self.icon_type = icon_type
        if changed:
            self.pop()
        self.update()

    def set_active(self, active: bool, badge: str = ""):
        was_active = self.is_active
        self.is_active = active
        self.badge_text = badge
        self._sync_colors()
        if active and not was_active:
            self.pop()
        self.update()

    def enterEvent(self, event):
        self._hovered = True
        self._sync_colors()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._pressed = False
        self._sync_colors()
        self._press.go(0.0)
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self._pressed = True
        self._sync_colors(70)
        self._press.go(1.0)
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._pressed = False
        self._sync_colors(160)
        self._press.go(0.0)
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(0.45)

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        round_variants = ("primary", "ghost", "glass", "white_circle")
        radius = rect.height() / 2.0 if (self.variant in round_variants and not self.text_label) else 10.0
        if self.text_label and self.variant in ("primary", "glass"):
            radius = rect.height() / 2.0
        if self.variant in ("win_control", "win_close"):
            radius = 6.0

        bg, fg, border_color = self._fade.current() or self._target_colors()
        # Skala ikon: mengecil sedikit saat ditekan, ditambah efek membal dari pop()
        icon_scale = self._pop.value() * (1.0 - 0.08 * clamp01(self._press.value()))
        icon_px = self.icon_size * icon_scale

        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.fillPath(path, bg)
        if border_color.alpha() > 0:
            painter.setPen(QPen(border_color, 1.0))
            painter.drawPath(path)

        if self.text_label:
            font = QFont("Segoe UI", 9, QFont.Bold if "primary" in self.variant else QFont.DemiBold)
            text_w = QFontMetricsF(font).horizontalAdvance(self.text_label)
            gap = 10.0
            group_w = self.icon_size + gap + text_w
            start_x = (self.width() - group_w) / 2.0
            draw_vector_icon(painter, self.icon_type, start_x + self.icon_size / 2.0,
                             self.height() / 2.0, icon_px, fg)
            painter.setPen(fg)
            painter.setFont(font)
            painter.drawText(QRectF(start_x + self.icon_size + gap, 0, text_w + 6, self.height()),
                             Qt.AlignVCenter | Qt.AlignLeft, self.text_label)
        else:
            cx, cy = self.width() / 2.0, self.height() / 2.0
            draw_vector_icon(painter, self.icon_type, cx, cy, icon_px, fg)
            if self.is_active:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(T.ACCENT))
                painter.drawEllipse(QPointF(cx, self.height() - 5.0), 2.0, 2.0)
            if self.badge_text:
                painter.setPen(QColor(T.ACCENT))
                painter.setFont(QFont("Segoe UI", 7, QFont.Bold))
                painter.drawText(QRectF(self.width() - 14, 3, 11, 11), Qt.AlignCenter, self.badge_text)


class NavItem(QPushButton):
    """Item navigasi sidebar: ikon vektor + label, dengan status aktif/hover."""
    def __init__(self, icon_type: str, text: str):
        super().__init__()
        self.icon_type = icon_type
        self.label = text
        self._hovered = False
        self._hover = Tween(self, 160, on_change=self.update)    # 0 = normal, 1 = hover
        self._check = Tween(self, 240, on_change=self.update)    # 0 = tak aktif, 1 = aktif
        self.setCheckable(True)
        self.toggled.connect(lambda on: self._check.go(1.0 if on else 0.0))
        self.setFixedHeight(38)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    def set_label(self, text: str):
        self.label = text
        self.update()

    def enterEvent(self, event):
        self._hovered = True
        self._hover.go(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._hover.go(0.0)
        super().leaveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        checked = self.isChecked()
        h = clamp01(self._hover.value())
        c = clamp01(self._check.value())
        rect = QRectF(0, 0, self.width(), self.height())

        bg_alpha = max(20.0 * c, 10.0 * h)
        if bg_alpha >= 1.0:
            path = QPainterPath()
            path.addRoundedRect(rect, 10, 10)
            p.fillPath(path, QColor(255, 255, 255, int(bg_alpha)))

        # Penanda aksen di sisi kiri: tumbuh dari tengah saat item menjadi aktif
        if c > 0.02:
            bar_h = 16.0 * c
            bar = QPainterPath()
            bar.addRoundedRect(QRectF(1.0, (self.height() - bar_h) / 2.0, 3.0, bar_h), 1.5, 1.5)
            p.fillPath(bar, QColor(T.ACCENT))

        icon_color = lerp_color(lerp_color(QColor(T.TEXT_2), QColor(T.TEXT), h), QColor(T.ACCENT), c)
        text_color = lerp_color(QColor(T.TEXT_2), QColor(T.TEXT), max(h, c))
        nudge = 2.0 * h * (1.0 - c)     # ikon dan teks bergeser sedikit ke kanan saat di-hover
        draw_vector_icon(p, self.icon_type, 24.0 + nudge, self.height() / 2.0, 16, icon_color)

        p.setPen(text_color)
        font = QFont("Segoe UI", 10, QFont.DemiBold if checked else QFont.Medium)
        p.setFont(font)
        elided = p.fontMetrics().elidedText(self.label, Qt.ElideRight, max(10, self.width() - 56))
        p.drawText(QRectF(46 + nudge, 0, self.width() - 54, self.height()), Qt.AlignVCenter | Qt.AlignLeft, elided)


class SidebarNav(QWidget):
    """Daftar navigasi vertikal dengan satu item aktif."""
    currentChanged = Signal(int)

    def __init__(self, entries: list[tuple[str, str]]):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self._items: list[NavItem] = []
        self._current = -1
        for idx, (icon_type, text) in enumerate(entries):
            item = NavItem(icon_type, text)
            item.clicked.connect(lambda _=False, i=idx: self.set_current(i, emit=True))
            layout.addWidget(item)
            self._items.append(item)

    def current(self) -> int:
        return self._current

    def set_labels(self, labels: list[str]):
        for item, text in zip(self._items, labels):
            item.set_label(text)

    def set_current(self, idx: int, emit: bool = False):
        self._current = idx
        for i, item in enumerate(self._items):
            item.setChecked(i == idx)
        if emit:
            self.currentChanged.emit(idx)


class ClickSlider(QSlider):
    """Slider yang langsung meloncat ke posisi yang diklik, lalu bisa diseret."""
    MARGIN = 6

    def __init__(self, orientation=Qt.Horizontal, parent=None):
        super().__init__(orientation, parent)
        self._dragging = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    def _apply_position(self, event):
        span = max(1, self.width() - 2 * self.MARGIN)
        value = QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), int(event.position().x() - self.MARGIN), span
        )
        self.setValue(value)
        self.sliderMoved.emit(value)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self.setSliderDown(True)
            self._apply_position(event)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            self._apply_position(event)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._dragging and event.button() == Qt.LeftButton:
            self._dragging = False
            self.setSliderDown(False)
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class ElidedLabel(QLabel):
    """Label yang memotong teks dengan '…' sesuai lebar yang tersedia."""
    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full_text = text
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        self._update_elide()

    def setText(self, text: str):
        self._full_text = text
        self.setToolTip(text)
        self._update_elide()

    def _update_elide(self):
        elided = self.fontMetrics().elidedText(self._full_text, Qt.ElideRight, max(0, self.width()))
        QLabel.setText(self, elided)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_elide()


class ArtistLinkLabel(ElidedLabel):
    """
    Label nama artis interaktif:
      - Jika album/lagu memiliki 1 artis -> langsung menuju halaman artis tersebut.
      - Jika album kolaborasi memiliki multi-artis -> menampilkan popup menu pilihan artis.
    """
    clicked = Signal(str)

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._artist_list: list[str] = []
        self._clickable = False

    def set_artists(self, artists: list[str] | str, clickable: bool = True, tooltip_text: str = ""):
        if isinstance(artists, str):
            clean = [artists.strip()] if artists.strip() else []
        else:
            clean = [a.strip() for a in artists if a and a.strip()]
        # Pertahankan urutan unik
        seen = set()
        self._artist_list = [a for a in clean if not (a.lower() in seen or seen.add(a.lower()))]
        self._clickable = bool(clickable and self._artist_list)
        self.setCursor(Qt.PointingHandCursor if self._clickable else Qt.ArrowCursor)
        if self._clickable and tooltip_text:
            self.setToolTip(tooltip_text)

    def set_clickable(self, clickable: bool):
        self._clickable = bool(clickable and self._artist_list)
        self.setCursor(Qt.PointingHandCursor if self._clickable else Qt.ArrowCursor)
        if not self._clickable:
            f = self.font()
            if f.underline():
                f.setUnderline(False)
                self.setFont(f)

    def enterEvent(self, event):
        if self._clickable:
            f = self.font()
            f.setUnderline(True)
            self.setFont(f)
        super().enterEvent(event)

    def leaveEvent(self, event):
        f = self.font()
        if f.underline():
            f.setUnderline(False)
            self.setFont(f)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._clickable and event.button() == Qt.LeftButton and self._artist_list:
            if len(self._artist_list) == 1:
                self.clicked.emit(self._artist_list[0])
            else:
                menu = QMenu(self)
                for art in self._artist_list:
                    act = QAction(make_icon("artist", 14, T.TEXT), art, menu)
                    act.triggered.connect(lambda _=False, a=art: self.clicked.emit(a))
                    menu.addAction(act)
                menu.exec(self.mapToGlobal(event.position().toPoint()))
            event.accept()
            return
        super().mouseReleaseEvent(event)


class CoverBox(QWidget):
    """Kotak sampul album dengan overlay gelap halus saat di-hover."""
    def __init__(self, size: int, radius: int = 10):
        super().__init__()
        self._radius = radius
        self._pix: QPixmap | None = None
        self._hover = False
        self._hover_t = Tween(self, 220, on_change=self.update)
        self.setFixedSize(size, size)

    def set_pixmap(self, pix: QPixmap):
        self._pix = pix
        self.update()

    def set_hover(self, hover: bool):
        self._hover = hover
        self._hover_t.go(1.0 if hover else 0.0)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self._pix is not None:
            painter.drawPixmap(0, 0, self._pix)
        alpha = int(90 * clamp01(self._hover_t.value()))
        if alpha > 0:
            path = QPainterPath()
            path.addRoundedRect(QRectF(0, 0, self.width(), self.height()), self._radius, self._radius)
            painter.fillPath(path, QColor(0, 0, 0, alpha))


IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")


def dropped_image_path(mime) -> str:
    """Jalur gambar pertama dari data seret-lepas (hanya berkas lokal bergambar); kosong bila tidak ada."""
    if mime is None or not mime.hasUrls():
        return ""
    for url in mime.urls():
        if url.isLocalFile() and url.toLocalFile().lower().endswith(IMAGE_EXTENSIONS):
            return url.toLocalFile()
    return ""


def make_circle_avatar(source: QPixmap | None, size: int, fallback_icon: str = "artist") -> QPixmap:
    """Avatar bulat (resolusi ganda). Tanpa gambar -> lingkaran abu dengan ikon kategori."""
    ratio = 2
    px = size * ratio
    result = QPixmap(px, px)
    result.fill(Qt.transparent)

    painter = QPainter(result)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    path = QPainterPath()
    path.addEllipse(QRectF(0, 0, px, px))
    painter.setClipPath(path)

    if source is not None and not source.isNull():
        scaled = source.scaled(px, px, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        painter.drawPixmap((px - scaled.width()) // 2, (px - scaled.height()) // 2, scaled)
    else:
        grad = QLinearGradient(0, 0, px, px)
        grad.setColorAt(0.0, QColor("#34343f"))
        grad.setColorAt(1.0, QColor("#24242c"))
        painter.fillPath(path, QBrush(grad))
        draw_vector_icon(painter, fallback_icon, px / 2.0, px / 2.0, px * 0.46, QColor("#8c8c99"))

    painter.setClipping(False)
    painter.setPen(QPen(QColor(255, 255, 255, 24), ratio))
    painter.drawEllipse(QRectF(ratio / 2.0, ratio / 2.0, px - ratio, px - ratio))
    painter.end()
    result.setDevicePixelRatio(ratio)
    return result


def table_cell(text: str, color: str, align: str = "l", bold: bool = False) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    h_align = {"l": Qt.AlignLeft, "r": Qt.AlignRight, "c": Qt.AlignHCenter}[align]
    item.setTextAlignment(h_align | Qt.AlignVCenter)
    item.setForeground(QColor(color))
    if bold:
        font = item.font()
        font.setBold(True)
        item.setFont(font)
    return item


class FullRowHoverDelegate(QStyledItemDelegate):
    """Menggambar efek hover penuh satu baris utuh dari kiri ke kanan pada tabel."""

    def __init__(self, table: QTableWidget):
        super().__init__(table)
        self._table = table
        self._hover_row = -1
        self._prev_row = -1          # baris yang baru ditinggalkan kursor: ikut memudar keluar
        self._prev_alpha = 0.0
        self._hover_t = Tween(table, 140, initial=1.0, on_change=lambda: table.viewport().update())
        table.setMouseTracking(True)
        table.viewport().setMouseTracking(True)
        table.viewport().installEventFilter(self)

    def eventFilter(self, obj, event):
        try:
            viewport = self._table.viewport()
        except RuntimeError:
            return False
        if obj is viewport:
            if event.type() == QEvent.MouseMove:
                self._set_hover_row(self._table.rowAt(int(event.position().y())))
            elif event.type() == QEvent.Leave:
                self._set_hover_row(-1)
        return super().eventFilter(obj, event)

    def _alpha_for(self, row: int) -> float:
        t = clamp01(self._hover_t.value())
        if row == self._hover_row:
            return 16.0 * t
        if row == self._prev_row:
            return self._prev_alpha * (1.0 - t)
        return 0.0

    def _set_hover_row(self, row: int):
        if row == self._hover_row:
            return
        self._prev_alpha = self._alpha_for(self._hover_row) if self._hover_row >= 0 else 0.0
        self._prev_row = self._hover_row
        self._hover_row = row
        self._hover_t.jump(0.0, notify=False)
        self._hover_t.go(1.0)
        self._table.viewport().update()

    def paint(self, painter: QPainter, option, index):
        alpha = self._alpha_for(index.row())
        if alpha >= 1.0:
            painter.save()
            painter.fillRect(option.rect, QColor(255, 255, 255, int(alpha)))
            painter.restore()
        super().paint(painter, option, index)


class FlatTrackTable(QTableWidget):
    """Daftar lagu satu album pada halaman Artis maupun Genre."""
    ROW_H = 32
    track_context_requested = Signal(dict, QPoint)

    def __init__(self, tracks: list[dict]):
        super().__init__(len(tracks), 3)
        self.setObjectName("FlatTracks")
        self.tracks = tracks
        self._hover_delegate = FullRowHoverDelegate(self)
        self.setItemDelegate(self._hover_delegate)

        self.horizontalHeader().setVisible(False)
        self.verticalHeader().setVisible(False)
        header = self.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        self.setColumnWidth(0, 52)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        self.setColumnWidth(2, 80)
        self.verticalHeader().setDefaultSectionSize(self.ROW_H)

        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setShowGrid(False)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFixedHeight(len(tracks) * self.ROW_H + 2)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_ctx)

    def _on_ctx(self, pos):
        row = self.rowAt(pos.y())
        if 0 <= row < len(self.tracks):
            self.track_context_requested.emit(self.tracks[row], self.viewport().mapToGlobal(pos))

    def selected_tracks(self) -> list[dict]:
        rows = sorted({i.row() for i in self.selectedIndexes()})
        return [self.tracks[r] for r in rows if 0 <= r < len(self.tracks)]

    def wheelEvent(self, event):
        event.ignore()

    def fill(self, current_path: str):
        self.setUpdatesEnabled(False)
        try:
            for row, track in enumerate(self.tracks):
                active = track["path"] == current_path
                c_main = T.ACCENT if active else (T.TEXT_3 if track.get("is_disliked") else T.TEXT)
                c_sub = T.ACCENT if active else T.TEXT_2
                c_num = T.ACCENT if active else T.TEXT_3
                num = "▶" if active else (str(track["track_no"]) if track["track_no"] != 999 else str(row + 1))
                fav_mark = "  ♥" if track.get("is_favorite") else ("  ⊘" if track.get("is_disliked") else "")
                self.setItem(row, 0, table_cell(num, c_num, "c"))
                self.setItem(row, 1, table_cell(f"{track['title']}{fav_mark}", c_main, "l", bold=active))
                self.setItem(row, 2, table_cell(format_time(track["duration"]), c_sub, "r"))
        finally:
            self.setUpdatesEnabled(True)


class AmbientBanner(QFrame):
    """Header detail album dengan gradasi warna dinamis dari sampul album."""
    def __init__(self):
        super().__init__()
        self._bg_color = QColor("#241c24")
        self._overlay = None
        self.setObjectName("AmbientBanner")

    def set_overlay(self, widget: QWidget, top: int = 26, bottom: int = 26, right: int = 24):
        """Menempatkan widget (spektrum) di sisi kanan banner: atas ≈ baris tombol kembali, bawah sejajar dasar sampul."""
        self._overlay = widget
        self._overlay_margins = (top, bottom, right)
        widget.setParent(self)
        widget.lower()          # di bawah tombol/teks lain
        widget.setVisible(getattr(widget, "_enabled", True))
        self._place_overlay()

    def _place_overlay(self):
        if self._overlay is None:
            return
        top, bottom, right = self._overlay_margins
        w = int(max(240, min(720, self.width() * 0.42)))
        h = max(60, self.height() - top - bottom)
        self._overlay.setGeometry(self.width() - right - w, top, w, h)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_overlay()

    def set_ambient_color(self, color: QColor):
        self._bg_color = color
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        top_c = QColor(self._bg_color)
        top_c.setAlpha(235)
        mid_c = QColor(self._bg_color)
        mid_c.setAlpha(110)

        grad = QLinearGradient(0, 0, 0, self.height())
        grad.setColorAt(0.0, top_c)
        grad.setColorAt(0.65, mid_c)
        grad.setColorAt(1.0, QColor(T.BG))

        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, self.width(), self.height()), 18, 18)
        painter.fillPath(path, QBrush(grad))

        painter.setPen(QPen(QColor(255, 255, 255, 14), 1))
        painter.drawPath(path)
        super().paintEvent(event)


class CustomTitleBar(QWidget):
    """Bilah judul kustom tanpa teks/logo ganda, mendukung seret jendela, klik ganda, dan tombol kontrol jendela."""

    def __init__(self, window: "TheSavePlayer"):
        super().__init__(window)
        self._win = window
        self._lang = "id"
        self._press_global: QPoint | None = None
        self._drag_offset: QPoint | None = None
        self.setFixedHeight(28)
        self.setObjectName("CustomTitleBar")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(2)

        left_cap = QFrame()
        left_cap.setObjectName("TitleBarSidebarCap")
        left_cap.setFixedWidth(244)
        layout.addWidget(left_cap)

        layout.addStretch(1)

        self.btn_min = VectorIconButton(
            "win_min", size=28, icon_size=12, variant="win_control", tooltip=tr(self._lang, "win_min")
        )
        self.btn_max = VectorIconButton(
            "win_max", size=28, icon_size=12, variant="win_control", tooltip=tr(self._lang, "win_max")
        )
        self.btn_close = VectorIconButton(
            "win_close", size=28, icon_size=12, variant="win_close", tooltip=tr(self._lang, "win_close")
        )

        self.btn_min.clicked.connect(self._win.showMinimized)
        self.btn_max.clicked.connect(self._win.toggle_maximize_restore)
        self.btn_close.clicked.connect(self._win.close)

        layout.addWidget(self.btn_min)
        layout.addWidget(self.btn_max)
        layout.addWidget(self.btn_close)

    def set_language(self, lang: str):
        self._lang = lang
        self.btn_min.setToolTip(tr(lang, "win_min"))
        self.btn_close.setToolTip(tr(lang, "win_close"))
        self.sync_maximize_icon()

    def sync_maximize_icon(self):
        is_full = self._win.isMaximized() or self._win.isFullScreen()
        self.btn_max.set_icon_type("win_restore" if is_full else "win_max")
        self.btn_max.setToolTip(tr(self._lang, "win_restore" if is_full else "win_max"))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            gpos = event.globalPosition().toPoint()
            self._press_global = gpos
            self._drag_offset = gpos - self._win.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press_global is not None and (event.buttons() & Qt.LeftButton):
            gpos = event.globalPosition().toPoint()
            if (gpos - self._press_global).manhattanLength() >= QApplication.startDragDistance():
                if self._win.isMaximized() or self._win.isFullScreen():
                    ratio_x = event.position().x() / max(1, self.width())
                    self._win.showNormal()
                    normal_w = self._win.width()
                    self._drag_offset = QPoint(int(normal_w * ratio_x), int(event.position().y()))
                if self._drag_offset is not None:
                    self._win.move(gpos - self._drag_offset)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._press_global = None
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_global = None
            self._drag_offset = None
            self._win.toggle_maximize_restore()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
