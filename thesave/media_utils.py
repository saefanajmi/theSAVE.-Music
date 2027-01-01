"""Cache sampul/thumbnail, gambar, format waktu & spesifikasi audio."""

import hashlib
import os
import threading
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush, QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
    QRadialGradient
)

from .config import COVERS_CACHE_DIR, LOSSLESS_FORMATS, ensure_storage_dirs, logger


class LRUCache:
    """Cache berukuran terbatas: entri paling lama tidak dipakai dibuang agar memori tidak membengkak."""

    def __init__(self, max_items: int):
        self._max = max_items
        self._data: OrderedDict = OrderedDict()

    def __contains__(self, key) -> bool:
        return key in self._data

    def __getitem__(self, key):
        value = self._data[key]
        self._data.move_to_end(key)
        return value

    def __setitem__(self, key, value):
        self._data[key] = value
        self._data.move_to_end(key)
        while len(self._data) > self._max:
            self._data.popitem(last=False)

    def __len__(self) -> int:
        return len(self._data)

    def clear(self):
        self._data.clear()


# Cache global di memori
PIXMAP_CACHE = LRUCache(400)
PLACEHOLDER_CACHE: dict[tuple[int, int], QPixmap] = {}
THUMB_SIZE = 320


def save_cover_to_cache(cover_bytes: bytes | None) -> str:
    """Menyimpan bytes sampul ke disk cache berdasarkan hash SHA1 dan mengembalikan hash-nya."""
    if not cover_bytes:
        return ""
    ensure_storage_dirs()
    cover_hash = hashlib.sha1(cover_bytes).hexdigest()
    target = COVERS_CACHE_DIR / f"{cover_hash}.bin"
    if not target.exists():
        try:
            target.write_bytes(cover_bytes)
        except Exception:
            logger.warning("Gagal menyimpan cache sampul %s", target, exc_info=True)
            return ""
    return cover_hash


def load_cover_from_cache(cover_hash: str) -> bytes | None:
    """Membaca bytes sampul dari cache lokal jika tersedia."""
    if not cover_hash:
        return None
    target = COVERS_CACHE_DIR / f"{cover_hash}.bin"
    if target.exists():
        try:
            return target.read_bytes()
        except Exception:
            logger.warning("Gagal membaca cache sampul %s", target, exc_info=True)
            return None
    return None


def _thumb_path(cover_hash: str) -> Path:
    return COVERS_CACHE_DIR / f"{cover_hash}.t.jpg"


