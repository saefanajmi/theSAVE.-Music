"""Visualizer audio real-time dengan banyak gaya (dipilih di Pengaturan Studio > Visualisasi).

Satu widget (`VisualizerWidget`) menggambar semua gaya dari data yang sama: 10 pita FFT, sampel gelombang kiri/kanan,
dan level RMS. Fungsi murni (interpolasi, kurva, peta warna, bingkai demo) dipisah di atas agar mudah diuji tanpa Qt.
"""
import math

from PySide6.QtCore import QPointF, QRectF, QTimer, Qt
from PySide6.QtGui import (
    QBrush, QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient
)
from PySide6.QtWidgets import QWidget

from .animations import clamp01, lerp, lerp_color
from .theme import T

# Urutan di sini = urutan tombol di Pengaturan. Nama tampilan ada di i18n (kunci "viz_<id>").
VISUALIZER_STYLES = [
    "bars", "mirror", "led", "curve", "circular", "scope", "stereo_scope", "vu", "spectrogram", "terrain3d", "sphere3d", "ribbon",
]
DEFAULT_STYLE = "bars"
WAVE_STYLES = {"scope", "stereo_scope", "vu", "ribbon"}     # gaya yang butuh sampel gelombang / level stereo, bukan hanya pita FFT
WAVE_POINTS = 128
HIST_STYLES = {"terrain3d", "sphere3d"}                      # gaya 3D yang memakai riwayat spektrum (baris terbaru di indeks 0)
HIST_LEN = 24                                                # jumlah bingkai riwayat yang disimpan
LEGACY_STYLES = {"ambient": "terrain3d", "particles": "sphere3d"}   # gaya lama yang sudah diganti; pilihan tersimpan dialihkan


def normalize_style(style: str) -> str:
    style = LEGACY_STYLES.get(style, style)
    return style if style in VISUALIZER_STYLES else DEFAULT_STYLE


# =========================================================
# FUNGSI MURNI (tanpa Qt)
# =========================================================
def interpolate_bands(bands10: list[float], n: int, floor: float = 0.04) -> list[float]:
    """10 pita FFT -> n nilai (0..1) dengan interpolasi linear (bass di indeks 0, treble di indeks terakhir)."""
    out = []
    for i in range(n):
        pos = i / (n - 1) * 9.0 if n > 1 else 0.0
        lo = int(pos)
        hi = min(9, lo + 1)
        frac = pos - lo
        v = bands10[lo] * (1.0 - frac) + bands10[hi] * frac
        out.append(max(floor, min(1.0, v)))
    return out


def catmull_rom(values: list[float], per_seg: int) -> list[float]:
    """Menghaluskan deret nilai dengan spline Catmull-Rom; panjang hasil = (n-1)*per_seg + 1."""
    n = len(values)
    if n < 2 or per_seg < 1:
        return list(values)
    out = []
    for i in range(n - 1):
        p0 = values[max(0, i - 1)]
        p1 = values[i]
        p2 = values[i + 1]
        p3 = values[min(n - 1, i + 2)]
        for k in range(per_seg):
            t = k / per_seg
            t2, t3 = t * t, t * t * t
            out.append(0.5 * (2 * p1 + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t2
                              + (-p0 + 3 * p1 - 3 * p2 + p3) * t3))
    out.append(values[-1])
    return out


def band_energy(bands10: list[float], lo: int, hi: int) -> float:
    """Energi rata-rata pita [lo, hi) yang dinormalkan 0..1 (nilai FFT punya lantai 0,08)."""
    chunk = bands10[lo:hi]
    if not chunk:
        return 0.0
    return clamp01((sum(chunk) / len(chunk) - 0.08) / 0.92)


def level_to_meter(rms: float, floor_db: float = -48.0) -> float:
    """RMS linear (0..1) -> posisi meter 0..1 pada skala dB (floor_db .. 0 dB)."""
    if rms <= 1e-6:
        return 0.0
    return clamp01((20.0 * math.log10(rms) - floor_db) / -floor_db)


def heat_rgba(v: float) -> tuple[int, int, int, int]:
    """Peta warna spectrogram: transparan -> merah tua -> aksen -> merah muda terang."""
    v = clamp01(v)
    if v < 0.22:
        a = v / 0.22
        return 120, 10, 30, int(lerp(0, 200, a))
    if v < 0.6:
        a = (v - 0.22) / 0.38
        return int(lerp(120, 250, a)), int(lerp(10, 36, a)), int(lerp(30, 60, a)), int(lerp(200, 255, a))
    a = (v - 0.6) / 0.4
    return int(lerp(250, 255, a)), int(lerp(36, 205, a)), int(lerp(60, 215, a)), 255


