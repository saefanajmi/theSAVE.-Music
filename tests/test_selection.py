"""Pilih banyak (Ctrl/Shift + klik, Ctrl+A), hapus massal, dan perbaikan notifikasi 'lagu tidak ditemukan'."""
import os
import types

import qt_stub as shim
from helpers import FakeDB, make_tracks, make_window


# ---------------- Notifikasi lagu hilang ----------------
def track_row(path, title):
    return {"path": path, "title": title, "artist": "a", "album": "b", "genre": "g", "year": "2020",
            "track_no": 1, "duration": 100, "format": "MP3"}


def test_notice_counts_only_tracks_in_unreachable_locations(app, patch, tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    patch.set(app, "APP_DATA_DIR", folder)
    patch.set(app, "DB_PATH", folder / "library.db")
    patch.set(app, "ensure_storage_dirs", lambda: None)
    music = tmp_path / "musik"
    music.mkdir()
    (music / "ada.mp3").write_bytes(b"x")
    db = app.LibraryDatabase()
    db.upsert_tracks([
        track_row(str(music / "ada.mp3"), "Ada"),
        track_row(str(music / "sudah_dihapus.mp3"), "Dihapus"),                  # folder ada, file tidak ada
        track_row(str(tmp_path / "drive_terlepas" / "album" / "x.mp3"), "Drive"),  # foldernya tidak terjangkau
    ])
    loaded = db.load_all_tracks()
    assert [t["title"] for t in loaded] == ["Ada"]
    assert db.deleted_count == 1 and db.missing_count == 1     # notifikasi hanya untuk yang tak terjangkau
    db.conn.close()


def test_notice_is_silent_when_all_missing_files_were_just_deleted(app, patch, tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    patch.set(app, "APP_DATA_DIR", folder)
    patch.set(app, "DB_PATH", folder / "library.db")
    patch.set(app, "ensure_storage_dirs", lambda: None)
    music = tmp_path / "musik"
    music.mkdir()
    db = app.LibraryDatabase()
    db.upsert_tracks([track_row(str(music / f"{i}.mp3"), f"L{i}") for i in range(195)])
    assert db.load_all_tracks() == [] and db.missing_count == 0 and db.deleted_count == 195
    db.conn.close()


# ---------------- Pemindaian vs penghapusan ----------------
def test_scan_batch_cannot_resurrect_just_deleted_tracks(app, tmp_path):
    tracks = make_tracks(tmp_path, 3)
    o = make_window(app, [])
    upserts = []
    o.db.get_favorite_paths = lambda paths: set()
    o.db.upsert_tracks = lambda batch: upserts.append([t["path"] for t in batch])
    o._scan_error_count, o._scan_dirty = 0, False
    o.scan_refresh_timer = types.SimpleNamespace(isActive=lambda: True)
    o._deleted_paths = {tracks[1]["path"]}
    app.TheSavePlayer._on_scan_batch_ready(o, [dict(t) for t in tracks])
    assert upserts == [[tracks[0]["path"], tracks[2]["path"]]]
    assert {t["path"] for t in o.library} == {tracks[0]["path"], tracks[2]["path"]}
    o._deleted_paths = {tracks[0]["path"]}
    upserts.clear()
    app.TheSavePlayer._on_scan_batch_ready(o, [dict(tracks[0])])
    assert not upserts


def test_user_initiated_scan_clears_tombstones_but_startup_scan_does_not(app, patch):
    created = []

    class FakeWorker:
        def __init__(self, *a, **k): created.append(self)
        def isRunning(self): return False
        def start(self): pass
        def __getattr__(self, name): return types.SimpleNamespace(connect=lambda f: None)

    patch.set(app, "LibraryScannerWorker", FakeWorker)
    o = make_window(app, [])
    o.scanner_worker, o._scanning, o._scan_error_count = None, False, 0
    o.lbl_scan_status = shim.Anything()
    o._update_empty_state = lambda: None
    o._deleted_paths = {"/x/a.mp3"}
    app.TheSavePlayer._start_background_scan(o, ["/m"], True, silent=True)
    assert o._deleted_paths == {"/x/a.mp3"}
    app.TheSavePlayer._start_background_scan(o, ["/m"], True, silent=False)
    assert o._deleted_paths == set() and len(created) == 2


# ---------------- Inti penghapusan ----------------
def removal_window(app, tmp_path, n=5):
    tracks = make_tracks(tmp_path, n)
    o = make_window(app, tracks)
    o.play_queue = list(tracks)
    o.calls, o.deleted = [], []
    o.db.delete_tracks = lambda paths: o.deleted.append(set(paths))
    o._reset_now_playing_dock = lambda: o.calls.append("reset")
    o._rebuild_albums_index_and_cards = lambda *a, **k: o.calls.append("rebuild")
    o.refresh_views = lambda **k: o.calls.append("refresh")
    o._update_empty_state = lambda: o.calls.append("empty")
    o.side_drawer = types.SimpleNamespace(update_queue=lambda q, i: o.calls.append("queue"))
    return o, tracks


def test_remove_tracks_deletes_files_rows_queue_and_sets_tombstones(app, tmp_path):
    o, tracks = removal_window(app, tmp_path)
    paths = {tracks[1]["path"], tracks[3]["path"]}
    failed = app.TheSavePlayer._remove_tracks(o, set(paths), delete_disk=True)
    assert failed == [] and o.deleted == [paths] and o._deleted_paths == paths
    assert all(not os.path.exists(p) for p in paths)
    assert [t["path"] for t in o.library] == [tracks[i]["path"] for i in (0, 2, 4)]
    assert [t["path"] for t in o.play_queue] == [tracks[i]["path"] for i in (0, 2, 4)]
    assert not (paths & set(o.track_by_path)) and not (paths & o.existing_paths)
    assert o.calls == ["rebuild", "refresh", "empty", "queue"]


def test_remove_tracks_keeps_files_when_only_removing_from_library(app, tmp_path):
    o, tracks = removal_window(app, tmp_path)
    app.TheSavePlayer._remove_tracks(o, {tracks[0]["path"]}, delete_disk=False)
    assert os.path.exists(tracks[0]["path"]) and tracks[0]["path"] not in o.track_by_path


def test_remove_current_track_stops_and_releases_the_file(app, tmp_path):
    o, tracks = removal_window(app, tmp_path)
    o.current_track_path = tracks[2]["path"]
    app.TheSavePlayer._remove_tracks(o, {tracks[2]["path"]}, delete_disk=True)
    assert o.calls[0] == "reset" and o.player.calls[-1][0] == "src"     # sumber dilepas sebelum file dihapus
    assert o.current_index == -1


def test_remove_tracks_reports_files_that_could_not_be_deleted(app, patch, tmp_path):
    o, tracks = removal_window(app, tmp_path)
    real_remove = os.remove

    def flaky(p):
        if p.endswith("t1.mp3"):
            raise PermissionError("dikunci")
        real_remove(p)

    patch.set(os, "remove", flaky)
    failed = app.TheSavePlayer._remove_tracks(o, {tracks[1]["path"], tracks[2]["path"]}, delete_disk=True)
    assert failed == ["t1.mp3"] and not os.path.exists(tracks[2]["path"])


# ---------------- Hapus banyak lagu / album ----------------
class FakeDialog:
    accept, disk, created = True, True, []

    def __init__(self, title, desc, parent=None, lang="id"):
        FakeDialog.created.append((title, desc))

    def exec(self): return 1 if FakeDialog.accept else 0
    def delete_from_disk(self): return FakeDialog.disk


def patch_dialog(app, patch, accept=True, disk=True):
    FakeDialog.accept, FakeDialog.disk, FakeDialog.created = accept, disk, []
    patch.set(app, "DeleteConfirmDialog", FakeDialog)
    patch.set(app, "QDialog", types.SimpleNamespace(Accepted=1))


def test_delete_many_tracks_asks_once_and_removes_all(app, patch, tmp_path):
    patch_dialog(app, patch)
    o, tracks = removal_window(app, tmp_path)
    removed = []
    o._remove_tracks = lambda paths, disk: removed.append((set(paths), disk)) or []
    o._clear_all_selection = lambda: o.calls.append("clear")
    app.TheSavePlayer._delete_tracks(o, tracks[:3])
    assert len(FakeDialog.created) == 1 and "3 lagu" in FakeDialog.created[0][0]
    assert removed == [({t["path"] for t in tracks[:3]}, True)] and "clear" in o.calls


def test_cancelled_confirmation_deletes_nothing(app, patch, tmp_path):
    patch_dialog(app, patch, accept=False)
    o, tracks = removal_window(app, tmp_path)
    o._remove_tracks = lambda *a: (_ for _ in ()).throw(AssertionError("tidak boleh menghapus"))
    app.TheSavePlayer._delete_tracks(o, tracks[:3])


def test_single_selection_uses_the_single_track_dialog(app, tmp_path):
    o, tracks = removal_window(app, tmp_path)
    seen = []
    o._delete_single_track = lambda t: seen.append(t)
    app.TheSavePlayer._delete_tracks(o, [tracks[0]])
    assert seen == [tracks[0]]


def album_window(app, tmp_path):
    tracks = make_tracks(tmp_path, 6)
    for i, t in enumerate(tracks):
        t["album"] = f"Album {i // 2}"
        t["track_no"] = i
    o = make_window(app, tracks)
    o.play_queue = list(tracks)
    o.albums_index = {}
    for t in tracks:
        o.albums_index.setdefault(app.get_track_album_key(t), []).append(t)
    o.visible_album_keys = list(o.albums_index)
    o.calls = []
    o._remove_tracks = lambda paths, disk: o.calls.append(("remove", set(paths))) or []
    o.stack = types.SimpleNamespace(currentIndex=lambda: 0)
    o._active_cards = {}
    o._opened_album_key = None
    return o, tracks


def test_delete_albums_removes_every_track_of_every_selected_album(app, patch, tmp_path):
    patch_dialog(app, patch)
    o, tracks = album_window(app, tmp_path)
    keys = o.visible_album_keys[:2]
    o._selected_albums = set(keys)
    app.TheSavePlayer._delete_albums(o, keys)
    assert FakeDialog.created[0][0].startswith("Hapus 2 album")
    assert "4 lagu" in FakeDialog.created[0][1]
    assert o.calls == [("remove", {t["path"] for t in tracks[:4]})] and not o._selected_albums


def test_context_delete_on_selected_album_deletes_the_whole_selection(app, tmp_path):
    o, _ = album_window(app, tmp_path)
    o._selected_albums = set(o.visible_album_keys[:2])
    seen = []
    o._delete_albums = lambda keys: seen.append(sorted(keys))
    app.TheSavePlayer._delete_album(o, o.visible_album_keys[0])
    assert seen == [sorted(o._selected_albums)]


# ---------------- Pilih album (Ctrl/Shift + klik, Ctrl+A) ----------------
class Card:
    def __init__(self): self.selected = None
    def set_selected(self, v): self.selected = v


def test_ctrl_click_toggles_and_shift_click_selects_a_range(app, tmp_path):
    o, _ = album_window(app, tmp_path)
    o.visible_album_keys = [("a", str(i)) for i in range(6)]
    o._active_cards = {k: Card() for k in o.visible_album_keys}
    o._album_anchor, o._selected_albums = None, set()
    o._announce_selection = lambda: None
    W = app.TheSavePlayer
    W._on_album_select_requested(o, ("a", "1"), False)
    W._on_album_select_requested(o, ("a", "3"), False)
    assert o._selected_albums == {("a", "1"), ("a", "3")}
    W._on_album_select_requested(o, ("a", "1"), False)                  # Ctrl+klik lagi = batal pilih
    assert o._selected_albums == {("a", "3")} and o._album_anchor == ("a", "1")
    W._on_album_select_requested(o, ("a", "5"), True)                   # Shift+klik: rentang dari jangkar
    assert o._selected_albums == {("a", str(i)) for i in (1, 2, 3, 4, 5)} | {("a", "3")}
    assert o._active_cards[("a", "2")].selected is True and o._active_cards[("a", "0")].selected is False


def test_ctrl_a_selects_all_albums_on_albums_page(app, tmp_path):
    o, _ = album_window(app, tmp_path)
    o._typing_in_text_field = lambda: False
    o._announce_selection = lambda: None
    o._selected_albums, o._album_anchor = set(), None
    app.TheSavePlayer._select_all_in_view(o)
    assert o._selected_albums == set(o.visible_album_keys)


def test_album_card_emits_selection_instead_of_opening_when_modifier_held(app):
    card = app.AlbumCard.__new__(app.AlbumCard)
    card.album_key = ("a", "b")
    events = []
    card.album_selected.connect(lambda k: events.append(("open", k)))
    card.select_requested.connect(lambda k, ext: events.append(("select", k, ext)))
    app.Qt.LeftButton, app.Qt.ShiftModifier, app.Qt.ControlModifier  # konstanta stub berbeda-beda

    def release(mods):
        card.mouseReleaseEvent(types.SimpleNamespace(button=lambda: app.Qt.LeftButton, modifiers=lambda: mods))

    release(app.Qt.NoModifier)
    release(app.Qt.ControlModifier)
    release(app.Qt.ShiftModifier)
    assert events == [("open", ("a", "b")), ("select", ("a", "b"), False), ("select", ("a", "b"), True)]


# ---------------- Pilih lagu ----------------
class FakeTable:
    def __init__(self, rows=()): self.rows, self.cleared, self.all = list(rows), 0, 0
    def selectedIndexes(self): return [types.SimpleNamespace(row=lambda r=r: r) for r in self.rows]
    def clearSelection(self): self.cleared += 1; self.rows = []
    def selectAll(self): self.all += 1


def test_selected_tracks_follow_the_active_page(app, tmp_path):
    tracks = make_tracks(tmp_path, 5)
    o = make_window(app, tracks)
    o._current_table_tracks, o._opened_album_tracks = tracks, tracks[::-1]
    o.table, o.album_tracks_table = FakeTable([3, 1, 1]), FakeTable([0])
    o.artist_view = types.SimpleNamespace(selected_tracks=lambda: ["artis"])
    o.genre_view = types.SimpleNamespace(selected_tracks=lambda: ["genre"])
    pages = {0: [], 1: [tracks[1], tracks[3]], 2: [tracks[4]], 3: ["artis"], 4: ["genre"]}
    for page, expected in pages.items():
        o.stack = types.SimpleNamespace(currentIndex=lambda p=page: p)
        assert app.TheSavePlayer._selected_tracks(o) == expected


def test_ctrl_a_selects_rows_on_each_page_and_text_in_search_box(app, tmp_path):
    o = make_window(app, make_tracks(tmp_path, 3))
    o.table, o.album_tracks_table = FakeTable(), FakeTable()
    o.artist_view = types.SimpleNamespace(select_all=lambda: o.shown.append("artis"))
    o.genre_view = types.SimpleNamespace(select_all=lambda: o.shown.append("genre"))
    o._announce_selection = lambda: None
    o._typing_in_text_field = lambda: False
    for page in (1, 2, 3, 4):
        o.stack = types.SimpleNamespace(currentIndex=lambda p=page: p)
        app.TheSavePlayer._select_all_in_view(o)
    assert o.table.all == 1 and o.album_tracks_table.all == 1 and o.shown == ["artis", "genre"]

    class Edit(shim.Anything):
        selected = 0
        def selectAll(self): Edit.selected += 1

    o._typing_in_text_field = lambda: True
    o.focusWidget = lambda: Edit()
    o.table.all = 0
    app.TheSavePlayer._select_all_in_view(o)
    assert Edit.selected == 1 and o.table.all == 0                  # Ctrl+A di kolom pencarian tidak memilih lagu


def test_delete_key_deletes_selection_but_not_while_typing(app, tmp_path):
    tracks = make_tracks(tmp_path, 4)
    o = make_window(app, tracks)
    o._current_table_tracks = tracks
    o.table = FakeTable([0, 2])
    o.stack = types.SimpleNamespace(currentIndex=lambda: 1)
    seen = []
    o._delete_tracks = lambda t: seen.append([x["title"] for x in t])
    o._typing_in_text_field = lambda: True
    app.TheSavePlayer._delete_selection(o)
    assert seen == []
    o._typing_in_text_field = lambda: False
    app.TheSavePlayer._delete_selection(o)
    assert seen == [["T0", "T2"]]
    o.stack = types.SimpleNamespace(currentIndex=lambda: 0)
    o._selected_albums = {("x", "y")}
    albums = []
    o._delete_albums = lambda k: albums.append(k)
    app.TheSavePlayer._delete_selection(o)
    assert albums == [[("x", "y")]]


def test_ctrl_shift_click_selects_instead_of_playing(app, patch, tmp_path):
    tracks = make_tracks(tmp_path, 3)
    o = make_window(app, tracks)
    o._current_table_tracks = tracks
    o.table = FakeTable()
    o._opened_album_tracks = tracks
    o.album_tracks_table = FakeTable()
    played = []
    o._start_playback_from_list = lambda lst, i: played.append(i)
    patch.set(app, "multi_select_held", lambda: True)
    app.TheSavePlayer._on_table_clicked(o, 1, 0)
    app.TheSavePlayer._on_album_track_clicked(o, 2, 0)
    assert played == []
    patch.set(app, "multi_select_held", lambda: False)
    app.TheSavePlayer._on_table_clicked(o, 1, 0)
    assert played == [1] and o.table.cleared == 1


def test_context_menu_on_multi_selection_opens_multi_menu(app, tmp_path):
    tracks = make_tracks(tmp_path, 4)
    o = make_window(app, tracks)
    o._selected_tracks = lambda: [tracks[0], tracks[2]]
    seen = []
    o._show_multi_track_menu = lambda sel, pos, pl: seen.append((len(sel), pl))
    app.TheSavePlayer._show_track_context_menu(o, tracks[2], None, in_playlist_id=7)
    assert seen == [(2, 7)]


def test_multi_menu_actions(app, tmp_path):
    tracks = make_tracks(tmp_path, 3)
    o = make_window(app, tracks)
    o.db.get_playlists = lambda: [(1, "Favoritku")]
    added, queued, deleted = [], [], []
    o.db.add_tracks_to_playlist = lambda pid, paths: added.append((pid, paths))
    o._enqueue_add_to_end = lambda t: queued.append(t["title"])
    o._delete_tracks = lambda t: deleted.append(len(t))
    actions = []

    class Menu:
        def __init__(self, *a): self.items = []
        def addAction(self, act): actions.append(act); self.items.append(act)
        def addMenu(self, m): pass
        def addSeparator(self): pass
        def setIcon(self, i): pass
        def exec(self, pos): pass

    class Action:
        def __init__(self, *args):
            self.text = args[-2] if len(args) == 3 else args[0]
            self.triggered = types.SimpleNamespace(connect=lambda f: setattr(self, "fn", f))

    patcher = qt_patch = None
    import qt_stub
    p = qt_stub.Patcher()
    try:
        p.set(app, "QMenu", Menu)
        p.set(app, "QAction", Action)
        app.TheSavePlayer._show_multi_track_menu(o, tracks[:2], None, in_playlist_id=None)
    finally:
        p.undo()
    texts = [a.text for a in actions]
    assert texts == ["Tambahkan 2 Lagu ke Antrean", "Favoritku", "Hapus 2 Lagu"]
    actions[0].fn(); actions[1].fn(); actions[2].fn()
    assert queued == ["T0", "T1"] and added == [(1, [tracks[0]["path"], tracks[1]["path"]])] and deleted == [2]


def test_flat_track_table_and_artist_view_selection_helpers(app):
    tracks = [{"title": str(i)} for i in range(4)]
    table = app.FlatTrackTable.__new__(app.FlatTrackTable)
    table.tracks = tracks
    table.selectedIndexes = lambda: [types.SimpleNamespace(row=lambda r=r: r) for r in (2, 0, 2, 9)]
    assert [t["title"] for t in app.FlatTrackTable.selected_tracks(table)] == ["0", "2"]

    class Sec:
        def __init__(self, rows): self.table = FakeTable(rows); self.tracks = rows
        def selected_tracks(self): return list(self.table.rows)
        def select_all(self): self.table.rows = [9, 9]
    view = app.ArtistView.__new__(app.ArtistView)
    a, b = Sec([1]), Sec([2])
    view._sections, view._bulk_select = [a, b], False
    assert app.ArtistView.selected_tracks(view) == [1, 2]
    app.ArtistView._on_section_selection(view, b)             # memilih di album B membatalkan pilihan manual di A
    assert a.table.cleared == 1 and b.table.cleared == 0
    a.table.rows = [1]
    app.ArtistView.select_all(view)                           # Ctrl+A: semua album sekaligus, tidak saling batal
    assert a.table.rows == [9, 9] and b.table.rows == [9, 9] and view._bulk_select is False


def test_escape_clears_selection_and_leaves_fullscreen_first(app, tmp_path):
    o = make_window(app, make_tracks(tmp_path, 2))
    o._selected_albums, o._album_anchor = {("a", "b")}, ("a", "b")
    o._active_cards = {}
    o.table, o.album_tracks_table = FakeTable([1]), FakeTable([1])
    o.artist_view = types.SimpleNamespace(clear_selection=lambda: o.shown.append("artis"))
    o.genre_view = types.SimpleNamespace(clear_selection=lambda: o.shown.append("genre"))
    state = {"full": True}
    o.isFullScreen = lambda: state["full"]
    o._exit_fullscreen_if_active = lambda: state.update(full=False)
    app.TheSavePlayer._on_escape(o)
    assert state["full"] is False and o._selected_albums == {("a", "b")}      # Esc pertama: keluar layar penuh saja
    app.TheSavePlayer._on_escape(o)
    assert not o._selected_albums and o.table.cleared == 1 and o.shown == ["artis", "genre"]


def test_new_texts_exist_in_both_languages(app):
    for lang in ("id", "en"):
        for key in ("sel_albums_hint", "sel_tracks_hint", "del_tracks_title", "del_tracks_desc", "del_albums_title",
                    "del_albums_desc", "ctx_multi_queue", "ctx_multi_remove_playlist", "ctx_multi_delete"):
            assert app.tr(lang, key, count=3, app="theSAVE") != key