def save_thumb_from_image(cover_hash: str, img: QImage) -> bool:
    """Menyimpan thumbnail persegi (maks. 320 px) ke disk. Aman dipanggil dari thread mana pun (QImage)."""
    if not cover_hash or img is None or img.isNull():
        return False
    target = _thumb_path(cover_hash)
    if target.exists():
        return True
    tmp = target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        ensure_storage_dirs()
        side = max(1, min(THUMB_SIZE, img.width(), img.height()))
        scaled = img.scaled(side, side, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        x_off = (scaled.width() - side) // 2
        y_off = (scaled.height() - side) // 2
        thumb = scaled.copy(x_off, y_off, side, side).convertToFormat(QImage.Format_RGB32)
        if not thumb.save(str(tmp), "JPEG", 88):
            logger.warning("Gagal menulis thumbnail %s", target)
            return False
        os.replace(tmp, target)
        return True
    except Exception:
        logger.warning("Gagal membuat thumbnail %s", target, exc_info=True)
        return False
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def get_thumb_bytes(cover_hash: str) -> bytes | None:
    """Bytes thumbnail kecil dari cache disk; dibuat sekali dari sampul asli bila belum ada."""
    if not cover_hash:
        return None
    try:
        return _thumb_path(cover_hash).read_bytes()
    except OSError:
        pass
    raw = load_cover_from_cache(cover_hash)
    if not raw:
        return None
    img = QImage()
    if img.loadFromData(raw) and save_thumb_from_image(cover_hash, img):
        try:
            return _thumb_path(cover_hash).read_bytes()
        except OSError:
            pass
    return raw


def format_time(ms: int) -> str:
    """Mengonversi milidetik menjadi format waktu MM:SS atau H:MM:SS."""
    seconds = max(0, ms // 1000)
    minutes, secs = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def parse_track_number(raw_val: str) -> int:
    """Mengekstrak nomor urut lagu dari tag metadata."""
    try:
        return int(str(raw_val).split("/")[0].strip())
    except (ValueError, IndexError):
        return 999


def extract_dominant_color_from_image(img: QImage | None) -> QColor:
    """Menghitung warna dominan menggunakan QImage (aman dijalankan di Worker Thread)."""
    if img is None or img.isNull():
        return QColor("#241c24")
    tiny = img.scaled(1, 1, Qt.IgnoreAspectRatio, Qt.FastTransformation)
    color = tiny.pixelColor(0, 0)
    h, s, v, _ = color.getHsv()
    s = min(210, max(65, s))
    v = min(125, max(42, v))
    return QColor.fromHsv(h, s, v)


def create_placeholder_cover(size: int = 150, radius: int = 10) -> QPixmap:
    """Membuat gambar sampul default dengan ikon not musik vektor."""
    cache_key = (size, radius)
    if cache_key in PLACEHOLDER_CACHE:
        return PLACEHOLDER_CACHE[cache_key]

    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)

    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor("#22222b"))
    grad.setColorAt(1.0, QColor("#15151b"))

    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
    painter.fillPath(path, QBrush(grad))

    painter.setPen(QColor(255, 255, 255, 18))
    painter.drawRoundedRect(QRectF(0.5, 0.5, size - 1, size - 1), radius, radius)

    cx, cy = size / 2.0, size / 2.0
    s = size * 0.16
    pen = QPen(QColor("#525262"), max(1.8, size * 0.018), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QColor("#525262"))
    painter.drawEllipse(QPointF(cx - s * 0.45, cy + s * 0.55), s * 0.35, s * 0.28)
    painter.drawEllipse(QPointF(cx + s * 0.55, cy + s * 0.40), s * 0.35, s * 0.28)
    painter.drawLine(QPointF(cx - s * 0.12, cy + s * 0.55), QPointF(cx - s * 0.12, cy - s * 0.65))
    painter.drawLine(QPointF(cx + s * 0.88, cy + s * 0.40), QPointF(cx + s * 0.88, cy - s * 0.80))
    painter.drawLine(QPointF(cx - s * 0.12, cy - s * 0.65), QPointF(cx + s * 0.88, cy - s * 0.80))

    painter.end()
    PLACEHOLDER_CACHE[cache_key] = pixmap
    return pixmap


def get_track_cover_bytes(track: dict) -> bytes | None:
    """Bytes sampul ASLI (untuk dialog edit/penulisan tag). Tidak disimpan di memori track."""
    if track.get("cover"):
        return track["cover"]
    c_hash = track.get("cover_hash", "")
    if c_hash:
        return load_cover_from_cache(c_hash)
    return None


def get_track_thumb_bytes(track: dict) -> bytes | None:
    """Bytes sampul kecil untuk tampilan (kartu, avatar, dock). Jauh lebih ringan dari sampul asli."""
    c_hash = track.get("cover_hash", "")
    if c_hash:
        data = get_thumb_bytes(c_hash)
        if data:
            return data
    return track.get("cover") or None


def track_has_cover(track: dict) -> bool:
    return bool(track.get("cover_hash") or track.get("cover"))


def get_rounded_cover(cover_bytes: bytes | None, size: int, radius: int = 10) -> QPixmap:
    """Memotong dan membulatkan sudut gambar sampul album dari raw bytes."""
    if not cover_bytes:
        return create_placeholder_cover(size, radius)

    cache_key = (hash(cover_bytes), size, radius)
    if cache_key in PIXMAP_CACHE:
        return PIXMAP_CACHE[cache_key]

    source = QPixmap()
    source.loadFromData(cover_bytes)
    if source.isNull():
        return create_placeholder_cover(size, radius)

    scaled = source.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    x_offset = (scaled.width() - size) // 2
    y_offset = (scaled.height() - size) // 2
    cropped = scaled.copy(x_offset, y_offset, size, size)

    result = QPixmap(size, size)
    result.fill(Qt.transparent)

    painter = QPainter(result)
    painter.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, cropped)

    painter.setPen(QColor(255, 255, 255, 26))
    painter.drawRoundedRect(QRectF(0.5, 0.5, size - 1, size - 1), radius, radius)
    painter.end()

    PIXMAP_CACHE[cache_key] = result
    return result


