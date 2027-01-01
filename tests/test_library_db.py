import os
import sqlite3
from pathlib import Path

LEGACY_SCHEMA = (
    "CREATE TABLE tracks (path TEXT PRIMARY KEY, title TEXT, artist TEXT, album TEXT, genre TEXT, year TEXT, "
    "track_no INTEGER, duration INTEGER, format TEXT, sample_rate INTEGER, bit_depth INTEGER, bitrate INTEGER, "
    "cover_hash TEXT, dom_color TEXT, mtime REAL, is_favorite INTEGER DEFAULT 0);"
)


def use_db(app, patch, folder: Path):
    folder.mkdir(exist_ok=True)
    patch.set(app, "APP_DATA_DIR", folder)
    patch.set(app, "DB_PATH", folder / "library.db")
    patch.set(app, "ensure_storage_dirs", lambda: None)
    return folder / "library.db"


def version(conn):
    return conn.execute("PRAGMA user_version").fetchone()[0]


def test_migrates_legacy_db_keeping_data_and_making_backup(app, patch, tmp_path):
    path = use_db(app, patch, tmp_path / "legacy")
    c = sqlite3.connect(path)
    c.executescript(LEGACY_SCHEMA)
    c.execute("INSERT INTO tracks(path,title) VALUES('/x/a.mp3','Lagu A')")
    c.commit()
    c.close()
    db = app.LibraryDatabase()
    cols = {r[1] for r in db.conn.execute("PRAGMA table_info(tracks)")}
    assert "album_artist" in cols and version(db.conn) == app.SCHEMA_VERSION
    assert db.conn.execute("SELECT title FROM tracks").fetchone()[0] == "Lagu A"
    bak = path.with_name("library.db.bak-v0")
    assert bak.exists()
    bc = sqlite3.connect(bak)
    assert "album_artist" not in {r[1] for r in bc.execute("PRAGMA table_info(tracks)")}
    assert bc.execute("SELECT title FROM tracks").fetchone()[0] == "Lagu A"
    bc.close()
    db.conn.close()


def test_reopen_does_not_migrate_or_back_up_again(app, patch, tmp_path):
    path = use_db(app, patch, tmp_path / "reopen")
    c = sqlite3.connect(path)
    c.executescript(LEGACY_SCHEMA)
    c.commit()
    c.close()
    app.LibraryDatabase().conn.close()
    os.remove(path.with_name("library.db.bak-v0"))
    app.LibraryDatabase().conn.close()
    assert not path.with_name("library.db.bak-v0").exists()


def test_fresh_install_has_version_and_no_backup(app, patch, tmp_path):
    path = use_db(app, patch, tmp_path / "fresh")
    db = app.LibraryDatabase()
    assert version(db.conn) == app.SCHEMA_VERSION and not list(path.parent.glob("*.bak*"))
    db.conn.close()


def test_newer_schema_is_left_untouched(app, patch, tmp_path):
    path = use_db(app, patch, tmp_path / "newer")
    c = sqlite3.connect(path)
    c.execute("PRAGMA user_version = 7")
    c.execute("CREATE TABLE tracks(path TEXT PRIMARY KEY, title TEXT)")
    c.commit()
    c.close()
    db = app.LibraryDatabase()
    assert db.schema_too_new and version(db.conn) == 7
    db.conn.close()


def test_failed_migration_rolls_back(app, patch, tmp_path):
    path = use_db(app, patch, tmp_path / "fail")

    def boom(self):
        raise sqlite3.OperationalError("simulasi gagal")

    patch.set(app.LibraryDatabase, "_migrate_to_v1", boom)
    try:
        app.LibraryDatabase()
    except sqlite3.OperationalError:
        pass
    else:
        raise AssertionError("migrasi yang gagal harus melempar error")
    c = sqlite3.connect(path)
    assert version(c) == 0
    c.close()


def test_dislike_love_and_artist_photo_storage(app, patch, tmp_path):
    use_db(app, patch, tmp_path / "rating")
    db = app.LibraryDatabase()
    assert db.get_disliked_paths() == set() and db.get_artist_photos() == {}

    db.set_disliked(["/m/a.mp3", "/m/b.mp3"], True)
    db.set_disliked(["/m/a.mp3"], False)
    assert db.get_disliked_paths() == {"/m/b.mp3"}

    db.set_artist_photo("Artis", "x.png")
    db.set_artist_photo("Artis", "y.png")            # timpa, bukan duplikat
    assert db.get_artist_photos() == {"Artis": "y.png"}
    db.remove_artist_photo("Artis")
    assert db.get_artist_photos() == {}

    db.delete_tracks({"/m/b.mp3"})                   # menghapus lagu juga membersihkan tanda "Tidak Suka"
    assert db.get_disliked_paths() == set()
    db.conn.close()


def test_new_install_flag_and_initial_language(app, patch, tmp_path):
    use_db(app, patch, tmp_path / "baru")
    first = app.LibraryDatabase()
    assert first.is_new_install() is True                 # berkas database baru dibuat pada pembukaan ini
    first.conn.close()
    second = app.LibraryDatabase()
    assert second.is_new_install() is False               # pembukaan berikutnya: sudah ada
    second.conn.close()
    il = __import__("sys").modules["thesave.i18n"].initial_language
    assert il("", True) == "en" and il("", False) == "id"          # baru -> Inggris; instalasi lama tanpa pilihan -> Indonesia
    assert il("id", True) == "id" and il("en", False) == "en"      # pilihan tersimpan selalu menang
    assert il("xx", True) == "en"
