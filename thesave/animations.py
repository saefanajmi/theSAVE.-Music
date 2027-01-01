"""Efek animasi UI: tween halus, perpindahan warna, fade halaman, crossfade sampul, drawer geser, fade jendela.

Semua animasi lewat satu saklar global `Motion.enabled` (Pengaturan > Efek Animasi). Bila dimatikan, setiap
komponen di sini langsung melompat ke keadaan akhir tanpa animasi, sehingga perilaku aplikasi tetap sama.
"""
from PySide6.QtCore import (
    QAbstractAnimation, QEasingCurve, QEvent, QObject, QParallelAnimationGroup, QPoint, QPointF, QPropertyAnimation, Qt,
    QTimer, QVariantAnimation,
)
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QLabel, QStackedWidget, QWidget

from .theme import T


class Motion:
    """Saklar global animasi. Dibaca setiap kali animasi akan dimulai, jadi bisa diubah kapan saja."""
    enabled = True

    @classmethod
    def set_enabled(cls, enabled: bool):
        cls.enabled = bool(enabled)


def clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def lerp_color(a: QColor, b: QColor, t: float) -> QColor:
    """Interpolasi RGBA. Warna transparan memakai RGB warna lawannya agar tidak muncul tepi gelap."""
    if a.alpha() == 0:
        a = QColor(b.red(), b.green(), b.blue(), 0)
    if b.alpha() == 0:
        b = QColor(a.red(), a.green(), a.blue(), 0)
    return QColor(
        int(round(lerp(a.red(), b.red(), t))),
        int(round(lerp(a.green(), b.green(), t))),
        int(round(lerp(a.blue(), b.blue(), t))),
        int(round(lerp(a.alpha(), b.alpha(), t))),
    )


class Tween(QObject):
    """Nilai float yang bergerak halus menuju target (mis. 0 = normal, 1 = hover)."""

    def __init__(self, owner: QObject, duration: int = 150, easing=None, initial: float = 0.0, on_change=None):
        super().__init__(owner)
        self._value = float(initial)
        self._duration = int(duration)
        self._on_change = on_change
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(easing if easing is not None else QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._tick)

    def value(self) -> float:
        return self._value

    def running(self) -> bool:
        return self._anim.state() == QAbstractAnimation.State.Running

    def on_finished(self, callback):
        """Memanggil `callback` setiap kali animasi tween selesai dengan sendirinya (bukan karena dihentikan/lompat)."""
        self._anim.finished.connect(callback)

    def _tick(self, v):
        self._value = float(v)
        if self._on_change is not None:
            self._on_change()

    def jump(self, target: float, notify: bool = True):
        """Langsung ke nilai target tanpa animasi."""
        self._anim.stop()
        self._value = float(target)
        if notify and self._on_change is not None:
            self._on_change()

    def go(self, target: float, duration: int | None = None, scale_duration: bool = True):
        """Bergerak halus ke target. Durasi dipersingkat bila jaraknya pendek (mis. pembalikan di tengah jalan)."""
        target = float(target)
        if not Motion.enabled:
            self.jump(target)
            return
        if not self.running() and abs(target - self._value) < 1e-3:
            return
        self._anim.stop()
        span = max(0.35, min(1.0, abs(target - self._value))) if scale_duration else 1.0
        self._anim.setDuration(max(1, int((duration or self._duration) * span)))
        self._anim.setStartValue(self._value)
        self._anim.setEndValue(target)
        self._anim.start()


class ColorFade(QObject):
    """Perpindahan halus antar-set warna (latar, ikon, teks, ...) setiap kali target berubah.

    `set_target((bg, fg, border))` dipanggil saat keadaan widget berubah (hover, tekan, aktif);
    `current()` mengembalikan warna yang sedang tampil untuk dipakai di paintEvent.
    Warna transparan dilambangkan QColor dengan alpha 0 (bukan None).
    """

    def __init__(self, owner: QObject, duration: int = 150, on_change=None):
        super().__init__(owner)
        self._from: tuple | None = None
        self._to: tuple | None = None
        self._duration = int(duration)
        self._tween = Tween(self, duration, on_change=on_change)

    def snap(self, colors):
        colors = tuple(QColor(c) for c in colors)
        self._from = self._to = colors
        self._tween.jump(1.0)

    def set_target(self, colors, duration: int | None = None, animate: bool = True):
        colors = tuple(QColor(c) for c in colors)
        if self._to is None or not animate or not Motion.enabled:
            self.snap(colors)
            return
        if colors == self._to:
            return
        self._from = self.current()
        self._to = colors
        self._tween.jump(0.0, notify=False)
        self._tween.go(1.0, duration or self._duration)

    def current(self) -> tuple | None:
        if self._to is None:
            return None
        if self._from is None:
            return self._to
        t = clamp01(self._tween.value())
        if t >= 0.999:
            return self._to
        return tuple(lerp_color(a, b, t) for a, b in zip(self._from, self._to))


