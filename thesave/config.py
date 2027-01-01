"""Konstanta aplikasi, lokasi penyimpanan, dan pencatatan log."""

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


SUPPORTED_EXTENSIONS = {
    ".mp3", ".flac", ".wav", ".m4a", ".aac", ".ogg",
    ".opus", ".wma", ".aiff", ".aif", ".alac", ".ape", ".wv"
}
LOSSLESS_FORMATS = {"FLAC", "WAV", "ALAC", "AIFF", "AIF", "APE", "WV"}
EQ_BAND_LABELS = ["32Hz", "64Hz", "125Hz", "250Hz", "500Hz", "1kHz", "2kHz", "4kHz", "8kHz", "16kHz"]
EQ_PRESETS: dict[str, tuple[int, list[int]]] = {
    "Flat": (0, [0, 0, 0, 0, 0, 0, 0, 0, 0, 0]),
    "Studio Reference": (0, [1, 1, 0, 0, 0, 0, 1, 2, 2, 1]),
    "Bass Boost": (-2, [7, 6, 4, 2, 0, 0, 0, 1, 2, 2]),
    "Acoustic": (0, [3, 2, 1, 1, 2, 1, 2, 3, 3, 2]),
    "Vocal Clarity": (-1, [-2, -1, 0, 2, 4, 5, 4, 2, 1, 0]),
    "Electronic": (-2, [5, 4, 2, 0, -2, 0, 2, 4, 5, 5]),
    "Rock": (-2, [4, 3, 2, 0, -1, 0, 2, 3, 4, 4]),
}
# Nama aplikasi resmi (dengan titik)
APP_NAME = "theSAVE."
APP_TITLE = f"{APP_NAME} Music"
PORTABLE_FLAG = "portable.flag"


def normalize_path(p: str, pathmod=os.path) -> str:
    """Bentuk baku jalur file: pemisah seragam, tanpa '.', '..' atau garis miring ganda. Murni teks (tidak menyentuh disk).
    Di Windows 'C:/Musik/a.mp3', 'C:/Musik\\a.mp3' dan 'C:\\Musik\\a.mp3' adalah file yang SAMA; tanpa penyeragaman,
    ketiganya dianggap tiga lagu berbeda (daftar ganda)."""
    return pathmod.normpath(p) if p else p


def path_key(p: str, pathmod=os.path) -> str:
    """Kunci identitas jalur: bentuk baku + abaikan huruf besar/kecil (Windows)."""
    return pathmod.normcase(pathmod.normpath(p)) if p else p


def _is_writable(folder: Path) -> bool:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".tulis_uji"
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def resolve_app_data_dir(exe_dir: Path, home: Path) -> Path:
    """Lokasi data pengguna. Mode PORTABEL: bila ada berkas 'portable.flag' di samping program, seluruh data
    (database, cache sampul, log) disimpan di folder 'data' di sampingnya, sehingga seluruh folder bisa dipindah
    atau dibawa di flashdisk. Bila folder itu tidak bisa ditulis, kembali ke folder profil pengguna."""
    if (exe_dir / PORTABLE_FLAG).exists() and _is_writable(exe_dir / "data"):
        return exe_dir / "data"
    return home / ".thesave_studio"


def _program_dir() -> Path:
    """Folder program: samping theSAVE.exe (hasil PyInstaller) atau folder proyek saat dijalankan dari kode sumber."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


# Direktori penyimpanan lokal (Database SQLite & Cache Artwork)
APP_DATA_DIR = resolve_app_data_dir(_program_dir(), Path.home())
COVERS_CACHE_DIR = APP_DATA_DIR / "covers"
ARTIST_PHOTOS_DIR = APP_DATA_DIR / "artist_photos"
DB_PATH = APP_DATA_DIR / "library.db"
SCHEMA_VERSION = 2          # naikkan setiap mengubah skema DB, lalu tambahkan langkah di LibraryDatabase._migrate
TEMP_MARK = ".thesave-"     # penanda file sementara saat menulis tag (diabaikan pemindai pustaka)
TEMP_STALE_SEC = 3600       # file sementara lebih tua dari ini dianggap sisa crash dan dibersihkan
LOG_PATH = APP_DATA_DIR / "thesave.log"
logger = logging.getLogger("thesave")


def setup_logging():
    """Log ke thesave.log di folder data (berputar otomatis) agar kegagalan senyap meninggalkan jejak."""
    if logger.handlers:
        return
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(LOG_PATH, maxBytes=512 * 1024, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    except OSError:
        logger.addHandler(logging.NullHandler())


def ensure_storage_dirs():
    """Memastikan folder database & cache sampul tersedia."""
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    COVERS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    ARTIST_PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
