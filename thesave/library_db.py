"""Database pustaka (SQLite) dengan skema berversi (PRAGMA user_version) dan migrasi."""

import os
import sqlite3
import threading
from pathlib import Path

from PySide6.QtGui import QColor

from .config import normalize_path, path_key
from .config import DB_PATH, SCHEMA_VERSION, ensure_storage_dirs, logger
from .tags import real_mp4_bitrate


ROOT_CHECK_TIMEOUT_SEC = 8.0   # cukup untuk HDD yang baru bangun dari tidur


class _DiskIndex:
    """Pengecekan keberadaan file yang hemat akses disk, dipakai saat memuat pustaka sebelum jendela tampil.

    Drive/share diperiksa sekali (dengan batas waktu) dan tiap folder dibaca sekali. Tanpa ini, drive atau NAS yang
    terputus membuat SETIAP lagu menunggu timeout Windows sendiri-sendiri."""

    def __init__(self):
        self._roots: dict[str, bool] = {}
        self._dirs: dict[str, set[str] | None] = {}   # None = folder tidak terjangkau

    def _root_ok(self, path: str) -> bool:
        root = os.path.splitdrive(path)[0] + os.sep
        if root not in self._roots:
            found = []
            probe = threading.Thread(target=lambda: found.append(os.path.isdir(root)), daemon=True)
            probe.start()
            probe.join(ROOT_CHECK_TIMEOUT_SEC)
            self._roots[root] = bool(found and found[0])
            if not self._roots[root]:
                logger.warning("Drive/lokasi tidak merespons, lagu di dalamnya dilewati: %s", root)
        return self._roots[root]

    def _names(self, folder: str) -> set[str] | None:
        if folder not in self._dirs:
            try:
                with os.scandir(folder or ".") as entries:
                    self._dirs[folder] = {os.path.normcase(e.name) for e in entries}
            except PermissionError:
                self._dirs[folder] = set()   # tidak boleh didaftar: periksa per file
            except OSError:
                self._dirs[folder] = None
        return self._dirs[folder]

    def exists(self, path: str) -> bool:
        if not self._root_ok(path):
            return False
        folder, name = os.path.split(path)
        names = self._names(folder)
        if names is None:
            return False
        # Cadangan os.path.exists: hanya untuk nama yang tidak ada di daftar (mis. beda huruf/Unicode).
        return os.path.normcase(name) in names or os.path.exists(path)

    def folder_reachable(self, path: str) -> bool:
        return self._root_ok(path) and self._names(os.path.dirname(path)) is not None


