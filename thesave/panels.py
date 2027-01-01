"""Panel samping, mini-player, kartu & seksi album, tampilan artis."""

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu,
    QPushButton, QScrollArea, QTextEdit, QVBoxLayout, QWidget
)

from .animations import CrossfadeLabel, FadeStackedWidget, Tween, clamp01
from .config import APP_NAME
from .i18n import tr
from .icons import make_icon, round_pixmap
from .media_utils import (
    album_display_artists, create_placeholder_cover, format_time, get_rounded_cover, get_track_thumb_bytes,
    track_has_cover
)
from .tags import extract_lyrics_for_track, parse_lrc_lyrics
from .theme import T
from .widgets import dropped_image_path, multi_select_held
from .widgets import (
    ArtistLinkLabel, CoverBox, ElidedLabel, FlatTrackTable, QUEUE_ACTIVE_ROLE, QueueListWidget, VectorIconButton
)


class StudioSideDrawer(QFrame):
    """Panel geser di sisi kanan untuk Antrean Putar (Up Next) & Lirik Lagu (tersinkronisasi .lrc maupun teks)."""
    play_queue_index = Signal(int)
    remove_queue_index = Signal(int)
    clear_queue_requested = Signal()
    reorder_queue_requested = Signal(list)
    seek_requested = Signal(int)

    WIDTH = 340

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SideDrawer")
        self.setFixedWidth(self.WIDTH)
        self._lang = "id"
        self._track_paths: list[str] = []
        self._has_active_track = False
        self._is_synced_lyrics = False
        self._synced_entries: list[tuple[int, str]] = []
        self._active_lyric_row = -1

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 18, 16, 16)
        root.setSpacing(12)

        tab_row = QHBoxLayout()
        tab_row.setSpacing(8)
        self.btn_tab_queue = QPushButton(tr(self._lang, "drawer_queue"))
        self.btn_tab_lyrics = QPushButton(tr(self._lang, "drawer_lyrics"))
        for idx, b in enumerate((self.btn_tab_queue, self.btn_tab_lyrics)):
            b.setObjectName("DrawerTab")
            b.setCheckable(True)
            b.setFixedHeight(32)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _=False, i=idx: self.set_tab(i))
        self.btn_tab_queue.setChecked(True)
        tab_row.addWidget(self.btn_tab_lyrics)   # Lirik Lagu di kiri
        tab_row.addWidget(self.btn_tab_queue)    # Antrean Putar di kanan
        root.addLayout(tab_row)

        self.drawer_stack = FadeStackedWidget(slide=10, duration=220)

        # Halaman 0: Antrean Putar
        q_page = QWidget()
        q_layout = QVBoxLayout(q_page)
        q_layout.setContentsMargins(0, 0, 0, 0)
        q_layout.setSpacing(8)

        q_top = QHBoxLayout()
        self.lbl_queue_count = QLabel(tr(self._lang, "queue_count", count=0))
        self.lbl_queue_count.setObjectName("DrawerSub")
        self.btn_clear_q = QPushButton(tr(self._lang, "clear"))
        self.btn_clear_q.setObjectName("ShuffleLink")
        self.btn_clear_q.setCursor(Qt.PointingHandCursor)
        self.btn_clear_q.clicked.connect(self.clear_queue_requested.emit)
        q_top.addWidget(self.lbl_queue_count)
        q_top.addStretch()
        q_top.addWidget(self.btn_clear_q)
        q_layout.addLayout(q_top)

        self.queue_list = QueueListWidget()
        self.queue_list.setObjectName("QueueList")
        self.queue_list.itemDoubleClicked.connect(self._on_item_dbl_clicked)
        self.queue_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.queue_list.customContextMenuRequested.connect(self._on_queue_context_menu)
        self.queue_list.order_changed.connect(self.reorder_queue_requested.emit)
        q_layout.addWidget(self.queue_list, 1)

        self.lbl_queue_hint = QLabel(tr(self._lang, "queue_hint"))
        self.lbl_queue_hint.setObjectName("DrawerHint")
        self.lbl_queue_hint.setAlignment(Qt.AlignCenter)
        q_layout.addWidget(self.lbl_queue_hint)
        self.drawer_stack.addWidget(q_page)

        # Halaman 1: Lirik Lagu (Mendukung Synced .lrc List & Plain Text)
        l_page = QWidget()
        l_layout = QVBoxLayout(l_page)
        l_layout.setContentsMargins(0, 0, 0, 0)
        l_layout.setSpacing(8)

        self.lbl_lyrics_header = QLabel(tr(self._lang, "no_track_playing"))
        self.lbl_lyrics_header.setObjectName("DrawerSub")
        self.lbl_lyrics_header.setWordWrap(True)
        l_layout.addWidget(self.lbl_lyrics_header)

        self.lbl_synced_badge = QLabel(tr(self._lang, "synced_badge"))
        self.lbl_synced_badge.setObjectName("SyncedLyricsTag")
        self.lbl_synced_badge.setVisible(False)
        l_layout.addWidget(self.lbl_synced_badge)

        self.lyrics_mode_stack = FadeStackedWidget(duration=180)

        self.lyrics_browser = QTextEdit()
        self.lyrics_browser.setObjectName("LyricsView")
        self.lyrics_browser.setReadOnly(True)
        self.lyrics_browser.setPlaceholderText(tr(self._lang, "lyrics_empty_hint"))
        self.lyrics_mode_stack.addWidget(self.lyrics_browser)

        self.synced_lyrics_list = QListWidget()
        self.synced_lyrics_list.setObjectName("SyncedLyricsList")
        self.synced_lyrics_list.setWordWrap(True)
        self.synced_lyrics_list.setFocusPolicy(Qt.NoFocus)
        self.synced_lyrics_list.setFrameShape(QFrame.NoFrame)
        self.synced_lyrics_list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.synced_lyrics_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.synced_lyrics_list.itemClicked.connect(self._on_synced_line_clicked)
        self.lyrics_mode_stack.addWidget(self.synced_lyrics_list)

        l_layout.addWidget(self.lyrics_mode_stack, 1)
        self.drawer_stack.addWidget(l_page)

        root.addWidget(self.drawer_stack, 1)

    def set_language(self, lang: str):
        self._lang = lang
        self.btn_tab_queue.setText(tr(lang, "drawer_queue"))
        self.btn_tab_lyrics.setText(tr(lang, "drawer_lyrics"))
        self.lbl_queue_count.setText(tr(lang, "queue_count", count=self.queue_list.count()))
        self.btn_clear_q.setText(tr(lang, "clear"))
        self.lbl_queue_hint.setText(tr(lang, "queue_hint"))
        self.lbl_synced_badge.setText(tr(lang, "synced_badge"))
        self.lyrics_browser.setPlaceholderText(tr(lang, "lyrics_empty_hint"))
        if not self._has_active_track:
            self.lbl_lyrics_header.setText(tr(lang, "no_track_playing"))

    def set_tab(self, index: int):
        self.btn_tab_queue.setChecked(index == 0)
        self.btn_tab_lyrics.setChecked(index == 1)
        self.drawer_stack.setCurrentIndex(index)

    def update_queue(self, queue: list[dict], current_index: int):
        self.lbl_queue_count.setText(tr(self._lang, "queue_count", count=len(queue)))
        self.queue_list.clear()
        self._track_paths = []
        for idx, t in enumerate(queue):
            active = (idx == current_index)
            prefix = "▶  " if active else f"{idx + 1}.  "
            item = QListWidgetItem(f"{prefix}{t['title']}\n     {t['artist']}")
            item.setData(Qt.UserRole, t["path"])
            item.setSizeHint(QSize(0, 48))
            if active:
                item.setData(QUEUE_ACTIVE_ROLE, True)
                item.setForeground(QColor(T.ACCENT))
                f = item.font()
                f.setBold(True)
                item.setFont(f)
            self.queue_list.addItem(item)
            self._track_paths.append(t["path"])

    def update_lyrics(self, track: dict | None):
        self._is_synced_lyrics = False
        self._synced_entries = []
        self._active_lyric_row = -1
        self.synced_lyrics_list.clear()
        self.lbl_synced_badge.setVisible(False)
        self.lyrics_mode_stack.setCurrentIndex(0)

        if not track:
            self._has_active_track = False
            self.lbl_lyrics_header.setText(tr(self._lang, "no_track_playing"))
            self.lyrics_browser.clear()
            return

        self._has_active_track = True
        self.lbl_lyrics_header.setText(f"{track['title']} — {track['artist']}")
        raw_lyrics = extract_lyrics_for_track(track["path"])
        if not raw_lyrics:
            self.lyrics_browser.clear()
            return

        is_synced, synced_entries, plain_text = parse_lrc_lyrics(raw_lyrics)
        if is_synced and synced_entries:
            self._is_synced_lyrics = True
            self._synced_entries = synced_entries
            self.lbl_synced_badge.setVisible(True)
            self.lyrics_mode_stack.setCurrentIndex(1)

            for ts_ms, text_line in synced_entries:
                item = QListWidgetItem(text_line)
                item.setData(Qt.UserRole, ts_ms)
                item.setToolTip(f"[{format_time(ts_ms)}] {text_line}")
                item.setForeground(QColor(T.TEXT_3))
                self.synced_lyrics_list.addItem(item)
        else:
            self.lyrics_browser.setPlainText(plain_text)

    def sync_lyric_position(self, position_ms: int):
        """Menyorot dan menggulir otomatis baris lirik .lrc sesuai waktu pemutaran lagu."""
        if not self._is_synced_lyrics or not self._synced_entries:
            return

        target_row = -1
        for i, (ts_ms, _txt) in enumerate(self._synced_entries):
            if position_ms >= ts_ms:
                target_row = i
            else:
                break

        if target_row == self._active_lyric_row:
            return

        # Reset gaya baris sebelumnya
        if 0 <= self._active_lyric_row < self.synced_lyrics_list.count():
            prev_item = self.synced_lyrics_list.item(self._active_lyric_row)
            prev_item.setForeground(QColor(T.TEXT_2 if self._active_lyric_row < target_row else T.TEXT_3))
            f_prev = prev_item.font()
            f_prev.setBold(False)
            f_prev.setPointSize(10)
            prev_item.setFont(f_prev)
            prev_item.setBackground(QBrush(Qt.transparent))

        self._active_lyric_row = target_row
        if 0 <= target_row < self.synced_lyrics_list.count():
            cur_item = self.synced_lyrics_list.item(target_row)
            cur_item.setForeground(QColor("#ffffff"))
            f_cur = cur_item.font()
            f_cur.setBold(True)
            f_cur.setPointSize(11)
            cur_item.setFont(f_cur)
            cur_item.setBackground(QBrush(QColor(250, 36, 60, 42)))
            self.synced_lyrics_list.scrollToItem(cur_item, QAbstractItemView.PositionAtCenter)

    def _on_synced_line_clicked(self, item: QListWidgetItem):
        ts_ms = item.data(Qt.UserRole)
        if isinstance(ts_ms, int):
            self.seek_requested.emit(ts_ms)

    def _on_item_dbl_clicked(self, item: QListWidgetItem):
        row = self.queue_list.row(item)
        if row >= 0:
            self.play_queue_index.emit(row)

    def _on_queue_context_menu(self, pos):
        item = self.queue_list.itemAt(pos)
        if not item:
            return
        row = self.queue_list.row(item)
        menu = QMenu(self)
        act_play = QAction(make_icon("play", 13, T.TEXT), tr(self._lang, "ctx_play_now"), menu)
        act_rem = QAction(make_icon("trash", 13, T.ACCENT_TEXT), tr(self._lang, "ctx_remove_queue"), menu)
        act_play.triggered.connect(lambda: self.play_queue_index.emit(row))
        act_rem.triggered.connect(lambda: self.remove_queue_index.emit(row))
        menu.addAction(act_play)
        menu.addAction(act_rem)
        menu.exec(self.queue_list.mapToGlobal(pos))


