"""Thread latar belakang: pemindai pustaka dan pembuat thumbnail."""

import os
import time
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .config import normalize_path, path_key
from .config import SUPPORTED_EXTENSIONS, TEMP_MARK, TEMP_STALE_SEC, logger
from .media_utils import _thumb_path, get_thumb_bytes
from .tags import extract_metadata_worker_safe


class ThumbnailBuilderWorker(QThread):
    """Membuat thumbnail yang belum ada (sekali, untuk pustaka lama) di latar belakang.
    Tidak menyimpan apa pun di memori: kartu memuat thumbnail dari disk hanya saat terlihat."""

    def __init__(self, hash_list: list[str], parent=None):
        super().__init__(parent)
        self.hash_list = hash_list
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        for c_hash in self.hash_list:
            if self._cancelled:
                return
            if not _thumb_path(c_hash).exists():
                get_thumb_bytes(c_hash)
            self.msleep(1)


class LibraryScannerWorker(QThread):
    """
    Thread latar belakang untuk memindai file audio baru MAUPUN mendeteksi file yang
    diubah metadata-nya oleh aplikasi eksternal (melalui perbandingan mtime).
    """
    batch_ready = Signal(list)
    progress = Signal(int, int)  # (sudah diproses, total); teks dirangkai di UI sesuai bahasa
    finished_scan = Signal(int)
    temp_cleanup = Signal(int, list)  # (jumlah file sementara dibersihkan, daftar salinan cadangan yang ditemukan)

    def __init__(self, paths: list[str], known_mtimes: dict[str, float], is_folder: bool = True, silent: bool = False):
        super().__init__()
        self.paths = paths
        self.known_mtimes = known_mtimes
        self.is_folder = is_folder
        self.silent = silent
        self._is_cancelled = False
        self._stale_removed = 0
        self._bak_found: list[str] = []

    def cancel(self):
        self._is_cancelled = True

    def _inspect_temp_leftover(self, full_path: str, name: str):
        """File '*.thesave-tmp.*' tua = sisa crash (aman dihapus). '*.thesave-bak.*' = salinan ASLI dari penulisan
        tag yang gagal dipulihkan: TIDAK pernah dihapus otomatis, hanya dilaporkan."""
        if Path(name).suffix.lower() not in SUPPORTED_EXTENSIONS:
            return
        if f"{TEMP_MARK}bak" in name:
            self._bak_found.append(full_path)
            return
        if f"{TEMP_MARK}tmp" in name:
            try:
                if time.time() - os.path.getmtime(full_path) > TEMP_STALE_SEC:
                    os.remove(full_path)
                    self._stale_removed += 1
            except OSError:
                logger.debug("Gagal membersihkan file sementara %s", full_path, exc_info=True)

    def _needs_scan(self, full_path: str) -> bool:
        if full_path not in self.known_mtimes:
            return True
        try:
            cur_mtime = os.path.getmtime(full_path)
            return abs(cur_mtime - self.known_mtimes[full_path]) > 0.5
        except OSError:
            return False

    def run(self):
        target_files = []
        seen: set[str] = set()   # folder pantauan yang saling tumpang-tindih tidak boleh memasukkan file yang sama dua kali
        if self.is_folder:
            for folder in self.paths:
                folder = normalize_path(folder)
                if not os.path.isdir(folder):
                    continue
                for root, _, files in os.walk(folder):
                    if self._is_cancelled:
                        return
                    for file in files:
                        if TEMP_MARK in file:
                            self._inspect_temp_leftover(os.path.join(root, file), file)
                            continue
                        if Path(file).suffix.lower() in SUPPORTED_EXTENSIONS:
                            full_path = normalize_path(os.path.join(root, file))
                            key = path_key(full_path)
                            if key not in seen and self._needs_scan(full_path):
                                seen.add(key)
                                target_files.append(full_path)
        else:
            for f in self.paths:
                f = normalize_path(f)
                if (Path(f).suffix.lower() in SUPPORTED_EXTENSIONS and TEMP_MARK not in os.path.basename(f)
                        and path_key(f) not in seen and self._needs_scan(f)):
                    seen.add(path_key(f))
                    target_files.append(f)

        if self._stale_removed or self._bak_found:
            self.temp_cleanup.emit(self._stale_removed, list(self._bak_found))

        total = len(target_files)
        if total == 0:
            self.finished_scan.emit(0)
            return

        batch = []
        for idx, file_path in enumerate(target_files, start=1):
            if self._is_cancelled:
                return
            batch.append(extract_metadata_worker_safe(file_path))

            if len(batch) >= 40:
                self.batch_ready.emit(batch)
                if not self.silent:
                    self.progress.emit(idx, total)
                batch = []
                self.msleep(25)

        if batch:
            self.batch_ready.emit(batch)
        self.finished_scan.emit(total)