def demo_frame(t: float):
    """Bingkai sintetis yang mulus: dipakai pratinjau di pengaturan dan saat backend tidak mengirim PCM."""
    bands = []
    for i in range(10):
        v = 0.34 + 0.26 * math.sin(t * 0.07 * (1.0 + i * 0.15) + i) * (1.0 - i * 0.035) + 0.12 * math.sin(t * 0.21 + i * 2.0)
        bands.append(max(0.08, min(0.95, v)))
    wl, wr = [], []
    for k in range(WAVE_POINTS):
        x = k / (WAVE_POINTS - 1)
        wl.append(0.34 * math.sin(2 * math.pi * (x * 3.0 + t * 0.05)) + 0.14 * math.sin(2 * math.pi * (x * 7.0 - t * 0.09)))
        wr.append(0.30 * math.sin(2 * math.pi * (x * 3.0 + t * 0.05 + 0.08)) + 0.16 * math.sin(2 * math.pi * (x * 5.0 + t * 0.07)))
    rl = 0.13 + 0.06 * math.sin(t * 0.11)
    rr = 0.13 + 0.06 * math.sin(t * 0.13 + 1.0)
    return bands, wl, wr, rl, rr


def project_3d(x: float, y: float, z: float, yaw: float, pitch: float, cam: float) -> tuple[float, float, float]:
    """Proyeksi perspektif titik 3D (y ke atas, z menjauh dari penonton) -> (sx, sy, kedalaman).

    Titik diputar `yaw` (sumbu tegak) lalu `pitch` (kamera menunduk); `cam` = jarak kamera. sx/sy sudah diskalakan perspektif
    (sy positif = ke atas layar); kedalaman makin besar = makin jauh.
    """
    cy, sy_ = math.cos(yaw), math.sin(yaw)
    x1 = x * cy + z * sy_
    z1 = -x * sy_ + z * cy
    cp, sp = math.cos(pitch), math.sin(pitch)
    y2 = y * cp + z1 * sp
    z2 = z1 * cp - y * sp
    s = cam / max(0.2, cam + z2)
    return x1 * s, y2 * s, z2


def fit_view(points: list[tuple[float, float]], w: float, h: float, margin: float = 0.06, max_stretch: float = 2.2):
    """Skala/offset agar kumpulan titik hasil proyeksi pas di kotak w x h: px = ox + sx*kx, py = oy - sy*ky.

    Skala x dan y boleh berbeda (dibatasi `max_stretch`) supaya kotak lebar-pendek tetap terisi tanpa gambar terlalu terdistorsi.
    """
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    kx = w * (1.0 - 2.0 * margin) / max(1e-6, x1 - x0)
    ky = h * (1.0 - 2.0 * margin) / max(1e-6, y1 - y0)
    if kx > ky * max_stretch:
        kx = ky * max_stretch
    elif ky > kx * max_stretch:
        ky = kx * max_stretch
    return kx, ky, w / 2.0 - (x0 + x1) / 2.0 * kx, h / 2.0 + (y0 + y1) / 2.0 * ky


def sphere_radius(v: float) -> float:
    """Nilai pita 0..1 -> jari-jari permukaan bola (1,0 = diam, hingga 1,55 saat penuh)."""
    return 1.0 + 0.55 * clamp01((v - 0.04) / 0.82)