class MiniPlayerWindow(QWidget):
    """Mode pemutar mini melayang yang ringkas untuk menghemat ruang layar."""
    restore_requested = Signal()

    def __init__(self, main_player: "TheSavePlayer"):
        super().__init__()
        self.main_player = main_player
        self._lang = "id"
        self.setWindowTitle(f"{APP_NAME} Mini")
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint)
        self.setFixedSize(410, 96)

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(12)

        self.lbl_cover = CrossfadeLabel()
        self.lbl_cover.setFixedSize(64, 64)
        self.lbl_cover.setPixmap(create_placeholder_cover(64, radius=10))
        root.addWidget(self.lbl_cover)

        mid = QVBoxLayout()
        mid.setSpacing(2)
        self.lbl_title = ElidedLabel(tr(self._lang, "no_track_playing"))
        self.lbl_title.setObjectName("MiniTitle")
        self.lbl_artist = ElidedLabel(f"{APP_NAME} Music")
        self.lbl_artist.setObjectName("MiniArtist")
        mid.addStretch()
        mid.addWidget(self.lbl_title)
        mid.addWidget(self.lbl_artist)
        mid.addStretch()
        root.addLayout(mid, 1)

        btns = QHBoxLayout()
        btns.setSpacing(6)
        self.btn_prev = VectorIconButton("prev", size=32, icon_size=14, variant="ghost", tooltip=tr(self._lang, "tip_prev_short"))
        self.btn_play = VectorIconButton("play", size=38, icon_size=15, variant="white_circle", tooltip=tr(self._lang, "tip_play_pause_short"))
        self.btn_next = VectorIconButton("next", size=32, icon_size=14, variant="ghost", tooltip=tr(self._lang, "tip_next_short"))
        self.btn_expand = VectorIconButton("mini", size=30, icon_size=13, variant="ghost", tooltip=tr(self._lang, "tip_restore_full"))

        self.btn_prev.clicked.connect(self.main_player.play_prev)
        self.btn_play.clicked.connect(self.main_player.toggle_play)
        self.btn_next.clicked.connect(self.main_player.play_next)
        self.btn_expand.clicked.connect(self.restore_requested.emit)

        for b in (self.btn_prev, self.btn_play, self.btn_next, self.btn_expand):
            btns.addWidget(b)
        root.addLayout(btns)

        self.setStyleSheet(f"""
            QWidget {{ background-color: {T.SURFACE}; color: {T.TEXT}; font-family: {T.FONT}; }}
            #MiniTitle {{ font-size: 13px; font-weight: 700; color: #ffffff; }}
            #MiniArtist {{ font-size: 11px; color: {T.TEXT_2}; }}
        """)

    def set_language(self, lang: str):
        self._lang = lang
        self.btn_prev.setToolTip(tr(lang, "tip_prev_short"))
        self.btn_play.setToolTip(tr(lang, "tip_play_pause_short"))
        self.btn_next.setToolTip(tr(lang, "tip_next_short"))
        self.btn_expand.setToolTip(tr(lang, "tip_restore_full"))
        if not self.main_player.current_track_path:
            self.lbl_title.setText(tr(lang, "no_track_playing"))

    def sync_track(self, title: str, artist: str, cover_bytes: bytes | None, is_playing: bool):
        self.lbl_title.setText(title)
        self.lbl_artist.setText(artist)
        self.lbl_cover.setPixmap(get_rounded_cover(cover_bytes, 64, radius=10))
        self.btn_play.set_icon_type("pause" if is_playing else "play")

    def closeEvent(self, event):
        event.ignore()
        self.restore_requested.emit()