# =========================================================
# PENYIMPANAN PUSTAKA OTOMATIS (SQLite)
# =========================================================
class LibraryDatabase:
    """Mengelola penyimpanan permanen pustaka, folder terdaftar, lagu disukai, playlist, dan pengaturan."""

    def __init__(self):
        ensure_storage_dirs()
        self._preexisting = DB_PATH.exists() and DB_PATH.stat().st_size > 0
        self.schema_too_new = False
        self.conn = sqlite3.connect(str(DB_PATH))
        self.conn.row_factory = sqlite3.Row
        self.missing_count = 0   # lagu yang foldernya tak terjangkau (drive/NAS terlepas): pantas diberi tahu
        self.deleted_count = 0   # lagu yang filenya hilang padahal foldernya ada (dihapus): tidak perlu notifikasi
        self.merged_duplicates = 0   # entri ganda (jalur sama, penulisan berbeda) yang digabung oleh migrasi v2
        self._init_schema()

    def is_new_install(self) -> bool:
        """True bila berkas database belum ada sebelum aplikasi dibuka kali ini (pertama kali dijalankan)."""
        return not self._preexisting

    def _init_schema(self):
        cur = self.conn.cursor()
        cur.executescript("""
            CREATE TABLE IF NOT EXISTS tracks (
                path TEXT PRIMARY KEY,
                title TEXT,
                artist TEXT,
                album_artist TEXT DEFAULT '',
                album TEXT,
                genre TEXT,
                year TEXT,
                track_no INTEGER,
                duration INTEGER,
                format TEXT,
                sample_rate INTEGER,
                bit_depth INTEGER,
                bitrate INTEGER,
                cover_hash TEXT,
                dom_color TEXT,
                mtime REAL,
                is_favorite INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS watched_folders (
                folder_path TEXT PRIMARY KEY
            );
            CREATE TABLE IF NOT EXISTS playlists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL
            );
            CREATE TABLE IF NOT EXISTS playlist_tracks (
                playlist_id INTEGER,
                track_path TEXT,
                position INTEGER,
                PRIMARY KEY (playlist_id, track_path),
                FOREIGN KEY (playlist_id) REFERENCES playlists(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            CREATE TABLE IF NOT EXISTS disliked_tracks (
                path TEXT PRIMARY KEY
            );
            CREATE TABLE IF NOT EXISTS new_tracks (
                path TEXT PRIMARY KEY
            );
            CREATE TABLE IF NOT EXISTS artist_photos (
                artist TEXT PRIMARY KEY,
                file TEXT NOT NULL
            );
        """)
        self.conn.commit()
        self._migrate()

    # --- Migrasi skema berversi (PRAGMA user_version) ---
    def _schema_version(self) -> int:
        return int(self.conn.execute("PRAGMA user_version").fetchone()[0])

    def _migrate_to_v1(self):
        # v1: kolom album_artist (DB lama dibuat tanpa kolom ini).
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(tracks)").fetchall()}
        if "album_artist" not in cols:
            self.conn.execute("ALTER TABLE tracks ADD COLUMN album_artist TEXT DEFAULT ''")

    def _migrate_to_v2(self):
        """v2: seragamkan penulisan jalur lalu gabungkan lagu ganda. Penyebab ganda: file yang sama tersimpan sebagai
        'C:/Musik/a.mp3', 'C:/Musik\\a.mp3' dan 'C:\\Musik\\a.mp3' (pemisah berbeda dari dialog folder, seret-lepas, dan
        penelusuran folder). Favorit digabung; playlist dipindahkan ke jalur baku tanpa entri ganda."""
        conn = self.conn
        rows = conn.execute("SELECT * FROM tracks").fetchall()
        columns = [d[0] for d in conn.execute("SELECT * FROM tracks LIMIT 0").description]
        groups: dict[str, list] = {}
        for r in rows:
            groups.setdefault(path_key(r["path"]), []).append(r)

        path_map: dict[str, str] = {}
        merged = 0
        for members in groups.values():
            members.sort(key=lambda r: r["mtime"] or 0.0, reverse=True)
            keeper = members[0]
            canonical = normalize_path(keeper["path"])
            favorite = 1 if any(r["is_favorite"] for r in members) else 0
            for r in members:
                path_map[r["path"]] = canonical
            if len(members) == 1 and keeper["path"] == canonical:
                continue
            merged += len(members) - 1
            conn.executemany("DELETE FROM tracks WHERE path = ?", [(r["path"],) for r in members])
            values = {col: keeper[col] for col in columns}
            values["path"], values["is_favorite"] = canonical, favorite
            conn.execute(
                f"INSERT OR REPLACE INTO tracks ({','.join(columns)}) VALUES ({','.join('?' * len(columns))})",
                [values[col] for col in columns],
            )

        playlist_rows = conn.execute("SELECT playlist_id, track_path, position FROM playlist_tracks").fetchall()
        merged_pl: dict[tuple, int] = {}
        pl_changed = False
        for r in playlist_rows:
            canonical = path_map.get(r["track_path"]) or normalize_path(r["track_path"])
            pl_changed = pl_changed or canonical != r["track_path"]
            key = (r["playlist_id"], canonical)
            pos = r["position"] if r["position"] is not None else 0
            if key not in merged_pl or pos < merged_pl[key]:
                merged_pl[key] = pos
        if pl_changed or len(merged_pl) != len(playlist_rows):
            conn.execute("DELETE FROM playlist_tracks")
            conn.executemany(
                "INSERT INTO playlist_tracks (playlist_id, track_path, position) VALUES (?, ?, ?)",
                [(pid, p, pos) for (pid, p), pos in merged_pl.items()],
            )

        folders = [r[0] for r in conn.execute("SELECT folder_path FROM watched_folders").fetchall()]
        canonical_folders: dict[str, str] = {}
        for f in folders:
            canonical_folders.setdefault(path_key(f), normalize_path(f))
        if sorted(canonical_folders.values()) != sorted(folders):
            conn.execute("DELETE FROM watched_folders")
            conn.executemany("INSERT INTO watched_folders (folder_path) VALUES (?)",
                             [(f,) for f in canonical_folders.values()])

        self.merged_duplicates = merged
        logger.info("Migrasi v2: %d entri lagu ganda digabung, jalur diseragamkan.", merged)

    def _backup_before_migration(self, from_version: int):
        if not self._preexisting:
            return
        bak_path = DB_PATH.with_name(f"{DB_PATH.name}.bak-v{from_version}")
        try:
            dst = sqlite3.connect(str(bak_path))
            try:
                self.conn.backup(dst)
            finally:
                dst.close()
            logger.info("Cadangan database sebelum migrasi: %s", bak_path)
        except Exception:
            logger.warning("Gagal membuat cadangan database sebelum migrasi", exc_info=True)

    def _migrate(self):
        version = self._schema_version()
        if version > SCHEMA_VERSION:
            # DB dibuat versi aplikasi yang lebih baru: jangan diubah/diturunkan.
            logger.warning("Skema database v%d lebih baru dari aplikasi (v%d); tidak dimigrasi.", version, SCHEMA_VERSION)
            self.schema_too_new = True
            return
        if version == SCHEMA_VERSION:
            return
        self._backup_before_migration(version)
        steps = {1: self._migrate_to_v1, 2: self._migrate_to_v2}
        for target in range(version + 1, SCHEMA_VERSION + 1):
            try:
                self.conn.execute("BEGIN")
                steps[target]()
                self.conn.execute(f"PRAGMA user_version = {target}")
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                logger.error("Migrasi database ke v%d gagal", target, exc_info=True)
                raise
        logger.info("Skema database dimigrasi dari v%d ke v%d", version, SCHEMA_VERSION)

    def _refresh_mp4_bitrates(self):
        """Sekali saja: ganti bitrate target (header) pada lagu M4A lama dengan bitrate sebenarnya."""
        if self.conn.execute("SELECT 1 FROM settings WHERE key = 'mp4_real_bitrate'").fetchone():
            return
        rows = self.conn.execute(
            "SELECT path, duration FROM tracks WHERE upper(format) IN ('M4A', 'ALAC')").fetchall()
        updates = []
        for r in rows:
            if os.path.exists(r["path"]):
                rate = real_mp4_bitrate(r["path"], r["duration"] or 0)
                if rate:
                    updates.append((rate, r["path"]))
        self.conn.executemany("UPDATE tracks SET bitrate = ? WHERE path = ?", updates)
        self.conn.execute("INSERT INTO settings (key, value) VALUES ('mp4_real_bitrate', '1')")
        self.conn.commit()

    def load_all_tracks(self) -> list[dict]:
        self._refresh_mp4_bitrates()
        cur = self.conn.cursor()
        rows = cur.execute("SELECT * FROM tracks ORDER BY rowid").fetchall()  # urutan masuk ke pustaka
        result = []
        unreachable_paths = []
        deleted_paths = []
        disk = _DiskIndex()
        for r in rows:
            p = r["path"]
            if not disk.exists(p):
                (deleted_paths if disk.folder_reachable(p) else unreachable_paths).append(p)
                continue
            c_hash = r["cover_hash"] or ""
            alb_artist = r["album_artist"] or ""
            meta = {
                "path": p,
                "title": r["title"] or Path(p).stem,
                "artist": r["artist"] or "Unknown Artist",
                "album_artist": alb_artist,
                "album": r["album"] or "Unknown Album",
                "genre": r["genre"] or "Unknown Genre",
                "year": r["year"] or "",
                "track_no": r["track_no"] if r["track_no"] is not None else 999,
                "duration": r["duration"] or 0,
                "format": r["format"] or "",
                "sample_rate": r["sample_rate"] or 0,
                "bit_depth": r["bit_depth"] or 0,
                "bitrate": r["bitrate"] or 0,
                "cover": None,
                "cover_hash": c_hash,
                "thumb_image": None,
                "dominant_color": QColor(r["dom_color"] or "#241c24"),
                "mtime": r["mtime"] or 0.0,
                "is_favorite": bool(r["is_favorite"]),
            }
            meta["search_blob"] = f"{meta['title']} {meta['artist']} {alb_artist} {meta['album']} {meta['genre']}".lower()
            result.append(meta)

        # JANGAN dihapus dari database: drive eksternal/NAS yang belum tersambung saat aplikasi dibuka
        # akan membuat pustaka, playlist, dan lagu disukai ikut lenyap permanen. Cukup tidak ditampilkan;
        # lagunya muncul kembali (dengan playlist & favoritnya utuh) begitu file tersedia lagi.
        # Notifikasi hanya untuk lagu yang foldernya tak terjangkau (kemungkinan drive terlepas). File yang hilang
        # padahal foldernya ada berarti sengaja dihapus: tetap disembunyikan, tanpa notifikasi.
        self.missing_count = len(unreachable_paths)
        self.deleted_count = len(deleted_paths)
        if unreachable_paths or deleted_paths:
            logger.info("Lagu tak ditemukan di disk: %d di lokasi tak terjangkau, %d dihapus; dipertahankan di database.",
                        len(unreachable_paths), len(deleted_paths))
        probable = self.conn.execute(
            "SELECT COUNT(*) FROM (SELECT 1 FROM tracks GROUP BY lower(artist), lower(album), lower(title), duration, track_no "
            "HAVING COUNT(*) > 1)"
        ).fetchone()[0]
        if probable:
            logger.warning("Dugaan lagu ganda (artis/album/judul/durasi sama, jalur berbeda): %d kelompok", probable)
        return result

    def upsert_tracks(self, tracks: list[dict]):
        if not tracks:
            return
        cur = self.conn.cursor()
        # Lagu yang belum pernah ada di pustaka ditandai "baru" sampai albumnya dibuka.
        known = {r[0] for r in cur.execute("SELECT path FROM tracks")}
        fresh = [(p,) for p in (normalize_path(t["path"]) for t in tracks) if p not in known]
        cur.executemany("INSERT OR IGNORE INTO new_tracks (path) VALUES (?)", fresh)
        data = [
            (
                normalize_path(t["path"]), t["title"], t["artist"], t.get("album_artist", ""),
                t["album"], t["genre"], t["year"],
                t["track_no"], t["duration"], t["format"], t.get("sample_rate", 0),
                t.get("bit_depth", 0), t.get("bitrate", 0), t.get("cover_hash", ""),
                t["dominant_color"].name() if isinstance(t.get("dominant_color"), QColor) else "#241c24",
                t.get("mtime", 0.0), 1 if t.get("is_favorite") else 0
            )
            for t in tracks
        ]
        cur.executemany("""
            INSERT INTO tracks (
                path, title, artist, album_artist, album, genre, year, track_no, duration, format,
                sample_rate, bit_depth, bitrate, cover_hash, dom_color, mtime, is_favorite
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(path) DO UPDATE SET
                title=excluded.title, artist=excluded.artist, album_artist=excluded.album_artist,
                album=excluded.album, genre=excluded.genre, year=excluded.year, track_no=excluded.track_no,
                duration=excluded.duration, format=excluded.format,
                sample_rate=excluded.sample_rate, bit_depth=excluded.bit_depth,
                bitrate=excluded.bitrate, cover_hash=excluded.cover_hash,
                dom_color=excluded.dom_color, mtime=excluded.mtime
        """, data)
        self.conn.commit()

    def delete_tracks(self, paths: set[str]):
        if not paths:
            return
        cur = self.conn.cursor()
        cur.executemany("DELETE FROM tracks WHERE path = ?", [(p,) for p in paths])
        cur.executemany("DELETE FROM playlist_tracks WHERE track_path = ?", [(p,) for p in paths])
        cur.executemany("DELETE FROM disliked_tracks WHERE path = ?", [(p,) for p in paths])
        cur.executemany("DELETE FROM new_tracks WHERE path = ?", [(p,) for p in paths])
        self.conn.commit()

    def new_track_paths(self) -> set[str]:
        return {r[0] for r in self.conn.execute("SELECT path FROM new_tracks")}

    def mark_seen(self, paths: list[str]):
        self.conn.executemany("DELETE FROM new_tracks WHERE path = ?", [(normalize_path(p),) for p in paths])
        self.conn.commit()

    def set_favorite(self, path: str, fav: bool):
        cur = self.conn.cursor()
        cur.execute("UPDATE tracks SET is_favorite = ? WHERE path = ?", (1 if fav else 0, path))
        self.conn.commit()

    def set_favorites(self, paths: list[str], fav: bool):
        """Menyukai / membatalkan suka banyak lagu sekaligus (satu transaksi)."""
        if not paths:
            return
        self.conn.executemany(
            "UPDATE tracks SET is_favorite = ? WHERE path = ?", [(1 if fav else 0, p) for p in paths]
        )
        self.conn.commit()

    def get_disliked_paths(self) -> set[str]:
        return {r["path"] for r in self.conn.execute("SELECT path FROM disliked_tracks").fetchall()}

    def set_disliked(self, paths: list[str], disliked: bool):
        """Tandai 'Tidak Suka' (dilewati saat acak / stasiun) untuk banyak lagu sekaligus."""
        if not paths:
            return
        if disliked:
            self.conn.executemany("INSERT OR IGNORE INTO disliked_tracks (path) VALUES (?)", [(p,) for p in paths])
        else:
            self.conn.executemany("DELETE FROM disliked_tracks WHERE path = ?", [(p,) for p in paths])
        self.conn.commit()

    def get_artist_photos(self) -> dict[str, str]:
        return {r["artist"]: r["file"] for r in self.conn.execute("SELECT artist, file FROM artist_photos").fetchall()}

    def set_artist_photo(self, artist: str, file_name: str):
        self.conn.execute(
            "INSERT INTO artist_photos (artist, file) VALUES (?, ?) ON CONFLICT(artist) DO UPDATE SET file = excluded.file",
            (artist, file_name),
        )
        self.conn.commit()

    def remove_artist_photo(self, artist: str):
        self.conn.execute("DELETE FROM artist_photos WHERE artist = ?", (artist,))
        self.conn.commit()

    def add_watched_folder(self, folder: str):
        cur = self.conn.cursor()
        cur.execute("INSERT OR IGNORE INTO watched_folders (folder_path) VALUES (?)", (normalize_path(folder),))
        self.conn.commit()

    def remove_watched_folder(self, folder: str):
        cur = self.conn.cursor()
        cur.execute("DELETE FROM watched_folders WHERE folder_path IN (?, ?)", (folder, normalize_path(folder)))
        self.conn.commit()

    def get_watched_folders(self) -> list[str]:
        cur = self.conn.cursor()
        rows = cur.execute("SELECT folder_path FROM watched_folders ORDER BY folder_path ASC").fetchall()
        return [r["folder_path"] for r in rows]

    def get_setting(self, key: str, default: str = "") -> str:
        cur = self.conn.cursor()
        row = cur.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row and row["value"] is not None else default

    def set_setting(self, key: str, value: str):
        cur = self.conn.cursor()
        cur.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value)
        )
        self.conn.commit()

    # --- Playlists ---
    def get_playlists(self) -> list[tuple[int, str]]:
        cur = self.conn.cursor()
        rows = cur.execute("SELECT id, name FROM playlists ORDER BY id ASC").fetchall()
        return [(r["id"], r["name"]) for r in rows]

    def create_playlist(self, name: str) -> int | None:
        clean = name.strip()
        if not clean:
            return None
        cur = self.conn.cursor()
        try:
            cur.execute("INSERT INTO playlists (name) VALUES (?)", (clean,))
            self.conn.commit()
            return cur.lastrowid
        except sqlite3.IntegrityError:
            return None

    def rename_playlist(self, playlist_id: int, new_name: str) -> bool:
        clean = new_name.strip()
        if not clean:
            return False
        cur = self.conn.cursor()
        try:
            cur.execute("UPDATE playlists SET name = ? WHERE id = ?", (clean, playlist_id))
            self.conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def delete_playlist(self, playlist_id: int):
        cur = self.conn.cursor()
        cur.execute("DELETE FROM playlist_tracks WHERE playlist_id = ?", (playlist_id,))
        cur.execute("DELETE FROM playlists WHERE id = ?", (playlist_id,))
        self.conn.commit()

    def add_tracks_to_playlist(self, playlist_id: int, track_paths: list[str]):
        cur = self.conn.cursor()
        row = cur.execute(
            "SELECT COALESCE(MAX(position), -1) AS max_pos FROM playlist_tracks WHERE playlist_id = ?",
            (playlist_id,)
        ).fetchone()
        pos = (row["max_pos"] if row else -1) + 1
        for p in track_paths:
            cur.execute(
                "INSERT OR IGNORE INTO playlist_tracks (playlist_id, track_path, position) VALUES (?, ?, ?)",
                (playlist_id, p, pos)
            )
            pos += 1
        self.conn.commit()

    def remove_track_from_playlist(self, playlist_id: int, track_path: str):
        cur = self.conn.cursor()
        cur.execute(
            "DELETE FROM playlist_tracks WHERE playlist_id = ? AND track_path = ?",
            (playlist_id, track_path)
        )
        self.conn.commit()

    def get_playlist_track_paths(self, playlist_id: int) -> list[str]:
        cur = self.conn.cursor()
        rows = cur.execute(
            "SELECT track_path FROM playlist_tracks WHERE playlist_id = ? ORDER BY position ASC",
            (playlist_id,)
        ).fetchall()
        return [r["track_path"] for r in rows]

    def get_favorite_paths(self, paths: list[str]) -> set[str]:
        """Status favorit tersimpan di database; dipakai agar pemindaian ulang tidak menimpanya."""
        result: set[str] = set()
        cur = self.conn.cursor()
        for i in range(0, len(paths), 500):
            chunk = paths[i:i + 500]
            marks = ",".join("?" * len(chunk))
            rows = cur.execute(
                f"SELECT path FROM tracks WHERE is_favorite = 1 AND path IN ({marks})", chunk
            ).fetchall()
            result.update(r["path"] for r in rows)
        return result

    def find_missing_paths(self, known_paths: set[str]) -> list[str]:
        """Path yang ada di database, tidak ada di pustaka aktif, dan benar-benar tidak ada di disk sekarang."""
        rows = self.conn.execute("SELECT path FROM tracks").fetchall()
        return [r["path"] for r in rows if r["path"] not in known_paths and not os.path.exists(r["path"])]

    def close(self):
        self.conn.close()