class _Veil(QWidget):
    """Lapisan warna polos di atas widget induk yang memudar menjadi transparan.

    Dipakai menggantikan QGraphicsOpacityEffect dan setWindowOpacity: keduanya memaksa seluruh isi digambar ke
    bitmap terpisah (atau jendela berlapis di Windows), sehingga muncul kedipan saat efek dipasang/dilepas dan teks
    berganti dari ClearType ke grayscale di akhir animasi. Lapisan ini hanya mengisi warna dengan alpha tertentu di
    atas isi yang digambar normal, jadi tidak ada perubahan jalur penggambaran sama sekali.
    """

    def __init__(self, parent: QWidget, color: QColor):
        super().__init__(parent)
        self._color = QColor(color)
        self._cover = 1.0     # 1 = menutup penuh, 0 = transparan
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setGeometry(parent.rect())

    def set_cover(self, value: float):
        self._cover = clamp01(value)
        self.raise_()
        self.update()

    def paintEvent(self, event):
        alpha = int(round(255 * self._cover))
        if alpha <= 0:
            return
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        color = QColor(self._color)
        color.setAlpha(alpha)
        painter.fillRect(self.rect(), color)


class FadeStackedWidget(QStackedWidget):
    """QStackedWidget yang memunculkan (dan opsional menggeser sedikit ke atas) halaman baru saat pindah halaman.

    Halaman baru tetap digambar normal; yang dianimasikan hanyalah lapisan gelap (T.BG) di atasnya yang memudar.
    Lapisan dilepas setelah selesai, jadi tidak ada perpindahan jalur penggambaran yang menimbulkan kedipan.
    """

    def __init__(self, parent=None, slide: int = 0, duration: int = 220):
        super().__init__(parent)
        self._slide = int(slide)
        self._duration = int(duration)
        self._group = None
        self._page = None
        self._veil: _Veil | None = None
        self._veil_tween: Tween | None = None

    def setCurrentIndex(self, index: int):
        self._finish()
        animate = (
            Motion.enabled and self.isVisible()
            and index != self.currentIndex() and 0 <= index < self.count()
        )
        if animate:
            self._cover_before_switch()    # tutup SEBELUM berpindah agar halaman baru tidak sempat tampil utuh
        super().setCurrentIndex(index)
        if animate:
            self._play(self.widget(index))

    def fade_current(self):
        """Memunculkan ulang halaman yang sedang tampil (untuk perpindahan menu yang memakai halaman yang sama)."""
        self._finish()
        if Motion.enabled and self.isVisible():
            self._cover_before_switch()
            self._play(self.currentWidget())

    def _cover_before_switch(self):
        # Selalu warna gelap tema. Jangan mengambil warna dari widget.grab(): halaman transparan menghasilkan
        # warna palet bawaan Qt (hampir putih), sehingga transisi berkedip putih.
        self._veil = _Veil(self, QColor(T.BG))
        self._veil.set_cover(1.0)
        self._veil.show()

    def _play(self, page: QWidget):
        if page is None or self._veil is None:
            self._finish()
            return
        lay = self.layout()
        if lay is not None:
            lay.activate()

        group = QParallelAnimationGroup(self)
        if self._slide:
            rest = self.contentsRect().topLeft()
            move = QPropertyAnimation(page, b"pos", group)
            move.setDuration(self._duration)
            move.setStartValue(QPoint(rest.x(), rest.y() + self._slide))
            move.setEndValue(rest)
            move.setEasingCurve(QEasingCurve.Type.OutCubic)
            group.addAnimation(move)

        veil = self._veil
        tween = Tween(self, self._duration, initial=1.0, on_change=lambda: veil.set_cover(1.0 - self._veil_tween.value()))
        self._veil_tween = tween
        self._page = page
        tween.jump(0.0, notify=False)
        tween.on_finished(self._finish)
        if self._slide:
            group.start()
            self._group = group
        else:
            group.deleteLater()
        tween.go(1.0, self._duration, scale_duration=False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._veil is not None:
            self._veil.setGeometry(self.rect())

    def _finish(self):
        group, page, veil, tween = self._group, self._page, self._veil, self._veil_tween
        self._group = self._page = self._veil = self._veil_tween = None
        if group is not None:
            group.stop()
            group.deleteLater()
        if tween is not None:
            tween.setParent(None)
            tween.jump(1.0, notify=False)
            tween.deleteLater()
        if veil is not None:
            try:
                veil.hide()
                veil.deleteLater()
            except RuntimeError:
                pass
        if page is not None:
            try:
                if self._slide:
                    page.setGeometry(self.contentsRect())   # kembalikan ke posisi tata letak yang tepat
            except RuntimeError:
                pass


class CrossfadeLabel(QLabel):
    """QLabel gambar yang berganti dengan crossfade dan sedikit efek 'muncul' saat pixmap diganti."""

    def __init__(self, parent=None, duration: int = 280):
        super().__init__(parent)
        self._cur: QPixmap | None = None
        self._old: QPixmap | None = None
        self._tw = Tween(self, duration, initial=1.0, on_change=self._tick)

    def _tick(self):
        if self._tw.value() >= 0.999:
            self._old = None
        self.update()

    def setPixmap(self, pix):
        old = self._cur
        self._cur = pix
        super().setPixmap(pix)
        can_fade = (
            Motion.enabled and self.isVisible()
            and old is not None and not old.isNull() and pix is not None and not pix.isNull()
            and old.cacheKey() != pix.cacheKey()
        )
        if can_fade:
            self._old = old
            self._tw.jump(0.0, notify=False)
            self._tw.go(1.0)
        else:
            self._old = None
            self._tw.jump(1.0)

    def _draw_centered(self, painter: QPainter, pix: QPixmap, opacity: float, scale: float):
        dpr = pix.devicePixelRatio() or 1.0
        pw, ph = pix.width() / dpr, pix.height() / dpr
        painter.save()
        painter.setOpacity(opacity)
        painter.translate(self.width() / 2.0, self.height() / 2.0)
        painter.scale(scale, scale)
        painter.drawPixmap(QPointF(-pw / 2.0, -ph / 2.0), pix)
        painter.restore()

    def paintEvent(self, event):
        t = clamp01(self._tw.value())
        if self._old is None or self._cur is None or t >= 0.999:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        self._draw_centered(painter, self._old, 1.0, 1.0)
        self._draw_centered(painter, self._cur, t, 0.94 + 0.06 * t)


class SlideReveal(QWidget):
    """Pembungkus yang menyingkap panel berlebar tetap dari tepi kanan: lebar dianimasikan, panel ikut bergeser masuk."""

    def __init__(self, child: QWidget, full_width: int, duration: int = 260, parent=None):
        super().__init__(parent)
        self._child = child
        self._full = int(full_width)
        self._open = False
        child.setParent(self)
        child.setFixedWidth(self._full)
        child.setVisible(True)
        self._tw = Tween(self, duration, on_change=self._apply)
        self.setFixedWidth(0)
        self.setVisible(False)

    def is_open(self) -> bool:
        return self._open

    def set_open(self, opened: bool):
        opened = bool(opened)
        if opened == self._open:
            return
        self._open = opened
        if opened:
            self.setVisible(True)
        self._tw.go(1.0 if opened else 0.0)

    def _apply(self):
        t = clamp01(self._tw.value())
        self.setFixedWidth(int(round(self._full * t)))
        if t <= 0.001 and not self._open:
            self.setVisible(False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._child.setGeometry(0, 0, self._full, self.height())


class _WindowFade(QObject):
    """Penutup warna latar di atas seluruh jendela saat pertama tampil.

    Penutup dipasang SEBELUM window.show() dan dipertahankan sampai jendela memanggil `start()` (yaitu setelah ukuran
    akhirnya, mis. maksimal, dan tata letak grid sudah stabil). Dengan begitu pengguna tidak pernah melihat tata letak
    setengah jadi yang lalu melompat. `start()` memudarkan penutup bila Efek Animasi aktif, atau melepasnya langsung bila mati.
    Tidak memakai setWindowOpacity: itu menjadikan jendela 'berlapis' di Windows dan memicu kedipan."""

    def __init__(self, window: QWidget, duration: int):
        super().__init__(window)
        self._window = window
        self._veil = _Veil(window, QColor(T.BG))
        self._veil.set_cover(1.0)
        self._veil.show()
        window.installEventFilter(self)
        self._tween = Tween(self, duration, initial=0.0, on_change=self._tick)
        self._tween.on_finished(self._done)
        self._started = False
        self._finished = False

    def start(self):
        if self._started:
            return
        self._started = True
        if not Motion.enabled:
            self._done()
            return
        self._tween.jump(0.0, notify=False)
        self._tween.go(1.0, scale_duration=False)

    def _tick(self):
        self._veil.set_cover(1.0 - self._tween.value())

    def _done(self):
        if self._finished:
            return
        self._finished = True
        self._window.removeEventFilter(self)
        self._veil.hide()
        self._veil.deleteLater()
        self.deleteLater()

    def eventFilter(self, obj, event):
        if not self._finished and obj is self._window and event.type() in (QEvent.Type.Resize, QEvent.Type.ChildAdded):
            self._veil.setGeometry(self._window.rect())
            self._veil.raise_()
        return False


def fade_in_window(window: QWidget, duration: int = 320):
    """Menutup jendela dengan warna latar sampai siap, lalu memunculkannya. Panggil SEBELUM window.show().

    Mengembalikan pengendali `_WindowFade`; jendela memanggil `.start()` ketika tata letaknya sudah final. Pengendali
    juga disimpan di `window._startup_fade` supaya jendela utama bisa menemukannya."""
    fade = _WindowFade(window, duration)
    window._startup_fade = fade
    return fade