class AlbumSection(QWidget):
    """Satu blok album ala iTunes pada halaman Artis & Genre."""
    play_requested = Signal(list, int)
    shuffle_requested = Signal(list)
    edit_requested = Signal(object)
    delete_requested = Signal(object)
    menu_requested = Signal(object, QPoint)      # (album_key, posisi global) -> menu klik kanan ala iTunes
    cover_dropped = Signal(object, str)          # (album_key, jalur gambar) -> ganti sampul lewat seret-lepas
    artist_selected = Signal(str)
    track_context_requested = Signal(dict, QPoint)
    COVER = 220

    def __init__(
        self,
        album_key: tuple[str, str],
        album: str,
        tracks: list[dict],
        artist_name: str,
        show_artist: bool,
        current_path: str,
        lang: str = "id",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)     # berinduk sejak dibuat: tanpa induk ia sempat berstatus jendela tingkat atas
        self._lang = lang
        self.album_key = album_key
        self.album_name = album
        self.tracks = tracks
        self._artists = album_display_artists(tracks)
        self.setAcceptDrops(True)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 18, 0, 18)
        root.setSpacing(32)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(10)

        self.cover = CoverBox(self.COVER, radius=12)
        cover_track = next((t for t in tracks if track_has_cover(t)), None)
        self.cover.set_pixmap(get_rounded_cover(get_track_thumb_bytes(cover_track) if cover_track else None, self.COVER, radius=12))
        self.cover.setContextMenuPolicy(Qt.CustomContextMenu)
        self.cover.customContextMenuRequested.connect(self._show_cover_context_menu)
        self.cover.setCursor(Qt.PointingHandCursor)
        self.cover.installEventFilter(self)

        self.btn_cover_play = VectorIconButton(
            "play", size=42, icon_size=16, variant="primary", tooltip=tr(lang, "play_album_tip"), parent=self.cover
        )
        self.btn_cover_play.setGeometry(self.COVER - 54, self.COVER - 54, 42, 42)
        self.btn_cover_play.setVisible(False)
        self.btn_cover_play.clicked.connect(lambda: self.play_requested.emit(self.tracks, 0))
        left.addWidget(self.cover)

        total_ms = sum(t["duration"] for t in tracks)
        minutes = max(1, round(total_ms / 60000))
        meta_row = QHBoxLayout()
        lbl_meta = QLabel(tr(lang, "album_meta_line", count=len(tracks), mins=minutes))
        lbl_meta.setObjectName("SectionMeta")
        btn_shuffle = QPushButton(tr(lang, "shuffle_short"))
        btn_shuffle.setObjectName("ShuffleLink")
        btn_shuffle.setIcon(make_icon("shuffle", 14, T.ACCENT_TEXT))
        btn_shuffle.setCursor(Qt.PointingHandCursor)
        btn_shuffle.setFocusPolicy(Qt.NoFocus)
        btn_shuffle.setFlat(True)
        btn_shuffle.clicked.connect(lambda: self.shuffle_requested.emit(self.tracks))
        meta_row.addWidget(lbl_meta)
        meta_row.addStretch()
        meta_row.addWidget(btn_shuffle)
        left.addLayout(meta_row)
        left.addStretch()

        left_wrap = QWidget()
        left_wrap.setFixedWidth(self.COVER)
        left_wrap.setLayout(left)
        root.addWidget(left_wrap, 0, Qt.AlignTop)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(2)

        # Judul dipotong dengan "…" (bukan dibungkus baris): tinggi blok album jadi tetap, sehingga sampul di bawahnya
        # tidak bergeser-geser ketika lebar area berubah (scrollbar muncul, jendela di-resize, potongan berikutnya masuk).
        lbl_title = ElidedLabel(album)
        lbl_title.setObjectName("SectionTitle")
        right.addWidget(lbl_title)

        parts = []
        if show_artist:
            parts.append(artist_name)
        genre = tracks[0]["genre"]
        if genre and genre != "Unknown Genre":
            parts.append(genre)
        year = next((t.get("year", "") for t in tracks if t.get("year")), "")
        if year:
            parts.append(year)
        if parts:
            lbl_sub = QLabel("  •  ".join(parts))
            lbl_sub.setObjectName("SectionSub")
            if show_artist and self._artists:
                lbl_sub.setCursor(Qt.PointingHandCursor)
                tip = (
                    tr(lang, "view_artist_tip", artist=self._artists[0])
                    if len(self._artists) == 1
                    else tr(lang, "select_artist_tip")
                )
                lbl_sub.setToolTip(tip)
                lbl_sub.mouseReleaseEvent = self._on_sub_clicked
            right.addWidget(lbl_sub)

        right.addSpacing(14)
        self.table = FlatTrackTable(tracks)
        self.table.fill(current_path)
        self.table.cellClicked.connect(self._on_cell_clicked)
        self.table.track_context_requested.connect(self.track_context_requested)
        right.addWidget(self.table)
        right.addStretch()
        root.addLayout(right, 1)

    def freeze_height(self):
        """Mengunci tinggi blok sejak dibuat. Tanpa ini tingginya 'mendarat' bertahap lewat beberapa putaran tata letak
        dan sampul album di bawahnya terlihat bergoyang naik-turun. Dipanggil setelah widget berinduk (gaya sudah berlaku)."""
        self.ensurePolished()
        for child in self.findChildren(QWidget):
            child.ensurePolished()
        lay = self.layout()
        if lay is not None:
            lay.activate()
            self.setFixedHeight(max(lay.sizeHint().height(), self.COVER + 36))

    def _on_sub_clicked(self, event):
        if event.button() == Qt.LeftButton and self._artists:
            if len(self._artists) == 1:
                self.artist_selected.emit(self._artists[0])
            else:
                menu = QMenu(self)
                for art in self._artists:
                    act = QAction(make_icon("artist", 14, T.TEXT), art, menu)
                    act.triggered.connect(lambda _=False, a=art: self.artist_selected.emit(a))
                    menu.addAction(act)
                menu.exec(event.globalPosition().toPoint())
            event.accept()

    def eventFilter(self, obj, event):
        if obj is self.cover:
            if event.type() == QEvent.Enter:
                self.cover.set_hover(True)
                self.btn_cover_play.setVisible(True)
            elif event.type() == QEvent.Leave:
                self.cover.set_hover(False)
                self.btn_cover_play.setVisible(False)
            elif event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                self.play_requested.emit(self.tracks, 0)
                return True
        return super().eventFilter(obj, event)

    def dragEnterEvent(self, event):
        if dropped_image_path(event.mimeData()):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        path = dropped_image_path(event.mimeData())
        if path:
            event.acceptProposedAction()
            self.cover_dropped.emit(self.album_key, path)
        else:
            super().dropEvent(event)

    def _show_cover_context_menu(self, pos):
        self.menu_requested.emit(self.album_key, self.cover.mapToGlobal(pos))

    def _on_cell_clicked(self, row: int, _col: int):
        if multi_select_held():   # Ctrl/Shift + klik = memilih beberapa lagu, bukan memutar
            return
        self.play_requested.emit(self.tracks, row)
        self.table.clearSelection()

    def selected_tracks(self) -> list[dict]:
        return self.table.selected_tracks()

    def select_all(self):
        self.table.selectAll()

    def refresh_active(self, current_path: str):
        self.table.fill(current_path)


