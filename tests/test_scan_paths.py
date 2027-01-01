"""Penyeragaman jalur (penyebab daftar lagu ganda), migrasi v2, dan pindai-otomatis-saat-dibuka yang opsional."""
import ntpath
import sqlite3
import types
from pathlib import Path

import qt_stub as shim
from helpers import FakeDB, make_tracks, make_window

COLUMNS = ("path,title,artist,album_artist,album,genre,year,track_no,duration,format,sample_rate,bit_depth,"
           "bitrate,cover_hash,dom_color,mtime,is_favorite")


def windows_paths(app, patch):
    """Membuat normalisasi berperilaku seperti Windows (ntpath) walau tes berjalan di OS lain."""
    patch.set(app, "normalize_path", lambda p, pathmod=ntpath: pathmod.normpath(p) if p else p)
    patch.set(app, "path_key", lambda p, pathmod=ntpath: pathmod.normcase(pathmod.normpath(p)) if p else p)


def use_db(app, patch, folder: Path):
    folder.mkdir(exist_ok=True)
    patch.set(app, "APP_DATA_DIR", folder)
    patch.set(app, "DB_PATH", folder / "library.db")
    patch.set(app, "ensure_storage_dirs", lambda: None)
    return folder / "library.db"


def insert_track(conn, path, title, mtime, fav=0):
    conn.execute(f"INSERT INTO tracks ({COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (path, title, "Doel Sumbang", "", "Top Hits", "Pop", "2007", 1, 250, "M4A", 44100, 16, 0, "", "#241c24", mtime, fav))


def test_normalize_path_unifies_windows_spellings(app):
    variants = ["C:/Users/x/Musik/Album/a.m4a", "C:/Users/x/Musik\\Album\\a.m4a", "C:\\Users\\x\\Musik\\Album\\a.m4a",
                "C:\\Users\\x\\Musik\\.\\Album\\\\a.m4a", "c:/users/X/musik/album/A.M4A"]
    assert len({app.normalize_path(v, ntpath) for v in variants[:4]}) == 1
    assert app.normalize_path(variants[0], ntpath) == "C:\\Users\\x\\Musik\\Album\\a.m4a"
    assert len({app.path_key(v, ntpath) for v in variants}) == 1        # abaikan huruf besar/kecil
    assert app.normalize_path("", ntpath) == ""


def test_migration_v2_merges_the_same_file_written_three_ways(app, patch, tmp_path):
    path = use_db(app, patch, tmp_path / "data")
    app.LibraryDatabase().conn.close()                                   # buat skema, lalu mundurkan ke v1
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 1")
    insert_track(conn, "C:/Musik/Top Hits/a.m4a", "Lama", 10.0, fav=0)             # dari dialog folder
    insert_track(conn, "C:/Musik\\Top Hits\\a.m4a", "Baru", 20.0, fav=1)           # dari penelusuran folder (campuran)
    insert_track(conn, "C:\\Musik\\Top Hits\\a.m4a", "Tertua", 5.0, fav=0)         # bentuk Windows murni
    insert_track(conn, "C:\\Musik\\Top Hits\\b.m4a", "Tunggal", 7.0)
    conn.executemany("INSERT INTO playlists (id, name) VALUES (?, ?)", [(1, "Santai"), (2, "Kerja")])
    conn.executemany("INSERT INTO playlist_tracks (playlist_id, track_path, position) VALUES (?, ?, ?)", [
        (1, "C:/Musik/Top Hits/a.m4a", 3), (1, "C:\\Musik\\Top Hits\\a.m4a", 1), (2, "C:/Musik\\Top Hits\\a.m4a", 0),
        (1, "C:/Musik/Top Hits/b.m4a", 2)])
    conn.executemany("INSERT INTO watched_folders (folder_path) VALUES (?)", [("C:/Musik",), ("C:\\Musik",), ("c:\\musik\\",)])
    conn.commit()
    conn.close()

    windows_paths(app, patch)
    db = app.LibraryDatabase()
    rows = {r["path"]: r for r in db.conn.execute("SELECT * FROM tracks")}
    assert sorted(rows) == ["C:\\Musik\\Top Hits\\a.m4a", "C:\\Musik\\Top Hits\\b.m4a"]
    merged = rows["C:\\Musik\\Top Hits\\a.m4a"]
    assert merged["title"] == "Baru" and merged["is_favorite"] == 1                 # data terbaru dipertahankan, favorit tergabung
    assert db.merged_duplicates == 2
    pl = sorted(tuple(r) for r in db.conn.execute("SELECT playlist_id, track_path, position FROM playlist_tracks"))
    assert pl == [(1, "C:\\Musik\\Top Hits\\a.m4a", 1), (1, "C:\\Musik\\Top Hits\\b.m4a", 2),
                  (2, "C:\\Musik\\Top Hits\\a.m4a", 0)]                              # tanpa entri ganda, posisi terkecil
    assert db.get_watched_folders() == ["C:\\Musik"]
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == app.SCHEMA_VERSION
    assert path.with_name("library.db.bak-v1").exists()                                # cadangan sebelum migrasi
    db.conn.close()


def test_migration_v2_leaves_a_clean_library_untouched(app, patch, tmp_path):
    path = use_db(app, patch, tmp_path / "data")
    app.LibraryDatabase().conn.close()
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 1")
    insert_track(conn, "/musik/a.mp3", "A", 1.0)
    insert_track(conn, "/musik/b.mp3", "B", 2.0)
    conn.commit()
    conn.close()
    db = app.LibraryDatabase()
    assert db.merged_duplicates == 0
    assert sorted(r["path"] for r in db.conn.execute("SELECT path FROM tracks")) == ["/musik/a.mp3", "/musik/b.mp3"]
    db.conn.close()


def test_upsert_and_watched_folders_store_canonical_paths(app, patch, tmp_path):
    use_db(app, patch, tmp_path / "data")
    windows_paths(app, patch)
    db = app.LibraryDatabase()
    row = {"path": "C:/Musik/Top Hits\\a.m4a", "title": "A", "artist": "x", "album": "b", "genre": "g", "year": "2020",
           "track_no": 1, "duration": 100, "format": "M4A"}
    db.upsert_tracks([dict(row)])
    db.upsert_tracks([dict(row, path="C:\\Musik\\Top Hits\\a.m4a", title="A2")])      # penulisan lain = file yang sama
    rows = db.conn.execute("SELECT path, title FROM tracks").fetchall()
    assert [(r["path"], r["title"]) for r in rows] == [("C:\\Musik\\Top Hits\\a.m4a", "A2")]
    db.add_watched_folder("C:/Musik/")
    db.add_watched_folder("C:\\Musik")
    assert db.get_watched_folders() == ["C:\\Musik"]
    db.remove_watched_folder("C:/Musik/")
    assert db.get_watched_folders() == []
    db.conn.close()


def test_scanner_does_not_list_a_file_twice_for_overlapping_or_respelled_folders(app, patch, tmp_path):
    d = tmp_path / "musik"
    (d / "sub").mkdir(parents=True)
    for name in ("a.mp3", "sub/b.mp3"):
        (d / name).write_bytes(b"x")
    patch.set(app, "extract_metadata_worker_safe", lambda p: {"path": p})
    w = app.LibraryScannerWorker([str(d), str(d) + "/./", str(d / "sub" / "..")], {}, is_folder=True, silent=True)
    got = []
    w.batch_ready.connect(got.extend)
    w.run()
    assert sorted(t["path"] for t in got) == [str(d / "a.mp3"), str(d / "sub" / "b.mp3")]


def test_scan_batch_with_another_spelling_updates_instead_of_duplicating(app, tmp_path):
    o = make_window(app, [])
    o.db.get_favorite_paths = lambda paths: set()
    o.db.upsert_tracks = lambda batch: None
    o._scan_error_count, o._scan_dirty = 0, False
    o.scan_refresh_timer = types.SimpleNamespace(isActive=lambda: True)
    base = {"title": "A", "artist": "x", "album": "b", "genre": "g", "year": "", "track_no": 1, "duration": 1, "format": "MP3"}
    app.TheSavePlayer._on_scan_batch_ready(o, [dict(base, path="/musik//a.mp3")])
    app.TheSavePlayer._on_scan_batch_ready(o, [dict(base, path="/musik/./a.mp3", title="A baru")])
    assert [t["path"] for t in o.library] == ["/musik/a.mp3"] and o.library[0]["title"] == "A baru"


# ---------------- Pindai otomatis saat dibuka: opsional, bawaan MATI ----------------
def test_startup_scan_is_off_by_default_and_on_when_enabled(app):
    shim.QTimer.singles.clear()
    o = make_window(app, [])
    o.db.get_watched_folders = lambda: ["/musik"]
    app.TheSavePlayer._maybe_start_startup_scan(o)
    assert shim.QTimer.singles == []                                     # tidak ada setting -> tidak memindai
    o.db.d["auto_scan_on_start"] = "0"
    app.TheSavePlayer._maybe_start_startup_scan(o)
    assert shim.QTimer.singles == []
    o.db.d["auto_scan_on_start"] = "1"
    app.TheSavePlayer._maybe_start_startup_scan(o)
    assert len(shim.QTimer.singles) == 1
    shim.QTimer.singles.clear()
    o.db.get_watched_folders = lambda: []
    app.TheSavePlayer._maybe_start_startup_scan(o)                       # diaktifkan, tapi belum ada folder
    assert shim.QTimer.singles == []


def test_user_notified_when_duplicates_were_merged(app, tmp_path):
    o = make_window(app, make_tracks(tmp_path, 1))
    o.db.merged_duplicates = 0
    app.TheSavePlayer._announce_db_migration(o)
    assert o.shown == []
    o.db.merged_duplicates = 84
    app.TheSavePlayer._announce_db_migration(o)
    assert "84 entri lagu ganda" in o.shown[0]


def test_restore_session_finds_queue_saved_with_another_path_spelling(app, tmp_path):
    tracks = make_tracks(tmp_path, 3)
    o = make_window(app, tracks)
    respelled = [str(tmp_path) + "//./" + Path(t["path"]).name for t in tracks]
    import json
    o.db.d["session_queue"] = json.dumps(respelled)
    o._session = {"volume": 80, "shuffle": False, "repeat": 0, "track": "", "position": 0}
    o.btn_mute = o.btn_shuffle = o.btn_repeat = shim.Anything()
    o.btn_repeat = types.SimpleNamespace(setToolTip=lambda t: None, set_active=lambda v, badge="": None)
    o.side_drawer = shim.Anything()
    app.TheSavePlayer._restore_session(o)
    assert [t["path"] for t in o.play_queue] == [t["path"] for t in tracks]


def test_dialog_and_texts_expose_the_auto_scan_option(app):
    import inspect
    src = inspect.getsource(app.StudioSettingsDialog.__init__)
    assert "chk_auto_scan" in src and "auto_scan_changed.emit" in src and "auto_scan: bool = False" in src
    for lang in ("id", "en"):
        for key in ("chk_auto_scan", "hint_auto_scan", "dup_merged_notice"):
            assert app.tr(lang, key, count=2) != key