def create_app_icon() -> QIcon:
    """Membuat ikon aplikasi vektor multi-resolusi (piringan vinil & play) untuk theSAVE."""
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pix = QPixmap(size, size)
        pix.fill(Qt.transparent)

        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing)

        margin = size * 0.06
        box = QRectF(margin, margin, size - margin * 2, size - margin * 2)
        radius = size * 0.24

        bg_grad = QLinearGradient(box.topLeft(), box.bottomRight())
        bg_grad.setColorAt(0.0, QColor("#1f1f28"))
        bg_grad.setColorAt(1.0, QColor("#0d0d12"))

        bg_path = QPainterPath()
        bg_path.addRoundedRect(box, radius, radius)
        painter.fillPath(bg_path, QBrush(bg_grad))

        glow = QRadialGradient(QPointF(size * 0.32, size * 0.28), size * 0.65)
        glow.setColorAt(0.0, QColor(250, 36, 60, 115))
        glow.setColorAt(1.0, QColor(250, 36, 60, 0))
        painter.fillPath(bg_path, QBrush(glow))

        painter.setPen(QPen(QColor(255, 255, 255, 40), max(1.0, size * 0.02)))
        painter.drawPath(bg_path)

        cx, cy = size / 2.0, size / 2.0
        ring_r = size * 0.33
        ring_grad = QLinearGradient(cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r)
        ring_grad.setColorAt(0.0, QColor("#ff4d67"))
        ring_grad.setColorAt(0.5, QColor("#fa243c"))
        ring_grad.setColorAt(1.0, QColor("#b8142a"))
        painter.setPen(QPen(QBrush(ring_grad), max(1.6, size * 0.055), Qt.SolidLine, Qt.RoundCap))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QPointF(cx, cy), ring_r, ring_r)

        if size >= 32:
            painter.setPen(QPen(QColor(255, 255, 255, 28), max(1.0, size * 0.014)))
            painter.drawEllipse(QPointF(cx, cy), ring_r * 0.74, ring_r * 0.74)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#ffffff"))
        play_r = size * 0.165
        offset_x = size * 0.02
        tri = QPainterPath()
        tri.moveTo(cx - play_r * 0.55 + offset_x, cy - play_r * 0.85)
        tri.lineTo(cx + play_r * 0.95 + offset_x, cy)
        tri.lineTo(cx - play_r * 0.55 + offset_x, cy + play_r * 0.85)
        tri.closeSubpath()
        painter.drawPath(tri)

        painter.end()
        icon.addPixmap(pix)

    return icon


def format_audio_spec(sample_rate: int, bit_depth: int, bitrate: int, fmt: str) -> str:
    """Menyusun label kualitas 'format • bitrate' (mis. 'MP3 • 320 kbps')."""
    if bitrate and bitrate > 0:
        return f"{fmt} • {round(bitrate / 1000)} kbps"
    return fmt


def album_display_artists(tracks: list[dict]) -> list[str]:
    """Nama yang tampil di bawah judul album: Album Artist bila ada, jika tidak semua artis lagunya."""
    names = {t.get("album_artist") for t in tracks if t.get("album_artist")}
    if not names:
        names = {t["artist"] for t in tracks if t.get("artist")}
    return sorted(names, key=str.lower) or ["Unknown Artist"]


def get_track_album_key(track: dict) -> tuple[str, str]:
    """
    Menghasilkan kunci unik album (album_lower, grouping_owner_lower) agar album dengan nama
    identik milik artis berbeda tidak tergabung, namun kompilasi dalam satu folder tetap menyatu.
    """
    alb_norm = (track.get("album") or "Unknown Album").strip().lower()
    alb_artist = (track.get("album_artist") or "").strip().lower()
    if alb_artist:
        return (alb_norm, f"aa:{alb_artist}")
    parent_dir = os.path.dirname(track.get("path", "")).strip().lower()
    if parent_dir:
        return (alb_norm, f"dir:{parent_dir}")
    artist_norm = (track.get("artist") or "Unknown Artist").strip().lower()
    return (alb_norm, f"ar:{artist_norm}")