class ArtistView(QWidget):
    """Halaman split-view ala iTunes untuk Artis & Genre: daftar submenu (kiri) + album & lagu (kanan)."""
    artist_selected = Signal(str)
    artist_link_clicked = Signal(str)
    play_requested = Signal(list, int)
    shuffle_requested = Signal(list)
    album_edit_requested = Signal(object)
    album_delete_requested = Signal(object)
    album_menu_requested = Signal(object, QPoint)
    album_cover_dropped = Signal(object, str)
    artist_menu_requested = Signal(str, QPoint)   # klik kanan pada baris daftar (nama kosong = baris "Semua ...")
    track_context_requested = Signal(dict, QPoint)
    CHUNK = 4

    def __init__(self, all_label: str = "Semua Artis", empty_text: str = "Tidak ada artis atau lagu yang cocok."):
        super().__init__()
        self._lang = "id"
        self._all_label = all_label
        self._empty_text = empty_text
        self._gen = 0
        self._pending: list[tuple[tuple[str, str], str, str, list[dict]]] = []
        self._sections: list[AlbumSection] = []
        self._placeholder: QLabel | None = None
        self._current_path = ""
        self._show_artist = False
        self._restore_scroll = 0
        self._bulk_select = False
        self.avatar_editable = False
        self._albums_sig = None      # sidik jari isi yang sedang tampil: bila sama, tidak dibangun ulang (mencegah sampul berkedip)
        self._list_sig = None

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.list = QListWidget()
        self.list.setObjectName("ArtistList")
        self.list.setFixedWidth(284)
        self.list.setIconSize(QSize(44, 44))
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.currentItemChanged.connect(self._on_item_changed)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._on_list_context)
        outer.addWidget(self.list)

        right = QWidget()
        right_v = QVBoxLayout(right)
        right_v.setContentsMargins(0, 0, 0, 0)
        right_v.setSpacing(0)

        header = QWidget()
        header_v = QVBoxLayout(header)
        header_v.setContentsMargins(32, 6, 32, 0)
        header_v.setSpacing(12)
        self.lbl_title = QLabel(self._all_label)
        self.lbl_title.setObjectName("ArtistTitle")
        line = QFrame()
        line.setObjectName("HLine")
        line.setFixedHeight(1)
        header_v.addWidget(self.lbl_title)
        header_v.addWidget(line)
        right_v.addWidget(header)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setObjectName("GridScroll")
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("GridContainer")
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(32, 0, 32, 24)
        self.content_layout.setSpacing(0)
        self.content_layout.addStretch()
        self.scroll.setWidget(content)
        right_v.addWidget(self.scroll, 1)

        outer.addWidget(right, 1)

    def set_language(self, lang: str, all_label: str, empty_text: str):
        self._lang = lang
        self._all_label = all_label
        self._empty_text = empty_text
        if self._placeholder is not None:
            self._placeholder.setText(empty_text)

    @staticmethod
    def _icon(pix: QPixmap) -> QIcon:
        icon = QIcon()
        for mode in (QIcon.Normal, QIcon.Active, QIcon.Selected):
            icon.addPixmap(pix, mode)
        return icon

    def populate(self, items: list[str], avatars: dict[str, QPixmap], all_avatar: QPixmap, selected: str):
        sig = (
            tuple(items), tuple(avatars[n].cacheKey() for n in items), all_avatar.cacheKey(),
            self._all_label, selected,
        )
        if sig == self._list_sig and self.list.count() == len(items) + 1:
            return                      # daftar identik: biarkan apa adanya agar avatar tidak berkedip
        self._list_sig = sig
        bar = self.list.verticalScrollBar()
        keep = bar.value()
        self.list.blockSignals(True)
        self.list.clear()

        all_item = QListWidgetItem(self._icon(all_avatar), self._all_label)
        all_item.setData(Qt.UserRole, "")
        all_item.setSizeHint(QSize(0, 58))
        self.list.addItem(all_item)
        target = all_item

        for name in items:
            item = QListWidgetItem(self._icon(avatars[name]), name)
            item.setData(Qt.UserRole, name)
            item.setToolTip(name)
            item.setSizeHint(QSize(0, 58))
            self.list.addItem(item)
            if name == selected:
                target = item

        self.list.setCurrentItem(target)
        self.list.blockSignals(False)
        if selected and target is not all_item:
            self.list.scrollToItem(target, QAbstractItemView.PositionAtCenter)
        else:
            bar.setValue(keep)

    def _on_list_context(self, pos):
        if not self.avatar_editable:
            return
        item = self.list.itemAt(pos)
        if item is not None:   # baris "Semua ..." membawa nama kosong
            self.artist_menu_requested.emit(item.data(Qt.UserRole) or "", self.list.viewport().mapToGlobal(pos))

    def _on_item_changed(self, current, _previous):
        if current is not None:
            self.artist_selected.emit(current.data(Qt.UserRole) or "")

    def _clear_sections(self):
        # JANGAN setParent(None): widget yang masih tampil berubah menjadi jendela tingkat atas dan sempat muncul
        # sebagai kotak putih ber-title bar di layar. Cukup sembunyikan lalu hapus, induknya tetap.
        for sec in self._sections:
            self.content_layout.removeWidget(sec)
            sec.hide()
            sec.deleteLater()
        self._sections = []
        if self._placeholder is not None:
            self.content_layout.removeWidget(self._placeholder)
            self._placeholder.hide()
            self._placeholder.deleteLater()
            self._placeholder = None

    def show_albums(self, title: str, groups: list[tuple[tuple[str, str], str, str, list[dict]]],
                    current_path: str, show_artist: bool, reset_scroll: bool):
        sig = (title, show_artist, self._lang, self._groups_signature(groups))
        if sig == self._albums_sig and (self._sections or self._placeholder is not None):
            # Isi identik dengan yang sedang tampil: tidak perlu dibongkar (sampul tidak berkedip).
            self._current_path = current_path
            self.refresh_active(current_path)
            if reset_scroll:
                self.scroll.verticalScrollBar().setValue(0)
            return
        self._albums_sig = sig
        self._gen += 1
        gen = self._gen
        self._restore_scroll = 0 if reset_scroll else self.scroll.verticalScrollBar().value()
        self.lbl_title.setText(title)
        self.scroll.setUpdatesEnabled(False)    # bongkar + potongan pertama tampil sekaligus, tanpa frame kosong di antaranya
        try:
            self._rebuild_first_chunk(groups, gen, current_path, show_artist)
        finally:
            self.scroll.setUpdatesEnabled(True)

    def _rebuild_first_chunk(self, groups, gen: int, current_path: str, show_artist: bool):
        self._clear_sections()
        self._pending = list(groups)
        self._current_path = current_path
        self._show_artist = show_artist

        if not groups:
            self._placeholder = QLabel(self._empty_text)
            self._placeholder.setObjectName("EmptyText")
            self._placeholder.setAlignment(Qt.AlignCenter)
            self._placeholder.setMinimumHeight(160)
            self.content_layout.insertWidget(0, self._placeholder)
            return
        self._build_chunk(gen)          # potongan pertama langsung dibuat, sisanya bertahap

    @staticmethod
    def _groups_signature(groups) -> tuple:
        """Sidik jari ringan atas semua yang memengaruhi tampilan album & tabel lagu."""
        keys = ("path", "title", "artist", "album", "track_no", "duration", "cover_hash", "year", "genre",
                "format", "bitrate", "bit_depth", "sample_rate", "is_favorite")
        out = []
        for alb_key, alb, artist, tracks in groups:
            rows = tuple(
                tuple(t.get(k) for k in keys) + (len(t.get("cover") or b""),) for t in tracks
            )
            out.append((alb_key, alb, artist, rows))
        return tuple(out)

    def _build_chunk(self, gen: int):
        if gen != self._gen:
            return
        for _ in range(self.CHUNK):
            if not self._pending:
                break
            alb_key, alb, artist, tracks = self._pending.pop(0)
            sec = AlbumSection(alb_key, alb, tracks, artist, self._show_artist, self._current_path, lang=self._lang,
                               parent=self.content_layout.parentWidget())
            sec.freeze_height()
            sec.play_requested.connect(self.play_requested)
            sec.shuffle_requested.connect(self.shuffle_requested)
            sec.edit_requested.connect(self.album_edit_requested)
            sec.delete_requested.connect(self.album_delete_requested)
            sec.menu_requested.connect(self.album_menu_requested)
            sec.cover_dropped.connect(self.album_cover_dropped)
            sec.artist_selected.connect(self.artist_link_clicked)
            sec.track_context_requested.connect(self.track_context_requested)
            sec.table.itemSelectionChanged.connect(lambda s=sec: self._on_section_selection(s))
            self.content_layout.insertWidget(self.content_layout.count() - 1, sec)
            self._sections.append(sec)

        self._fit_content()
        if self._pending:
            QTimer.singleShot(0, lambda: self._build_chunk(gen))
        elif self._restore_scroll:
            val = self._restore_scroll
            QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(val))

    def _fit_content(self):
        """Membesarkan widget isi scroll sesuai tinggi blok SEKARANG JUGA, lalu menata. Tanpa ini QScrollArea baru
        membesarkannya di putaran event berikutnya; selama itu blok bertinggi tetap terhimpit/bertumpuk lalu merenggang
        bertahap (sampul terlihat bergoyang), terutama pada kunjungan pertama ke halaman."""
        content = self.content_layout.parentWidget()
        lay = self.content_layout
        need = lay.sizeHint().height()
        width = max(content.width(), self.scroll.viewport().width())
        content.resize(width, max(content.height(), need))
        lay.activate()

    def _on_section_selection(self, sec):
        """Pilihan manual hanya berlaku pada satu album sekaligus (Ctrl+A memilih semuanya)."""
        if self._bulk_select or not sec.table.selectedIndexes():
            return
        for other in self._sections:
            if other is not sec and other.table.selectedIndexes():
                other.table.clearSelection()

    def selected_tracks(self) -> list[dict]:
        out: list[dict] = []
        for sec in self._sections:
            out.extend(sec.selected_tracks())
        return out

    def select_all(self):
        self._bulk_select = True
        try:
            for sec in self._sections:
                sec.select_all()
        finally:
            self._bulk_select = False

    def clear_selection(self):
        for sec in self._sections:
            sec.table.clearSelection()

    def refresh_active(self, current_path: str):
        self._current_path = current_path
        for sec in self._sections:
            sec.refresh_active(current_path)


