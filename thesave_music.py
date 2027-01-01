"""
theSAVE. Music (v0.2.0)

Fitur lengkap yang terintegrasi:
  1. Penyimpanan Pustaka Otomatis (SQLite + Cache Artwork), Auto-Rescan cerdas berbasis mtime,
     serta Pengelola Folder Terpantau (Watched Folders).
  2. Kontrol Audio Kelas Studio:
     - Pemilihan Perangkat Output Audio (Speaker / Headphone / DAC eksternal).
     - Transisi fade antar-lagu (0-10 detik: fade out lalu fade in; BUKAN crossfade tumpang-tindih
       dan belum gapless karena memakai satu QMediaPlayer).
     - Spektrum Frekuensi FFT Real-time dan Equalizer 10-band sungguhan (filter FIR via numpy; QMediaPlayer
       tetap mendekode, audionya diproses lalu diputar lewat QAudioSink). Butuh PySide6 6.8+ dan numpy;
       tanpa itu Equalizer dinonaktifkan dan audio diputar normal.
     - Info Teknis Audio Detail (Bit Depth / Sample Rate • Format, mis. 24-bit / 96 kHz • FLAC).
  3. Lirik Tersinkronisasi Waktu (.lrc):
     - Sorotan baris aktif otomatis, auto-scroll halus, dan klik baris untuk seek detik lagu.
  4. Pengelompokan Album Akurat & Navigasi Multi-Artis:
     - Kunci komposit album (Album + Album Artist / Folder) mencegah bentrok nama album.
     - Menu pilihan artis pada album kolaborasi & navigasi langsung ke subfolder Artis/Genre.
  5. Pengurutan Kolom Tabel (Sorting) & Tombol Media Hardware Global (Windows Media Keys + SMTC).
  6. Pengaturan Bahasa (Bahasa Indonesia & English), Playlist Kustom, Lagu Disukai (♥),
     Antrean Drag-and-Drop, Drag & Drop File/Folder, Mini Player, dan System Tray.
"""

import faulthandler
import sys
import time

from PySide6.QtWidgets import QApplication

from thesave.animations import fade_in_window
from thesave.config import APP_DATA_DIR, APP_NAME, logger, setup_logging
from thesave.main_window import TheSavePlayer
from thesave.media_utils import create_app_icon


def _install_excepthook():
    def hook(exc_type, exc, tb):
        logger.critical("Exception tak tertangani", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)
    sys.excepthook = hook


def _watch_slow_startup():
    """Bila startup lebih dari 15 detik, tulis posisi kode yang sedang macet ke startup_hang.txt."""
    try:
        trace = open(APP_DATA_DIR / "startup_hang.txt", "w", encoding="utf-8")
        faulthandler.dump_traceback_later(15, repeat=True, file=trace)
        return trace
    except (OSError, RuntimeError, ValueError):
        return None


def main():
    setup_logging()
    _install_excepthook()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("theSAVE")
    app.setWindowIcon(create_app_icon())
    started = time.monotonic()
    trace = _watch_slow_startup()
    window = TheSavePlayer()
    fade_in_window(window)   # jendela memudar masuk saat pertama tampil (mengikuti pengaturan Efek Animasi)
    window.show()
    faulthandler.cancel_dump_traceback_later()
    if trace is not None:
        trace.close()
    logger.info("Jendela tampil setelah %.1f detik", time.monotonic() - started)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
