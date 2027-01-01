"""Jendela utama aplikasi (TheSavePlayer)."""

import hashlib
import json
import os
import random
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path
from string import Template

import PySide6
from PySide6.QtCore import QByteArray, QEvent, QFile, QPoint, QSize, QTimer, QUrl, Qt, qVersion
from PySide6.QtGui import QAction, QColor, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QFileDialog, QFrame, QGraphicsDropShadowEffect,
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea, QSystemTrayIcon, QTableWidget,
    QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget
)

from .audio_engine import (
    AppAudioOutput, EqAwarePlayer, EqualizerEngine, HAS_BUFFER_OUTPUT, QAudioBufferOutput
)
from .config import normalize_path
from .config import (
    ARTIST_PHOTOS_DIR, APP_NAME, APP_TITLE, LOSSLESS_FORMATS, SUPPORTED_EXTENSIONS, logger, setup_logging
)
from .dialogs import (
    AlbumMetadataDialog, DeleteConfirmDialog, ReleaseNotesDialog, StudioSettingsDialog, TrackMetadataDialog
)
from .eq_dsp import np
from .fft import compute_fft_10_bands, extract_pcm_samples_from_buffer, extract_stereo_samples_from_buffer
from .i18n import NAV_ENTRIES, initial_language, tr
from .icons import make_icon
from .library_db import LibraryDatabase
from .release_notes import load_release_notes
from .media_utils import (
    _thumb_path, create_app_icon, create_placeholder_cover, extract_dominant_color_from_image,
    format_audio_spec, format_time, get_rounded_cover, album_display_artists, get_track_album_key, get_track_thumb_bytes,
    save_cover_to_cache, save_thumb_from_image, track_has_cover
)
from .animations import CrossfadeLabel, FadeStackedWidget, Motion, SlideReveal
from .panels import AlbumCard, ArtistView, MiniPlayerWindow, StudioSideDrawer
from . import __version__ as APP_VERSION
from .tags import real_tag_value, write_audio_metadata
from .theme import T
from .visualizers import VisualizerWidget, normalize_style
from .widgets import multi_select_held
from .widgets import (
    AmbientBanner, ArtistLinkLabel, ClickSlider, CustomTitleBar, ElidedLabel, FullRowHoverDelegate,
    MiniEqualizer, SidebarNav, VectorIconButton, make_circle_avatar
)
from .workers import LibraryScannerWorker, ThumbnailBuilderWorker