class AlbumCard(QFrame):
    """Kartu album dengan kunci komposit album_key & dukungan multi-artis interaktif."""
    album_selected = Signal(object)
    album_quick_play = Signal(object)
    album_edit_requested = Signal(object)
    album_delete_requested = Signal(object)
    album_menu_requested = Signal(object, QPoint)   # (album_key, posisi global) -> menu klik kanan ala iTunes
    cover_dropped = Signal(object, str)             # (album_key, jalur gambar) -> ganti sampul lewat seret-lepas
    artist_selected = Signal(str)
    select_requested = Signal(object, bool)   # (album_key, perluas_rentang) — Ctrl = pilih/batal, Shift = rentang

    DEFAULT_CARD_WIDTH = 168
    DEFAULT_COVER_SIZE = 150
    CARD_EXTRA_H = 75  # margin 9+12, spasi 8x2, judul 20, artis 18

    @staticmethod
    def card_height_for(card_width: int) -> int:
        cw = max(124, card_width)
        return max(106, cw - 18) + AlbumCard.CARD_EXTRA_H

    def __init__(
        self,
        album_key: tuple[str, str],
        album_name: str,
        artist_name: str,
        cover_bytes: bytes | None,
        thumb_img: QImage | None = None,
        artists_list: list[str] | None = None,
        lang: str = "id"
    ):
        super().__init__()
        self._lang = lang
        self.album_key = album_key
        self.album_name = album_name
        self._artists_list = artists_list or ([artist_name] if artist_name else [])
        self._cover_bytes = cover_bytes
        self._thumb_img = thumb_img
        self._has_cover = bool(cover_bytes) or (thumb_img is not None and not thumb_img.isNull())
        self._card_width = self.DEFAULT_CARD_WIDTH
        self._cover_size = self.DEFAULT_COVER_SIZE

        self.setFixedSize(self._card_width, self.card_height_for(self._card_width))
        self.setCursor(Qt.PointingHandCursor)
        self.setAcceptDrops(True)
        self.setObjectName("AlbumCard")
        self.setProperty("selected", False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(9, 9, 9, 12)
        layout.setSpacing(8)

        self.cover_box = CoverBox(self._cover_size, radius=10)
        self.cover_box.setContextMenuPolicy(Qt.CustomContextMenu)
        self.cover_box.customContextMenuRequested.connect(self._show_artwork_context_menu)
        self._apply_cover_pixmap(cover_bytes, thumb_img)

        self.btn_hover_play = VectorIconButton(
            "play", size=38, icon_size=15, variant="primary", tooltip=tr(lang, "play_album_tip"), parent=self.cover_box
        )
        self.btn_hover_play.setGeometry(self._cover_size - 48, self._cover_size - 48, 38, 38)
        self.btn_hover_play.setVisible(False)
        # Tombol play muncul dengan fade + naik sedikit saat kursor masuk, dan memudar saat keluar
        self._hovering = False
        self._play_rest = QPoint(self._cover_size - 48, self._cover_size - 48)
        self._play_fx = QGraphicsOpacityEffect(self.btn_hover_play)
        self._play_fx.setOpacity(0.0)
        self.btn_hover_play.setGraphicsEffect(self._play_fx)
        self._play_t = Tween(self, 190, easing=QEasingCurve.Type.OutCubic, on_change=self._apply_play_anim)
        self.btn_hover_play.clicked.connect(lambda: self.album_quick_play.emit(self.album_key))
        layout.addWidget(self.cover_box)

        self.lbl_new = QLabel(tr(lang, "badge_new"), self.cover_box)
        self.lbl_new.setStyleSheet(
            f"background-color: {T.ACCENT}; color: #ffffff; border: 1px solid rgba(255,255,255,90);"
            "border-radius: 9px; padding: 0 7px; font-size: 10px; font-weight: 800;")
        self.lbl_new.setFixedHeight(18)
        self.lbl_new.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.lbl_new.adjustSize()
        self.lbl_new.move(8, 8)
        self.lbl_new.hide()

        self.lbl_album = ElidedLabel(album_name)
        self.lbl_album.setObjectName("CardAlbumTitle")
        self.lbl_album.setFixedHeight(20)
        layout.addWidget(self.lbl_album)

        self.lbl_artist = ArtistLinkLabel(artist_name)
        self.lbl_artist.setObjectName("CardArtistName")
        self.lbl_artist.setFixedHeight(18)
        self._sync_artist_tooltip()
        self.lbl_artist.clicked.connect(self.artist_selected)
        layout.addWidget(self.lbl_artist)

    def _sync_artist_tooltip(self):
        tip = (
            tr(self._lang, "view_artist_tip", artist=self._artists_list[0])
            if len(self._artists_list) == 1
            else tr(self._lang, "select_artist_tip")
        )
        self.lbl_artist.set_artists(self._artists_list, clickable=True, tooltip_text=tip)

    def set_language(self, lang: str):
        self._lang = lang
        self.btn_hover_play.setToolTip(tr(lang, "play_album_tip"))
        self.lbl_new.setText(tr(lang, "badge_new"))
        self.lbl_new.adjustSize()
        self._sync_artist_tooltip()

    def set_new(self, is_new: bool):
        self.lbl_new.setVisible(bool(is_new))

    def set_card_dimensions(self, card_width: int):
        """Menyesuaikan ukuran kartu dan artwork secara dinamis agar mengisi penuh lebar baris."""
        card_width = max(124, card_width)
        cover_size = max(106, card_width - 18)
        if card_width == self._card_width and cover_size == self._cover_size:
            return
        self._card_width = card_width
        self._cover_size = cover_size
        self.setFixedSize(card_width, self.card_height_for(card_width))
        self.cover_box.setFixedSize(cover_size, cover_size)
        btn_size = max(32, min(40, int(cover_size * 0.25)))
        margin = max(8, int(cover_size * 0.065))
        self.btn_hover_play.setFixedSize(btn_size, btn_size)
        self.btn_hover_play.icon_size = max(13, int(btn_size * 0.4))
        self.btn_hover_play.setGeometry(
            cover_size - btn_size - margin,
            cover_size - btn_size - margin,
            btn_size,
            btn_size
        )
        self._play_rest = QPoint(cover_size - btn_size - margin, cover_size - btn_size - margin)
        self._apply_play_anim()
        self._apply_cover_pixmap(self._cover_bytes, self._thumb_img)

    def _apply_play_anim(self):
        """Menerapkan kemajuan animasi tombol play: transparansi dan posisi (naik 8 px saat muncul)."""
        t = clamp01(self._play_t.value())
        self._play_fx.setOpacity(t)
        self.btn_hover_play.move(self._play_rest.x(), self._play_rest.y() + int(round(8 * (1.0 - t))))
        if t <= 0.001 and not self._hovering:
            self.btn_hover_play.setVisible(False)

    def _show_artwork_context_menu(self, pos):
        self.album_menu_requested.emit(self.album_key, self.cover_box.mapToGlobal(pos))

    def dragEnterEvent(self, event):
        if dropped_image_path(event.mimeData()):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        path = dropped_image_path(event.mimeData())
        if path:
            event.acceptProposedAction()
            self.cover_dropped.emit(self.album_key, path)
        else:
            super().dropEvent(event)

    def contextMenuEvent(self, event):
        """Klik kanan di bagian mana pun pada kartu (judul, artis, tepi) membuka menu yang sama."""
        self.album_menu_requested.emit(self.album_key, event.globalPos())
        event.accept()

    def _apply_cover_pixmap(self, cover_bytes: bytes | None, thumb_img: QImage | None):
        size = self._cover_size
        if cover_bytes:
            self.cover_box.set_pixmap(get_rounded_cover(cover_bytes, size, radius=10))
            self._has_cover = True
        elif thumb_img is not None and not thumb_img.isNull():
            self.cover_box.set_pixmap(round_pixmap(QPixmap.fromImage(thumb_img), size, 10))
            self._has_cover = True
        else:
            self.cover_box.set_pixmap(get_rounded_cover(None, size, radius=10))

    def reset_hover(self):
        """Dipanggil saat kartu didaur ulang di grid virtual agar tombol play hover tidak 'menempel'."""
        self._hovering = False
        self._play_t.jump(0.0)
        self.btn_hover_play.setVisible(False)

    def update_metadata_display(
        self,
        new_album_key: tuple[str, str],
        new_album_name: str,
        new_artist_name: str,
        cover_bytes: bytes | None,
        thumb_img: QImage | None = None,
        force_cover: bool = False,
        artists_list: list[str] | None = None
    ):
        self.album_key = new_album_key
        self.album_name = new_album_name
        self._artists_list = artists_list or ([new_artist_name] if new_artist_name else [])
        self.lbl_album.setText(new_album_name)
        self.lbl_artist.setText(new_artist_name)
        self._sync_artist_tooltip()
        if force_cover:
            self._cover_bytes = cover_bytes
            self._thumb_img = thumb_img
            self._has_cover = bool(cover_bytes) or (thumb_img is not None and not thumb_img.isNull())
            self._apply_cover_pixmap(cover_bytes, thumb_img)
        else:
            self.update_cover_if_needed(cover_bytes, thumb_img)

    def update_cover_if_needed(self, cover_bytes: bytes | None, thumb_img: QImage | None = None):
        if not self._has_cover and (cover_bytes or thumb_img is not None):
            self._cover_bytes = cover_bytes
            self._thumb_img = thumb_img
            self._apply_cover_pixmap(cover_bytes, thumb_img)

    def enterEvent(self, event: QEvent):
        self._hovering = True
        self.btn_hover_play.setVisible(True)
        self._play_t.go(1.0)
        self.cover_box.set_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent):
        self._hovering = False
        self._play_t.go(0.0)
        self.cover_box.set_hover(False)
        super().leaveEvent(event)

    def set_selected(self, selected: bool):
        if bool(self.property("selected")) == bool(selected):
            return
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            mods = event.modifiers()
            if mods & Qt.ShiftModifier:
                self.select_requested.emit(self.album_key, True)
            elif mods & Qt.ControlModifier:
                self.select_requested.emit(self.album_key, False)
            else:
                self.album_selected.emit(self.album_key)
        super().mouseReleaseEvent(event)