def mirror_index(m: int, segs: int, hist_len: int) -> int:
    """Bujur ke-m dari `segs` -> indeks riwayat. Dicerminkan: bujur 0 = terbaru, bujur segs/2 = terlama, sehingga tanpa sambungan."""
    half = max(1, segs // 2)
    d = min(m % segs, segs - (m % segs))
    return min(hist_len - 1, int(round(d * (hist_len - 1) / half)))


def fit_wave(xs: list[float]) -> list[float]:
    """Memotong/mengisi daftar sampel agar tepat WAVE_POINTS."""
    if len(xs) >= WAVE_POINTS:
        return list(xs[:WAVE_POINTS])
    return list(xs) + [0.0] * (WAVE_POINTS - len(xs))


_VU_GREEN = (48, 209, 88)
_VU_YELLOW = (255, 214, 10)
_VU_RED = (255, 69, 58)


def vu_segment_rgb(frac: float) -> tuple[int, int, int]:
    return _VU_GREEN if frac < 0.62 else (_VU_YELLOW if frac < 0.85 else _VU_RED)


# =========================================================
# WIDGET
# =========================================================
class VisualizerWidget(QWidget):
    """Visualizer multi-gaya. `preview=True` menggambar latar kartu dan tetap hidup dengan data demo saat tidak ada audio."""

    BARS = 40
    SPEC_COLS = 110
    SPEC_ROWS = 32
    TERRAIN_ROWS = 22
    SPHERE_RINGS = 14
    SPHERE_SEGS = 32

    def __init__(self, parent=None, style: str = DEFAULT_STYLE, preview: bool = False):
        super().__init__(parent)
        self.setMinimumHeight(60)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._style = normalize_style(style)
        self._preview = preview
        self._playing = False
        self._enabled = True
        self._live_ticks = 0
        self._t = 0

        self._vals = [0.04] * self.BARS
        self._targets = [0.04] * self.BARS
        self._peaks = [0.04] * self.BARS
        self._wave_l = [0.0] * WAVE_POINTS
        self._wave_r = [0.0] * WAVE_POINTS
        self._wave_tl = [0.0] * WAVE_POINTS
        self._wave_tr = [0.0] * WAVE_POINTS
        self._lvl = [0.0, 0.0]
        self._lvl_t = [0.0, 0.0]
        self._lvl_peak = [0.0, 0.0]
        self._lvl_hold = [0, 0]
        self._energy = [0.0, 0.0, 0.0]     # bass, mid, treble (dihaluskan)
        self._energy_t = [0.0, 0.0, 0.0]
        self._bass_avg = 0.0
        self._beat_cd = 0
        self._beat = 0.0
        self._rot = 0.0
        self._hist: list[list[float]] = []
        self._hist_tick = 0
        self._reset_hist()
        self._spec_img: QImage | None = None
        self._spec_idle = 0

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    # ---------------- kontrol ----------------
    def style(self) -> str:
        return self._style

    def needs_wave(self) -> bool:
        return self._style in WAVE_STYLES

    def set_style(self, style: str):
        style = normalize_style(style)
        if style == self._style:
            return
        self._style = style
        self._reset_hist()
        self._spec_img = None
        self._spec_idle = 0
        self._ensure_timer()
        self.update()

    def set_enabled(self, enabled: bool):
        """Menyalakan/mematikan visualizer banner (Pengaturan > Spektrum Audio). Saat mati: disembunyikan dan tanpa timer."""
        self._enabled = bool(enabled)
        if self.parent() is not None:      # tanpa induk, setVisible(True) akan membuka jendela terpisah
            self.setVisible(self._enabled)
        if not self._enabled:
            self._timer.stop()
        else:
            self._ensure_timer()

    def set_playing(self, playing: bool):
        self._playing = bool(playing)
        if self._playing:
            self._ensure_timer()
        else:
            self._targets = [0.04] * self.BARS      # semuanya turun halus lalu timer berhenti sendiri
            self._wave_tl = [0.0] * WAVE_POINTS
            self._wave_tr = [0.0] * WAVE_POINTS
            self._lvl_t = [0.0, 0.0]
            self._energy_t = [0.0, 0.0, 0.0]
            self._spec_idle = self.SPEC_COLS if self._style == "spectrogram" else 0

    def _ensure_timer(self):
        if self._enabled and (self._playing or self._moving()) and not self._timer.isActive():
            self._timer.start()

    # ---------------- data masuk ----------------
    def push_spectrum(self, bands10: list[float]):
        """Kompatibel dengan pemanggil lama: hanya pita FFT."""
        self.push_frame(bands10)

    def push_frame(self, bands10: list[float], wave_l=None, wave_r=None, rms_l: float = 0.0, rms_r: float = 0.0):
        """Menerima 10 pita FFT dan (opsional) sampel gelombang kiri/kanan beserta RMS-nya."""
        if len(bands10) < 10 or not self._enabled:
            return
        self._set_targets(bands10)
        if wave_l:
            self._wave_tl = fit_wave(wave_l)
            self._wave_tr = fit_wave(wave_r if wave_r else wave_l)
            self._lvl_t = [clamp01(rms_l), clamp01(rms_r)]
        self._live_ticks = 8
        self._ensure_timer()

    def _set_targets(self, bands10: list[float]):
        self._targets = interpolate_bands(bands10, self.BARS)
        self._energy_t = [band_energy(bands10, 0, 3), band_energy(bands10, 3, 7), band_energy(bands10, 7, 10)]

    # ---------------- simulasi per bingkai ----------------
    def _moving(self) -> bool:
        if self._spec_idle > 0 and self._style == "spectrogram":
            return True
        if self._style in HIST_STYLES and any(max(row) > 0.05 for row in self._hist):
            return True
        if any(abs(v - t) > 0.004 for v, t in zip(self._vals, self._targets)):
            return True
        if any(p - v > 0.004 for p, v in zip(self._peaks, self._vals)):
            return True
        if max(self._lvl + self._lvl_peak + self._energy) > 0.01:
            return True
        return max(abs(x) for x in self._wave_l) > 0.01 or max(abs(x) for x in self._wave_r) > 0.01

    def _tick(self):
        self._t += 1
        if self._playing and self._live_ticks > 0:
            self._live_ticks -= 1
        elif self._playing:
            # Backend tidak mengirim PCM (atau pratinjau tanpa audio): bingkai sintetis yang mulus
            bands, wl, wr, rl, rr = demo_frame(self._t)
            self._set_targets(bands)
            self._wave_tl, self._wave_tr, self._lvl_t = wl, wr, [rl, rr]

        for i in range(self.BARS):
            rate = 0.55 if self._targets[i] > self._vals[i] else 0.22
            self._vals[i] += (self._targets[i] - self._vals[i]) * rate
            self._peaks[i] = max(self._vals[i], self._peaks[i] - 0.012)
        for i in range(WAVE_POINTS):
            self._wave_l[i] += (self._wave_tl[i] - self._wave_l[i]) * 0.6
            self._wave_r[i] += (self._wave_tr[i] - self._wave_r[i]) * 0.6
        for ch in (0, 1):
            tgt = self._lvl_t[ch]
            self._lvl[ch] += (tgt - self._lvl[ch]) * (0.5 if tgt > self._lvl[ch] else 0.12)
            if self._lvl[ch] >= self._lvl_peak[ch]:
                self._lvl_peak[ch] = self._lvl[ch]
                self._lvl_hold[ch] = 18
            elif self._lvl_hold[ch] > 0:
                self._lvl_hold[ch] -= 1
            else:
                self._lvl_peak[ch] = max(self._lvl[ch], self._lvl_peak[ch] - 0.015)
        for i in range(3):
            tgt = self._energy_t[i]
            self._energy[i] += (tgt - self._energy[i]) * (0.6 if tgt > self._energy[i] else 0.15)

        bass = self._energy[0]
        self._bass_avg = self._bass_avg * 0.93 + bass * 0.07
        if self._beat_cd > 0:
            self._beat_cd -= 1
        elif bass > self._bass_avg * 1.3 + 0.08:
            self._beat = 1.0
            self._beat_cd = 6
        self._beat *= 0.85
        self._rot = (self._rot + 0.35 + 1.8 * bass) % 360.0

        if self._style in HIST_STYLES:
            self._step_history()
        elif self._style == "spectrogram":
            self._step_spectrogram()
        self.update()
        if not self._playing and not self._moving():
            self._timer.stop()

    def _reset_hist(self):
        self._hist = [[0.04] * self.BARS for _ in range(HIST_LEN)]
        self._hist_tick = 0

    def _step_history(self):
        """Menyimpan bingkai spektrum tiap 2 tick (±15 per detik); baris terbaru di indeks 0, terlama jatuh dari ujung."""
        self._hist_tick += 1
        if self._hist_tick % 2 == 0:
            self._hist.insert(0, list(self._vals))
            del self._hist[HIST_LEN:]

    def _ensure_spec_image(self) -> QImage:
        if self._spec_img is None:
            img = QImage(self.SPEC_COLS, self.SPEC_ROWS, QImage.Format_ARGB32)
            img.fill(Qt.transparent)
            self._spec_img = img
        return self._spec_img

    def _step_spectrogram(self):
        if not self._playing and self._spec_idle <= 0:
            return
        img = self._ensure_spec_image()
        prev = img.copy()
        painter = QPainter(img)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.drawImage(-1, 0, prev)      # geser satu kolom ke kiri
        painter.end()
        last = self.SPEC_COLS - 1
        for r in range(self.SPEC_ROWS):
            v = 0.0
            if self._playing:
                v = clamp01((self._vals[int(r * (self.BARS - 1) / (self.SPEC_ROWS - 1))] - 0.04) / 0.8)
            red, green, blue, alpha = heat_rgba(v)
            img.setPixelColor(last, self.SPEC_ROWS - 1 - r, QColor(red, green, blue, alpha))
        if not self._playing:
            self._spec_idle -= 1

    # ---------------- menggambar ----------------
    def paintEvent(self, event):
        w, h = self.width(), self.height()
        if w < 20 or h < 20:
            return
        dpr = self.devicePixelRatioF()
        img = QImage(int(w * dpr), int(h * dpr), QImage.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.transparent)

        q = QPainter(img)
        q.setRenderHint(QPainter.Antialiasing)
        if self._preview:
            card = QPainterPath()
            card.addRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 12, 12)
            q.fillPath(card, QColor(T.BG))
            q.setPen(QPen(QColor(T.BORDER), 1.0))
            q.drawPath(card)
            q.setClipPath(card)
        getattr(self, "_paint_" + self._style)(q, float(w), float(h))
        q.end()

        p = QPainter(self)
        p.drawImage(0, 0, img)

    @staticmethod
    def _accent_gradient(y_from: float, y_to: float) -> QLinearGradient:
        grad = QLinearGradient(0, y_from, 0, y_to)
        grad.setColorAt(0.0, QColor(T.ACCENT_LO))
        grad.setColorAt(0.6, QColor(T.ACCENT))
        grad.setColorAt(1.0, QColor("#ff8596"))
        return grad

    def _paint_bars(self, q: QPainter, w: float, h: float):
        n = self.BARS
        gap = 4.0
        bar_w = max(2.0, (w - gap * (n - 1)) / n)
        base = h
        q.setPen(Qt.NoPen)
        q.setBrush(QBrush(self._accent_gradient(base, 0)))
        for i in range(n):
            x = i * (bar_w + gap)
            bh = max(3.0, h * self._vals[i])
            q.setBrush(QBrush(self._accent_gradient(base, 0)))
            q.drawRoundedRect(QRectF(x, base - bh, bar_w, bh), bar_w / 2.0, bar_w / 2.0)
            peak_y = max(0.0, base - max(3.0, h * self._peaks[i]) - 5.0)
            q.setBrush(QColor(255, 255, 255, 120))
            q.drawRoundedRect(QRectF(x, peak_y, bar_w, 2.0), 1.0, 1.0)
        # Memudar ke latar di bagian bawah (DestinationOut pada buffer terpisah membuat batang transparan)
        q.setCompositionMode(QPainter.CompositionMode_DestinationOut)
        fade = QLinearGradient(0, h * 0.38, 0, h)
        fade.setColorAt(0.0, QColor(0, 0, 0, 0))
        fade.setColorAt(0.55, QColor(0, 0, 0, 120))
        fade.setColorAt(1.0, QColor(0, 0, 0, 245))
        q.fillRect(QRectF(0, h * 0.38, w, h - h * 0.38), QBrush(fade))
        q.setCompositionMode(QPainter.CompositionMode_SourceOver)

    def _paint_mirror(self, q: QPainter, w: float, h: float):
        n = self.BARS
        gap = 3.0
        bar_w = max(2.0, (w - gap * (n - 1)) / n)
        mid = h / 2.0
        half = mid - 2.0
        up = QLinearGradient(0, mid, 0, 0)
        up.setColorAt(0.0, QColor(T.ACCENT))
        up.setColorAt(1.0, QColor("#ff8596"))
        down = QLinearGradient(0, mid, 0, h)
        down.setColorAt(0.0, QColor(T.ACCENT))
        down.setColorAt(1.0, QColor("#ff8596"))
        q.setPen(Qt.NoPen)
        for i in range(n):
            x = i * (bar_w + gap)
            bh = max(2.0, half * self._vals[i])
            ph = max(2.0, half * self._peaks[i])
            q.setOpacity(1.0)
            q.setBrush(QBrush(up))
            q.drawRoundedRect(QRectF(x, mid - bh, bar_w, bh), bar_w / 2.0, bar_w / 2.0)
            q.setBrush(QColor(255, 255, 255, 130))
            q.drawRoundedRect(QRectF(x, max(0.0, mid - ph - 4.0), bar_w, 2.0), 1.0, 1.0)
            q.setOpacity(0.5)           # bayangan di bawah garis tengah
            q.setBrush(QBrush(down))
            q.drawRoundedRect(QRectF(x, mid, bar_w, bh), bar_w / 2.0, bar_w / 2.0)
        q.setOpacity(1.0)

    def _paint_led(self, q: QPainter, w: float, h: float):
        cols, rows, gap = 24, 14, 3.0
        cell_w = (w - gap * (cols - 1)) / cols
        cell_h = (h - gap * (rows - 1)) / rows
        lo, hi = QColor(T.ACCENT_LO), QColor("#ff8596")
        row_colors = [lerp_color(lo, hi, r / (rows - 1)) for r in range(rows)]
        off = QColor(255, 255, 255, 18)
        cap = QColor(255, 255, 255, 175)
        q.setPen(Qt.NoPen)
        for c in range(cols):
            src = int(round(c * (self.BARS - 1) / (cols - 1)))
            lit = int(self._vals[src] * rows + 0.5)
            pk = int(self._peaks[src] * rows)
            x = c * (cell_w + gap)
            for r in range(rows):
                y = h - (r + 1) * cell_h - r * gap
                if r < lit:
                    q.setBrush(row_colors[r])
                elif r == pk - 1 and pk > lit:
                    q.setBrush(cap)
                else:
                    q.setBrush(off)
                q.drawRoundedRect(QRectF(x, y, cell_w, cell_h), 2.0, 2.0)

    def _paint_curve(self, q: QPainter, w: float, h: float):
        pts = catmull_rom(self._vals, 4)
        n = len(pts)
        line = QPainterPath()
        for i, v in enumerate(pts):
            x = i / (n - 1) * w
            y = h - max(2.0, h * 0.94 * clamp01(v))
            if i == 0:
                line.moveTo(x, y)
            else:
                line.lineTo(x, y)
        area = QPainterPath(line)
        area.lineTo(w, h)
        area.lineTo(0, h)
        area.closeSubpath()
        fill = QLinearGradient(0, 0, 0, h)
        fill.setColorAt(0.0, QColor(250, 36, 60, 190))
        fill.setColorAt(1.0, QColor(250, 36, 60, 0))
        q.fillPath(area, QBrush(fill))
        q.setBrush(Qt.NoBrush)
        q.setPen(QPen(QColor(250, 36, 60, 70), 7.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        q.drawPath(line)
        q.setPen(QPen(QColor(T.ACCENT_HI), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        q.drawPath(line)

    def _paint_circular(self, q: QPainter, w: float, h: float):
        cx, cy = w / 2.0, h / 2.0
        base = min(w, h)
        r0 = base * 0.24
        max_len = base * 0.24
        bass = self._energy[0]
        glow_r = r0 * 2.5
        glow = QRadialGradient(QPointF(cx, cy), glow_r)
        glow.setColorAt(0.0, QColor(250, 36, 60, int(60 + 110 * bass)))
        glow.setColorAt(0.5, QColor(250, 36, 60, int(25 + 40 * bass)))
        glow.setColorAt(1.0, QColor(250, 36, 60, 0))
        q.setPen(Qt.NoPen)
        q.setBrush(QBrush(glow))
        q.drawEllipse(QPointF(cx, cy), glow_r, glow_r)

        count = 72
        half = count // 2
        lo, hi = QColor(T.ACCENT_LO), QColor("#ff8596")
        for i in range(count):
            j = i if i < half else count - 1 - i             # simetris kiri-kanan
            v = self._vals[int(j * (self.BARS - 1) / (half - 1))]
            ang = math.radians(self._rot + i * 360.0 / count - 90.0)
            ca, sa = math.cos(ang), math.sin(ang)
            length = max(2.0, max_len * v)
            q.setPen(QPen(lerp_color(lo, hi, clamp01(v)), 3.2, Qt.SolidLine, Qt.RoundCap))
            q.drawLine(QPointF(cx + ca * r0, cy + sa * r0), QPointF(cx + ca * (r0 + length), cy + sa * (r0 + length)))

        ring = r0 * (0.9 + 0.14 * bass + 0.08 * self._beat)
        q.setBrush(QColor(250, 36, 60, 38))
        q.setPen(QPen(QColor(T.ACCENT_HI), 2.0))
        q.drawEllipse(QPointF(cx, cy), ring, ring)

    def _draw_wave(self, q: QPainter, samples: list[float], w: float, cy: float, amp: float, gain: float, color: QColor):
        n = len(samples)
        pts = [(i / (n - 1) * w, cy - max(-1.0, min(1.0, s * gain)) * amp) for i, s in enumerate(samples)]
        path = QPainterPath()
        path.moveTo(pts[0][0], pts[0][1])
        for k in range(1, n - 1):
            mx = (pts[k][0] + pts[k + 1][0]) / 2.0
            my = (pts[k][1] + pts[k + 1][1]) / 2.0
            path.quadTo(pts[k][0], pts[k][1], mx, my)
        path.lineTo(pts[-1][0], pts[-1][1])
        q.setBrush(Qt.NoBrush)
        glow = QColor(color)
        glow.setAlpha(60)
        q.setPen(QPen(glow, 8.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        q.drawPath(path)
        q.setPen(QPen(color, 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        q.drawPath(path)
        q.setPen(QPen(QColor(255, 255, 255, 120), 0.9, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        q.drawPath(path)

    def _paint_scope(self, q: QPainter, w: float, h: float):
        mid = h / 2.0
        q.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
        q.drawLine(QPointF(0, mid), QPointF(w, mid))
        mono = [(a + b) / 2.0 for a, b in zip(self._wave_l, self._wave_r)]
        self._draw_wave(q, mono, w, mid, h * 0.42, 2.4, QColor(T.ACCENT_HI))

    def _paint_stereo_scope(self, q: QPainter, w: float, h: float):
        cy_l, cy_r = h * 0.27, h * 0.73
        amp = h * 0.22
        label_font = QFont("Segoe UI", 8, QFont.Bold)
        for cy, samples, color, label in (
            (cy_l, self._wave_l, QColor(T.ACCENT_HI), "L"),
            (cy_r, self._wave_r, QColor("#ff8596"), "R"),
        ):
            q.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
            q.drawLine(QPointF(0, cy), QPointF(w, cy))
            self._draw_wave(q, samples, w, cy, amp, 2.4, color)
            q.setFont(label_font)
            q.setPen(QColor(255, 255, 255, 120))
            q.drawText(QRectF(6, cy - amp, 16, 16), Qt.AlignLeft | Qt.AlignVCenter, label)

    def _paint_vu(self, q: QPainter, w: float, h: float):
        gap_rows = 14.0
        meter_h = min(34.0, (h - gap_rows) / 2.0)
        top = (h - (2 * meter_h + gap_rows)) / 2.0
        label_w = 24.0
        segs, seg_gap = 36, 2.5
        seg_w = (w - label_w - seg_gap * (segs - 1)) / segs
        label_font = QFont("Segoe UI", 9, QFont.Bold)
        q.setPen(Qt.NoPen)
        for ch, label in ((0, "L"), (1, "R")):
            y = top + ch * (meter_h + gap_rows)
            level = level_to_meter(self._lvl[ch])
            lit = int(level * segs + 0.5)
            peak_seg = int(level_to_meter(self._lvl_peak[ch]) * segs) - 1
            for i in range(segs):
                r, g, b = vu_segment_rgb((i + 1) / segs)
                if i < lit:
                    color = QColor(r, g, b, 255)
                elif i == peak_seg:
                    color = QColor(r, g, b, 230)
                else:
                    color = QColor(r, g, b, 38)
                q.setBrush(color)
                q.drawRoundedRect(QRectF(label_w + i * (seg_w + seg_gap), y, seg_w, meter_h), 2.0, 2.0)
            q.setFont(label_font)
            q.setPen(QColor(255, 255, 255, 150))
            q.drawText(QRectF(0, y, label_w - 4, meter_h), Qt.AlignRight | Qt.AlignVCenter, label)
            q.setPen(Qt.NoPen)

    def _paint_spectrogram(self, q: QPainter, w: float, h: float):
        img = self._ensure_spec_image()
        q.setRenderHint(QPainter.SmoothPixmapTransform)
        q.drawImage(QRectF(0, 0, w, h), img)
        q.setCompositionMode(QPainter.CompositionMode_DestinationOut)      # tepi kiri memudar
        edge = QLinearGradient(0, 0, w * 0.14, 0)
        edge.setColorAt(0.0, QColor(0, 0, 0, 255))
        edge.setColorAt(1.0, QColor(0, 0, 0, 0))
        q.fillRect(QRectF(0, 0, w * 0.14, h), QBrush(edge))
        q.setCompositionMode(QPainter.CompositionMode_SourceOver)

    def _paint_terrain3d(self, q: QPainter, w: float, h: float):
        """Medan spektrum 3D: sumbu x = frekuensi (bass kiri), sumbu z = waktu (terbaru di depan), tinggi = amplitudo.
        Baris digambar dari yang terjauh ke terdekat; tiap baris mengisi area di bawah profilnya sehingga menutupi baris di belakangnya."""
        rows = min(self.TERRAIN_ROWS, len(self._hist))
        cols = self.BARS
        yaw = 0.42 * math.sin(self._t * 0.011) + 0.06 * self._energy[0]
        pitch, cam = 0.62, 3.4
        corners = [project_3d(x, y, z, yaw, pitch, cam)[:2] for x in (-1.0, 1.0) for y in (0.0, 1.0) for z in (-1.0, 1.0)]
        kx, ky, ox, oy = fit_view(corners, w, h)

        def pt(x: float, y: float, z: float) -> QPointF:
            sx, sy, _ = project_3d(x, y, z, yaw, pitch, cam)
            return QPointF(ox + sx * kx, oy - sy * ky)

        xs = [-1.0 + 2.0 * i / (cols - 1) for i in range(cols)]
        hi, lo = QColor(T.ACCENT_HI), QColor(T.ACCENT_LO)
        q.setPen(QPen(QColor(255, 255, 255, 26), 1.0))                    # lantai
        floor = QPolygonF([pt(-1, 0, -1), pt(1, 0, -1), pt(1, 0, 1), pt(-1, 0, 1)])
        q.setBrush(Qt.NoBrush)
        q.drawPolygon(floor)

        prev: list[QPointF] | None = None
        for j in range(rows - 1, -1, -1):                                  # terlama (jauh) dulu
            t = j / max(1, rows - 1)
            z = -1.0 + 2.0 * t
            row = self._hist[j]
            pts = [pt(xs[i], clamp01((row[i] - 0.04) / 0.82) * 0.95, z) for i in range(cols)]
            body = QPolygonF(pts + [pt(1.0, 0.0, z), pt(-1.0, 0.0, z)])
            q.setPen(Qt.NoPen)
            q.setBrush(QColor(22, 6, 14, int(212 - 40 * t)))
            q.drawPolygon(body)

            if prev is not None:                                           # rusuk penghubung ke baris di belakangnya
                rib = QColor(lo)
                rib.setAlpha(int(120 - 70 * t))
                q.setPen(QPen(rib, 0.8))
                path = QPainterPath()
                for i in range(0, cols, 3):
                    path.moveTo(pts[i])
                    path.lineTo(prev[i])
                q.setBrush(Qt.NoBrush)
                q.drawPath(path)

            line = QPainterPath()
            line.moveTo(pts[0])
            for p in pts[1:]:
                line.lineTo(p)
            col = lerp_color(hi, lo, t)
            col.setAlpha(int(255 - 150 * t))
            q.setBrush(Qt.NoBrush)
            if j == 0:                                                     # baris terbaru berpendar
                glow = QColor(hi)
                glow.setAlpha(70)
                q.setPen(QPen(glow, 6.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                q.drawPath(line)
            q.setPen(QPen(col, 1.8 - 0.8 * t, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            q.drawPath(line)
            prev = pts

    def _paint_sphere3d(self, q: QPainter, w: float, h: float):
        """Bola spektrum 3D: lintang = frekuensi (bass di selatan, treble di utara), bujur = riwayat waktu (dicerminkan agar mulus);
        jari-jari permukaan mengikuti amplitudo. Garis digambar dalam tiga tingkat kedalaman agar bagian belakang lebih redup."""
        rings, segs = self.SPHERE_RINGS, self.SPHERE_SEGS
        cx, cy = w / 2.0, h / 2.0
        k = min(w, h) * 0.5 / 1.75
        yaw = math.radians(self._rot)
        pitch = 0.42 + 0.08 * math.sin(self._t * 0.02)
        cam = 5.2

        bass = self._energy[0]
        glow_r = k * (1.5 + 0.35 * bass + 0.2 * self._beat)
        glow = QRadialGradient(QPointF(cx, cy), glow_r)
        glow.setColorAt(0.0, QColor(250, 36, 60, int(55 + 90 * bass)))
        glow.setColorAt(0.6, QColor(250, 36, 60, int(18 + 30 * bass)))
        glow.setColorAt(1.0, QColor(250, 36, 60, 0))
        q.setPen(Qt.NoPen)
        q.setBrush(QBrush(glow))
        q.drawEllipse(QPointF(cx, cy), glow_r, glow_r)

        radius = []
        for ri in range(rings + 1):
            bar = int(ri / rings * (self.BARS - 1) + 0.5)
            radius.append([sphere_radius(self._hist[mirror_index(m, segs, len(self._hist))][bar]) for m in range(segs)])
        for ri in (0, rings):                                              # kutub: satu jari-jari (rata-rata) agar tidak bergetar
            mean = sum(radius[ri]) / segs
            radius[ri] = [mean] * segs

        grid = []
        for ri in range(rings + 1):
            phi = -math.pi / 2.0 + math.pi * ri / rings
            sp, cp = math.sin(phi), math.cos(phi)
            line = []
            for m in range(segs):
                theta = 2.0 * math.pi * m / segs
                r = radius[ri][m]
                sx, sy, zz = project_3d(r * cp * math.cos(theta), r * sp, r * cp * math.sin(theta), yaw, pitch, cam)
                line.append((cx + sx * k, cy - sy * k, zz))
            grid.append(line)

        bins = [QPainterPath(), QPainterPath(), QPainterPath()]            # belakang, tengah, depan

        def seg(a, b):
            zm = (a[2] + b[2]) / 2.0
            path = bins[0] if zm > 0.5 else (bins[1] if zm > -0.5 else bins[2])
            path.moveTo(a[0], a[1])
            path.lineTo(b[0], b[1])

        for ri in range(1, rings):                                         # cincin lintang
            for m in range(segs):
                seg(grid[ri][m], grid[ri][(m + 1) % segs])
        for m in range(0, segs, 2):                                        # garis bujur
            for ri in range(rings):
                seg(grid[ri][m], grid[ri + 1][m])

        lo, mid, hi = QColor(T.ACCENT_LO), QColor(T.ACCENT), QColor(T.ACCENT_HI)
        lo.setAlpha(80)
        mid.setAlpha(165)
        hi.setAlpha(245)
        q.setBrush(Qt.NoBrush)
        for path, color, width in ((bins[0], lo, 1.0), (bins[1], mid, 1.2), (bins[2], hi, 1.6)):
            if path is bins[2]:
                halo = QColor(color)
                halo.setAlpha(45)
                q.setPen(QPen(halo, 5.0, Qt.SolidLine, Qt.RoundCap))
                q.drawPath(path)
            q.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap))
            q.drawPath(path)

    def _paint_ribbon(self, q: QPainter, w: float, h: float):
        """Pita gelombang: bentuk gelombang mono dicerminkan terhadap garis tengah sehingga membentuk pita terisi yang menyempit
        di titik nol dan membesar di puncak (gaya "waveform" ala pemutar musik)."""
        mid = h / 2.0
        amp = h * 0.44
        mono = [(a + b) / 2.0 for a, b in zip(self._wave_l, self._wave_r)]
        n = len(mono)
        top = [(i / (n - 1) * w, mid - max(-1.0, min(1.0, s * 2.4)) * amp) for i, s in enumerate(mono)]
        bot = [(x, 2.0 * mid - y) for x, y in top]

        def smooth(path: QPainterPath, pts, first_move: bool):
            if first_move:
                path.moveTo(pts[0][0], pts[0][1])
            else:
                path.lineTo(pts[0][0], pts[0][1])
            for k in range(1, len(pts) - 1):
                path.quadTo(pts[k][0], pts[k][1], (pts[k][0] + pts[k + 1][0]) / 2.0, (pts[k][1] + pts[k + 1][1]) / 2.0)
            path.lineTo(pts[-1][0], pts[-1][1])

        body = QPainterPath()
        smooth(body, top, True)
        smooth(body, bot[::-1], False)
        body.closeSubpath()
        fill = QLinearGradient(0, 0, w, 0)
        fill.setColorAt(0.0, QColor(250, 36, 60, 40))
        fill.setColorAt(0.5, QColor(250, 36, 60, 150))
        fill.setColorAt(1.0, QColor(255, 133, 150, 90))
        q.fillPath(body, QBrush(fill))

        q.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
        q.drawLine(QPointF(0, mid), QPointF(w, mid))
        q.setBrush(Qt.NoBrush)
        for pts, color in ((top, QColor(T.ACCENT_HI)), (bot, QColor("#ff8596"))):
            path = QPainterPath()
            smooth(path, pts, True)
            glow = QColor(color)
            glow.setAlpha(55)
            q.setPen(QPen(glow, 7.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            q.drawPath(path)
            q.setPen(QPen(color, 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            q.drawPath(path)