# =========================================================
# JENDELA UTAMA
# =========================================================
class TheSavePlayer(QMainWindow):
    GRID_GAP = 14
    GRID_MIN_MARGIN = 24
    GRID_ROW_GAP = 20
    GRID_TOP_MARGIN = 8
    RECENT_PAGE_SIZE = 72   # Baru Ditambahkan: album per halaman, terbaru lebih dulu
    GRID_BOTTOM_MARGIN = 32
    GRID_PAGER_SPACE = 56   # ruang ekstra di bawah grid untuk panel tombol halaman melayang
    GRID_BUFFER_ROWS = 2
    RESIZE_MARGIN = 6

    def __init__(self):
        super().__init__()
        setup_logging()
        self._warned_once: set[str] = set()
        self.setWindowTitle(APP_TITLE)
        self.app_icon = create_app_icon()
        self.setWindowIcon(self.app_icon)
        self.setWindowFlags(
            Qt.Window
            | Qt.FramelessWindowHint
            | Qt.WindowSystemMenuHint
            | Qt.WindowMinimizeButtonHint
            | Qt.WindowMaximizeButtonHint
        )
        self.setMinimumSize(1020, 640)
        self.setAcceptDrops(True)

        self._apply_modern_theme()
        self._apply_dark_titlebar()

        initial_w, initial_h = 1340, 820
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            initial_w = min(initial_w, max(1020, avail.width() - 80))
            initial_h = min(initial_h, max(640, avail.height() - 80))
            x = avail.x() + (avail.width() - initial_w) // 2
            y = avail.y() + (avail.height() - initial_h) // 2
            self.setGeometry(x, y, initial_w, initial_h)
        else:
            self.resize(initial_w, initial_h)

        # Database lokal otomatis & preferensi tersimpan
        self.db = LibraryDatabase()
        saved_lang = self.db.get_setting("language", "")
        if saved_lang not in ("id", "en"):
            saved_lang = initial_language(saved_lang, self.db.is_new_install())
            self.db.set_setting("language", saved_lang)       # dikunci agar peluncuran berikutnya konsisten
        self._spectrum_enabled = self.db.get_setting("spectrum_enabled", "1") != "0"
        self._viz_style = normalize_style(self.db.get_setting("viz_style", "bars"))
        self._animations_enabled = self.db.get_setting("animations_enabled", "1") != "0"
        Motion.set_enabled(self._animations_enabled)
        self._lang = saved_lang
        self._disliked: set[str] = self.db.get_disliked_paths()   # lagu "Tidak Suka": dilewati saat acak & stasiun

        # Konfigurasi Studio DSP & Crossfade tersimpan
        self._selected_device_id: bytes = bytes.fromhex(self.db.get_setting("audio_device_id", ""))
        try:
            self._crossfade_sec = max(0, min(10, int(self.db.get_setting("crossfade_sec", "0") or 0)))
        except ValueError:
            self._crossfade_sec = 0
        self._eq_preset = self.db.get_setting("eq_preset", "Flat") or "Flat"
        try:
            self._eq_preamp = int(self.db.get_setting("eq_preamp", "0") or 0)
            self._eq_gains = json.loads(self.db.get_setting("eq_gains", "[0,0,0,0,0,0,0,0,0,0]"))
            if not isinstance(self._eq_gains, list) or len(self._eq_gains) != 10:
                self._eq_gains = [0] * 10
        except Exception:
            self._eq_preamp = 0
            self._eq_gains = [0] * 10

        self._restore_window_geometry()
        self._session = self._read_session_state()
        self._user_volume = self._session["volume"] / 100.0
        self._is_crossfading = False
        self._crossfade_fade_in_timer = QTimer(self)
        self._crossfade_fade_in_timer.setInterval(40)
        self._crossfade_fade_in_timer.timeout.connect(self._step_crossfade_fade_in)
        self._active_settings_dlg: StudioSettingsDialog | None = None

        # Data State (album diindeks berdasarkan composite album_key = (album_lower, owner_lower))
        self.library: list[dict] = []
        self.track_by_path: dict[str, dict] = {}
        self.existing_paths: set[str] = set()
        self.albums_index: dict[tuple[str, str], list[dict]] = defaultdict(list)
        self.album_infos: dict[tuple[str, str], dict] = {}
        self._card_pool: list[AlbumCard] = []
        self._active_cards: dict[tuple[str, str], AlbumCard] = {}
        self._grid_cols = 1
        self._grid_card_w = AlbumCard.DEFAULT_CARD_WIDTH
        self._grid_side_margin = self.GRID_MIN_MARGIN
        self._grid_row_h = AlbumCard.card_height_for(AlbumCard.DEFAULT_CARD_WIDTH) + self.GRID_ROW_GAP
        self.visible_album_keys: list[tuple[str, str]] = []
        self._recent_page = 0
        self._recent_pages = 1

        self.filtered_tracks: list[dict] = []
        self.play_queue: list[dict] = []
        self.current_index = -1
        self.current_track_path = ""
        self.is_shuffle = self._session["shuffle"]
        self.repeat_mode = self._session["repeat"]
        self._shuffle_cycle: set[str] = set()   # lagu yang sudah diputar pada siklus acak berjalan
        self._play_history: list[str] = []      # riwayat untuk tombol 'sebelumnya' (berbasis path, tahan edit antrean)
        self._skip_history_push = False
        self._finished_paths: set[str] = set()  # selesai diputar & dikeluarkan dari antrean (bisa dipanggil 'sebelumnya')
        self._pending_seek_ms = 0
        self._restored_paused = False
        self._session_queue_sig = None
        self._deleted_paths: set[str] = set()                  # lagu yang baru dihapus: pemindaian yang masih berjalan tidak boleh menghidupkannya lagi
        self._selected_albums: set[tuple[str, str]] = set()    # album terpilih (Ctrl/Shift + klik)
        self._album_anchor = None
        self._current_table_tracks: list[dict] = []
        self._opened_album_key: tuple[str, str] | None = None
        self._opened_album_name: str = ""
        self._opened_album_tracks: list[dict] = []
        self._active_playlist_id: int | None = None
        self._active_playlist_name: str = ""
        self._last_grid_cols = -1
        self._last_card_width = -1
        self._scanning = False
        self._is_startup_loading = True

        # State Sortir Tabel Utama
        self._table_sort_col: int = -1
        self._table_sort_order: Qt.SortOrder = Qt.AscendingOrder

        # State halaman Artis & Genre
        self._selected_artist = ""
        self._artist_groups: dict = {}
        self._artist_avatar_cache: dict[str, QPixmap] = {}
        self._artist_photos: dict[str, str] = self.db.get_artist_photos()   # nama artis -> berkas foto unggahan

        self._selected_genre = ""
        self._genre_groups: dict = {}
        self._genre_avatar_cache: dict[str, QPixmap] = {}

        self._force_quit = False
        self.scanner_worker: LibraryScannerWorker | None = None
        self.cover_loader_worker: ThumbnailBuilderWorker | None = None
        self._scan_dirty = False
        self._scan_error_count = 0
        self._last_fft_ts = 0.0

        # Timer debounce
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(200)
        self.search_timer.timeout.connect(self._execute_search_filter)

        # Seek saat slider diseret dibatasi (~16x/detik): setPosition beruntun membanjiri decoder dan engine audio.
        self._seek_target = None
        self._seek_timer = QTimer(self)
        self._seek_timer.setSingleShot(True)
        self._seek_timer.setInterval(60)
        self._seek_timer.timeout.connect(self._apply_seek_target)

        self.resize_timer = QTimer(self)
        self.resize_timer.setSingleShot(True)
        self.resize_timer.setInterval(80)
        self.resize_timer.timeout.connect(self._relayout_grid)

        # Pembaruan tampilan saat pemindaian digabung (maks. sekali per ~1,2 dtk), bukan per batch.
        self.scan_refresh_timer = QTimer(self)
        self.scan_refresh_timer.setSingleShot(True)
        self.scan_refresh_timer.setInterval(1200)
        self.scan_refresh_timer.timeout.connect(self._flush_scan_refresh)

        self._artist_timer = QTimer(self)
        self._artist_timer.setSingleShot(True)
        self._artist_timer.setInterval(250)
        self._artist_timer.timeout.connect(lambda: self._render_artist_page(reset_scroll=False))

        self._genre_timer = QTimer(self)
        self._genre_timer.setSingleShot(True)
        self._genre_timer.setInterval(250)
        self._genre_timer.timeout.connect(lambda: self._render_genre_page(reset_scroll=False))

        # Audio Engine + Output Device + Real-time FFT Buffer Output + Equalizer DSP
        self.player = EqAwarePlayer()
        self._qt_audio_output = QAudioOutput()
        self.audio_output = AppAudioOutput(self._qt_audio_output)
        self._apply_selected_audio_device(self._selected_device_id)
        self.player.setAudioOutput(self._qt_audio_output)
        self.audio_output.setVolume(self._user_volume)
        self._consec_play_errors = 0
        self._error_skip_pending = False

        self.buffer_output = None
        if HAS_BUFFER_OUTPUT and QAudioBufferOutput is not None:
            try:
                self.buffer_output = QAudioBufferOutput(self)
                self.player.setAudioBufferOutput(self.buffer_output)
                self.buffer_output.audioBufferReceived.connect(self._on_audio_buffer_received)
            except Exception:
                self.buffer_output = None

        self.eq_engine = EqualizerEngine(self.player, parent=self)
        self.eq_engine.set_buffer_output_available(self.buffer_output is not None)
        self.audio_output.attach_engine(self.eq_engine)
        self.player.discontinuity.connect(self.eq_engine.flush)
        self.eq_engine.availability_changed.connect(self._on_eq_availability_changed)
        self.eq_engine.set_curve(self._eq_gains, self._eq_preamp)
        logger.info(
            "PySide6 %s / Qt %s; QAudioBufferOutput=%s; numpy=%s; equalizer=%s",
            getattr(PySide6, "__version__", "?"), qVersion(), self.buffer_output is not None,
            getattr(np, "__version__", None), self.eq_engine.unavailable_code() or "siap",
        )

        self._setup_ui()
        self._setup_tray_and_mini()
        self._connect_signals()
        self._register_global_media_hotkeys()

        self._restore_saved_library()
        self._apply_language()
        self._restore_session()
        self._announce_db_migration()
        self._session_timer = QTimer(self)
        self._session_timer.setInterval(15000)
        self._session_timer.timeout.connect(self._save_session_state)
        self._session_timer.start()
        self._is_startup_loading = False
        self._first_show_done = False   # tata letak grid awal dihitung di showEvent pertama (viewport sudah berukuran asli)
        self._startup_pending = False   # True dari tampil pertama sampai ukuran jendela final & grid stabil
        self._startup_deadline = 0.0
        self._startup_probe = QTimer(self)
        self._startup_probe.setSingleShot(True)
        self._startup_probe.setInterval(110)    # jeda tanpa resize baru yang dianggap "ukuran sudah final"
        self._startup_probe.timeout.connect(self._finish_startup)
        if self.db.missing_count:
            self._show_status_message(tr(self._lang, "lib_missing_notice", count=self.db.missing_count))

    # -----------------------------------------------------
    # Kontrol Audio Studio (Device Output, EQ, FFT Spectrum, Crossfade)
    # -----------------------------------------------------
    def _apply_selected_audio_device(self, device_id: bytes):
        self._selected_device_id = device_id
        if not device_id:
            self.audio_output.setDevice(QMediaDevices.defaultAudioOutput())
            return
        for dev in QMediaDevices.audioOutputs():
            if bytes(dev.id()) == device_id:
                self.audio_output.setDevice(dev)
                return
        self.audio_output.setDevice(QMediaDevices.defaultAudioOutput())

    def _on_audio_device_changed(self, device_id: bytes):
        self._apply_selected_audio_device(device_id)
        self.db.set_setting("audio_device_id", device_id.hex() if device_id else "")

    def _on_crossfade_changed(self, sec: int):
        self._crossfade_sec = max(0, min(10, sec))
        self.db.set_setting("crossfade_sec", str(self._crossfade_sec))
        if self._crossfade_sec == 0 and self._is_crossfading:
            self._crossfade_fade_in_timer.stop()
            self._is_crossfading = False
            self.audio_output.setVolume(self._user_volume)

    def _on_eq_changed(self, preset: str, preamp: int, gains: list[int]):
        self._eq_preset = preset
        self._eq_preamp = preamp
        self._eq_gains = list(gains)
        self.db.set_setting("eq_preset", preset)
        self.db.set_setting("eq_preamp", str(preamp))
        self.db.set_setting("eq_gains", json.dumps(self._eq_gains))
        self.eq_engine.retry()   # pengguna mengubah EQ: beri kesempatan lagi bila sebelumnya dimatikan karena gagal
        self.eq_engine.set_curve(self._eq_gains, self._eq_preamp)

    def _eq_note_text(self) -> str:
        code = self.eq_engine.unavailable_code()
        if code == "":
            return tr(self._lang, "eq_active_note")
        if code == "numpy":
            return tr(self._lang, "eq_no_numpy_note")
        if code == "buffer":
            return tr(self._lang, "eq_inactive_note")
        return tr(self._lang, "eq_fail_note", reason=self.eq_engine.failed_detail())

    def _on_eq_availability_changed(self, ok: bool, detail: str):
        if not ok:
            self._show_status_message(tr(self._lang, "eq_fail_status", reason=detail), 10000)

    def _apply_seek_target(self):
        if self._seek_target is not None:
            target, self._seek_target = self._seek_target, None
            self.player.setPosition(target)

    def _on_seek_moved(self, value: int):
        self._seek_target = int(value)
        if not self._seek_timer.isActive():
            self._apply_seek_target()
            self._seek_timer.start()

    def _on_audio_buffer_received(self, buffer):
        """Slot buffer audio: tidak boleh melempar exception (dipanggil ~40x/detik; banjir log & bisa mengganggu pemutaran)."""
        try:
            self._process_audio_buffer(buffer)
        except Exception:
            now = time.monotonic()
            if now - getattr(self, "_last_buffer_err_log", 0.0) > 30.0:
                self._last_buffer_err_log = now
                logger.warning("Pemrosesan buffer audio gagal", exc_info=True)

    def _process_audio_buffer(self, buffer):
        """Frame PCM real-time dari QMediaPlayer: diproses equalizer (bila aktif) dan dianalisis spektrumnya."""
        if self.player.playbackState() != QMediaPlayer.PlayingState:
            return
        eq_samples = None
        if self.eq_engine.is_active() and self.eq_engine.feed(buffer):
            eq_samples = self.eq_engine.last_samples
        # Batasi ~22 fps dan lewati sama sekali bila jendela utama tidak terlihat (Mini Player/tray/minimize).
        now = time.monotonic()
        if now - self._last_fft_ts < 0.045 or not self.isVisible() or self.isMinimized():
            return
        self._last_fft_ts = now
        dlg = self._active_settings_dlg if (self._active_settings_dlg is not None and self._active_settings_dlg.isVisible()) else None
        # Sampel stereo (oscilloscope/VU) hanya dihitung bila gaya yang aktif membutuhkannya atau pratinjau pengaturan terbuka
        wave = None
        if self.hero_spectrum.needs_wave() or dlg is not None:
            wave = extract_stereo_samples_from_buffer(buffer)
        samples = eq_samples or (wave[0] if wave and wave[0] else None) or extract_pcm_samples_from_buffer(buffer)
        if not samples:
            return
        bands = compute_fft_10_bands(samples)
        self.mini_eq.push_spectrum(bands)
        if wave:
            self.hero_spectrum.push_frame(bands, *wave)
        else:
            self.hero_spectrum.push_frame(bands)
        if dlg is not None:
            dlg.spectrum_bar.set_bands(bands)
            if wave:
                dlg.viz_preview.push_frame(bands, *wave)
            else:
                dlg.viz_preview.push_frame(bands)

    def _step_crossfade_fade_in(self):
        cur_vol = self.audio_output.volume()
        target = self._user_volume
        if cur_vol >= target - 0.02:
            self.audio_output.setVolume(target)
            self._crossfade_fade_in_timer.stop()
            self._is_crossfading = False
        else:
            self.audio_output.setVolume(min(target, cur_vol + max(0.03, target / 18.0)))

    def _close_to_tray_enabled(self) -> bool:
        """Menutup jendela menyembunyikan aplikasi ke tray hanya bila opsi ini dinyalakan (MATI secara bawaan)."""
        return self.db.get_setting("close_to_tray", "0") == "1"

    def _open_studio_settings(self, initial_tab: int = 0):
        dlg = StudioSettingsDialog(
            lang=self._lang,
            current_device_id=self._selected_device_id,
            crossfade_sec=self._crossfade_sec,
            eq_preset=self._eq_preset,
            eq_preamp=self._eq_preamp,
            eq_gains=self._eq_gains,
            watched_folders=self.db.get_watched_folders(),
            parent=self,
            eq_available=self.eq_engine.unavailable_code() == "",
            eq_note=self._eq_note_text(),
            auto_scan=self.db.get_setting("auto_scan_on_start", "0") == "1",
            close_to_tray=self._close_to_tray_enabled(),
            viz_style=self._viz_style,
        )
        dlg._switch_tab(initial_tab)
        dlg.viz_style_changed.connect(self._on_viz_style_changed)
        dlg.output_device_changed.connect(self._on_audio_device_changed)
        dlg.auto_scan_changed.connect(
            lambda on: self.db.set_setting("auto_scan_on_start", "1" if on else "0"))
        dlg.close_to_tray_changed.connect(
            lambda on: self.db.set_setting("close_to_tray", "1" if on else "0"))
        dlg.crossfade_changed.connect(self._on_crossfade_changed)
        dlg.eq_changed.connect(self._on_eq_changed)
        dlg.add_folder_requested.connect(lambda: self._add_folder_from_settings(dlg))
        dlg.rescan_requested.connect(self._rescan_watched_folders_now)
        dlg.remove_folder_requested.connect(lambda fp, rem: self._remove_watched_folder(fp, rem, dlg))
        def _refresh_eq_state(_ok=False, _detail=""):
            dlg.set_eq_available(self.eq_engine.unavailable_code() == "", self._eq_note_text())

        self.eq_engine.availability_changed.connect(_refresh_eq_state)
        self._active_settings_dlg = dlg
        dlg.exec()
        self._active_settings_dlg = None
        try:
            self.eq_engine.availability_changed.disconnect(_refresh_eq_state)
        except (TypeError, RuntimeError):
            pass

    def _add_folder_from_settings(self, dlg: StudioSettingsDialog):
        folder = QFileDialog.getExistingDirectory(dlg, tr(self._lang, "dlg_select_folder"))
        if not folder:
            return
        self.db.add_watched_folder(folder)
        dlg.refresh_folders_list(self.db.get_watched_folders())
        self._start_background_scan([folder], is_folder=True)

    def _rescan_watched_folders_now(self):
        watched = self.db.get_watched_folders()
        if watched:
            self._start_background_scan(watched, is_folder=True, silent=False)

    def _remove_watched_folder(self, folder_path: str, remove_tracks: bool, dlg: StudioSettingsDialog):
        self.db.remove_watched_folder(folder_path)
        if remove_tracks:
            norm_folder = os.path.normcase(os.path.normpath(folder_path))
            target_paths = {
                t["path"] for t in self.library
                if os.path.normcase(os.path.normpath(t["path"])).startswith(norm_folder + os.sep)
                or os.path.normcase(os.path.normpath(os.path.dirname(t["path"]))) == norm_folder
            }
            if target_paths:
                if self.current_track_path in target_paths:
                    self._reset_now_playing_dock()
                self.library = [t for t in self.library if t["path"] not in target_paths]
                for p in target_paths:
                    self.track_by_path.pop(p, None)
                self.existing_paths -= target_paths
                self.play_queue = [t for t in self.play_queue if t["path"] not in target_paths]
                self.current_index = next(
                    (i for i, t in enumerate(self.play_queue) if t["path"] == self.current_track_path),
                    -1
                )
                self.db.delete_tracks(target_paths)
                self._rebuild_albums_index_and_cards()
                self.refresh_views(force_relayout=True)
                self._update_empty_state()
                self.side_drawer.update_queue(self.play_queue, self.current_index)
        dlg.refresh_folders_list(self.db.get_watched_folders())

    # -----------------------------------------------------
    # Drag & Drop Folder / File Audio langsung ke jendela
    # -----------------------------------------------------
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        if not event.mimeData().hasUrls():
            super().dropEvent(event)
            return

        folders = []
        files = []
        for url in event.mimeData().urls():
            local_path = url.toLocalFile()
            if not local_path:
                continue
            if os.path.isdir(local_path):
                folders.append(local_path)
                self.db.add_watched_folder(local_path)
            elif os.path.isfile(local_path) and Path(local_path).suffix.lower() in SUPPORTED_EXTENSIONS:
                files.append(local_path)

        if folders:
            self._start_background_scan(folders, is_folder=True)
        elif files:
            self._start_background_scan(files, is_folder=False)
        event.acceptProposedAction()

    # -----------------------------------------------------
    # Pembangun komponen kecil
    # -----------------------------------------------------
    @staticmethod
    def _make_cell(text: str, color: str, align: str = "l", bold: bool = False) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        h_align = {"l": Qt.AlignLeft, "r": Qt.AlignRight, "c": Qt.AlignHCenter}[align]
        item.setTextAlignment(h_align | Qt.AlignVCenter)
        item.setForeground(QColor(color))
        if bold:
            font = item.font()
            font.setBold(True)
            item.setFont(font)
        return item

    @staticmethod
    def _build_table(columns: list[tuple[str, str, int, str]], sortable: bool = False) -> QTableWidget:
        table = QTableWidget(0, len(columns))
        table.setHorizontalHeaderLabels([c[0] for c in columns])
        header = table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionsClickable(sortable)
        header.setSortIndicatorShown(sortable)
        if sortable:
            header.setCursor(Qt.PointingHandCursor)
        header.setMinimumSectionSize(40)
        for i, (_, mode, width, align) in enumerate(columns):
            if mode == "stretch":
                header.setSectionResizeMode(i, QHeaderView.Stretch)
            else:
                header.setSectionResizeMode(i, QHeaderView.Fixed)
                table.setColumnWidth(i, width)
            h_align = {"l": Qt.AlignLeft, "r": Qt.AlignRight, "c": Qt.AlignHCenter}[align]
            table.horizontalHeaderItem(i).setTextAlignment(h_align | Qt.AlignVCenter)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.ExtendedSelection)   # Ctrl/Shift + klik, Ctrl+A
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setFocusPolicy(Qt.NoFocus)
        table.setMouseTracking(True)
        table.setCursor(Qt.PointingHandCursor)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(34)
        table.setShowGrid(False)
        table.setAlternatingRowColors(False)
        table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        table.setContextMenuPolicy(Qt.CustomContextMenu)
        table.setItemDelegate(FullRowHoverDelegate(table))
        return table

    def _build_empty_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("EmptyPage")
        layout = QVBoxLayout(page)
        layout.setAlignment(Qt.AlignCenter)
        layout.setSpacing(10)

        logo = QLabel()
        logo.setPixmap(self.app_icon.pixmap(96, 96))
        logo.setAlignment(Qt.AlignCenter)
        layout.addWidget(logo)
        layout.addSpacing(8)

        self.lbl_empty_title = QLabel(tr(self._lang, "empty_title"))
        self.lbl_empty_title.setObjectName("EmptyTitle")
        self.lbl_empty_title.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.lbl_empty_title)

        self.lbl_empty_hint = QLabel(tr(self._lang, "empty_hint"))
        self.lbl_empty_hint.setObjectName("EmptyText")
        self.lbl_empty_hint.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.lbl_empty_hint)
        layout.addSpacing(14)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)
        btn_row.setAlignment(Qt.AlignCenter)
        self.btn_empty_folder = VectorIconButton(
            "folder", size=42, icon_size=15, variant="primary", text_label=tr(self._lang, "add_folder_btn")
        )
        self.btn_empty_files = VectorIconButton(
            "plus", size=42, icon_size=14, variant="glass", text_label=tr(self._lang, "add_files_btn")
        )
        btn_row.addWidget(self.btn_empty_folder)
        btn_row.addWidget(self.btn_empty_files)
        layout.addLayout(btn_row)
        return page

    # -----------------------------------------------------
    # UI
    # -----------------------------------------------------
    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.title_bar = CustomTitleBar(self)
        root_layout.addWidget(self.title_bar)

        upper_layout = QHBoxLayout()
        upper_layout.setContentsMargins(0, 0, 0, 0)
        upper_layout.setSpacing(0)

        # ---------------- Sidebar ----------------
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(244)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(16, 2, 16, 16)
        side_layout.setSpacing(4)

        self.brand_widget = QWidget()
        self.brand_widget.setObjectName("BrandRow")
        self.brand_widget.setCursor(Qt.ArrowCursor)
        brand_row = QHBoxLayout(self.brand_widget)
        brand_row.setContentsMargins(6, 0, 0, 0)
        brand_row.setSpacing(10)
        brand_logo = QLabel()
        brand_logo.setFixedSize(28, 28)
        brand_logo.setPixmap(self.app_icon.pixmap(28, 28))
        brand_name = QLabel(APP_NAME)
        brand_name.setObjectName("BrandName")
        brand_badge = QLabel("MUSIC")
        brand_badge.setObjectName("BrandBadge")
        brand_row.addWidget(brand_logo)
        brand_row.addWidget(brand_name)
        brand_row.addWidget(brand_badge)
        brand_row.addStretch()
        side_layout.addWidget(self.brand_widget)

        for w_ in (self.brand_widget, brand_logo, brand_name, brand_badge):
            w_.setContextMenuPolicy(Qt.CustomContextMenu)
            w_.customContextMenuRequested.connect(self._on_brand_context_menu)

        side_layout.addSpacing(20)
        self.lbl_lib_section = QLabel(tr(self._lang, "sec_library"))
        self.lbl_lib_section.setObjectName("SidebarSection")
        side_layout.addWidget(self.lbl_lib_section)
        side_layout.addSpacing(2)

        self.nav = SidebarNav(NAV_ENTRIES)
        self.nav.set_current(1)
        side_layout.addWidget(self.nav)

        side_layout.addSpacing(14)
        pl_header = QHBoxLayout()
        pl_header.setContentsMargins(0, 0, 4, 0)
        self.lbl_pl_section = QLabel(tr(self._lang, "sec_playlists"))
        self.lbl_pl_section.setObjectName("SidebarSection")
        self.btn_new_playlist = VectorIconButton(
            "plus", size=24, icon_size=12, variant="ghost", tooltip=tr(self._lang, "new_playlist_tip")
        )
        pl_header.addWidget(self.lbl_pl_section)
        pl_header.addStretch()
        pl_header.addWidget(self.btn_new_playlist)
        side_layout.addLayout(pl_header)

        self.playlist_list = QListWidget()
        self.playlist_list.setObjectName("PlaylistSidebarList")
        self.playlist_list.setFocusPolicy(Qt.NoFocus)
        self.playlist_list.setFrameShape(QFrame.NoFrame)
        self.playlist_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.playlist_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.playlist_list.customContextMenuRequested.connect(self._on_playlist_sidebar_context)
        self.playlist_list.itemClicked.connect(self._on_playlist_clicked)
        side_layout.addWidget(self.playlist_list, 1)

        upper_layout.addWidget(sidebar)

        # ---------------- Kanvas kanan ----------------
        right_canvas = QWidget()
        right_canvas.setObjectName("RightCanvas")
        right_layout = QVBoxLayout(right_canvas)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        self.root_stack = FadeStackedWidget(duration=260)
        right_layout.addWidget(self.root_stack)

        # Halaman 0: empty state
        self.root_stack.addWidget(self._build_empty_page())

        # Halaman 1: konten
        content_page = QWidget()
        content_page.setObjectName("ContentPage")
        content_layout = QVBoxLayout(content_page)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        top_header = QFrame()
        top_header.setObjectName("ContentHeader")
        top_header.setFixedHeight(66)
        th_layout = QHBoxLayout(top_header)
        th_layout.setContentsMargins(28, 0, 24, 6)
        th_layout.setSpacing(12)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        self.lbl_page_title = QLabel("Album")
        self.lbl_page_title.setObjectName("PageTitle")
        self.lbl_count_info = QLabel("0 Album  •  0 Lagu")
        self.lbl_count_info.setObjectName("PageSubtitle")
        title_col.addWidget(self.lbl_page_title)
        title_col.addWidget(self.lbl_count_info)
        th_layout.addLayout(title_col)
        th_layout.addStretch()

        self.lbl_scan_status = QLabel("")
        self.lbl_scan_status.setObjectName("ScanStatusPill")
        self.lbl_scan_status.setVisible(False)
        th_layout.addWidget(self.lbl_scan_status)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(tr(self._lang, "search_placeholder"))
        self.search_input.setToolTip(tr(self._lang, "search_tip"))
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setFixedSize(280, 38)
        self.search_input.addAction(make_icon("search", 16, T.TEXT_3), QLineEdit.LeadingPosition)
        th_layout.addWidget(self.search_input)

        self.btn_mini_mode = VectorIconButton(
            "mini", size=38, icon_size=16, variant="glass", tooltip=tr(self._lang, "mini_mode_tip")
        )
        th_layout.addWidget(self.btn_mini_mode)

        content_layout.addWidget(top_header)

        self.stack = FadeStackedWidget(duration=400)

        # View 0: Grid album
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setObjectName("GridScroll")
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        # Grid virtual: kartu hanya dibuat untuk baris yang terlihat (lihat _update_visible_cards).
        self.grid_container = QWidget()
        self.grid_container.setObjectName("GridContainer")
        self.scroll_area.setWidget(self.grid_container)
        self.scroll_area.viewport().installEventFilter(self)
        # Blok seleksi: seret mouse di area kosong untuk memilih beberapa album sekaligus.
        # (State diisi SEBELUM filter dipasang: pembuatan widget memicu event ke eventFilter.)
        self._band_origin = None
        self._band_moved = False
        self._band_base: set = set()
        self._band = QFrame(self.grid_container)
        self._band.setObjectName("SelectionBand")
        self._band.setAttribute(Qt.WA_StyledBackground, True)
        self._band.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._band.hide()
        self.grid_container.installEventFilter(self)
        self.stack.addWidget(self.scroll_area)

        # View 1: Tabel semua lagu / Favorit / Playlist (Dapat diurutkan / Sortable)
        table_wrapper = QWidget()
        tw_layout = QVBoxLayout(table_wrapper)
        tw_layout.setContentsMargins(20, 0, 20, 12)
        self.table = self._build_table([
            ("#", "fixed", 52, "c"),
            (tr(self._lang, "col_title"), "stretch", 0, "l"),
            (tr(self._lang, "col_artist"), "stretch", 0, "l"),
            (tr(self._lang, "col_album"), "stretch", 0, "l"),
            (tr(self._lang, "col_genre"), "fixed", 118, "l"),
            (tr(self._lang, "col_year"), "fixed", 68, "c"),
            (tr(self._lang, "col_quality"), "fixed", 145, "l"),
            (tr(self._lang, "col_duration"), "fixed", 76, "r"),
        ], sortable=True)
        self.table.horizontalHeader().sectionClicked.connect(self._on_main_table_header_clicked)
        tw_layout.addWidget(self.table)
        self.stack.addWidget(table_wrapper)

        # View 2: Detail album
        self.detail_page = QWidget()
        self.detail_page.setObjectName("DetailPage")
        detail_layout = QVBoxLayout(self.detail_page)
        detail_layout.setContentsMargins(20, 0, 20, 12)
        detail_layout.setSpacing(12)

        self.ambient_banner = AmbientBanner()
        banner_layout = QVBoxLayout(self.ambient_banner)
        banner_layout.setContentsMargins(24, 18, 24, 26)
        banner_layout.setSpacing(18)

        nav_row = QHBoxLayout()
        self.btn_back_albums = VectorIconButton(
            "back", size=34, icon_size=14, variant="glass", text_label=tr(self._lang, "all_albums")
        )
        nav_row.addWidget(self.btn_back_albums)
        nav_row.addStretch()
        banner_layout.addLayout(nav_row)

        info_row = QHBoxLayout()
        info_row.setSpacing(28)

        self.lbl_detail_cover = QLabel()
        self.lbl_detail_cover.setFixedSize(196, 196)
        self.lbl_detail_cover.setAlignment(Qt.AlignCenter)
        self.lbl_detail_cover.setContextMenuPolicy(Qt.CustomContextMenu)
        self.lbl_detail_cover.customContextMenuRequested.connect(self._show_detail_cover_context_menu)
        shadow = QGraphicsDropShadowEffect(self.lbl_detail_cover)
        shadow.setBlurRadius(42)
        shadow.setOffset(0, 12)
        shadow.setColor(QColor(0, 0, 0, 170))
        self.lbl_detail_cover.setGraphicsEffect(shadow)
        info_row.addWidget(self.lbl_detail_cover)

        meta_col = QVBoxLayout()
        meta_col.setSpacing(6)
        meta_col.addStretch()

        self.lbl_tag_album = QLabel("ALBUM")
        self.lbl_tag_album.setObjectName("MicroTag")
        meta_col.addWidget(self.lbl_tag_album)

        self.lbl_detail_album = QLabel("Nama Album")
        self.lbl_detail_album.setObjectName("DetailAlbumTitle")
        self.lbl_detail_album.setWordWrap(True)
        meta_col.addWidget(self.lbl_detail_album)

        self.lbl_detail_artist = ArtistLinkLabel("Nama Artis")
        self.lbl_detail_artist.setObjectName("DetailArtistName")
        self.lbl_detail_artist.clicked.connect(self._navigate_to_artist)
        meta_col.addWidget(self.lbl_detail_artist)

        self.lbl_detail_stats = QLabel("0 Lagu  •  0:00")
        self.lbl_detail_stats.setObjectName("DetailStats")
        meta_col.addWidget(self.lbl_detail_stats)

        action_row = QHBoxLayout()
        action_row.setSpacing(12)
        self.btn_play_album = VectorIconButton(
            "play", size=42, icon_size=15, variant="primary", text_label=tr(self._lang, "play_all")
        )
        self.btn_shuffle_album = VectorIconButton(
            "shuffle", size=42, icon_size=15, variant="glass", text_label=tr(self._lang, "shuffle_album")
        )
        action_row.addWidget(self.btn_play_album)
        action_row.addWidget(self.btn_shuffle_album)
        action_row.addStretch()

        meta_col.addSpacing(12)
        meta_col.addLayout(action_row)
        meta_col.addStretch()

        info_row.addLayout(meta_col, stretch=1)
        banner_layout.addLayout(info_row)
        # Spektrum: melayang di kanan banner, dari baris atas (sejajar tombol kembali) hingga dasar sampul album.
        self.hero_spectrum = VisualizerWidget(style=self._viz_style)
        self.ambient_banner.set_overlay(self.hero_spectrum, top=26, bottom=26, right=24)
        self.hero_spectrum.set_enabled(self._spectrum_enabled)
        detail_layout.addWidget(self.ambient_banner)

        self.album_tracks_table = self._build_table([
            ("#", "fixed", 52, "c"),
            (tr(self._lang, "col_track_title"), "stretch", 0, "l"),
            (tr(self._lang, "col_artist"), "stretch", 0, "l"),
            (tr(self._lang, "col_studio_quality"), "fixed", 190, "l"),
            (tr(self._lang, "col_duration"), "fixed", 85, "r"),
        ], sortable=False)
        detail_layout.addWidget(self.album_tracks_table, stretch=1)
        self.stack.addWidget(self.detail_page)

        # View 3: Artis
        self.artist_view = ArtistView(
            all_label=tr(self._lang, "all_artists"),
            empty_text=tr(self._lang, "empty_artists")
        )
        self.stack.addWidget(self.artist_view)

        # View 4: Genre
        self.genre_view = ArtistView(
            all_label=tr(self._lang, "all_genres"),
            empty_text=tr(self._lang, "empty_genres")
        )
        self.stack.addWidget(self.genre_view)

        content_layout.addWidget(self.stack, stretch=1)

        # Pemilih halaman untuk Baru Ditambahkan: panel melayang di pojok kanan bawah grid,
        # hanya tampil ketika scroll sudah mentok ke bawah.
        self.pager = QFrame(self.scroll_area.viewport())
        self.pager.setObjectName("PagerPill")
        self.pager.setAttribute(Qt.WA_StyledBackground, True)
        self.pager.setStyleSheet(
            f"QFrame#PagerPill {{ background: {T.SURFACE}; border: 1px solid {T.BORDER_HI};"
            " border-radius: 14px; }")
        self._pager_layout = QHBoxLayout(self.pager)
        self._pager_layout.setContentsMargins(8, 6, 8, 6)
        self._pager_layout.setSpacing(6)
        self.pager.hide()
        self.stack.currentChanged.connect(lambda _i: self._update_pager())
        _vbar = self.scroll_area.verticalScrollBar()
        _vbar.valueChanged.connect(lambda _v: self._sync_pager_visibility())
        _vbar.rangeChanged.connect(lambda _a, _b: self._sync_pager_visibility())
        self.root_stack.addWidget(content_page)

        upper_layout.addWidget(right_canvas, stretch=1)

        # ---------------- Studio Side Drawer (Queue & Synced Lyrics) ----------------
        self.side_drawer = StudioSideDrawer()
        self.drawer_reveal = SlideReveal(self.side_drawer, StudioSideDrawer.WIDTH)   # drawer meluncur masuk dari kanan
        upper_layout.addWidget(self.drawer_reveal)

        root_layout.addLayout(upper_layout, stretch=1)

        # ---------------- Dock pemutar ----------------
        bottom_dock = QFrame()
        bottom_dock.setObjectName("BottomDock")
        bottom_dock.setFixedHeight(90)
        dock = QHBoxLayout(bottom_dock)
        dock.setContentsMargins(20, 10, 22, 10)
        dock.setSpacing(18)

        now_left = QHBoxLayout()
        now_left.setSpacing(12)

        self.lbl_now_cover = CrossfadeLabel()
        self.lbl_now_cover.setFixedSize(56, 56)
        self.lbl_now_cover.setAlignment(Qt.AlignCenter)
        self.lbl_now_cover.setPixmap(create_placeholder_cover(56, radius=9))
        now_left.addWidget(self.lbl_now_cover)

        track_text_col = QVBoxLayout()
        track_text_col.setSpacing(3)
        track_text_col.addStretch()

        title_eq_row = QHBoxLayout()
        title_eq_row.setSpacing(8)
        self.mini_eq = MiniEqualizer()
        self.lbl_now_title = ElidedLabel(tr(self._lang, "no_track_playing"))
        self.lbl_now_title.setObjectName("DockTrackTitle")
        title_eq_row.addWidget(self.mini_eq)
        title_eq_row.addWidget(self.lbl_now_title, 1)

        self.lbl_now_artist = ArtistLinkLabel(tr(self._lang, "select_folder_start"))
        self.lbl_now_artist.setObjectName("DockTrackArtist")
        self.lbl_now_artist.clicked.connect(self._navigate_to_artist)
        track_text_col.addLayout(title_eq_row)
        track_text_col.addWidget(self.lbl_now_artist)
        track_text_col.addStretch()
        now_left.addLayout(track_text_col, stretch=1)

        self.btn_now_fav = VectorIconButton(
            "heart", size=34, icon_size=15, variant="ghost", tooltip=tr(self._lang, "tip_like")
        )
        now_left.addWidget(self.btn_now_fav)
        dock.addLayout(now_left, 3)

        center = QVBoxLayout()
        center.setSpacing(4)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)
        self.btn_shuffle = VectorIconButton("shuffle", size=34, icon_size=15, variant="ghost", tooltip=tr(self._lang, "tip_shuffle"))
        self.btn_prev = VectorIconButton("prev", size=36, icon_size=16, variant="ghost", tooltip=tr(self._lang, "tip_prev"))
        self.btn_play = VectorIconButton("play", size=42, icon_size=17, variant="white_circle", tooltip=tr(self._lang, "tip_play_pause"))
        self.btn_next = VectorIconButton("next", size=36, icon_size=16, variant="ghost", tooltip=tr(self._lang, "tip_next"))
        self.btn_repeat = VectorIconButton("repeat", size=34, icon_size=15, variant="ghost", tooltip=tr(self._lang, "tip_repeat"))
        btn_row.addStretch()
        for b in [self.btn_shuffle, self.btn_prev, self.btn_play, self.btn_next, self.btn_repeat]:
            btn_row.addWidget(b)
        btn_row.addStretch()
        center.addLayout(btn_row)

        seek_row = QHBoxLayout()
        seek_row.setSpacing(10)
        self.lbl_elapsed = QLabel("0:00")
        self.lbl_elapsed.setObjectName("DockTime")
        self.lbl_elapsed.setFixedWidth(44)
        self.lbl_elapsed.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.slider_seek = ClickSlider(Qt.Horizontal)
        self.slider_seek.setObjectName("SeekSlider")
        self.slider_seek.setRange(0, 0)
        self.slider_seek.setFixedHeight(16)
        self.lbl_total_time = QLabel("0:00")
        self.lbl_total_time.setObjectName("DockTime")
        self.lbl_total_time.setFixedWidth(44)
        self.lbl_total_time.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        seek_row.addWidget(self.lbl_elapsed)
        seek_row.addWidget(self.slider_seek, stretch=1)
        seek_row.addWidget(self.lbl_total_time)
        center.addLayout(seek_row)
        dock.addLayout(center, 4)

        right_controls = QHBoxLayout()
        right_controls.setSpacing(6)
        right_controls.addStretch()

        self.lbl_format_badge = QLabel("LOSSLESS")
        self.lbl_format_badge.setObjectName("LosslessBadge")
        self.lbl_format_badge.setVisible(False)
        right_controls.addWidget(self.lbl_format_badge)

        self.btn_eq = VectorIconButton("eq", size=34, icon_size=15, variant="ghost", tooltip=tr(self._lang, "tip_eq"))
        self.btn_lyrics = VectorIconButton("lyrics", size=34, icon_size=15, variant="ghost", tooltip=tr(self._lang, "tip_lyrics"))
        self.btn_queue = VectorIconButton("queue", size=34, icon_size=15, variant="ghost", tooltip=tr(self._lang, "tip_queue"))
        self.btn_mute = VectorIconButton("volume", size=34, icon_size=16, variant="ghost", tooltip=tr(self._lang, "tip_mute"))
        self.slider_volume = ClickSlider(Qt.Horizontal)
        self.slider_volume.setRange(0, 100)
        self.slider_volume.setValue(int(round(self._user_volume * 100)))
        self.slider_volume.setFixedWidth(92)
        self.slider_volume.setFixedHeight(16)

        right_controls.addWidget(self.btn_eq)
        right_controls.addWidget(self.btn_lyrics)
        right_controls.addWidget(self.btn_queue)
        right_controls.addWidget(self.btn_mute)
        right_controls.addWidget(self.slider_volume)
        dock.addLayout(right_controls, 3)

        root_layout.addWidget(bottom_dock)

    def _setup_tray_and_mini(self):
        """Menyiapkan jendela Mini Player dan ikon System Tray Windows."""
        self.mini_window = MiniPlayerWindow(self)
        self.mini_window.restore_requested.connect(self._exit_mini_mode)

        self.tray_icon = QSystemTrayIcon(self.app_icon, self)
        self.tray_icon.setToolTip(APP_TITLE)
        tray_menu = QMenu()
        self.tray_act_show = QAction(tr(self._lang, "tray_open", app=APP_NAME), tray_menu)
        self.tray_act_play = QAction(tr(self._lang, "tray_play"), tray_menu)
        self.tray_act_next = QAction(tr(self._lang, "tray_next"), tray_menu)
        self.tray_act_quit = QAction(tr(self._lang, "tray_quit"), tray_menu)

        self.tray_act_show.triggered.connect(self._restore_from_tray)
        self.tray_act_play.triggered.connect(self.toggle_play)
        self.tray_act_next.triggered.connect(self.play_next)
        self.tray_act_quit.triggered.connect(self._quit_completely)

        tray_menu.addAction(self.tray_act_show)
        tray_menu.addSeparator()
        tray_menu.addAction(self.tray_act_play)
        tray_menu.addAction(self.tray_act_next)
        tray_menu.addSeparator()
        tray_menu.addAction(self.tray_act_quit)

        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self._on_tray_activated)
        self.tray_icon.show()

    def _apply_modern_theme(self):
        qss = Template("""
            * { font-family: $FONT; }
            QMainWindow, #RightCanvas, #ContentPage, #DetailPage, #EmptyPage {
                background-color: $BG;
                color: $TEXT;
            }
            QToolTip {
                background-color: #24242c;
                color: $TEXT;
                border: 1px solid #34343f;
                border-radius: 6px;
                padding: 5px 8px;
                font-size: 12px;
            }

            /* ---------- Menu Konteks Klik Kanan ---------- */
            QMenu {
                background-color: $SURFACE_2;
                color: $TEXT;
                border: 1px solid $BORDER_HI;
                border-radius: 10px;
                padding: 6px;
                font-size: 13px;
            }
            QMenu::item {
                padding: 7px 30px 7px 12px;
                border-radius: 6px;
                background-color: transparent;
            }
            /* Panah submenu dikunci di tepi kanan (tidak mengikuti lebar teks), seperti iTunes */
            QMenu::right-arrow {
                subcontrol-origin: padding;
                subcontrol-position: right center;
                right: 10px;
                width: 10px;
                height: 10px;
            }
            QMenu::item:selected {
                background-color: rgba(255, 255, 255, 18);
                color: #ffffff;
            }
            QMenu::item:disabled {
                color: $TEXT_3;
                font-size: 11px;
                font-weight: 700;
                background-color: transparent;
            }
            QMenu::separator {
                height: 1px;
                background-color: $BORDER;
                margin: 4px 8px;
            }

            /* ---------- Message box ---------- */
            QMessageBox { background-color: $SURFACE; }
            QMessageBox QLabel { color: $TEXT; font-size: 13px; }
            QMessageBox QPushButton {
                background-color: $SURFACE_2; color: $TEXT; border: 1px solid $BORDER_HI;
                border-radius: 8px; padding: 6px 18px; min-width: 72px; font-weight: 600;
            }
            QMessageBox QPushButton:hover { background-color: #262630; }
            QMessageBox QPushButton:default { background-color: $ACCENT; color: #ffffff; border-color: $ACCENT; }

            /* ---------- Custom Titlebar ---------- */
            #CustomTitleBar {
                background-color: $BG;
            }
            #TitleBarSidebarCap {
                background-color: $SIDEBAR;
                border-right: 1px solid $BORDER;
            }

            /* ---------- Sidebar ---------- */
            #Sidebar {
                background-color: $SIDEBAR;
                border-right: 1px solid $BORDER;
            }
            #BrandName {
                font-size: 20px;
                font-weight: 800;
                color: #ffffff;
                letter-spacing: -0.4px;
            }
            #BrandBadge {
                background-color: #202028;
                color: #8e8e9c;
                font-size: 9px;
                font-weight: 800;
                padding: 2px 6px;
                border-radius: 5px;
                letter-spacing: 0.8px;
            }
            #SidebarSection {
                font-size: 11px;
                font-weight: 700;
                color: $TEXT_3;
                letter-spacing: 1.3px;
                padding-left: 14px;
            }
            #PlaylistSidebarList {
                background-color: transparent;
                border: none;
                outline: none;
            }
            #PlaylistSidebarList::item {
                color: $TEXT_2;
                font-size: 13px;
                font-weight: 500;
                padding: 7px 12px;
                border-radius: 8px;
                margin: 1px 0px;
            }
            #PlaylistSidebarList::item:hover {
                background-color: rgba(255, 255, 255, 10);
                color: $TEXT;
            }
            #PlaylistSidebarList::item:selected {
                background-color: rgba(255, 255, 255, 20);
                color: #ffffff;
                font-weight: 600;
            }

            /* ---------- Side Drawer (Queue & Synced Lyrics) ---------- */
            #SideDrawer {
                background-color: $SIDEBAR;
                border-left: 1px solid $BORDER;
            }
            #DrawerTab {
                background-color: $SURFACE;
                color: $TEXT_2;
                border: 1px solid $BORDER;
                border-radius: 8px;
                font-size: 12px;
                font-weight: 600;
            }
            #DrawerTab:checked {
                background-color: rgba(250, 36, 60, 36);
                color: #ffffff;
                border-color: rgba(250, 36, 60, 110);
            }
            #DrawerSub { font-size: 12px; font-weight: 600; color: $TEXT_2; }
            #DrawerHint { font-size: 11px; color: $TEXT_3; }
            #SyncedLyricsTag {
                background-color: rgba(250, 36, 60, 26);
                color: $ACCENT_TEXT;
                border: 1px solid rgba(250, 36, 60, 70);
                border-radius: 6px;
                padding: 3px 8px;
                font-size: 10px;
                font-weight: 700;
            }
            #QueueList {
                background-color: transparent;
                border: none;
                outline: none;
                color: $TEXT;
            }
            #QueueList::item {
                font-size: 12px;
                padding: 6px 8px;
                border-radius: 8px;
                border-bottom: 1px solid rgba(255, 255, 255, 8);
            }
            #QueueList::item:hover { background-color: rgba(255, 255, 255, 12); }
            #QueueList::item:selected { background-color: rgba(250, 36, 60, 35); }
            #LyricsView {
                background-color: $SURFACE;
                border: 1px solid $BORDER;
                border-radius: 12px;
                padding: 14px;
                font-size: 14px;
                line-height: 165%;
                color: $TEXT;
            }
            #SyncedLyricsList {
                background-color: $SURFACE;
                border: 1px solid $BORDER;
                border-radius: 12px;
                padding: 10px 6px;
                font-size: 13px;
                outline: none;
            }
            #SyncedLyricsList::item {
                padding: 8px 12px;
                border-radius: 8px;
                margin: 2px 4px;
            }
            #SyncedLyricsList::item:hover {
                background-color: rgba(255, 255, 255, 14);
                color: #ffffff;
            }

            /* ---------- Header konten ---------- */
            #ContentHeader { background-color: $BG; }
            #PageTitle {
                font-size: 28px;
                font-weight: 800;
                color: #ffffff;
                letter-spacing: -0.6px;
            }
            #PageSubtitle {
                font-size: 12px;
                font-weight: 500;
                color: $TEXT_3;
            }
            #ScanStatusPill {
                background-color: rgba(250, 36, 60, 32);
                color: $ACCENT_TEXT;
                border: 1px solid rgba(250, 36, 60, 90);
                border-radius: 14px;
                padding: 5px 14px;
                font-size: 12px;
                font-weight: 600;
            }
            QLineEdit {
                background-color: $SURFACE;
                border: 1px solid $BORDER;
                border-radius: 19px;
                padding: 0px 10px;
                font-size: 13px;
                color: $TEXT;
                selection-background-color: $ACCENT;
            }
            QLineEdit:hover { border: 1px solid $BORDER_HI; }
            QLineEdit:focus {
                border: 1px solid $ACCENT;
                background-color: $SURFACE_2;
            }

            /* ---------- Empty state ---------- */
            #EmptyTitle {
                font-size: 22px;
                font-weight: 800;
                color: #ffffff;
                letter-spacing: -0.3px;
            }
            #EmptyText {
                font-size: 13px;
                color: $TEXT_2;
                line-height: 150%;
            }

            /* ---------- Grid album ---------- */
            #GridScroll, #GridContainer { background-color: $BG; border: none; }
            #AlbumCard {
                background-color: transparent;
                border: 1px solid transparent;
                border-radius: 14px;
            }
            #AlbumCard:hover {
                background-color: $SURFACE;
                border: 1px solid $BORDER;
            }
            #AlbumCard[selected="true"] {
                background-color: rgba(250, 36, 60, 34);
                border: 1px solid $ACCENT;
            }
            #SelectionBand {
                background-color: rgba(250, 36, 60, 38);
                border: 1px solid $ACCENT;
                border-radius: 2px;
            }
            #CardAlbumTitle {
                font-size: 13px;
                font-weight: 700;
                color: #f4f4f5;
                background: transparent;
            }
            #CardArtistName {
                font-size: 12px;
                color: $TEXT_3;
                background: transparent;
            }
            #CardArtistName:hover { color: $TEXT_2; }

            /* ---------- Detail album ---------- */
            #AmbientBanner { background: transparent; }
            #MicroTag {
                font-size: 11px;
                font-weight: 800;
                color: rgba(255, 255, 255, 170);
                letter-spacing: 1.6px;
                background: transparent;
            }
            #DetailAlbumTitle {
                font-size: 32px;
                font-weight: 800;
                color: #ffffff;
                letter-spacing: -0.7px;
                background: transparent;
            }
            #DetailArtistName {
                font-size: 16px;
                font-weight: 700;
                color: $ACCENT_TEXT;
                background: transparent;
            }
            #DetailArtistName:hover { color: #ffffff; }
            #DetailStats {
                font-size: 12px;
                color: rgba(255, 255, 255, 160);
                background: transparent;
            }

            /* ---------- Tabel ---------- */
            QTableWidget {
                background-color: $BG;
                color: $TEXT;
                border: none;
                font-size: 13px;
                outline: none;
                selection-background-color: transparent;
            }
            QTableWidget::item {
                padding: 1px 10px;
                border-bottom: 1px solid rgba(255, 255, 255, 10);
            }
            QTableWidget::item:selected { background-color: rgba(250, 36, 60, 46); }
            QHeaderView { background-color: $BG; }
            QHeaderView::section {
                background-color: $BG;
                color: $TEXT_3;
                padding: 7px 10px;
                border: none;
                border-bottom: 1px solid $BORDER;
                font-size: 11px;
                font-weight: 700;
                letter-spacing: 0.8px;
            }
            QHeaderView::section:hover {
                color: #ffffff;
            }
            QTableCornerButton::section { background-color: $BG; border: none; }

            /* ---------- Dock pemutar ---------- */
            #BottomDock {
                background-color: $SURFACE;
                border-top: 1px solid $BORDER;
            }
            #DockTrackTitle { font-size: 14px; font-weight: 700; color: #ffffff; }
            #DockTrackArtist { font-size: 12px; color: $TEXT_2; }
            #DockTrackArtist:hover { color: #ffffff; }
            #DockTime { font-size: 11px; color: $TEXT_3; font-weight: 600; }
            #LosslessBadge {
                background-color: rgba(250, 36, 60, 28);
                color: $ACCENT_TEXT;
                border: 1px solid rgba(250, 36, 60, 85);
                font-size: 10px;
                font-weight: 800;
                padding: 3px 8px;
                border-radius: 6px;
                letter-spacing: 0.4px;
            }

            /* ---------- Halaman Artis & Genre ---------- */
            #ArtistList {
                background-color: $SIDEBAR;
                border: none;
                border-right: 1px solid $BORDER;
                outline: none;
                padding: 6px 0px;
            }
            #ArtistList::item {
                color: $TEXT_2;
                font-size: 13px;
                font-weight: 600;
                padding: 4px 10px;
                margin: 1px 8px;
                border-radius: 10px;
            }
            #ArtistList::item:hover { background-color: rgba(255, 255, 255, 12); color: $TEXT; }
            #ArtistList::item:selected { background-color: rgba(255, 255, 255, 24); color: #ffffff; }
            #ArtistTitle {
                font-size: 26px;
                font-weight: 800;
                color: #ffffff;
                letter-spacing: -0.5px;
            }
            #HLine { background-color: $BORDER; }
            #SectionTitle {
                font-size: 22px;
                font-weight: 800;
                color: #ffffff;
                letter-spacing: -0.3px;
            }
            #SectionSub { font-size: 13px; color: $TEXT_3; }
            #SectionSub:hover { color: $ACCENT_TEXT; }
            #SectionMeta { font-size: 12px; color: $TEXT_3; }
            #ShuffleLink {
                color: $ACCENT_TEXT;
                background: transparent;
                border: none;
                font-size: 12px;
                font-weight: 700;
                padding: 2px 4px;
            }
            #ShuffleLink:hover { color: #ffffff; }
            QTableWidget#FlatTracks { border-top: 1px solid rgba(255, 255, 255, 14); }

            /* ---------- Slider & Scrollbar ---------- */
            QSlider::groove:horizontal { height: 4px; background: #2c2c36; border-radius: 2px; }
            QSlider::sub-page:horizontal { background: $ACCENT; border-radius: 2px; }
            QSlider::handle:horizontal {
                background: #ffffff; width: 12px; height: 12px; margin: -4px 0; border-radius: 6px;
            }
            QSlider::handle:horizontal:hover {
                width: 14px; height: 14px; margin: -5px 0; border-radius: 7px;
            }
            QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
            QScrollBar::handle:vertical { background: #2c2c36; min-height: 32px; border-radius: 3px; }
            QScrollBar::handle:vertical:hover { background: #454556; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
        """)
        tokens = {k: v for k, v in vars(T).items() if not k.startswith("_")}
        self.setStyleSheet(qss.safe_substitute(tokens))

    def _connect_signals(self):
        self.btn_empty_folder.clicked.connect(self.add_folder)
        self.btn_empty_files.clicked.connect(self.add_files)
        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_next.clicked.connect(self.play_next)
        self.btn_prev.clicked.connect(self.play_prev)
        self.btn_shuffle.clicked.connect(self.toggle_shuffle)
        self.btn_repeat.clicked.connect(self.toggle_repeat)
        self.btn_now_fav.clicked.connect(self._toggle_current_track_favorite)

        self.btn_new_playlist.clicked.connect(self._create_new_playlist)
        self.btn_mini_mode.clicked.connect(self._enter_mini_mode)
        self.btn_eq.clicked.connect(lambda: self._open_studio_settings(0))
        self.btn_queue.clicked.connect(lambda: self._toggle_drawer(0))
        self.btn_lyrics.clicked.connect(lambda: self._toggle_drawer(1))

        self.side_drawer.play_queue_index.connect(self._play_from_queue_index)
        self.side_drawer.remove_queue_index.connect(self._remove_from_queue_index)
        self.side_drawer.clear_queue_requested.connect(self._clear_queue)
        self.side_drawer.reorder_queue_requested.connect(self._reorder_queue)
        self.side_drawer.seek_requested.connect(self.player.setPosition)

        self.search_input.textChanged.connect(lambda: self.search_timer.start())
        self.nav.currentChanged.connect(self._on_nav_changed)
        self.scroll_area.verticalScrollBar().valueChanged.connect(self._update_visible_cards)

        self.table.cellClicked.connect(self._on_table_clicked)
        self.table.customContextMenuRequested.connect(self._on_main_table_context_menu)
        self.album_tracks_table.cellClicked.connect(self._on_album_track_clicked)
        self.album_tracks_table.customContextMenuRequested.connect(self._on_album_table_context_menu)

        self.artist_view.artist_selected.connect(self._on_artist_selected)
        self.artist_view.artist_link_clicked.connect(self._navigate_to_artist)
        self.artist_view.play_requested.connect(self._on_artist_play)
        self.artist_view.shuffle_requested.connect(self._on_artist_shuffle)
        self.artist_view.album_edit_requested.connect(self._edit_album_metadata)
        self.artist_view.album_delete_requested.connect(self._delete_album)
        self.artist_view.album_menu_requested.connect(self._show_album_context_menu)
        self.artist_view.track_context_requested.connect(self._show_track_context_menu)
        self.artist_view.avatar_editable = True
        self.artist_view.artist_menu_requested.connect(lambda n, p: self._show_list_context_menu("artist", n, p))
        self.artist_view.album_cover_dropped.connect(self._on_album_cover_dropped)

        self.genre_view.artist_selected.connect(self._on_genre_selected)
        self.genre_view.artist_link_clicked.connect(self._navigate_to_artist)
        self.genre_view.play_requested.connect(self._on_artist_play)
        self.genre_view.shuffle_requested.connect(self._on_artist_shuffle)
        self.genre_view.album_edit_requested.connect(self._edit_album_metadata)
        self.genre_view.album_delete_requested.connect(self._delete_album)
        self.genre_view.album_menu_requested.connect(self._show_album_context_menu)
        self.genre_view.track_context_requested.connect(self._show_track_context_menu)
        self.genre_view.avatar_editable = True
        self.genre_view.artist_menu_requested.connect(lambda n, p: self._show_list_context_menu("genre", n, p))
        self.genre_view.album_cover_dropped.connect(self._on_album_cover_dropped)

        self.btn_back_albums.clicked.connect(self._back_to_albums_view)
        self.btn_play_album.clicked.connect(self._play_opened_album)
        self.btn_shuffle_album.clicked.connect(self._shuffle_opened_album)

        self.slider_volume.valueChanged.connect(self._on_volume_changed)
        self.btn_mute.clicked.connect(self._toggle_mute)
        self.slider_seek.sliderMoved.connect(self._on_seek_moved)
        self.slider_seek.sliderReleased.connect(self._apply_seek_target)

        self.player.positionChanged.connect(self._on_position_changed)
        self.player.durationChanged.connect(self._on_duration_changed)
        self.player.mediaStatusChanged.connect(self._on_media_status_changed)
        self.player.errorOccurred.connect(self._on_player_error)

        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)
        QShortcut(QKeySequence("Ctrl+Right"), self, activated=self.play_next)
        QShortcut(QKeySequence("Ctrl+Left"), self, activated=self.play_prev)
        QShortcut(QKeySequence("F11"), self, activated=self.toggle_fullscreen)
        QShortcut(QKeySequence("Escape"), self, activated=self._on_escape)
        QShortcut(QKeySequence("Ctrl+A"), self, activated=self._select_all_in_view)
        QShortcut(QKeySequence("Delete"), self, activated=self._delete_selection)

    # -----------------------------------------------------
    # Penyimpanan Otomatis (Restore & Auto-Rescan Cerdas)
    # -----------------------------------------------------
    def _restore_saved_library(self):
        saved_tracks = self.db.load_all_tracks()
        unique_hashes = []
        seen_hashes = set()

        if saved_tracks:
            for t in saved_tracks:
                self.existing_paths.add(t["path"])
                self.library.append(t)
                self.track_by_path[t["path"]] = t
                c_hash = t.get("cover_hash", "")
                if c_hash and c_hash not in seen_hashes:
                    seen_hashes.add(c_hash)
                    if not _thumb_path(c_hash).exists():
                        unique_hashes.append(c_hash)

            self._rebuild_albums_index_and_cards()
            self.refresh_views(force_relayout=True)

        self._refresh_playlist_sidebar()
        self._update_empty_state()

        if unique_hashes:
            self.cover_loader_worker = ThumbnailBuilderWorker(unique_hashes)
            self.cover_loader_worker.start()

        self._maybe_start_startup_scan()

    def _announce_db_migration(self):
        merged = getattr(self.db, "merged_duplicates", 0)
        if merged:
            self._show_status_message(tr(self._lang, "dup_merged_notice", count=merged), 10000)

    def _maybe_start_startup_scan(self):
        """Pemindaian otomatis saat aplikasi dibuka bersifat opsional dan MATI secara bawaan (pengaturan 'auto_scan_on_start')."""
        watched = self.db.get_watched_folders()
        if watched and self.db.get_setting("auto_scan_on_start", "0") == "1":
            QTimer.singleShot(1500, lambda: self._start_background_scan(watched, is_folder=True, silent=True))

    # -----------------------------------------------------
    # Mini Player & System Tray
    # -----------------------------------------------------
    def _enter_mini_mode(self):
        is_playing = (self.player.playbackState() == QMediaPlayer.PlayingState)
        cur_track = self.track_by_path.get(self.current_track_path)
        if cur_track:
            self.mini_window.sync_track(
                cur_track["title"],
                f"{cur_track['artist']} — {cur_track['album']}",
                get_track_thumb_bytes(cur_track),
                is_playing
            )
        self.hide()
        self.mini_window.show()

    def _exit_mini_mode(self):
        self.mini_window.hide()
        self.showNormal()
        self.activateWindow()

    def _restore_from_tray(self):
        self.mini_window.hide()
        self.showNormal()
        self.activateWindow()

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._restore_from_tray()

    def _quit_completely(self):
        self._force_quit = True
        self._unregister_global_media_hotkeys()
        self.tray_icon.hide()
        self.mini_window.hide()
        self.close()

    # -----------------------------------------------------
    # Studio Drawer (Antrean Putar & Lirik Tersinkronisasi)
    # -----------------------------------------------------
    def _toggle_drawer(self, tab_index: int):
        if self.drawer_reveal.is_open() and self.side_drawer.drawer_stack.currentIndex() == tab_index:
            self.drawer_reveal.set_open(False)
            self.btn_queue.set_active(False)
            self.btn_lyrics.set_active(False)
        else:
            self.side_drawer.set_tab(tab_index)
            self.drawer_reveal.set_open(True)
            self.btn_queue.set_active(tab_index == 0)
            self.btn_lyrics.set_active(tab_index == 1)

    def _play_from_queue_index(self, idx: int):
        if 0 <= idx < len(self.play_queue):
            self.current_index = idx
            self._load_and_play(self.play_queue[idx])

    def _remove_from_queue_index(self, idx: int):
        if not (0 <= idx < len(self.play_queue)):
            return
        self.play_queue.pop(idx)
        if not self.play_queue:
            self.current_index = -1
        elif idx < self.current_index:
            self.current_index -= 1
        elif idx == self.current_index:
            self.current_index = min(self.current_index, len(self.play_queue) - 1)
        self.side_drawer.update_queue(self.play_queue, self.current_index)

    def _clear_queue(self):
        self.play_queue.clear()
        self._finished_paths.clear()
        self.current_index = -1
        self.side_drawer.update_queue(self.play_queue, self.current_index)

    def _reorder_queue(self, ordered_paths: list[str]):
        new_q = [self.track_by_path[p] for p in ordered_paths if p in self.track_by_path]
        if not new_q:
            return
        self.play_queue = new_q
        self.current_index = next(
            (i for i, t in enumerate(self.play_queue) if t["path"] == self.current_track_path),
            0
        )
        self.side_drawer.update_queue(self.play_queue, self.current_index)

    def _enqueue_play_next(self, track: dict):
        if not self.play_queue or self.current_index < 0:
            # Tidak ada lagu aktif: putar sekarang, sisa antrean tetap dipertahankan.
            self.play_queue.insert(0, track)
            self.current_index = 0
            self._load_and_play(track)
            return
        insert_pos = min(len(self.play_queue), self.current_index + 1)
        self.play_queue.insert(insert_pos, track)
        self.side_drawer.update_queue(self.play_queue, self.current_index)

    def _enqueue_add_to_end(self, track: dict):
        if not self.play_queue:
            self.play_queue = [track]
            self.current_index = 0
            self._load_and_play(track)
            return
        self.play_queue.append(track)
        self.side_drawer.update_queue(self.play_queue, self.current_index)

    # -----------------------------------------------------
    # Playlist Kustom & Lagu Disukai (♥)
    # -----------------------------------------------------
    def _refresh_playlist_sidebar(self):
        self.playlist_list.clear()
        for pl_id, pl_name in self.db.get_playlists():
            item = QListWidgetItem(make_icon("playlist", 15, T.TEXT_2), f"  {pl_name}")
            item.setData(Qt.UserRole, (pl_id, pl_name))
            item.setSizeHint(QSize(0, 36))
            self.playlist_list.addItem(item)
            if self._active_playlist_id == pl_id:
                self.playlist_list.setCurrentItem(item)

    def _create_new_playlist(self):
        name, ok = QInputDialog.getText(
            self, tr(self._lang, "new_playlist_title"), tr(self._lang, "new_playlist_prompt")
        )
        if ok and name.strip():
            pl_id = self.db.create_playlist(name.strip())
            if pl_id is not None:
                self._refresh_playlist_sidebar()
            else:
                self._warn(APP_NAME, tr(self._lang, "msg_playlist_exists", name=name.strip()))

    def _on_playlist_clicked(self, item: QListWidgetItem):
        data = item.data(Qt.UserRole)
        if not data:
            return
        pl_id, pl_name = data
        self._active_playlist_id = pl_id
        self._active_playlist_name = pl_name
        self.nav.set_current(-1, emit=False)
        self.lbl_page_title.setText(pl_name)
        same_page = self.stack.currentIndex() == 1
        self.stack.setCurrentIndex(1)
        self.refresh_views(force_relayout=False)
        if same_page:
            self.stack.fade_current()

    def _on_playlist_sidebar_context(self, pos):
        item = self.playlist_list.itemAt(pos)
        if not item:
            return
        pl_id, pl_name = item.data(Qt.UserRole)
        menu = QMenu(self)
        act_rename = QAction(make_icon("edit", 14, T.TEXT), tr(self._lang, "rename_playlist_menu"), menu)
        act_del = QAction(make_icon("trash", 14, T.ACCENT_TEXT), tr(self._lang, "delete_playlist_menu"), menu)

        def do_rename():
            new_n, ok = QInputDialog.getText(
                self, tr(self._lang, "rename_playlist_title"), tr(self._lang, "rename_playlist_prompt"), text=pl_name
            )
            if ok and new_n.strip():
                if self.db.rename_playlist(pl_id, new_n.strip()):
                    if self._active_playlist_id == pl_id:
                        self._active_playlist_name = new_n.strip()
                        self.lbl_page_title.setText(self._active_playlist_name)
                    self._refresh_playlist_sidebar()
                else:
                    self._warn(APP_NAME, tr(self._lang, "msg_playlist_exists", name=new_n.strip()))

        def do_delete():
            self.db.delete_playlist(pl_id)
            if self._active_playlist_id == pl_id:
                self._active_playlist_id = None
                self.nav.set_current(1, emit=True)
            self._refresh_playlist_sidebar()

        act_rename.triggered.connect(do_rename)
        act_del.triggered.connect(do_delete)
        menu.addAction(act_rename)
        menu.addAction(act_del)
        menu.exec(self.playlist_list.mapToGlobal(pos))

    def _toggle_track_favorite(self, track: dict):
        new_state = not track.get("is_favorite", False)
        track["is_favorite"] = new_state
        self.db.set_favorite(track["path"], new_state)
        if track["path"] == self.current_track_path:
            self.btn_now_fav.set_icon_type("heart_filled" if new_state else "heart")
            self.btn_now_fav.set_active(new_state)
        self.refresh_views(force_relayout=False)
        if self.stack.currentIndex() == 2 and self._opened_album_key:
            self._render_album_tracks_table()

    def _toggle_current_track_favorite(self):
        cur_track = self.track_by_path.get(self.current_track_path)
        if cur_track:
            self._toggle_track_favorite(cur_track)

    # -----------------------------------------------------
    # Menu Klik Kanan Lagu Individual (Context Menu)
    # -----------------------------------------------------
    def _on_main_table_context_menu(self, pos):
        row = self.table.rowAt(pos.y())
        if 0 <= row < len(self._current_table_tracks):
            self._show_track_context_menu(
                self._current_table_tracks[row],
                self.table.viewport().mapToGlobal(pos),
                in_playlist_id=self._active_playlist_id
            )

    def _on_album_table_context_menu(self, pos):
        row = self.album_tracks_table.rowAt(pos.y())
        if 0 <= row < len(self._opened_album_tracks):
            self._show_track_context_menu(
                self._opened_album_tracks[row],
                self.album_tracks_table.viewport().mapToGlobal(pos)
            )

    def _show_track_context_menu(self, track: dict, global_pos: QPoint, in_playlist_id: int | None = None):
        selected = self._selected_tracks()
        if len(selected) > 1 and track["path"] in {t["path"] for t in selected}:
            self._show_multi_track_menu(selected, global_pos, in_playlist_id)
            return
        menu = QMenu(self)

        act_play_next = QAction(make_icon("play", 14, T.TEXT), tr(self._lang, "ctx_play_next"), menu)
        act_add_queue = QAction(make_icon("queue", 14, T.TEXT), tr(self._lang, "ctx_add_queue"), menu)

        is_fav = track.get("is_favorite", False)
        act_fav = QAction(
            make_icon("heart_filled" if is_fav else "heart", 14, T.ACCENT_TEXT if is_fav else T.TEXT),
            tr(self._lang, "ctx_unlike" if is_fav else "ctx_like"),
            menu
        )

        pl_menu = QMenu(tr(self._lang, "ctx_add_playlist"), menu)
        pl_menu.setIcon(make_icon("playlist", 14, T.TEXT))
        playlists = self.db.get_playlists()
        for pl_id, pl_name in playlists:
            act_pl = QAction(pl_name, pl_menu)
            act_pl.triggered.connect(lambda _=False, pid=pl_id: self.db.add_tracks_to_playlist(pid, [track["path"]]))
            pl_menu.addAction(act_pl)
        if playlists:
            pl_menu.addSeparator()
        act_new_pl = QAction(tr(self._lang, "ctx_new_playlist"), pl_menu)

        def create_and_add():
            name, ok = QInputDialog.getText(
                self, tr(self._lang, "new_playlist_title"), tr(self._lang, "new_playlist_short_prompt")
            )
            if ok and name.strip():
                new_id = self.db.create_playlist(name.strip())
                if new_id is not None:
                    self.db.add_tracks_to_playlist(new_id, [track["path"]])
                    self._refresh_playlist_sidebar()
                else:
                    self._warn(APP_NAME, tr(self._lang, "msg_playlist_exists", name=name.strip()))

        act_new_pl.triggered.connect(create_and_add)
        pl_menu.addAction(act_new_pl)

        act_goto_artist = QAction(
            make_icon("artist", 14, T.TEXT), tr(self._lang, "ctx_view_artist", artist=track["artist"]), menu
        )
        act_edit = QAction(make_icon("edit", 14, T.TEXT), tr(self._lang, "ctx_edit_track"), menu)
        act_reveal = QAction(make_icon("folder", 14, T.TEXT), tr(self._lang, "ctx_reveal_explorer"), menu)
        act_del = QAction(make_icon("trash", 14, T.ACCENT_TEXT), tr(self._lang, "ctx_delete_track"), menu)

        act_play_next.triggered.connect(lambda: self._enqueue_play_next(track))
        act_add_queue.triggered.connect(lambda: self._enqueue_add_to_end(track))
        act_fav.triggered.connect(lambda: self._toggle_track_favorite(track))
        act_goto_artist.triggered.connect(lambda: self._navigate_to_artist(track["artist"]))
        act_edit.triggered.connect(lambda: self._edit_single_track(track))
        act_reveal.triggered.connect(lambda: self._reveal_in_explorer(track["path"]))
        act_del.triggered.connect(lambda: self._delete_single_track(track))

        menu.addAction(act_play_next)
        menu.addAction(act_add_queue)
        menu.addSeparator()
        menu.addAction(act_fav)
        menu.addMenu(pl_menu)
        if in_playlist_id is not None:
            act_rem_pl = QAction(make_icon("trash", 14, T.TEXT_2), tr(self._lang, "ctx_remove_playlist"), menu)

            def remove_from_pl():
                self.db.remove_track_from_playlist(in_playlist_id, track["path"])
                self.refresh_views(force_relayout=False)

            act_rem_pl.triggered.connect(remove_from_pl)
            menu.addAction(act_rem_pl)
        menu.addSeparator()
        menu.addAction(act_goto_artist)
        menu.addAction(act_edit)
        menu.addAction(act_reveal)
        menu.addSeparator()
        menu.addAction(act_del)
        menu.exec(global_pos)

    @staticmethod
    def _reveal_in_explorer(file_path: str):
        norm = os.path.normpath(file_path)
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", norm])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", norm])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(norm)])

    # --- Helper pesan & log ---
    def _warn(self, title: str, text: str):
        QMessageBox.warning(self, title, text)

    def _log_once(self, key: str, message: str, exc_info: bool = False):
        if key in self._warned_once:
            return
        self._warned_once.add(key)
        logger.warning(message, exc_info=exc_info)

    @staticmethod
    def _names_block(names: list[str], limit: int = 8) -> str:
        lines = [f"• {n}" for n in names[:limit]]
        if len(names) > limit:
            lines.append(f"… (+{len(names) - limit})")
        return "\n".join(lines)

    def _skipped_parts_text(self, skipped: list[str]) -> str:
        parts = ", ".join(tr(self._lang, f"part_{p}") for p in skipped)
        return tr(self._lang, "msg_meta_skipped", parts=parts)

    def _show_status_message(self, text: str, ms: int = 8000):
        self.lbl_scan_status.setText(text)
        self.lbl_scan_status.setVisible(True)
        QTimer.singleShot(ms, self._hide_status_message_if_idle)

    def _hide_status_message_if_idle(self):
        if not self._scanning:
            self.lbl_scan_status.setVisible(False)

    def _empty_hint_text(self) -> str:
        text = tr(self._lang, "empty_hint")
        count = getattr(self.db, "missing_count", 0)
        if count:
            text = tr(self._lang, "missing_hint") + "\n\n" + tr(self._lang, "lib_missing_notice", count=count)
        return text

    def _purge_missing_tracks(self):
        missing = self.db.find_missing_paths(set(self.track_by_path.keys()))
        if not missing:
            QMessageBox.information(self, APP_NAME, tr(self._lang, "purge_none"))
            return
        answer = QMessageBox.question(
            self, APP_NAME, tr(self._lang, "purge_confirm", count=len(missing)),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if answer != QMessageBox.Yes:
            return
        self.db.delete_tracks(set(missing))
        self.db.missing_count = 0
        self._update_empty_state()
        self.refresh_views(force_relayout=False)
        logger.info("Membersihkan %d entri lagu yang hilang atas permintaan pengguna.", len(missing))

    def _edit_single_track(self, track: dict):
        dlg = TrackMetadataDialog(track, parent=self, lang=self._lang)
        if dlg.exec() != QDialog.Accepted:
            return
        vals = dlg.get_values()

        # Tulis ke file DULU. Jika gagal, jangan ubah pustaka: tampilan harus selalu sama dengan isi file.
        ok, err, skipped = write_audio_metadata(
            track["path"], vals["title"], vals["artist"], vals["album"],
            vals["genre"], vals["year"], track_no=vals["track_no"], lyrics_text=vals["lyrics"],
            album_artist=vals["album_artist"], extra=vals["extra"]
        )
        if not ok:
            self._warn(
                tr(self._lang, "msg_meta_fail_title"),
                tr(self._lang, "msg_meta_fail_one", name=Path(track["path"]).name, err=err)
            )
            return
        if skipped:
            self._warn(APP_NAME, self._skipped_parts_text(skipped))

        track["title"] = vals["title"]
        track["artist"] = vals["artist"]
        track["album"] = vals["album"]
        track["album_artist"] = real_tag_value(vals["album_artist"])
        track["genre"] = vals["genre"]
        track["year"] = vals["year"]
        track["track_no"] = vals["track_no"]
        track["search_blob"] = f"{vals['title']} {vals['artist']} {track['album_artist']} {vals['album']} {vals['genre']}".lower()
        try:
            track["mtime"] = os.path.getmtime(track["path"])
        except OSError:
            pass
        self.db.upsert_tracks([track])
        self._rebuild_albums_index_and_cards()
        self.refresh_views(force_relayout=True)
        if self.stack.currentIndex() == 2:
            self._open_album_detail(get_track_album_key(track))
        if track["path"] == self.current_track_path:
            self._sync_now_playing_ui(track)
            self.side_drawer.update_lyrics(track)

    def _edit_album_metadata(self, album_key: tuple[str, str]):
        tracks = self.albums_index.get(album_key, [])
        if not tracks:
            return

        current_album_title = tracks[0]["album"]
        dialog = AlbumMetadataDialog(current_album_title, tracks, parent=self, lang=self._lang)
        if dialog.exec() != QDialog.Accepted:
            return

        edited = dialog.get_edited_data()
        new_album = edited["album"]
        new_album_artist = edited["album_artist"]
        new_genre = edited["genre"]
        new_year = edited["year"]
        cover_bytes = edited["cover_bytes"]
        cover_changed = edited["cover_changed"]

        new_dom_color = QColor("#241c24")
        new_cover_hash = ""
        if cover_changed and cover_bytes:
            new_cover_hash = save_cover_to_cache(cover_bytes)
            img = QImage()
            if img.loadFromData(cover_bytes):
                new_dom_color = extract_dominant_color_from_image(img)
                if new_cover_hash:
                    save_thumb_from_image(new_cover_hash, img)

        edits_by_path = {item["path"]: item for item in edited["tracks"]}
        album_artist_mem = real_tag_value(new_album_artist)
        updated_tracks = []
        failed: list[tuple[str, str]] = []
        skipped_parts: set[str] = set()
        new_album_key: tuple[str, str] | None = None

        for t in tracks:
            te = edits_by_path.get(t["path"], {})
            new_title = te["title"] if te else t["title"]
            new_artist = te["artist"] if te else t["artist"]
            new_track_no = te["track_no"] if te else t["track_no"]
            track_genre = t["genre"] if new_genre is None else new_genre
            track_year = t["year"] if new_year is None else new_year

            # Tulis ke file dulu; hanya lagu yang BERHASIL ditulis yang diubah di pustaka.
            ok, err, skipped = write_audio_metadata(
                file_path=t["path"],
                title=new_title,
                artist=new_artist,
                album=new_album,
                genre=track_genre,
                year=track_year,
                track_no=new_track_no,
                cover_bytes=cover_bytes,
                update_cover=cover_changed,
                album_artist=new_album_artist,
                extra=edited["extra"]
            )
            if not ok:
                failed.append((Path(t["path"]).name, err))
                continue
            skipped_parts.update(skipped)

            t["album"] = new_album
            t["album_artist"] = album_artist_mem
            t["genre"] = track_genre
            t["year"] = track_year
            t["title"] = new_title
            t["artist"] = new_artist
            t["track_no"] = new_track_no
            if cover_changed:
                t["cover"] = cover_bytes if (cover_bytes and not new_cover_hash) else None
                t["cover_hash"] = new_cover_hash
                t["thumb_image"] = None
                t["dominant_color"] = new_dom_color
            t["search_blob"] = f"{t['title']} {t['artist']} {album_artist_mem} {t['album']} {t['genre']}".lower()
            if new_album_key is None:
                new_album_key = get_track_album_key(t)
            try:
                t["mtime"] = os.path.getmtime(t["path"])
            except OSError:
                pass
            updated_tracks.append(t)

            if t["path"] == self.current_track_path:
                self._sync_now_playing_ui(t)

        if updated_tracks:
            self.db.upsert_tracks(updated_tracks)
            self._rebuild_albums_index_and_cards()
            self.refresh_views(force_relayout=True)
            if self.stack.currentIndex() == 2 and self._opened_album_key == album_key and new_album_key:
                self._open_album_detail(new_album_key)

        if failed:
            self._warn(
                tr(self._lang, "msg_meta_fail_title"),
                tr(self._lang, "msg_meta_fail_many", count=len(failed),
                   names=self._names_block([n for n, _ in failed]), err=failed[0][1])
            )
        if skipped_parts and updated_tracks:
            self._warn(APP_NAME, self._skipped_parts_text(sorted(skipped_parts)))

    # -----------------------------------------------------
    # Pilih banyak (Ctrl/Shift + klik, Ctrl+A, Delete, Esc)
    # -----------------------------------------------------
    def _selected_tracks(self) -> list[dict]:
        """Lagu yang sedang dipilih pada halaman aktif (tabel semua lagu, detail album, artis, genre)."""
        page = self.stack.currentIndex()
        if page == 1:
            rows = sorted({i.row() for i in self.table.selectedIndexes()})
            return [self._current_table_tracks[r] for r in rows if 0 <= r < len(self._current_table_tracks)]
        if page == 2:
            rows = sorted({i.row() for i in self.album_tracks_table.selectedIndexes()})
            return [self._opened_album_tracks[r] for r in rows if 0 <= r < len(self._opened_album_tracks)]
        if page == 3:
            return self.artist_view.selected_tracks()
        if page == 4:
            return self.genre_view.selected_tracks()
        return []

    def _typing_in_text_field(self) -> bool:
        return isinstance(self.focusWidget(), (QLineEdit, QTextEdit))

    def _announce_selection(self):
        if self.stack.currentIndex() == 0:
            count, key = len(self._selected_albums), "sel_albums_hint"
        else:
            count, key = len(self._selected_tracks()), "sel_tracks_hint"
        if count:
            self._show_status_message(tr(self._lang, key, count=count), 6000)

    def _select_all_in_view(self):
        """Ctrl+A: pilih semua lagu (atau semua album) pada halaman aktif; di kolom pencarian memilih teksnya."""
        if self._typing_in_text_field():
            self.focusWidget().selectAll()
            return
        page = self.stack.currentIndex()
        if page == 0:
            self._selected_albums = set(self.visible_album_keys)
            self._album_anchor = None
            self._refresh_album_selection()
        elif page == 1:
            self.table.selectAll()
        elif page == 2:
            self.album_tracks_table.selectAll()
        elif page == 3:
            self.artist_view.select_all()
        elif page == 4:
            self.genre_view.select_all()
        self._announce_selection()

    def _clear_all_selection(self):
        self._selected_albums.clear()
        self._album_anchor = None
        self._refresh_album_selection()
        self.table.clearSelection()
        self.album_tracks_table.clearSelection()
        self.artist_view.clear_selection()
        self.genre_view.clear_selection()

    def _on_escape(self):
        if self.isFullScreen():
            self._exit_fullscreen_if_active()
            return
        self._clear_all_selection()

    def _refresh_album_selection(self):
        for key, card in self._active_cards.items():
            card.set_selected(key in self._selected_albums)

    def _on_album_select_requested(self, key: tuple[str, str], extend: bool):
        keys = self.visible_album_keys
        if extend and self._album_anchor in keys and key in keys:
            a, b = sorted((keys.index(self._album_anchor), keys.index(key)))
            self._selected_albums |= set(keys[a:b + 1])
        else:
            self._selected_albums ^= {key}
            self._album_anchor = key
        self._refresh_album_selection()
        self._announce_selection()

    def _albums_in_rect(self, left: int, top: int, right: int, bottom: int) -> set:
        """Kunci album yang kartunya beririsan dengan persegi (koordinat isi grid); dihitung dari geometri grid
        sehingga juga mencakup kartu yang belum dibuat widgetnya oleh grid virtual."""
        keys = self.visible_album_keys
        cols = max(1, self._grid_cols)
        row_h = max(1, self._grid_row_h)
        card_w, card_h = self._grid_card_w, row_h - self.GRID_ROW_GAP
        first_row = max(0, (top - self.GRID_TOP_MARGIN) // row_h)
        last_row = max(first_row, (bottom - self.GRID_TOP_MARGIN) // row_h)
        hit: set = set()
        for row in range(first_row, last_row + 1):
            y = self.GRID_TOP_MARGIN + row * row_h
            if y > bottom or y + card_h < top:
                continue
            for col in range(cols):
                idx = row * cols + col
                if idx >= len(keys):
                    break
                x = self._grid_side_margin + col * (card_w + self.GRID_GAP)
                if x <= right and x + card_w >= left:
                    hit.add(keys[idx])
        return hit

    def _autoscroll_for(self, event):
        viewport = self.scroll_area.viewport()
        y = viewport.mapFromGlobal(event.globalPosition().toPoint()).y()
        bar = self.scroll_area.verticalScrollBar()
        if y < 0:
            bar.setValue(bar.value() + max(-60, y))
        elif y > viewport.height():
            bar.setValue(bar.value() + min(60, y - viewport.height()))

    def _handle_grid_mouse(self, event) -> bool:
        """Blok seleksi di area kosong grid album; klik area kosong tanpa menyeret membatalkan pilihan."""
        etype = event.type()
        if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            if self.grid_container.childAt(pos) is not None:
                return False                      # klik pada kartu: ditangani kartu itu sendiri
            self._band_origin = (pos.x(), pos.y())
            self._band_moved = False
            self._band_base = set(self._selected_albums) if multi_select_held() else set()
            return True
        if self._band_origin is None:
            return False
        if etype == QEvent.MouseMove:
            pos = event.position().toPoint()
            ox, oy = self._band_origin
            if not self._band_moved:
                if abs(pos.x() - ox) + abs(pos.y() - oy) < QApplication.startDragDistance():
                    return True
                self._band_moved = True
            self._autoscroll_for(event)
            left, right = sorted((ox, pos.x()))
            top, bottom = sorted((oy, pos.y()))
            left, right = max(0, left), min(self.grid_container.width(), right)
            top = max(0, top)
            self._band.setGeometry(left, top, max(1, right - left), max(1, bottom - top))
            self._band.show()
            self._band.raise_()
            self._selected_albums = self._band_base | self._albums_in_rect(left, top, right, bottom)
            self._refresh_album_selection()
            return True
        if etype == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            moved = self._band_moved
            self._band_origin, self._band_moved = None, False
            self._band.hide()
            if moved:
                self._album_anchor = None
                self._announce_selection()
            elif not multi_select_held():
                self._clear_all_selection()
            return True
        return False

    def _delete_selection(self):
        """Tombol Delete: hapus album/lagu terpilih (diabaikan saat mengetik di kolom teks)."""
        if self._typing_in_text_field():
            return
        if self.stack.currentIndex() == 0:
            if self._selected_albums:
                self._delete_albums(sorted(self._selected_albums))
            return
        tracks = self._selected_tracks()
        if tracks:
            self._delete_tracks(tracks)

    def _show_multi_track_menu(self, tracks: list[dict], global_pos: QPoint, in_playlist_id: int | None = None):
        count = len(tracks)
        paths = [t["path"] for t in tracks]
        menu = QMenu(self)

        act_queue = QAction(make_icon("queue", 14, T.TEXT), tr(self._lang, "ctx_multi_queue", count=count), menu)
        act_queue.triggered.connect(lambda: [self._enqueue_add_to_end(t) for t in tracks])
        menu.addAction(act_queue)

        pl_menu = QMenu(tr(self._lang, "ctx_add_playlist"), menu)
        pl_menu.setIcon(make_icon("playlist", 14, T.TEXT))
        for pl_id, pl_name in self.db.get_playlists():
            act_pl = QAction(pl_name, pl_menu)
            act_pl.triggered.connect(lambda _=False, pid=pl_id: self.db.add_tracks_to_playlist(pid, paths))
            pl_menu.addAction(act_pl)
        menu.addMenu(pl_menu)

        if in_playlist_id is not None:
            act_rem = QAction(make_icon("trash", 14, T.TEXT_2), tr(self._lang, "ctx_multi_remove_playlist", count=count), menu)

            def remove_from_playlist():
                for p in paths:
                    self.db.remove_track_from_playlist(in_playlist_id, p)
                self.refresh_views(force_relayout=False)

            act_rem.triggered.connect(remove_from_playlist)
            menu.addAction(act_rem)

        menu.addSeparator()
        act_del = QAction(make_icon("trash", 14, T.ACCENT_TEXT), tr(self._lang, "ctx_multi_delete", count=count), menu)
        act_del.triggered.connect(lambda: self._delete_tracks(tracks))
        menu.addAction(act_del)
        menu.exec(global_pos)

    def _remove_tracks(self, target_paths: set[str], delete_disk: bool) -> list[str]:
        """Inti penghapusan untuk lagu tunggal, album, maupun pilihan banyak. Mengembalikan nama file yang gagal dihapus."""
        if self.current_track_path in target_paths:
            self._reset_now_playing_dock()
            self.player.setSource(QUrl())   # lepaskan file agar bisa dihapus dari disk (Windows mengunci file yang dibuka)

        # "Makam sementara": pemindaian yang masih berjalan tidak boleh menghidupkan kembali lagu yang baru dihapus.
        self._deleted_paths |= target_paths

        self.library = [t for t in self.library if t["path"] not in target_paths]
        for p in target_paths:
            self.track_by_path.pop(p, None)
        self.existing_paths -= target_paths
        self.play_queue = [t for t in self.play_queue if t["path"] not in target_paths]
        self.current_index = next(
            (i for i, t in enumerate(self.play_queue) if t["path"] == self.current_track_path),
            -1
        )
        self.db.delete_tracks(target_paths)

        delete_failed: list[str] = []
        if delete_disk:
            for p in target_paths:
                try:
                    if os.path.exists(p):
                        # Ke Recycle Bin agar bisa dipulihkan; bila gagal, file dibiarkan utuh.
                        if not QFile(p).moveToTrash():
                            raise OSError("Gagal memindahkan ke Recycle Bin")
                except Exception:
                    logger.warning("Gagal menghapus file dari disk: %s", p, exc_info=True)
                    delete_failed.append(Path(p).name)

        self._rebuild_albums_index_and_cards()
        self.refresh_views(force_relayout=True)
        self._update_empty_state()
        self.side_drawer.update_queue(self.play_queue, self.current_index)
        return delete_failed

    def _report_delete_failures(self, delete_failed: list[str]):
        if delete_failed:
            self._warn(tr(self._lang, "msg_delete_fail_title"),
                       tr(self._lang, "msg_delete_fail", names=self._names_block(delete_failed)))

    def _delete_single_track(self, track: dict):
        dlg = DeleteConfirmDialog(
            tr(self._lang, "del_track_title", title=track["title"]),
            tr(self._lang, "del_track_desc", app=APP_NAME),
            parent=self,
            lang=self._lang
        )
        if dlg.exec() != QDialog.Accepted:
            return
        self._report_delete_failures(self._remove_tracks({track["path"]}, dlg.delete_from_disk()))

    def _delete_tracks(self, tracks: list[dict]):
        """Hapus beberapa lagu sekaligus (pilihan Ctrl/Shift/Ctrl+A) dengan satu konfirmasi."""
        if len(tracks) == 1:
            self._delete_single_track(tracks[0])
            return
        dlg = DeleteConfirmDialog(
            tr(self._lang, "del_tracks_title", count=len(tracks)),
            tr(self._lang, "del_tracks_desc", app=APP_NAME),
            parent=self,
            lang=self._lang
        )
        if dlg.exec() != QDialog.Accepted:
            return
        failed = self._remove_tracks({t["path"] for t in tracks}, dlg.delete_from_disk())
        self._clear_all_selection()
        self._report_delete_failures(failed)

    # -----------------------------------------------------
    # Pengelolaan state & navigasi
    # -----------------------------------------------------
    def _focus_search(self):
        self.search_input.setFocus()
        self.search_input.selectAll()

    def _set_page_title(self):
        if self._active_playlist_id is not None:
            self.lbl_page_title.setText(self._active_playlist_name)
        elif 0 <= self.nav.current() < len(NAV_ENTRIES):
            self.lbl_page_title.setText(tr(self._lang, f"nav_{self.nav.current()}"))

    def _update_empty_state(self):
        show_empty = (not self.library) and (not self._scanning)
        missing = bool(getattr(self.db, "missing_count", 0))
        self.lbl_empty_title.setText(tr(self._lang, "missing_title" if missing else "empty_title"))
        self.lbl_empty_hint.setText(self._empty_hint_text())
        self.root_stack.setCurrentIndex(0 if show_empty else 1)

    def _reset_now_playing_dock(self):
        self.player.stop()
        self.current_track_path = ""
        self.btn_play.set_icon_type("play")
        self.mini_eq.set_playing(False)
        self.hero_spectrum.set_playing(False)
        self.lbl_now_title.setText(tr(self._lang, "no_track_playing"))
        self.lbl_now_artist.setText(tr(self._lang, "select_folder_start"))
        self.lbl_now_artist.set_clickable(False)
        self.lbl_now_cover.setPixmap(create_placeholder_cover(56, radius=9))
        self.lbl_format_badge.setVisible(False)
        self.btn_now_fav.set_icon_type("heart")
        self.btn_now_fav.set_active(False)
        self.slider_seek.setRange(0, 0)
        self.lbl_elapsed.setText("0:00")
        self.lbl_total_time.setText("0:00")
        self.side_drawer.update_lyrics(None)

    # -----------------------------------------------------
    # Edit Metadata & Hapus Album (Berbasis Kunci Komposit album_key)
    # -----------------------------------------------------
    def _show_detail_cover_context_menu(self, pos):
        if not self._opened_album_key:
            return
        self._show_album_context_menu(self._opened_album_key, self.lbl_detail_cover.mapToGlobal(pos))

    # -----------------------------------------------------
    # Menu klik kanan album ala iTunes (kartu album, halaman Artis/Genre, sampul detail)
    # -----------------------------------------------------
    def _album_context_tracks(self, album_key: tuple[str, str]) -> tuple[list[tuple[str, str]], list[dict]]:
        """Album yang dikenai aksi: bila album yang diklik termasuk pilihan banyak, semua album terpilih."""
        selected = getattr(self, "_selected_albums", set())
        keys = sorted(selected) if (album_key in selected and len(selected) > 1) else [album_key]
        tracks: list[dict] = []
        for key in keys:
            tracks.extend(self.albums_index.get(key, []))
        return keys, tracks

    def _enqueue_many(self, tracks: list[dict], play_next: bool):
        if not tracks:
            return
        if not self.play_queue:
            self._start_playback_from_list(list(tracks), 0)
            return
        if self.current_index < 0:
            # Pemutaran sudah berhenti tetapi antrean masih berisi: jangan timpa sisanya.
            pos = 0 if play_next else len(self.play_queue)
            self.play_queue[pos:pos] = list(tracks)
            self.current_index = pos
            self._load_and_play(self.play_queue[pos])
            return
        if play_next:
            pos = min(len(self.play_queue), self.current_index + 1)
            self.play_queue[pos:pos] = list(tracks)
        else:
            self.play_queue.extend(tracks)
        self.side_drawer.update_queue(self.play_queue, self.current_index)

    def _shuffle_play_tracks(self, tracks: list[dict]):
        pool = [t for t in tracks if t["path"] not in self._disliked] or list(tracks)
        random.shuffle(pool)
        self.is_shuffle = True
        self.btn_shuffle.set_active(True)
        self._start_playback_from_list(pool, 0)

    def _start_station(self, tracks: list[dict]):
        """Stasiun: lagu album + lagu serupa (artis atau genre yang sama), diacak. Lagu 'Tidak Suka' dilewati."""
        seeds = [t for t in tracks if t["path"] not in self._disliked] or list(tracks)
        seed_paths = {t["path"] for t in tracks}
        artists = {t["artist"].lower() for t in tracks}
        genres = {t["genre"].lower() for t in tracks if t.get("genre") and t["genre"] != "Unknown Genre"}
        similar = [
            t for t in self.library
            if t["path"] not in seed_paths and t["path"] not in self._disliked
            and (t["artist"].lower() in artists or t["genre"].lower() in genres)
        ]
        random.shuffle(similar)
        mix = list(seeds) + similar[:max(0, 100 - len(seeds))]
        random.shuffle(mix)
        self._start_playback_from_list(mix, 0)

    def _set_tracks_loved(self, tracks: list[dict], loved: bool):
        paths = [t["path"] for t in tracks]
        for t in tracks:
            t["is_favorite"] = loved
        self.db.set_favorites(paths, loved)
        if loved:   # menyukai membatalkan "Tidak Suka"
            self._set_tracks_disliked(tracks, False, refresh=False)
        self._after_rating_change(paths)

    def _set_tracks_disliked(self, tracks: list[dict], disliked: bool, refresh: bool = True):
        paths = [t["path"] for t in tracks]
        if disliked:
            self._disliked.update(paths)
            for t in tracks:
                if t.get("is_favorite"):
                    t["is_favorite"] = False
            self.db.set_favorites(paths, False)
        else:
            self._disliked.difference_update(paths)
        for t in tracks:
            t["is_disliked"] = disliked
        self.db.set_disliked(paths, disliked)
        if refresh:
            self._after_rating_change(paths)

    def _after_rating_change(self, paths: list[str]):
        if self.current_track_path in paths:
            cur = self.track_by_path.get(self.current_track_path)
            fav = bool(cur and cur.get("is_favorite"))
            self.btn_now_fav.set_icon_type("heart_filled" if fav else "heart")
            self.btn_now_fav.set_active(fav)
        self.refresh_views(force_relayout=False)
        if self.stack.currentIndex() == 2 and self._opened_album_key:
            self._render_album_tracks_table()

    def _show_album_context_menu(self, album_key: tuple[str, str], global_pos: QPoint):
        keys, tracks = self._album_context_tracks(album_key)
        if not tracks:
            return
        lang = self._lang
        multi = len(keys) > 1
        name = tr(lang, "ctx_albums_count", count=len(keys)) if multi else tracks[0]["album"]
        short = name if len(name) <= 40 else name[:39] + "…"
        paths = [t["path"] for t in tracks]

        menu = QMenu(self)

        # Tambahkan ke Playlist >
        pl_menu = QMenu(tr(lang, "ctx_add_playlist"), menu)
        pl_menu.setIcon(make_icon("playlist", 14, T.TEXT))
        playlists = self.db.get_playlists()
        for pl_id, pl_name in playlists:
            act_pl = QAction(pl_name, pl_menu)
            act_pl.triggered.connect(lambda _=False, pid=pl_id: self.db.add_tracks_to_playlist(pid, paths))
            pl_menu.addAction(act_pl)
        if playlists:
            pl_menu.addSeparator()
        act_new_pl = QAction(tr(lang, "ctx_new_playlist"), pl_menu)

        def create_and_add():
            pl_name, ok = QInputDialog.getText(
                self, tr(lang, "new_playlist_title"), tr(lang, "new_playlist_short_prompt")
            )
            if ok and pl_name.strip():
                new_id = self.db.create_playlist(pl_name.strip())
                if new_id is not None:
                    self.db.add_tracks_to_playlist(new_id, paths)
                    self._refresh_playlist_sidebar()
                else:
                    self._warn(APP_NAME, tr(lang, "msg_playlist_exists", name=pl_name.strip()))

        act_new_pl.triggered.connect(create_and_add)
        pl_menu.addAction(act_new_pl)
        menu.addMenu(pl_menu)
        menu.addSeparator()

        act_play = QAction(make_icon("play", 14, T.TEXT), tr(lang, "ctx_album_play", name=short), menu)
        act_shuffle = QAction(make_icon("shuffle", 14, T.TEXT), tr(lang, "ctx_album_shuffle", name=short), menu)
        act_next = QAction(make_icon("play", 14, T.TEXT), tr(lang, "ctx_play_next").split(" (")[0], menu)
        act_later = QAction(make_icon("queue", 14, T.TEXT), tr(lang, "ctx_album_play_later"), menu)
        act_station = QAction(make_icon("playlist", 14, T.TEXT), tr(lang, "ctx_album_station"), menu)
        act_play.triggered.connect(lambda: self._start_playback_from_list(list(tracks), 0))
        act_shuffle.triggered.connect(lambda: self._shuffle_play_tracks(tracks))
        act_next.triggered.connect(lambda: self._enqueue_many(tracks, True))
        act_later.triggered.connect(lambda: self._enqueue_many(tracks, False))
        act_station.triggered.connect(lambda: self._start_station(tracks))
        for act in (act_play, act_shuffle, act_next, act_later, act_station):
            menu.addAction(act)
        menu.addSeparator()

        act_info = QAction(make_icon("edit", 14, T.TEXT), tr(lang, "ctx_album_info"), menu)
        act_info.setEnabled(not multi)
        act_info.triggered.connect(lambda: self._edit_album_metadata(album_key))
        menu.addAction(act_info)

        all_loved = all(t.get("is_favorite") for t in tracks)
        act_love = QAction(
            make_icon("heart_filled" if all_loved else "heart", 14, T.ACCENT_TEXT if all_loved else T.TEXT),
            tr(lang, "ctx_album_unlove" if all_loved else "ctx_album_love"), menu
        )
        act_love.triggered.connect(lambda: self._set_tracks_loved(tracks, not all_loved))
        menu.addAction(act_love)
        menu.addSeparator()

        act_delete = QAction(make_icon("trash", 14, T.ACCENT_TEXT), tr(lang, "ctx_album_delete_lib"), menu)
        act_delete.triggered.connect(lambda: self._delete_album(album_key))
        menu.addAction(act_delete)
        menu.exec(global_pos)

    # -----------------------------------------------------
    # Menu klik kanan daftar Artis/Genre + foto profil kustom (termasuk baris "Semua ...")
    # -----------------------------------------------------
    @staticmethod
    def _photo_key(kind: str, name: str) -> str:
        """Kunci penyimpanan foto. Artis memakai namanya apa adanya (kompatibel dengan versi sebelumnya)."""
        base = name or "__all__"
        return base if kind == "artist" else f"genre::{base}"

    def _list_group_tracks(self, kind: str, name: str) -> list[dict]:
        groups = self._artist_groups if kind == "artist" else self._genre_groups
        tracks = list(groups.get(name, []))
        tracks.sort(key=lambda t: ((t.get("album") or "").lower(), t.get("track_no", 999), t["title"].lower()))
        return tracks

    def _show_list_context_menu(self, kind: str, name: str, global_pos: QPoint):
        lang = self._lang
        menu = QMenu(self)
        tracks = self._list_group_tracks(kind, name) if name else []
        if tracks:
            short = name if len(name) <= 40 else name[:39] + "…"
            act_play = QAction(make_icon("play", 14, T.TEXT), tr(lang, "ctx_album_play", name=short), menu)
            act_shuffle = QAction(make_icon("shuffle", 14, T.TEXT), tr(lang, "ctx_album_shuffle", name=short), menu)
            act_next = QAction(make_icon("play", 14, T.TEXT), tr(lang, "ctx_play_next").split(" (")[0], menu)
            act_later = QAction(make_icon("queue", 14, T.TEXT), tr(lang, "ctx_album_play_later"), menu)
            act_play.triggered.connect(lambda: self._start_playback_from_list(list(tracks), 0))
            act_shuffle.triggered.connect(lambda: self._shuffle_play_tracks(tracks))
            act_next.triggered.connect(lambda: self._enqueue_many(tracks, True))
            act_later.triggered.connect(lambda: self._enqueue_many(tracks, False))
            for act in (act_play, act_shuffle, act_next, act_later):
                menu.addAction(act)
            menu.addSeparator()
        act_up = QAction(make_icon("image", 14, T.TEXT), tr(lang, "ctx_artist_upload_photo"), menu)
        act_up.triggered.connect(lambda: self._upload_list_photo(kind, name))
        menu.addAction(act_up)
        if self._photo_key(kind, name) in self._artist_photos:
            act_rm = QAction(make_icon("trash", 14, T.ACCENT_TEXT), tr(lang, "ctx_artist_remove_photo"), menu)
            act_rm.triggered.connect(lambda: self._remove_list_photo(kind, name))
            menu.addAction(act_rm)
        menu.exec(global_pos)

    def _rerender_list_page(self, kind: str, name: str):
        (self._artist_avatar_cache if kind == "artist" else self._genre_avatar_cache).pop(name or "__all__", None)
        if kind == "artist":
            self._render_artist_page()
        else:
            self._render_genre_page()

    def _upload_list_photo(self, kind: str, name: str):
        lang = self._lang
        label = name or tr(lang, "all_artists" if kind == "artist" else "all_genres")
        path, _ = QFileDialog.getOpenFileName(
            self, tr(lang, "dlg_artist_photo_title", artist=label), "", tr(lang, "dlg_artist_photo_filter")
        )
        if not path:
            return
        img = QImage(path)
        if img.isNull():
            self._warn(APP_NAME, tr(lang, "msg_artist_photo_failed"))
            return
        side = 256   # potong tengah jadi persegi, cukup tajam untuk avatar
        img = img.scaled(side, side, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        img = img.copy((img.width() - side) // 2, (img.height() - side) // 2, side, side)
        key = self._photo_key(kind, name)
        file_name = hashlib.sha1(key.lower().encode("utf-8")).hexdigest()[:16] + ".png"
        try:
            ARTIST_PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
            if not img.save(str(ARTIST_PHOTOS_DIR / file_name), "PNG"):
                raise OSError("save gagal")
        except OSError as e:
            logger.warning("Gagal menyimpan foto %s: %s", key, e)
            self._warn(APP_NAME, tr(lang, "msg_artist_photo_failed"))
            return
        self.db.set_artist_photo(key, file_name)
        self._artist_photos[key] = file_name
        self._rerender_list_page(kind, name)

    def _remove_list_photo(self, kind: str, name: str):
        key = self._photo_key(kind, name)
        file_name = self._artist_photos.pop(key, None)
        self.db.remove_artist_photo(key)
        if file_name:
            try:
                (ARTIST_PHOTOS_DIR / file_name).unlink()
            except OSError:
                pass
        self._rerender_list_page(kind, name)

    def _list_avatar(self, kind: str, name: str, groups: dict) -> QPixmap:
        """Avatar bulat: foto unggahan > sampul album pertama > ikon bawaan. name kosong = baris 'Semua ...'."""
        cache = self._artist_avatar_cache if kind == "artist" else self._genre_avatar_cache
        cached = cache.get(name or "__all__")
        if cached is not None:
            return cached
        src = QPixmap()
        photo = self._artist_photos.get(self._photo_key(kind, name))
        if photo:   # bila berkas hilang, kembali ke sampul album / ikon
            src.load(str(ARTIST_PHOTOS_DIR / photo))
        if src.isNull() and name:
            cover_track = next((t for t in groups.get(name, []) if track_has_cover(t)), None)
            if cover_track:
                src.loadFromData(get_track_thumb_bytes(cover_track))
        cached = make_circle_avatar(src if not src.isNull() else None, 44, fallback_icon=kind)
        cache[name or "__all__"] = cached
        return cached

    # -----------------------------------------------------
    # Ganti sampul album dengan seret-lepas gambar ke kartu album
    # -----------------------------------------------------
    def _on_album_cover_dropped(self, album_key: tuple[str, str], image_path: str):
        tracks = self.albums_index.get(album_key, [])
        if not tracks:
            return
        lang = self._lang
        try:
            cover_bytes = Path(image_path).read_bytes()
        except OSError:
            cover_bytes = b""
        img = QImage()
        if not cover_bytes or not img.loadFromData(cover_bytes):
            self._warn(APP_NAME, tr(lang, "msg_cover_drop_failed"))
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle(tr(lang, "dlg_cover_drop_title"))
        box.setText(tr(lang, "dlg_cover_drop_text", album=tracks[0]["album"], count=len(tracks)))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        if box.exec() != QMessageBox.Yes:
            return

        cover_hash = save_cover_to_cache(cover_bytes)
        dom_color = extract_dominant_color_from_image(img)
        if cover_hash:
            save_thumb_from_image(cover_hash, img)
        updated: list[dict] = []
        failed: list[tuple[str, str]] = []
        skipped_parts: set[str] = set()
        for t in tracks:
            ok, err, skipped = write_audio_metadata(
                file_path=t["path"], title=t["title"], artist=t["artist"], album=t["album"],
                genre=t["genre"], year=t["year"], track_no=t["track_no"],
                cover_bytes=cover_bytes, update_cover=True, album_artist=t.get("album_artist", "")
            )
            if not ok:
                failed.append((Path(t["path"]).name, err))
                continue
            skipped_parts.update(skipped)
            t["cover"] = cover_bytes if not cover_hash else None
            t["cover_hash"] = cover_hash
            t["thumb_image"] = None
            t["dominant_color"] = dom_color
            try:
                t["mtime"] = os.path.getmtime(t["path"])
            except OSError:
                pass
            updated.append(t)
            if t["path"] == self.current_track_path:
                self._sync_now_playing_ui(t)
        if updated:
            self.db.upsert_tracks(updated)
            self._rebuild_albums_index_and_cards(force_cover_key=album_key)
            self.refresh_views(force_relayout=True)
            if self.stack.currentIndex() == 2 and self._opened_album_key == album_key:
                self._open_album_detail(album_key)
        if failed:
            self._warn(
                tr(lang, "msg_meta_fail_title"),
                tr(lang, "msg_meta_fail_many", count=len(failed),
                   names=self._names_block([n for n, _ in failed]), err=failed[0][1])
            )
        if skipped_parts and updated:
            self._warn(APP_NAME, self._skipped_parts_text(sorted(skipped_parts)))

    def _delete_album(self, album_key: tuple[str, str]):
        # Klik kanan pada album yang termasuk pilihan banyak: hapus semua album terpilih.
        if album_key in self._selected_albums and len(self._selected_albums) > 1:
            self._delete_albums(sorted(self._selected_albums))
            return
        tracks = list(self.albums_index.get(album_key, []))
        if not tracks:
            return

        album_title = tracks[0]["album"]
        dialog = DeleteConfirmDialog(
            tr(self._lang, "del_album_title", album=album_title),
            tr(self._lang, "del_album_desc", count=len(tracks), app=APP_NAME),
            parent=self,
            lang=self._lang
        )
        if dialog.exec() != QDialog.Accepted:
            return

        failed = self._remove_tracks({t["path"] for t in tracks}, dialog.delete_from_disk())
        self._selected_albums.discard(album_key)
        if self.stack.currentIndex() == 2 and self._opened_album_key == album_key:
            self._back_to_albums_view()
        self._report_delete_failures(failed)

    def _delete_albums(self, album_keys: list[tuple[str, str]]):
        """Hapus beberapa album sekaligus dengan satu konfirmasi."""
        paths: set[str] = set()
        for key in album_keys:
            paths |= {t["path"] for t in self.albums_index.get(key, [])}
        if not paths:
            return
        dialog = DeleteConfirmDialog(
            tr(self._lang, "del_albums_title", count=len(album_keys)),
            tr(self._lang, "del_albums_desc", count=len(paths), app=APP_NAME),
            parent=self,
            lang=self._lang
        )
        if dialog.exec() != QDialog.Accepted:
            return
        failed = self._remove_tracks(paths, dialog.delete_from_disk())
        self._selected_albums.clear()
        self._album_anchor = None
        if self.stack.currentIndex() == 2 and self._opened_album_key in album_keys:
            self._back_to_albums_view()
        self._refresh_album_selection()
        self._report_delete_failures(failed)

    def _rebuild_albums_index_and_cards(self, force_cover_key: tuple[str, str] | None = None):
        """Membangun ulang indeks album + data ringan per album.
        Widget kartu TIDAK dibuat di sini: grid virtual membuatnya hanya untuk baris yang terlihat."""
        new_index: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for t in self.library:
            new_index[get_track_album_key(t)].append(t)

        infos: dict[tuple[str, str], dict] = {}
        new_paths = self.db.new_track_paths()
        for alb_key, alb_tracks in new_index.items():
            alb_tracks.sort(key=lambda x: (x["track_no"], x["title"].lower()))
            cover_track = next((t for t in alb_tracks if track_has_cover(t)), alb_tracks[0])
            artists_list = album_display_artists(alb_tracks)
            infos[alb_key] = {
                "title": alb_tracks[0]["album"],
                "artists_list": artists_list,
                "artist_display": artists_list[0] if len(artists_list) == 1 else ", ".join(artists_list),
                "cover_track": cover_track,
                "is_new": any(normalize_path(t["path"]) in new_paths for t in alb_tracks),
            }

        self.albums_index = new_index
        self.album_infos = infos
        selected = getattr(self, "_selected_albums", None)
        if selected:
            selected &= set(infos)

    # -----------------------------------------------------
    # Pemindaian latar belakang & Pengaturan Bahasa
    # -----------------------------------------------------
    def _set_language(self, lang: str):
        if lang not in ("id", "en") or lang == self._lang:
            return
        self._lang = lang
        self.db.set_setting("language", lang)
        self._apply_language()

    def _apply_language(self):
        """Memperbarui seluruh teks antarmuka sesuai bahasa yang dipilih ('id' atau 'en')."""
        lang = self._lang

        self.title_bar.set_language(lang)
        self.side_drawer.set_language(lang)
        self.mini_window.set_language(lang)
        self.tray_act_show.setText(tr(lang, "tray_open", app=APP_NAME))
        self.tray_act_play.setText(tr(lang, "tray_play"))
        self.tray_act_next.setText(tr(lang, "tray_next"))
        self.tray_act_quit.setText(tr(lang, "tray_quit"))

        self.lbl_lib_section.setText(tr(lang, "sec_library"))
        self.lbl_pl_section.setText(tr(lang, "sec_playlists"))
        self.btn_new_playlist.setToolTip(tr(lang, "new_playlist_tip"))
        self.nav.set_labels([tr(lang, f"nav_{i}") for i in range(len(NAV_ENTRIES))])

        self._update_empty_state()
        self.btn_empty_folder.text_label = tr(lang, "add_folder_btn")
        self.btn_empty_folder.update()
        self.btn_empty_files.text_label = tr(lang, "add_files_btn")
        self.btn_empty_files.update()

        self.search_input.setPlaceholderText(tr(lang, "search_placeholder"))
        self.search_input.setToolTip(tr(lang, "search_tip"))
        self.btn_mini_mode.setToolTip(tr(lang, "mini_mode_tip"))
        if self.stack.currentIndex() == 2 and self._opened_album_name:
            self.lbl_page_title.setText(self._opened_album_name)
        else:
            self._set_page_title()

        self.table.setHorizontalHeaderLabels([
            "#",
            tr(lang, "col_title"),
            tr(lang, "col_artist"),
            tr(lang, "col_album"),
            tr(lang, "col_genre"),
            tr(lang, "col_year"),
            tr(lang, "col_quality"),
            tr(lang, "col_duration"),
        ])
        self.album_tracks_table.setHorizontalHeaderLabels([
            "#",
            tr(lang, "col_track_title"),
            tr(lang, "col_artist"),
            tr(lang, "col_studio_quality"),
            tr(lang, "col_duration"),
        ])

        self.btn_back_albums.text_label = tr(
            lang, "nav_0" if self.nav.current() == 0 else "all_albums"
        )
        self.btn_back_albums.update()
        self.btn_play_album.text_label = tr(lang, "play_all")
        self.btn_play_album.update()
        self.btn_shuffle_album.text_label = tr(lang, "shuffle_album")
        self.btn_shuffle_album.update()

        for card in (*self._active_cards.values(), *self._card_pool):
            card.set_language(lang)

        self.artist_view.set_language(lang, tr(lang, "all_artists"), tr(lang, "empty_artists"))
        self.genre_view.set_language(lang, tr(lang, "all_genres"), tr(lang, "empty_genres"))

        self.btn_now_fav.setToolTip(tr(lang, "tip_like"))
        self.btn_shuffle.setToolTip(tr(lang, "tip_shuffle"))
        self.btn_prev.setToolTip(tr(lang, "tip_prev"))
        self.btn_play.setToolTip(tr(lang, "tip_play_pause"))
        self.btn_next.setToolTip(tr(lang, "tip_next"))
        repeat_keys = ["repeat_off", "repeat_all", "repeat_one"]
        self.btn_repeat.setToolTip(tr(lang, repeat_keys[self.repeat_mode]))
        self.btn_eq.setToolTip(tr(lang, "tip_eq"))
        self.btn_lyrics.setToolTip(tr(lang, "tip_lyrics"))
        self.btn_queue.setToolTip(tr(lang, "tip_queue"))
        self.btn_mute.setToolTip(tr(lang, "tip_mute"))
        if not self.current_track_path:
            self.lbl_now_title.setText(tr(lang, "no_track_playing"))
            self.lbl_now_artist.setText(tr(lang, "select_folder_start"))
        else:
            cur_track = self.track_by_path.get(self.current_track_path)
            if cur_track:
                self.lbl_now_artist.set_artists(
                    cur_track["artist"],
                    clickable=True,
                    tooltip_text=tr(lang, "view_artist_tip", artist=cur_track["artist"])
                )

        self.refresh_views(force_relayout=False)
        if self.stack.currentIndex() == 2 and self._opened_album_key:
            self._open_album_detail(self._opened_album_key)
        elif self.stack.currentIndex() == 3:
            self._render_artist_page(reset_scroll=False)
        elif self.stack.currentIndex() == 4:
            self._render_genre_page(reset_scroll=False)

    def _on_brand_context_menu(self, pos):
        """Menu klik kanan pada logo/nama theSAVE. di pojok kiri atas."""
        sender = self.sender()
        menu = QMenu(self)
        act_folder = QAction(make_icon("folder", 14, T.TEXT), tr(self._lang, "menu_add_folder"), menu)
        act_files = QAction(make_icon("plus", 14, T.TEXT), tr(self._lang, "menu_add_files"), menu)
        act_folder.triggered.connect(self.add_folder)
        act_files.triggered.connect(self.add_files)
        if self._scanning:
            act_folder.setEnabled(False)
            act_files.setEnabled(False)
        menu.addAction(act_folder)
        menu.addAction(act_files)

        # Submenu Pengaturan (di bawah Tambah File Audio...)
        menu.addSeparator()
        settings_menu = QMenu(tr(self._lang, "menu_settings"), menu)
        settings_menu.setIcon(make_icon("settings", 14, T.TEXT))

        act_studio_cfg = QAction(
            make_icon("eq", 14, T.ACCENT_TEXT),
            tr(self._lang, "menu_studio_settings").replace("&", "&&"),
            settings_menu
        )
        act_studio_cfg.triggered.connect(lambda: self._open_studio_settings(0))
        settings_menu.addAction(act_studio_cfg)
        act_purge = QAction(make_icon("trash", 14, T.TEXT), tr(self._lang, "menu_purge_missing"), settings_menu)
        act_purge.triggered.connect(self._purge_missing_tracks)
        settings_menu.addAction(act_purge)
        settings_menu.addSeparator()

        def mark(selected: bool, label: str) -> str:
            return f"{'✓  ' if selected else '     '}{label}"

        # Pengaturan > Bahasa > Bahasa Indonesia / English
        lang_menu = settings_menu.addMenu(tr(self._lang, "menu_language"))
        act_id = QAction(mark(self._lang == "id", "Bahasa Indonesia"), lang_menu)
        act_en = QAction(mark(self._lang == "en", "English"), lang_menu)
        act_id.triggered.connect(lambda: self._set_language("id"))
        act_en.triggered.connect(lambda: self._set_language("en"))
        lang_menu.addAction(act_id)
        lang_menu.addAction(act_en)

        # Pengaturan > Spektrum Audio > Aktifkan / Nonaktifkan
        spec_menu = settings_menu.addMenu(tr(self._lang, "menu_spectrum"))
        act_spec_on = QAction(mark(self._spectrum_enabled, tr(self._lang, "menu_spectrum_on")), spec_menu)
        act_spec_off = QAction(mark(not self._spectrum_enabled, tr(self._lang, "menu_spectrum_off")), spec_menu)
        act_spec_on.triggered.connect(lambda: self._set_spectrum_enabled(True))
        act_spec_off.triggered.connect(lambda: self._set_spectrum_enabled(False))
        spec_menu.addAction(act_spec_on)
        spec_menu.addAction(act_spec_off)

        # Pengaturan > Efek Animasi > Aktifkan / Nonaktifkan
        anim_menu = settings_menu.addMenu(tr(self._lang, "menu_animations"))
        act_anim_on = QAction(mark(self._animations_enabled, tr(self._lang, "menu_animations_on")), anim_menu)
        act_anim_off = QAction(mark(not self._animations_enabled, tr(self._lang, "menu_animations_off")), anim_menu)
        act_anim_on.triggered.connect(lambda: self._set_animations_enabled(True))
        act_anim_off.triggered.connect(lambda: self._set_animations_enabled(False))
        anim_menu.addAction(act_anim_on)
        anim_menu.addAction(act_anim_off)

        menu.addMenu(settings_menu)

        # Tentang berada di menu utama, di bawah Pengaturan (bukan bagian dari pengaturan).
        menu.addSeparator()
        act_about = QAction(tr(self._lang, "menu_about", app=APP_TITLE).replace("&", "&&"), menu)
        act_about.triggered.connect(self._show_release_notes)
        menu.addAction(act_about)

        anchor = sender if isinstance(sender, QWidget) else self.brand_widget
        menu.exec(anchor.mapToGlobal(pos))

    def _set_spectrum_enabled(self, enabled: bool):
        """Menyalakan/mematikan spektrum besar di banner album dan menyimpan pilihannya."""
        self._spectrum_enabled = bool(enabled)
        self.db.set_setting("spectrum_enabled", "1" if enabled else "0")
        self.hero_spectrum.set_enabled(self._spectrum_enabled)

    def _on_viz_style_changed(self, style: str):
        """Gaya visualizer banner dipilih di Pengaturan Studio > Visualisasi (tersimpan)."""
        self._viz_style = normalize_style(style)
        self.db.set_setting("viz_style", self._viz_style)
        self.hero_spectrum.set_style(self._viz_style)

    def _set_animations_enabled(self, enabled: bool):
        """Menyalakan/mematikan seluruh efek animasi UI dan menyimpan pilihannya."""
        self._animations_enabled = bool(enabled)
        self.db.set_setting("animations_enabled", "1" if enabled else "0")
        Motion.set_enabled(self._animations_enabled)

    def _show_release_notes(self):
        dlg = ReleaseNotesDialog(load_release_notes(), APP_VERSION, parent=self, lang=self._lang, icon=self.app_icon)
        dlg.exec()

    def add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, tr(self._lang, "dlg_select_folder"))
        if not folder:
            return
        self.db.add_watched_folder(folder)
        self._start_background_scan([folder], is_folder=True)

    def add_files(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, tr(self._lang, "dlg_select_files"), "",
            "Audio Files (*.mp3 *.flac *.wav *.m4a *.aac *.ogg *.opus *.wma *.aiff *.alac *.ape *.wv);;All Files (*)"
        )
        if not files:
            return
        self._start_background_scan(files, is_folder=False)

    def _start_background_scan(self, paths: list[str], is_folder: bool, silent: bool = False):
        if self.scanner_worker and self.scanner_worker.isRunning():
            return
        if not silent:
            self._deleted_paths.clear()   # pengguna sengaja menambah/memindai ulang: boleh muncul lagi

        self._scanning = True
        self._scan_error_count = 0
        if not silent:
            self.lbl_scan_status.setText(tr(self._lang, "scan_collecting"))
            self.lbl_scan_status.setVisible(True)
            self._update_empty_state()

        known_mtimes = {normalize_path(t["path"]): t.get("mtime", 0.0) for t in self.library}
        self.scanner_worker = LibraryScannerWorker(paths, known_mtimes, is_folder=is_folder, silent=silent)
        self.scanner_worker.batch_ready.connect(self._on_scan_batch_ready)
        self.scanner_worker.progress.connect(self._on_scan_progress)
        self.scanner_worker.temp_cleanup.connect(self._on_temp_cleanup)
        self.scanner_worker.finished_scan.connect(self._on_scan_finished)
        self.scanner_worker.start()

    def _on_temp_cleanup(self, removed: int, bak_paths: list):
        if removed:
            logger.info("Membersihkan %d file sementara sisa penulisan tag", removed)
        if bak_paths:
            logger.warning("Salinan cadangan sisa penulisan tag yang gagal dipulihkan: %s", bak_paths)
            self._show_status_message(
                tr(self._lang, "temp_bak_notice", count=len(bak_paths), name=Path(bak_paths[0]).name), 12000)

    def _on_scan_progress(self, idx: int, total: int):
        self.lbl_scan_status.setText(tr(self._lang, "scan_progress", idx=idx, total=total))

    def _on_scan_batch_ready(self, batch: list[dict]):
        for t in batch:
            t["path"] = normalize_path(t["path"])
        if self._deleted_paths:
            batch = [t for t in batch if t["path"] not in self._deleted_paths]
            if not batch:
                return
        new_paths = [t["path"] for t in batch if t["path"] not in self.track_by_path]
        fav_paths = self.db.get_favorite_paths(new_paths) if new_paths else set()
        for track in batch:
            if track.get("read_error"):
                self._scan_error_count += 1
            p = track["path"]
            track["is_disliked"] = p in self._disliked
            if p in self.track_by_path:
                # Pertahankan status favorit untuk lagu yang tag eksternalnya diperbarui
                existing = self.track_by_path[p]
                track["is_favorite"] = existing.get("is_favorite", False)
                existing.update(track)
            else:
                # Lagu yang sempat hilang lalu kembali: pulihkan favoritnya dari database.
                track["is_favorite"] = p in fav_paths
                self.existing_paths.add(p)
                self.library.append(track)
                self.track_by_path[p] = track

        self.db.upsert_tracks(batch)
        # Penyegaran UI digabung: sebelumnya indeks album dibangun ulang untuk SETIAP batch (kuadratik).
        self._scan_dirty = True
        if not self.scan_refresh_timer.isActive():
            self.scan_refresh_timer.start()

    def _flush_scan_refresh(self):
        if not self._scan_dirty:
            return
        self._scan_dirty = False
        self._artist_avatar_cache.clear()
        self._genre_avatar_cache.clear()
        self._rebuild_albums_index_and_cards()
        self.refresh_views(force_relayout=True)
        self._update_empty_state()

    def _on_scan_finished(self, _total_added: int):
        self._scanning = False
        self.scan_refresh_timer.stop()
        self.lbl_scan_status.setVisible(False)
        self._flush_scan_refresh()
        self._update_empty_state()
        if self._scan_error_count:
            self._show_status_message(tr(self._lang, "scan_errors", count=self._scan_error_count))
            logger.warning("Pemindaian selesai dengan %d file gagal dibaca.", self._scan_error_count)
            self._scan_error_count = 0

    # -----------------------------------------------------
    # Penyegaran tampilan, sortir tabel & grid responsif
    # -----------------------------------------------------
    def _pager_wanted(self) -> bool:
        return self.stack.currentIndex() == 0 and self.nav.current() == 0 and self._recent_pages > 1

    def _update_pager(self):
        if not self._pager_wanted():
            self.pager.hide()
            return
        while self._pager_layout.count():
            widget = self._pager_layout.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.deleteLater()
        page, last = self._recent_page, self._recent_pages - 1
        items = [("‹", max(0, page - 1))]
        # Halaman pertama, terakhir, dan sekitar halaman aktif saja agar muat di layar.
        near = {0, last, *range(max(0, page - 4), min(last, page + 4) + 1)}
        items += [(str(i + 1), i) for i in sorted(near)]
        items.append(("›", min(last, page + 1)))
        for text, target in items:
            btn = QPushButton(text)
            btn.setFixedSize(34, 30)
            btn.setCursor(Qt.PointingHandCursor)
            current = text.isdigit() and target == page
            btn.setStyleSheet(
                f"QPushButton {{ background: {T.ACCENT if current else T.SURFACE_2};"
                f" color: {'#ffffff' if current else T.TEXT_2}; border: 1px solid {T.BORDER};"
                " border-radius: 8px; font-weight: 700; }"
                f"QPushButton:disabled {{ color: {T.BORDER}; }}")
            btn.setEnabled(text.isdigit() or target != page)
            btn.clicked.connect(lambda _=False, p=target: self._go_recent_page(p))
            self._pager_layout.addWidget(btn)
        self.pager.adjustSize()
        self._sync_pager_visibility()

    def _sync_pager_visibility(self):
        """Tombol halaman hanya muncul saat scroll mentok ke bawah (atau konten tidak perlu di-scroll)."""
        if not hasattr(self, "pager"):
            return
        if not self._pager_wanted():
            self.pager.hide()
            return
        bar = self.scroll_area.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        if at_bottom:
            self._position_pager()
            self.pager.show()
            self.pager.raise_()
        else:
            self.pager.hide()

    def _position_pager(self):
        vp = self.scroll_area.viewport()
        self.pager.adjustSize()
        margin = 16
        x = max(0, vp.width() - self.pager.width() - margin)
        y = max(0, vp.height() - self.pager.height() - margin)
        self.pager.move(x, y)

    def _go_recent_page(self, page: int):
        if page == self._recent_page:
            return
        self._recent_page = page
        self._clear_all_selection()
        self.scroll_area.verticalScrollBar().setValue(0)
        self.refresh_views(force_relayout=True)
        self.stack.fade_current()

    def _execute_search_filter(self):
        self._recent_page = 0
        self.refresh_views(force_relayout=True)

    def _on_nav_changed(self, row: int):
        self._active_playlist_id = None
        self._recent_page = 0
        if not self._is_startup_loading:
            self._clear_all_selection()
        self.playlist_list.clearSelection()
        self._set_page_title()

        target = {0: 0, 1: 0, 2: 1, 5: 1, 3: 3, 4: 4}.get(row, self.stack.currentIndex())
        same_page = target == self.stack.currentIndex()     # mis. Baru Ditambahkan <-> Album memakai halaman yang sama
        self.stack.setCurrentIndex(target)

        self.refresh_views(force_relayout=True)
        if same_page and not self._is_startup_loading:
            self.stack.fade_current()
        if not self._is_startup_loading and target in (3, 4):
            # Isi halaman Artis/Genre langsung dibuat (bukan menunggu timer 250 ms) agar tidak kosong lalu muncul tiba-tiba.
            if target == 3:
                self._artist_timer.stop()
                self._render_artist_page(reset_scroll=False)
            else:
                self._genre_timer.stop()
                self._render_genre_page(reset_scroll=False)

    def _on_main_table_header_clicked(self, logical_index: int):
        if logical_index == 0:
            # Klik kolom '#' mengembalikan ke urutan default
            self._table_sort_col = -1
            self._table_sort_order = Qt.AscendingOrder
            self.table.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
        else:
            if self._table_sort_col == logical_index:
                self._table_sort_order = (
                    Qt.DescendingOrder if self._table_sort_order == Qt.AscendingOrder else Qt.AscendingOrder
                )
            else:
                self._table_sort_col = logical_index
                self._table_sort_order = Qt.AscendingOrder
            self.table.horizontalHeader().setSortIndicator(self._table_sort_col, self._table_sort_order)

        self.refresh_views(force_relayout=False)

    def _apply_table_sorting(self, tracks: list[dict]) -> list[dict]:
        col = self._table_sort_col
        if col <= 0:
            return tracks
        reverse = (self._table_sort_order == Qt.DescendingOrder)

        def sort_key(t: dict):
            if col == 1:
                return (t["title"] or "").lower()
            if col == 2:
                return (t["artist"] or "").lower()
            if col == 3:
                return (t["album"] or "").lower()
            if col == 4:
                return (t["genre"] or "").lower()
            if col == 5:
                return t.get("year") or "0000"
            if col == 6:
                # Urutkan kualitas studio berdasarkan bit_depth -> sample_rate -> bitrate
                return (
                    1 if t["format"] in LOSSLESS_FORMATS else 0,
                    t.get("bit_depth", 0),
                    t.get("sample_rate", 0),
                    t.get("bitrate", 0),
                )
            if col == 7:
                return t.get("duration", 0)
            return 0

        return sorted(tracks, key=sort_key, reverse=reverse)

    def refresh_views(self, force_relayout: bool = False):
        query = self.search_input.text().strip().lower()
        nav_row = self.nav.current()

        if self._active_playlist_id is not None:
            pl_paths = self.db.get_playlist_track_paths(self._active_playlist_id)
            base_tracks = [self.track_by_path[p] for p in pl_paths if p in self.track_by_path]
        elif nav_row == 5:
            base_tracks = [t for t in self.library if t.get("is_favorite")]
        else:
            base_tracks = self.library

        if query:
            self.filtered_tracks = [t for t in base_tracks if query in t["search_blob"]]
        else:
            self.filtered_tracks = list(base_tracks)

        seen_keys: list[tuple[str, str]] = []
        seen_set = set()
        if nav_row == 0:
            for t in reversed(self.filtered_tracks):
                k = get_track_album_key(t)
                if k not in seen_set:
                    seen_set.add(k)
                    seen_keys.append(k)
        else:
            for t in self.filtered_tracks:
                k = get_track_album_key(t)
                if k not in seen_set:
                    seen_set.add(k)
                    seen_keys.append(k)
            seen_keys.sort(key=lambda k: k[0])

        if self._active_playlist_id is not None:
            self.lbl_count_info.setText(tr(self._lang, "count_playlist", tracks=len(self.filtered_tracks)))
        elif nav_row == 5:
            self.lbl_count_info.setText(tr(self._lang, "count_liked", tracks=len(self.filtered_tracks)))
        else:
            self.lbl_count_info.setText(
                tr(self._lang, "count_lib", albums=len(seen_keys), tracks=len(self.filtered_tracks))
            )

        if nav_row == 0 and self._active_playlist_id is None:
            size = self.RECENT_PAGE_SIZE
            self._recent_pages = max(1, (len(seen_keys) + size - 1) // size)
            self._recent_page = min(self._recent_page, self._recent_pages - 1)
            seen_keys = seen_keys[self._recent_page * size:(self._recent_page + 1) * size]
        else:
            self._recent_pages = 1
        self.visible_album_keys = seen_keys
        self._update_pager()

        if self.stack.currentIndex() == 0:
            if force_relayout:
                self._relayout_grid()
        elif self.stack.currentIndex() == 1:
            sorted_tracks = self._apply_table_sorting(self.filtered_tracks)
            self._populate_main_table(sorted_tracks)
        elif self.stack.currentIndex() == 3:
            self._artist_timer.start()
        elif self.stack.currentIndex() == 4:
            self._genre_timer.start()

    def eventFilter(self, obj, event):
        grid = getattr(self, "grid_container", None)
        if (
            obj is grid and grid is not None
            and event.type() in (QEvent.MouseButtonPress, QEvent.MouseMove, QEvent.MouseButtonRelease)
            and self.stack.currentIndex() == 0
            and self._handle_grid_mouse(event)
        ):
            return True
        if (
            event.type() == QEvent.Resize
            and hasattr(self, "scroll_area") and hasattr(self, "pager")
            and obj is self.scroll_area.viewport()
        ):
            if self.pager.isVisible():
                self._position_pager()
            self._sync_pager_visibility()
        # Viewport berubah ukuran (termasuk karena scrollbar muncul/hilang) -> hitung ulang grid.
        if (
            event.type() == QEvent.Resize
            and hasattr(self, "scroll_area")
            and obj is self.scroll_area.viewport()
            and not self._is_startup_loading
            and not self._startup_pending
            and self.stack.currentIndex() == 0
        ):
            self.resize_timer.start()
        return super().eventFilter(obj, event)

    def _compute_responsive_grid_metrics(self) -> tuple[int, int, int]:
        """Menghitung jumlah kolom, lebar kartu, dan margin kiri/kanan agar grid memenuhi layar secara proporsional."""
        vp_width = self.scroll_area.viewport().width()
        if vp_width <= 60:
            vp_width = max(720, self.width() - 250)

        avail_w = max(280, vp_width - 2 * self.GRID_MIN_MARGIN)
        min_card_w = 152
        cols = max(2, (avail_w + self.GRID_GAP) // (min_card_w + self.GRID_GAP))

        card_w = (avail_w - (cols - 1) * self.GRID_GAP) // cols
        if card_w > 224:
            cols = max(cols + 1, (avail_w + self.GRID_GAP) // (196 + self.GRID_GAP))
            card_w = (avail_w - (cols - 1) * self.GRID_GAP) // cols

        total_row_w = cols * card_w + (cols - 1) * self.GRID_GAP
        side_margin = max(self.GRID_MIN_MARGIN, (vp_width - total_row_w) // 2)
        return cols, card_w, side_margin

    def _relayout_grid(self):
        if self._is_startup_loading:
            return
        cols, card_w, side_margin = self._compute_responsive_grid_metrics()
        self._last_grid_cols = cols
        self._last_card_width = card_w
        self._grid_cols = cols
        self._grid_card_w = card_w
        self._grid_side_margin = side_margin
        self._grid_row_h = AlbumCard.card_height_for(card_w) + self.GRID_ROW_GAP

        rows = (len(self.visible_album_keys) + cols - 1) // cols
        content_h = rows * self._grid_row_h - self.GRID_ROW_GAP if rows else 0
        bottom = self.GRID_BOTTOM_MARGIN + (self.GRID_PAGER_SPACE if self._recent_pages > 1 and self.nav.current() == 0 else 0)
        self.grid_container.setMinimumHeight(self.GRID_TOP_MARGIN + content_h + bottom)
        self._update_visible_cards(force_rebind=True)

    def _acquire_card(self) -> "AlbumCard":
        if self._card_pool:
            return self._card_pool.pop()
        card = AlbumCard(("", ""), "", "", None, None, artists_list=[], lang=self._lang)
        card.setParent(self.grid_container)
        card.album_selected.connect(self._open_album_detail)
        card.select_requested.connect(self._on_album_select_requested)
        card.album_quick_play.connect(self._quick_play_album)
        card.album_edit_requested.connect(self._edit_album_metadata)
        card.album_delete_requested.connect(self._delete_album)
        card.album_menu_requested.connect(self._show_album_context_menu)
        card.cover_dropped.connect(self._on_album_cover_dropped)
        card.artist_selected.connect(self._navigate_to_artist)
        return card

    def _release_card(self, card: "AlbumCard"):
        card.hide()
        card.reset_hover()
        self._card_pool.append(card)

    def _bind_card(self, card: "AlbumCard", key: tuple[str, str], info: dict):
        card.set_card_dimensions(self._grid_card_w)
        card.update_metadata_display(
            key, info["title"], info["artist_display"],
            get_track_thumb_bytes(info["cover_track"]), None,
            force_cover=True, artists_list=info["artists_list"]
        )
        card.set_selected(key in self._selected_albums)
        card.set_new(info.get("is_new", False))
        card.reset_hover()

    def _update_visible_cards(self, _value=None, force_rebind: bool = False):
        """Grid virtual: hanya baris yang terlihat (+ buffer) yang punya widget; sisanya didaur ulang."""
        if self._is_startup_loading or self.stack.currentIndex() != 0:
            return
        keys = self.visible_album_keys
        cols = max(1, self._grid_cols)
        row_h = max(1, self._grid_row_h)
        top = self.scroll_area.verticalScrollBar().value()
        view_h = self.scroll_area.viewport().height()
        first_row = max(0, (top - self.GRID_TOP_MARGIN) // row_h - self.GRID_BUFFER_ROWS)
        last_row = max(first_row, (top + view_h - self.GRID_TOP_MARGIN) // row_h + self.GRID_BUFFER_ROWS)
        start = first_row * cols
        end = min(len(keys), (last_row + 1) * cols)
        wanted = keys[start:end]
        wanted_set = set(wanted)

        for key in [k for k in self._active_cards if k not in wanted_set]:
            self._release_card(self._active_cards.pop(key))

        for pos, key in enumerate(wanted, start=start):
            info = self.album_infos.get(key)
            if info is None:
                continue
            card = self._active_cards.get(key)
            fresh = card is None
            if fresh:
                card = self._acquire_card()
                self._active_cards[key] = card
            if fresh or force_rebind:
                self._bind_card(card, key, info)
            row, col = divmod(pos, cols)
            card.move(
                self._grid_side_margin + col * (self._grid_card_w + self.GRID_GAP),
                self.GRID_TOP_MARGIN + row * row_h
            )
            if not card.isVisible():
                card.show()

    def _settle_grid_layout(self, max_passes: int = 4):
        """Menghitung tata letak grid sampai stabil dalam SATU putaran, sebelum frame pertama digambar.

        Menata grid mengubah tinggi isi, sehingga scrollbar bisa muncul dan lebar viewport menyusut; hasilnya jumlah
        kolom/lebar kartu berubah dan grid harus ditata ulang. Bila itu dibiarkan lewat timer resize, pengguna melihat
        kartu 'mencari posisi' sesaat setelah jendela tampil. Di sini perulangan dijalankan sampai ukurannya konvergen."""
        previous = None
        for _ in range(max_passes):
            self._relayout_grid()
            QApplication.sendPostedEvents(None, QEvent.LayoutRequest)   # biarkan scrollbar muncul & viewport menyesuaikan sekarang juga
            signature = (self._grid_cols, self._grid_card_w, self._grid_side_margin, self.scroll_area.viewport().width())
            if signature == previous:
                break
            previous = signature
        self.resize_timer.stop()    # event Resize viewport selama penataan tadi tidak perlu memicu penataan ulang lagi

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self, "_first_show_done", True):
            return
        self._first_show_done = True
        self._startup_pending = True
        self._startup_deadline = time.monotonic() + 1.2     # batas aman: penutup tidak boleh bertahan lebih lama
        self._startup_probe.start()
        lay = self.layout()
        if lay is not None:
            lay.activate()
        central = self.centralWidget() if hasattr(self, "centralWidget") else None
        if central is not None and central.layout() is not None:
            central.layout().activate()
        self._settle_grid_layout()

    def _finish_startup(self):
        """Ukuran jendela sudah final (mis. setelah dimaksimalkan Windows): tata grid sekali lagi, lalu buka penutup."""
        if not self._startup_pending:
            return
        self._startup_pending = False
        self._startup_probe.stop()
        self.resize_timer.stop()
        if self.stack.currentIndex() == 0:
            self._settle_grid_layout()
        fade = getattr(self, "_startup_fade", None)
        if fade is not None:
            fade.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "title_bar"):
            self.title_bar.sync_maximize_icon()
        if self._is_startup_loading:
            return
        if getattr(self, "_startup_pending", False):
            # Masih fase tampil pertama: tunda penataan sampai ukuran berhenti berubah (jendela tertutup penutup).
            if time.monotonic() >= self._startup_deadline:
                self._finish_startup()
            else:
                self._startup_probe.start()
            return
        if self.stack.currentIndex() == 0 and self.visible_album_keys:
            self.resize_timer.start()

    # -----------------------------------------------------
    # Tabel lagu
    # -----------------------------------------------------
    def _populate_main_table(self, tracks: list[dict]):
        self._current_table_tracks = tracks
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(tracks))
            for row, track in enumerate(tracks):
                active = track["path"] == self.current_track_path
                c_main = T.ACCENT if active else (T.TEXT_3 if track.get("is_disliked") else T.TEXT)
                c_sub = T.ACCENT if active else T.TEXT_2
                c_num = T.ACCENT if active else T.TEXT_3
                num_text = "▶" if active else str(row + 1)
                fav_mark = "  ♥" if track.get("is_favorite") else ("  ⊘" if track.get("is_disliked") else "")
                spec_str = format_audio_spec(
                    track.get("sample_rate", 0),
                    track.get("bit_depth", 0),
                    track.get("bitrate", 0),
                    track["format"]
                )

                self.table.setItem(row, 0, self._make_cell(num_text, c_num, "c"))
                self.table.setItem(row, 1, self._make_cell(f"{track['title']}{fav_mark}", c_main, "l", bold=active))
                self.table.setItem(row, 2, self._make_cell(track["artist"], c_sub, "l"))
                self.table.setItem(row, 3, self._make_cell(track["album"], c_sub, "l"))
                self.table.setItem(row, 4, self._make_cell(track["genre"], c_sub, "l"))
                self.table.setItem(row, 5, self._make_cell(track.get("year", "") or "—", c_sub, "c"))
                self.table.setItem(row, 6, self._make_cell(spec_str, T.ACCENT_TEXT if active else T.TEXT_3, "l"))
                self.table.setItem(row, 7, self._make_cell(format_time(track["duration"]), c_sub, "r"))
        finally:
            self.table.setUpdatesEnabled(True)

    # -----------------------------------------------------
    # Detail album (berbasis album_key)
    # -----------------------------------------------------
    def _open_album_detail(self, album_key: tuple[str, str]):
        tracks = self.albums_index.get(album_key, [])
        if not tracks:
            return

        self._selected_albums.clear()
        self._refresh_album_selection()
        self._mark_album_seen(album_key)
        self._opened_album_key = album_key
        self._opened_album_name = tracks[0]["album"]
        self._opened_album_tracks = tracks

        first_track = tracks[0]
        cover_track = next((t for t in tracks if track_has_cover(t)), first_track)
        self.lbl_detail_cover.setPixmap(get_rounded_cover(get_track_thumb_bytes(cover_track), 196, radius=12))
        self.ambient_banner.set_ambient_color(cover_track.get("dominant_color", QColor("#241c24")))

        artists_list = album_display_artists(tracks)
        artist_display = artists_list[0] if len(artists_list) == 1 else ", ".join(artists_list)
        total_ms = sum(t["duration"] for t in tracks)

        self.lbl_detail_album.setText(self._opened_album_name)
        self.lbl_detail_artist.setText(artist_display)
        tip = (
            tr(self._lang, "view_artist_tip", artist=artists_list[0])
            if len(artists_list) == 1
            else tr(self._lang, "select_artist_tip")
        )
        self.lbl_detail_artist.set_artists(artists_list, clickable=True, tooltip_text=tip)

        stats = []
        if first_track["genre"] != "Unknown Genre":
            stats.append(first_track["genre"])
        if first_track.get("year"):
            stats.append(first_track["year"])
        stats.append(tr(self._lang, "songs_count", count=len(tracks)))
        stats.append(format_time(total_ms))
        self.lbl_detail_stats.setText("  •  ".join(stats))

        self.lbl_page_title.setText(self._opened_album_name)
        self.btn_back_albums.text_label = tr(self._lang, "nav_0" if self.nav.current() == 0 else "all_albums")
        self.btn_back_albums.update()

        self._render_album_tracks_table()
        self.stack.setCurrentIndex(2)

    def _render_album_tracks_table(self):
        self.album_tracks_table.setUpdatesEnabled(False)
        try:
            self.album_tracks_table.setRowCount(len(self._opened_album_tracks))
            for row, track in enumerate(self._opened_album_tracks):
                active = track["path"] == self.current_track_path
                c_main = T.ACCENT if active else (T.TEXT_3 if track.get("is_disliked") else T.TEXT)
                c_sub = T.ACCENT if active else T.TEXT_2
                c_num = T.ACCENT if active else T.TEXT_3
                num_str = "▶" if active else (str(track["track_no"]) if track["track_no"] != 999 else str(row + 1))
                fav_mark = "  ♥" if track.get("is_favorite") else ("  ⊘" if track.get("is_disliked") else "")
                spec_str = format_audio_spec(
                    track.get("sample_rate", 0),
                    track.get("bit_depth", 0),
                    track.get("bitrate", 0),
                    track["format"]
                )

                self.album_tracks_table.setItem(row, 0, self._make_cell(num_str, c_num, "c"))
                self.album_tracks_table.setItem(row, 1, self._make_cell(f"{track['title']}{fav_mark}", c_main, "l", bold=active))
                self.album_tracks_table.setItem(row, 2, self._make_cell(track["artist"], c_sub, "l"))
                self.album_tracks_table.setItem(row, 3, self._make_cell(spec_str, T.ACCENT_TEXT if active else T.TEXT_3, "l"))
                self.album_tracks_table.setItem(row, 4, self._make_cell(format_time(track["duration"]), c_sub, "r"))
        finally:
            self.album_tracks_table.setUpdatesEnabled(True)

    def _back_to_albums_view(self):
        self._set_page_title()
        self.stack.setCurrentIndex(0)
        self.refresh_views(force_relayout=True)

    def _mark_album_seen(self, album_key: tuple[str, str]):
        """Menghapus tanda "baru" setelah album dibuka atau diputar."""
        info = self.album_infos.get(album_key)
        if not info or not info.get("is_new"):
            return
        self.db.mark_seen([t["path"] for t in self.albums_index.get(album_key, [])])
        info["is_new"] = False
        card = self._active_cards.get(album_key)
        if card:
            card.set_new(False)

    def _mark_track_album_seen(self, track: dict):
        """Lagu benar-benar diputar (dari antrean mana pun): albumnya tidak lagi "baru"."""
        self._mark_album_seen(get_track_album_key(track))

    def _quick_play_album(self, album_key: tuple[str, str]):
        tracks = self.albums_index.get(album_key, [])
        if tracks:
            self._mark_album_seen(album_key)
            self._start_playback_from_list(tracks, 0)

    def _play_opened_album(self):
        if self._opened_album_tracks:
            self._start_playback_from_list(self._opened_album_tracks, 0)

    def _shuffle_opened_album(self):
        if not self._opened_album_tracks:
            return
        shuffled = list(self._opened_album_tracks)
        random.shuffle(shuffled)
        self.is_shuffle = True
        self.btn_shuffle.set_active(True)
        self._start_playback_from_list(shuffled, 0)

    # -----------------------------------------------------
    # Halaman Artis & Genre
    # -----------------------------------------------------
    def _navigate_to_artist(self, artist_name: str):
        """Mengarahkan langsung ke submenu artis terkait di halaman Artis dan menampilkan seluruh albumnya."""
        target = (artist_name or "").strip()
        if not target:
            return

        if self.search_input.text().strip():
            self.search_input.blockSignals(True)
            self.search_input.clear()
            self.search_input.blockSignals(False)
            self.search_timer.stop()

        self._active_playlist_id = None
        self.playlist_list.clearSelection()
        self._selected_artist = target

        self.nav.set_current(3, emit=False)
        self._set_page_title()
        self.stack.setCurrentIndex(3)
        self.refresh_views(force_relayout=False)
        self._artist_timer.stop()
        self._render_artist_page(reset_scroll=True)

    def _render_artist_page(self, reset_scroll: bool = False):
        groups: dict[str, list[dict]] = defaultdict(list)
        for t in self.filtered_tracks:
            groups[t.get("album_artist") or t["artist"]].append(t)
        self._artist_groups = groups
        names = sorted(groups.keys(), key=str.lower)

        if self._selected_artist and self._selected_artist not in groups:
            matched_key = next((k for k in groups if k.lower() == self._selected_artist.lower()), "")
            if not matched_key:
                # Tautan artis lagu (mis. "A & B") diarahkan ke Album Artist-nya.
                wanted = self._selected_artist.lower()
                matched_key = next((k for k, ts in groups.items()
                                    if any(t["artist"].lower() == wanted for t in ts)), "")
            self._selected_artist = matched_key

        avatars = {name: self._list_avatar("artist", name, groups) for name in names}
        all_avatar = self._list_avatar("artist", "", groups)
        self.artist_view.populate(names, avatars, all_avatar, self._selected_artist)
        self._update_artist_albums(reset_scroll=reset_scroll)

    def _update_artist_albums(self, reset_scroll: bool = True):
        if self._selected_artist:
            title = self._selected_artist
            target_tracks = self._artist_groups.get(self._selected_artist, [])
            show_artist = any(t["artist"] != self._selected_artist for t in target_tracks)
        else:
            title = tr(self._lang, "all_artists")
            target_tracks = self.filtered_tracks
            show_artist = True

        by_alb: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for t in target_tracks:
            by_alb[get_track_album_key(t)].append(t)

        groups = []
        for alb_key in sorted(by_alb.keys(), key=lambda k: k[0]):
            trks = sorted(by_alb[alb_key], key=lambda x: (x["track_no"], x["title"].lower()))
            alb_title = trks[0]["album"]
            artists = album_display_artists(trks)
            groups.append((alb_key, alb_title, ", ".join(artists), trks))

        self.artist_view.show_albums(title, groups, self.current_track_path, show_artist, reset_scroll)

    def _on_artist_selected(self, artist_name: str):
        self._selected_artist = artist_name
        self._update_artist_albums(reset_scroll=True)

    def _on_artist_play(self, tracks: list, index: int):
        self._start_playback_from_list(tracks, index)

    def _on_artist_shuffle(self, tracks: list):
        shuffled = list(tracks)
        random.shuffle(shuffled)
        self.is_shuffle = True
        self.btn_shuffle.set_active(True)
        self._start_playback_from_list(shuffled, 0)

    def _render_genre_page(self, reset_scroll: bool = False):
        groups: dict[str, list[dict]] = defaultdict(list)
        for t in self.filtered_tracks:
            groups[t["genre"]].append(t)
        self._genre_groups = groups
        names = sorted(groups.keys(), key=str.lower)
        if self._selected_genre and self._selected_genre not in groups:
            self._selected_genre = ""

        avatars = {name: self._list_avatar("genre", name, groups) for name in names}
        all_avatar = self._list_avatar("genre", "", groups)
        self.genre_view.populate(names, avatars, all_avatar, self._selected_genre)
        self._update_genre_albums(reset_scroll=reset_scroll)

    def _update_genre_albums(self, reset_scroll: bool = True):
        if self._selected_genre:
            title = self._selected_genre
            target_tracks = self._genre_groups.get(self._selected_genre, [])
        else:
            title = tr(self._lang, "all_genres")
            target_tracks = self.filtered_tracks

        by_alb: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for t in target_tracks:
            by_alb[get_track_album_key(t)].append(t)

        groups = []
        for alb_key in sorted(by_alb.keys(), key=lambda k: k[0]):
            trks = sorted(by_alb[alb_key], key=lambda x: (x["track_no"], x["title"].lower()))
            alb_title = trks[0]["album"]
            artists = album_display_artists(trks)
            groups.append((alb_key, alb_title, ", ".join(artists), trks))

        self.genre_view.show_albums(title, groups, self.current_track_path, True, reset_scroll)

    def _on_genre_selected(self, genre_name: str):
        self._selected_genre = genre_name
        self._update_genre_albums(reset_scroll=True)

    # -----------------------------------------------------
    # Pemutaran audio, Crossfade & kontrol dock
    # -----------------------------------------------------
    def _on_table_clicked(self, row: int, _col: int):
        if multi_select_held():
            return
        if 0 <= row < len(self._current_table_tracks):
            self._start_playback_from_list(self._current_table_tracks, row)
            self.table.clearSelection()

    def _on_album_track_clicked(self, row: int, _col: int):
        if multi_select_held():
            return
        if 0 <= row < len(self._opened_album_tracks):
            self._start_playback_from_list(self._opened_album_tracks, row)
            self.album_tracks_table.clearSelection()

    def _start_playback_from_list(self, source_list: list[dict], index: int):
        self.play_queue = list(source_list)
        self.current_index = index
        self._shuffle_cycle.clear()
        self._play_history.clear()
        self._finished_paths.clear()
        self._skip_history_push = True  # antrean baru: lagu dari antrean lama tidak masuk riwayat
        self._load_and_play(self.play_queue[index])

    def _sync_now_playing_ui(self, track: dict):
        self.lbl_now_title.setText(track["title"])
        self.lbl_now_artist.setText(f"{track['artist']} — {track['album']}")
        self.lbl_now_artist.set_artists(
            track["artist"],
            clickable=True,
            tooltip_text=tr(self._lang, "view_artist_tip", artist=track["artist"])
        )
        cov = get_track_thumb_bytes(track)
        self.lbl_now_cover.setPixmap(get_rounded_cover(cov, 56, radius=9))

        spec = format_audio_spec(
            track.get("sample_rate", 0),
            track.get("bit_depth", 0),
            track.get("bitrate", 0),
            track["format"]
        )
        self.lbl_format_badge.setText(spec)
        self.lbl_format_badge.setVisible(bool(spec))

        is_fav = track.get("is_favorite", False)
        self.btn_now_fav.set_icon_type("heart_filled" if is_fav else "heart")
        self.btn_now_fav.set_active(is_fav)

        self.mini_window.sync_track(
            track["title"],
            f"{track['artist']} — {track['album']}",
            cov,
            self.player.playbackState() == QMediaPlayer.PlayingState
        )

    # -----------------------------------------------------
    # Sesi tersimpan (volume, shuffle, repeat, antrean, lagu & posisi terakhir, ukuran jendela)
    # -----------------------------------------------------
    def _read_session_state(self) -> dict:
        state = {"volume": 80, "shuffle": False, "repeat": 0, "track": "", "position": 0}
        try:
            raw = json.loads(self.db.get_setting("session_state", "") or "{}")
            if isinstance(raw, dict):
                state["volume"] = max(0, min(100, int(raw.get("volume", 80))))
                state["shuffle"] = bool(raw.get("shuffle", False))
                state["repeat"] = max(0, min(2, int(raw.get("repeat", 0))))
                state["track"] = str(raw.get("track", "") or "")
                state["position"] = max(0, int(raw.get("position", 0)))
        except (ValueError, TypeError):
            logger.warning("session_state tidak valid; memakai nilai bawaan", exc_info=True)
        return state

    def _restore_window_geometry(self):
        hex_geometry = self.db.get_setting("window_geometry", "")
        if not hex_geometry:
            return
        try:
            self.restoreGeometry(QByteArray.fromHex(hex_geometry.encode("ascii")))
        except Exception:
            logger.warning("Gagal memulihkan ukuran/posisi jendela", exc_info=True)

    def _save_window_geometry(self):
        try:
            self.db.set_setting("window_geometry", bytes(self.saveGeometry().toHex().data()).decode("ascii"))
        except Exception:
            logger.warning("Gagal menyimpan ukuran/posisi jendela", exc_info=True)

    def _queue_signature(self):
        return (len(self.play_queue), hash(tuple(t["path"] for t in self.play_queue)))

    def _save_session_state(self):
        """Dipanggil berkala (15 dtk) dan saat aplikasi ditutup; antrean hanya ditulis bila berubah."""
        try:
            position = self._pending_seek_ms if self._pending_seek_ms > 0 else int(self.player.position())
            state = {
                "volume": int(round(self._user_volume * 100)),
                "shuffle": bool(self.is_shuffle),
                "repeat": int(self.repeat_mode),
                "track": self.current_track_path,
                "position": max(0, position),
            }
            self.db.set_setting("session_state", json.dumps(state))
            sig = self._queue_signature()
            if sig != self._session_queue_sig:
                paths = [t["path"] for t in self.play_queue][:10000]
                self.db.set_setting("session_queue", json.dumps(paths))
                self._session_queue_sig = sig
        except Exception:
            logger.warning("Gagal menyimpan sesi", exc_info=True)

    def _refresh_repeat_button(self):
        tips = [
            tr(self._lang, "repeat_off"),
            tr(self._lang, "repeat_all"),
            tr(self._lang, "repeat_one"),
        ]
        self.btn_repeat.setToolTip(tips[self.repeat_mode])
        self.btn_repeat.set_active(self.repeat_mode > 0, badge="1" if self.repeat_mode == 2 else "")

    def _restore_session(self):
        """Memulihkan tombol, antrean, dan lagu terakhir (dimuat dalam keadaan jeda pada posisi terakhir)."""
        self.btn_mute.set_icon_type("mute" if self._user_volume <= 0 else "volume")
        self.btn_shuffle.set_active(self.is_shuffle)
        self._refresh_repeat_button()
        try:
            paths = json.loads(self.db.get_setting("session_queue", "") or "[]")
        except ValueError:
            paths = []
        if not isinstance(paths, list):
            return
        queue = [self.track_by_path[normalize_path(p)] for p in paths
                 if isinstance(p, str) and normalize_path(p) in self.track_by_path]
        if not queue:
            return
        self.play_queue = queue
        self._session_queue_sig = self._queue_signature()
        track_path = normalize_path(self._session["track"])
        idx = next((i for i, t in enumerate(queue) if t["path"] == track_path), -1)
        if idx >= 0 and os.path.isfile(track_path):
            self.current_index = idx
            self._pending_seek_ms = self._session["position"]
            self._load_and_play(queue[idx], autoplay=False)
        else:
            self.current_index = -1
        self.side_drawer.update_queue(self.play_queue, self.current_index)

    # -----------------------------------------------------
    # Urutan acak (shuffle) berriwayat
    # -----------------------------------------------------
    def _note_track_started(self, prev_path: str, new_path: str):
        if self._skip_history_push:
            self._skip_history_push = False
        elif prev_path and prev_path != new_path:
            self._play_history.append(prev_path)
            if len(self._play_history) > 200:
                del self._play_history[:-200]
        self._shuffle_cycle.add(new_path)

    def _shuffle_remaining(self) -> list[int]:
        cur = self.current_track_path
        return [
            i for i, t in enumerate(self.play_queue)
            if t["path"] not in self._shuffle_cycle and t["path"] != cur
            and t["path"] not in self._disliked
        ]

    def _has_next_track(self) -> bool:
        """Apakah ada lagu berikutnya untuk pemutaran OTOMATIS (tombol 'berikutnya' manual selalu jalan)."""
        if not self.play_queue:
            return False
        if self.repeat_mode == 1:
            return True
        if self.is_shuffle and len(self.play_queue) > 1:
            return bool(self._shuffle_remaining())
        return self.current_index < len(self.play_queue) - 1

    def _pop_history_index(self):
        while self._play_history:
            path = self._play_history.pop()
            if path == self.current_track_path:
                continue
            for i, t in enumerate(self.play_queue):
                if t["path"] == path:
                    return i
            idx = self._restore_finished_track(path)
            if idx is not None:
                return idx
        return None

    def _restore_finished_track(self, path: str):
        """Masukkan kembali lagu yang sudah selesai ke antrean, tepat sebelum lagu aktif."""
        track = self.track_by_path.get(path)
        if path not in self._finished_paths or track is None:
            return None
        self._finished_paths.discard(path)
        idx = max(0, self.current_index)
        self.play_queue.insert(idx, track)
        return idx

    # -----------------------------------------------------
    # Lagu selesai diputar keluar dari antrean
    # -----------------------------------------------------
    def _finish_current_track(self):
        """Lanjut ke lagu berikutnya setelah lagu aktif selesai.

        Lagu yang selesai dikeluarkan dari antrean, kecuali mode ulang semua (antrean harus utuh).
        """
        idx = self.current_index
        path = self.current_track_path
        # Lagu aktif bisa saja sudah dihapus manual dari antrean: jangan buang lagu lain.
        consume = (self.repeat_mode == 0 and 0 <= idx < len(self.play_queue)
                   and self.play_queue[idx]["path"] == path)
        has_next = self._has_next_track()
        if has_next:
            self.play_next()
        else:
            self._show_stopped_ui()
        if not consume:
            return
        self.play_queue.pop(idx)
        self._finished_paths.add(path)
        if not has_next:
            self.current_index = -1
        elif idx < self.current_index:
            self.current_index -= 1
        self.side_drawer.update_queue(self.play_queue, self.current_index)

    def _load_and_play(self, track: dict, autoplay: bool = True):
        was_crossfading = self._is_crossfading
        self._crossfade_fade_in_timer.stop()

        self._note_track_started(self.current_track_path, track["path"])
        self._restored_paused = not autoplay
        self.current_track_path = track["path"]
        self.player.setSource(QUrl.fromLocalFile(track["path"]))

        if was_crossfading and self._crossfade_sec > 0 and not self.audio_output.isMuted():
            self.audio_output.setVolume(0.05)
            self._crossfade_fade_in_timer.start()
        elif not self.audio_output.isMuted():
            self.audio_output.setVolume(self._user_volume)
            self._is_crossfading = False

        if autoplay:
            self.player.play()
            self.btn_play.set_icon_type("pause")
            self.mini_eq.set_playing(True)
            self.hero_spectrum.set_playing(True)
        else:
            self._show_stopped_ui()

        self._sync_now_playing_ui(track)
        self._update_windows_smtc(track, is_playing=autoplay)
        self.side_drawer.update_queue(self.play_queue, self.current_index)
        self.side_drawer.update_lyrics(track)
        if autoplay:
            self._mark_track_album_seen(track)

        if self.stack.currentIndex() == 1:
            self._populate_main_table(self._current_table_tracks)
        elif self.stack.currentIndex() == 2:
            self._render_album_tracks_table()
        elif self.stack.currentIndex() == 3:
            self.artist_view.refresh_active(self.current_track_path)
        elif self.stack.currentIndex() == 4:
            self.genre_view.refresh_active(self.current_track_path)

    def toggle_play(self):
        if self.player.source().isEmpty():
            if self.filtered_tracks:
                self._start_playback_from_list(self.filtered_tracks, 0)
            return

        cur_track = self.track_by_path.get(self.current_track_path)
        if not self.play_queue and cur_track and self.current_track_path in self._finished_paths:
            # Memutar ulang lagu terakhir yang sudah selesai: tampilkan lagi di antrean.
            self._finished_paths.discard(self.current_track_path)
            self.play_queue = [cur_track]
            self.current_index = 0
            self.side_drawer.update_queue(self.play_queue, self.current_index)
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
            self.btn_play.set_icon_type("play")
            self.mini_eq.set_playing(False)
            self.hero_spectrum.set_playing(False)
            self.mini_window.btn_play.set_icon_type("play")
            if cur_track:
                self._update_windows_smtc(cur_track, is_playing=False)
        else:
            self.player.play()
            self.btn_play.set_icon_type("pause")
            self.mini_eq.set_playing(True)
            self.hero_spectrum.set_playing(True)
            self.mini_window.btn_play.set_icon_type("pause")
            self._restored_paused = False
            if cur_track:
                self._mark_track_album_seen(cur_track)
                self._update_windows_smtc(cur_track, is_playing=True)

    def play_next(self):
        if not self.play_queue:
            return
        if self.is_shuffle and len(self.play_queue) > 1:
            remaining = self._shuffle_remaining()
            if not remaining:
                # Semua lagu sudah terputar (tombol manual / ulangi semua): mulai siklus acak baru.
                self._shuffle_cycle = {self.current_track_path}
                remaining = self._shuffle_remaining() or [
                    i for i in range(len(self.play_queue)) if i != self.current_index
                ]
            self.current_index = random.choice(remaining)
        else:
            self.current_index = (self.current_index + 1) % len(self.play_queue)
        self._load_and_play(self.play_queue[self.current_index])

    def play_prev(self):
        if not self.play_queue:
            return
        if self.player.position() > 3000:
            self.player.setPosition(0)
            return
        if self.is_shuffle:
            idx = self._pop_history_index()
            if idx is None:
                self.player.setPosition(0)  # belum ada riwayat: ulang lagu ini
                return
            self._skip_history_push = True
            self.current_index = idx
            self._load_and_play(self.play_queue[idx])
            return
        if self._play_history:
            idx = self._restore_finished_track(self._play_history[-1])
            if idx is not None:
                self._play_history.pop()
                self._skip_history_push = True
                self.current_index = idx
                self._load_and_play(self.play_queue[idx])
                return
        self.current_index = (self.current_index - 1) % len(self.play_queue)
        self._load_and_play(self.play_queue[self.current_index])

    def toggle_shuffle(self):
        self.is_shuffle = not self.is_shuffle
        self._shuffle_cycle = {self.current_track_path} if self.current_track_path else set()
        self.btn_shuffle.set_active(self.is_shuffle)

    def toggle_repeat(self):
        self.repeat_mode = (self.repeat_mode + 1) % 3
        self._refresh_repeat_button()

    def _on_volume_changed(self, value: int):
        self._user_volume = value / 100.0
        if not self._is_crossfading:
            self.audio_output.setVolume(self._user_volume)
        if value > 0 and self.audio_output.isMuted():
            self.audio_output.setMuted(False)
        self.btn_mute.set_icon_type("mute" if value == 0 else "volume")

    def _toggle_mute(self):
        muted = not self.audio_output.isMuted()
        self.audio_output.setMuted(muted)
        self.btn_mute.set_icon_type("mute" if muted else "volume")

    def _on_position_changed(self, position: int):
        if position > 1500:
            self._consec_play_errors = 0  # pemutaran sehat: reset hitungan gagal beruntun
        if not self.slider_seek.isSliderDown():
            self.slider_seek.setValue(position)
        self.lbl_elapsed.setText(format_time(position))

        # Sinkronisasi sorotan baris lirik .lrc secara real-time
        self.side_drawer.sync_lyric_position(position)

        # Fade out menjelang akhir lagu (lalu fade in di lagu berikutnya)
        in_fade_zone = False
        if self._crossfade_sec > 0 and self.repeat_mode != 2 and not self.audio_output.isMuted():
            duration = self.player.duration()
            if duration > 4000:
                fade_ms = min(self._crossfade_sec * 1000, duration // 3)
                remaining = duration - position
                if 0 < remaining <= fade_ms and self._has_next_track():
                    in_fade_zone = True
                    self._is_crossfading = True
                    ratio = max(0.0, remaining / float(fade_ms))
                    self.audio_output.setVolume(self._user_volume * ratio)
                    if remaining <= 220:
                        self._finish_current_track()

        # Pengguna menggeser posisi keluar dari zona fade: kembalikan volume (dulu tersangkut kecil).
        if not in_fade_zone and self._is_crossfading and not self._crossfade_fade_in_timer.isActive():
            self._is_crossfading = False
            self.audio_output.setVolume(self._user_volume)

    def _on_duration_changed(self, duration: int):
        self.slider_seek.setRange(0, duration)
        self.lbl_total_time.setText(format_time(duration))

    def _on_media_status_changed(self, status):
        if self._pending_seek_ms > 0 and status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            pos, self._pending_seek_ms = self._pending_seek_ms, 0
            if 0 < pos < self.player.duration() - 3000:
                self.player.setPosition(pos)
        if status == QMediaPlayer.EndOfMedia:
            self.eq_engine.request_soft_flush()
            if self.repeat_mode == 2:
                self.player.setPosition(0)
                self.player.play()
            else:
                self._finish_current_track()

    def _hide_missing_track(self, path: str):
        """File lenyap saat aplikasi berjalan: sembunyikan dari tampilan. Baris database (playlist, lagu disukai)
        sengaja DIPERTAHANKAN; lagu muncul lagi saat file kembali dan terpindai."""
        if path not in self.track_by_path:
            return
        try:
            self.library = [t for t in self.library if t["path"] != path]
            self.track_by_path.pop(path, None)
            self.existing_paths.discard(path)
            self._rebuild_albums_index_and_cards()
            self.refresh_views(force_relayout=True)
            self._update_empty_state()
        except Exception:
            logger.warning("Gagal menyembunyikan lagu yang hilang: %s", path, exc_info=True)

    def _show_stopped_ui(self):
        self.btn_play.set_icon_type("play")
        self.mini_eq.set_playing(False)
        self.hero_spectrum.set_playing(False)
        self.mini_window.btn_play.set_icon_type("play")

    def _on_player_error(self, error, error_string):
        if error == QMediaPlayer.NoError:
            return
        bad_path = self.current_track_path
        logger.warning("Error pemutaran '%s': %s (kode %s)", bad_path, error_string, error)
        self.lbl_now_artist.setText(tr(self._lang, "play_error", err=error_string))
        if bad_path and not os.path.exists(bad_path):
            self._hide_missing_track(bad_path)
            self._show_status_message(tr(self._lang, "play_file_missing", name=Path(bad_path).name), 6000)
        if self._restored_paused:
            self._pending_seek_ms = 0
            self._show_stopped_ui()
            return
        if self._error_skip_pending:
            return
        self._consec_play_errors += 1
        has_next = self._has_next_track()
        too_many = self._consec_play_errors > min(5, max(1, len(self.play_queue) - 1))
        if not has_next or too_many:
            self.player.stop()
            self._show_stopped_ui()
            if too_many:
                self._show_status_message(tr(self._lang, "play_error_stop"), 8000)
            self._consec_play_errors = 0
            return
        self._error_skip_pending = True
        name = Path(bad_path).name if bad_path else ""
        QTimer.singleShot(300, lambda: self._skip_failed_track(bad_path, name))

    def _skip_failed_track(self, bad_path, name: str):
        self._error_skip_pending = False
        if bad_path != self.current_track_path:
            return  # pengguna sudah memilih lagu lain
        self._show_status_message(tr(self._lang, "play_skipped", name=name), 5000)
        self.play_next()

    # -----------------------------------------------------
    # Integrasi Tombol Media Hardware Global & Windows SMTC
    # -----------------------------------------------------
    def _register_global_media_hotkeys(self):
        """Mendaftarkan pintasan tombol fisik Media Keys (Play/Pause, Next, Prev, Stop) secara global di Windows."""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            # ID hotkey: 9001..9004 -> VK_MEDIA_PLAY_PAUSE (0xB3), NEXT (0xB0), PREV (0xB1), STOP (0xB2)
            failed = [
                hex(vk) for hk_id, vk in ((9001, 0xB3), (9002, 0xB0), (9003, 0xB1), (9004, 0xB2))
                if not user32.RegisterHotKey(hwnd, hk_id, 0, vk)
            ]
            if failed:
                logger.warning("Tombol media global gagal didaftarkan (dipakai aplikasi lain?): %s", ", ".join(failed))
        except Exception:
            logger.warning("Gagal mendaftarkan tombol media global", exc_info=True)

    def _unregister_global_media_hotkeys(self):
        if sys.platform != "win32":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            for hk_id in (9001, 9002, 9003, 9004):
                user32.UnregisterHotKey(hwnd, hk_id)
        except Exception:
            pass

    def _update_windows_smtc(self, track: dict, is_playing: bool):
        """Memperbarui metadata lagu pada Windows System Media Transport Controls (jika winsdk tersedia)."""
        if sys.platform != "win32":
            return
        try:
            from winsdk.windows.media.playback import BackgroundMediaPlayer
            from winsdk.windows.media import MediaPlaybackStatus, MediaPlaybackType
            smtc = BackgroundMediaPlayer.current.system_media_transport_controls
            smtc.is_enabled = True
            smtc.is_play_enabled = True
            smtc.is_pause_enabled = True
            smtc.is_next_enabled = True
            smtc.is_previous_enabled = True
            smtc.playback_status = (
                MediaPlaybackStatus.PLAYING if is_playing else MediaPlaybackStatus.PAUSED
            )
            updater = smtc.display_updater
            updater.type = MediaPlaybackType.MUSIC
            updater.music_properties.title = track.get("title", "")
            updater.music_properties.artist = track.get("artist", "")
            updater.music_properties.album_title = track.get("album", "")
            updater.update()
        except Exception:
            self._log_once("smtc", "Kontrol media Windows (SMTC) tidak aktif; pasang paket 'winsdk' untuk mengaktifkannya.", exc_info=True)

    def closeEvent(self, event):
        if (not self._force_quit and self._close_to_tray_enabled() and self.tray_icon.isVisible()
                and self.player.playbackState() == QMediaPlayer.PlayingState):
            event.ignore()
            self.hide()
            self.tray_icon.showMessage(
                tr(self._lang, "tray_bg_title", app=APP_NAME),
                tr(self._lang, "tray_bg_msg"),
                QSystemTrayIcon.Information,
                2500
            )
            return

        self._unregister_global_media_hotkeys()
        if self.scanner_worker and self.scanner_worker.isRunning():
            self.scanner_worker.cancel()
            self.scanner_worker.wait(800)
        self.scan_refresh_timer.stop()
        if self.cover_loader_worker and self.cover_loader_worker.isRunning():
            self.cover_loader_worker.cancel()
            self.cover_loader_worker.wait(800)
        self._session_timer.stop()
        self._save_session_state()
        self._save_window_geometry()
        self.eq_engine.shutdown()
        self.db.close()
        super().closeEvent(event)

    def _apply_dark_titlebar(self):
        if sys.platform != "win32":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            dwmapi = ctypes.windll.dwmapi
            dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1)), ctypes.sizeof(ctypes.c_int))
            dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(ctypes.c_int(2)), ctypes.sizeof(ctypes.c_int))
        except Exception:
            self._log_once("dwm", "Gagal menerapkan title bar gelap Windows", exc_info=True)

    def toggle_maximize_restore(self):
        if self.isFullScreen():
            self.showNormal()
        elif self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        if hasattr(self, "title_bar"):
            self.title_bar.sync_maximize_icon()

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()
        if hasattr(self, "title_bar"):
            self.title_bar.sync_maximize_icon()

    def _exit_fullscreen_if_active(self):
        if self.isFullScreen():
            self.showNormal()
            if hasattr(self, "title_bar"):
                self.title_bar.sync_maximize_icon()

    def nativeEvent(self, event_type, message):
        """Menangani ubah ukuran jendela (WM_NCHITTEST) & tombol media hardware global (WM_HOTKEY / WM_APPCOMMAND)."""
        if sys.platform == "win32" and event_type in (b"windows_generic_MSG", "windows_generic_MSG"):
            try:
                import ctypes
                from ctypes import wintypes

                msg = wintypes.MSG.from_address(int(message))

                # 1. Global Hardware Media Keys (WM_HOTKEY)
                if msg.message == 0x0312:  # WM_HOTKEY
                    hk_id = int(msg.wParam)
                    if hk_id == 9001:
                        self.toggle_play()
                        return True, 0
                    if hk_id == 9002:
                        self.play_next()
                        return True, 0
                    if hk_id == 9003:
                        self.play_prev()
                        return True, 0
                    if hk_id == 9004:
                        self.player.stop()
                        self.btn_play.set_icon_type("play")
                        self.mini_eq.set_playing(False)
                        self.hero_spectrum.set_playing(False)
                        return True, 0

                # 2. Shell Media Commands (WM_APPCOMMAND)
                if msg.message == 0x0319:  # WM_APPCOMMAND
                    cmd = (int(msg.lParam) >> 16) & 0x0FFF
                    if cmd == 14:    # APPCOMMAND_MEDIA_PLAY_PAUSE
                        self.toggle_play()
                        return True, 1
                    if cmd == 11:    # APPCOMMAND_MEDIA_NEXTTRACK
                        self.play_next()
                        return True, 1
                    if cmd == 12:    # APPCOMMAND_MEDIA_PREVIOUSTRACK
                        self.play_prev()
                        return True, 1
                    if cmd == 13:    # APPCOMMAND_MEDIA_STOP
                        self.player.stop()
                        self.btn_play.set_icon_type("play")
                        self.mini_eq.set_playing(False)
                        self.hero_spectrum.set_playing(False)
                        return True, 1

                # 3. Frameless Window Edge Resize (WM_NCHITTEST)
                if msg.message == 0x0084:  # WM_NCHITTEST
                    if self.isMaximized() or self.isFullScreen():
                        return False, 0

                    x_pos = ctypes.c_short(msg.lParam & 0xFFFF).value
                    y_pos = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
                    local_pos = self.mapFromGlobal(QPoint(x_pos, y_pos))
                    lx, ly = local_pos.x(), local_pos.y()
                    w, h = self.width(), self.height()
                    m = self.RESIZE_MARGIN

                    left = lx < m
                    right = lx >= w - m
                    top = ly < m
                    bottom = ly >= h - m

                    if top and left:
                        return True, 13      # HTTOPLEFT
                    if top and right:
                        return True, 14      # HTTOPRIGHT
                    if bottom and left:
                        return True, 16      # HTBOTTOMLEFT
                    if bottom and right:
                        return True, 17      # HTBOTTOMRIGHT
                    if left:
                        return True, 10      # HTLEFT
                    if right:
                        return True, 11      # HTRIGHT
                    if top:
                        return True, 12      # HTTOP
                    if bottom:
                        return True, 15      # HTBOTTOM
            except Exception:
                self._log_once("native_event", "Kesalahan pada nativeEvent (resize/tombol media)", exc_info=True)
        return super().nativeEvent(event_type, message)

    def mousePressEvent(self, event):
        """Klik di area kosong mana pun (tanpa Ctrl/Shift) membatalkan pilihan lagu/album."""
        if event.button() == Qt.LeftButton and not multi_select_held():
            self._clear_all_selection()
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Space and not isinstance(self.focusWidget(), QLineEdit):
            self.toggle_play()
            event.accept()
            return
        super().keyPressEvent(event)
