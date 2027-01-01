"""Membaca metadata/lirik dan MENULIS tag audio secara atomik (salinan sementara + verifikasi)."""

import os
import shutil
from pathlib import Path

from PySide6.QtGui import QColor, QImage
from mutagen import File as MutagenFile
from mutagen.aiff import AIFF
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, ID3NoHeaderError, COMM, TALB, TBPM, TCMP, TCOM, TIT1, TPOS, TCON, TDRC, TIT2, TPE1, TPE2, TRCK, USLT
from mutagen.mp4 import MP4, MP4Cover
from mutagen.wave import WAVE

from .config import TEMP_MARK, logger
from .media_utils import (
    extract_dominant_color_from_image, parse_track_number, save_cover_to_cache,
    save_thumb_from_image
)


def parse_lrc_lyrics(raw_lyrics: str) -> tuple[bool, list[tuple[int, str]], str]:
    """
    Mengurai lirik mentah menjadi:
      - is_synced: True jika terdapat tag waktu [mm:ss] atau [mm:ss.xx]
      - synced_lines: daftar terurut (timestamp_ms, teks_baris)
      - plain_text: teks lirik bersih tanpa tag waktu
    """
    if not raw_lyrics or not raw_lyrics.strip():
        return False, [], ""

    synced_entries: list[tuple[int, str]] = []
    plain_lines: list[str] = []

    for raw_line in raw_lyrics.splitlines():
        line = raw_line.strip()
        if not line:
            plain_lines.append("")
            continue

        timestamps: list[int] = []
        rest = line
        while rest.startswith("[") and "]" in rest:
            close_idx = rest.find("]")
            tag = rest[1:close_idx].strip()
            rest = rest[close_idx + 1:].strip()

            # Cek apakah tag merupakan waktu mm:ss(.xx)
            if ":" in tag:
                parts = tag.split(":", 1)
                if parts[0].isdigit():
                    try:
                        mins = int(parts[0])
                        secs = float(parts[1])
                        ts_ms = int((mins * 60.0 + secs) * 1000)
                        timestamps.append(ts_ms)
                    except ValueError:
                        pass

        if timestamps:
            text_val = rest if rest else "♪"
            plain_lines.append(rest)
            for ts in timestamps:
                synced_entries.append((ts, text_val))
        else:
            plain_lines.append(line)

    if synced_entries:
        synced_entries.sort(key=lambda item: item[0])
        return True, synced_entries, "\n".join(plain_lines).strip()

    return False, [], "\n".join(plain_lines).strip()


def extract_lyrics_for_track(file_path: str) -> str:
    """Membaca lirik dari file .lrc pendamping atau tag metadata tertanam (USLT / LYRICS)."""
    p = Path(file_path)
    lrc_path = p.with_suffix(".lrc")
    if lrc_path.exists():
        try:
            text = lrc_path.read_text(encoding="utf-8", errors="ignore").strip()
            if text:
                return text
        except Exception:
            logger.warning("Gagal membaca file lirik %s", lrc_path, exc_info=True)

    try:
        raw = MutagenFile(file_path)
        if raw is not None and hasattr(raw, "tags") and raw.tags:
            for key in raw.tags.keys():
                if key.startswith("USLT"):
                    val = getattr(raw.tags[key], "text", "")
                    if val:
                        return str(val).strip()
            for tag_name in ("lyrics", "LYRICS", "\xa9lyr", "UNSYNCEDLYRICS"):
                if tag_name in raw.tags:
                    val = raw.tags[tag_name]
                    if isinstance(val, list) and val:
                        return str(val[0]).strip()
                    return str(val).strip()
    except Exception:
        logger.warning("Gagal membaca lirik tertanam dari %s", file_path, exc_info=True)
    return ""


def real_mp4_bitrate(file_path: str, duration_ms: int) -> int:
    """
    Bitrate rata-rata sebenarnya (bps) = ukuran data audio (atom 'mdat') / durasi. Header M4A hanya
    mencatat angka target (mis. 256 kbps untuk semua lagu iTunes). 0 bila tidak bisa dihitung.
    """
    if duration_ms <= 0:
        return 0
    try:
        total = os.path.getsize(file_path)
        pos = data = 0
        with open(file_path, "rb") as f:
            while pos + 8 <= total:
                f.seek(pos)
                head = f.read(16)
                size, header = int.from_bytes(head[:4], "big"), 8
                if size == 1:          # ukuran 64-bit
                    size, header = int.from_bytes(head[8:16], "big"), 16
                elif size == 0:        # sampai akhir file
                    size = total - pos
                if size < header:
                    break
                if head[4:8] == b"mdat":
                    data += min(size, total - pos) - header
                pos += size
        return int(data * 8000 / duration_ms)
    except OSError:
        logger.warning("Gagal menghitung bitrate %s", file_path, exc_info=True)
        return 0


def extract_metadata_worker_safe(file_path: str) -> dict:
    """Mengekstrak metadata + spesifikasi teknis + thumbnail di background thread."""
    path_obj = Path(file_path)
    fmt = path_obj.suffix.upper().replace(".", "")
    meta = {
        "path": file_path,
        "title": path_obj.stem,
        "artist": "Unknown Artist",
        "album_artist": "",
        "album": path_obj.parent.name or "Unknown Album",
        "genre": "Unknown Genre",
        "year": "",
        "track_no": 999,
        "duration": 0,
        "format": fmt,
        "sample_rate": 0,
        "bit_depth": 0,
        "bitrate": 0,
        "cover": None,
        "cover_hash": "",
        "thumb_image": None,
        "dominant_color": QColor("#241c24"),
        "mtime": 0.0,
        "is_favorite": False,
        "read_error": False,
    }

    try:
        meta["mtime"] = os.path.getmtime(file_path)
        audio = MutagenFile(file_path, easy=True)
        if audio is not None:
            meta["title"] = audio.get("title", [meta["title"]])[0]
            meta["artist"] = audio.get("artist", [meta["artist"]])[0]
            meta["album_artist"] = audio.get("albumartist", [""])[0]
            meta["album"] = audio.get("album", [meta["album"]])[0]
            meta["genre"] = audio.get("genre", [meta["genre"]])[0]
            raw_year = str(audio.get("date", [""])[0])[:4]
            meta["year"] = raw_year if raw_year.isdigit() else ""
            if "tracknumber" in audio:
                meta["track_no"] = parse_track_number(audio["tracknumber"][0])
            if hasattr(audio, "info"):
                if hasattr(audio.info, "length"):
                    meta["duration"] = int(audio.info.length * 1000)
                meta["sample_rate"] = int(getattr(audio.info, "sample_rate", 0) or 0)
                meta["bit_depth"] = int(getattr(audio.info, "bits_per_sample", 0) or 0)
                meta["bitrate"] = int(getattr(audio.info, "bitrate", 0) or 0)
                if path_obj.suffix.lower() in (".m4a", ".alac"):
                    meta["bitrate"] = real_mp4_bitrate(file_path, meta["duration"]) or meta["bitrate"]

        raw_audio = MutagenFile(file_path)
        if raw_audio is not None:
            if hasattr(raw_audio, "tags") and raw_audio.tags:
                if not meta["album_artist"]:
                    if "TPE2" in raw_audio.tags:
                        meta["album_artist"] = str(raw_audio.tags["TPE2"].text[0])
                    elif "aART" in raw_audio.tags:
                        meta["album_artist"] = str(raw_audio.tags["aART"][0])
                for key in raw_audio.tags.keys():
                    if key.startswith("APIC"):
                        meta["cover"] = raw_audio.tags[key].data
                        break
                if meta["cover"] is None and "covr" in raw_audio.tags:
                    meta["cover"] = bytes(raw_audio.tags["covr"][0])
            if meta["cover"] is None and hasattr(raw_audio, "pictures") and raw_audio.pictures:
                meta["cover"] = raw_audio.pictures[0].data

        if meta["cover"]:
            meta["cover_hash"] = save_cover_to_cache(meta["cover"])
            img = QImage()
            if img.loadFromData(meta["cover"]):
                meta["dominant_color"] = extract_dominant_color_from_image(img)
                if meta["cover_hash"]:
                    save_thumb_from_image(meta["cover_hash"], img)
            if meta["cover_hash"]:
                # Sampul sudah aman di cache disk: jangan tahan bytes mentah di memori untuk setiap lagu.
                meta["cover"] = None
    except Exception:
        meta["read_error"] = True
        logger.warning("Gagal membaca metadata: %s", file_path, exc_info=True)

    meta["search_blob"] = f"{meta['title']} {meta['artist']} {meta['album_artist']} {meta['album']} {meta['genre']}".lower()
    return meta


PLACEHOLDER_VALUES = {"Unknown Artist", "Unknown Album", "Unknown Genre"}


def real_tag_value(value: str | None) -> str:
    """Teks pengganti tampilan ('Unknown …') bukan data asli: tidak boleh ditulis ke tag file pengguna."""
    v = (value or "").strip()
    return "" if v in PLACEHOLDER_VALUES else v


# Detail tambahan ala iTunes: nama -> (frame ID3, atom MP4, komentar Vorbis)
EXTRA_TEXT = {
    "composer": (TCOM, "\xa9wrt", "composer"),
    "grouping": (TIT1, "\xa9grp", "grouping"),
}
EXTRA_FIELDS = ("composer", "grouping", "comment", "bpm", "disc_no", "disc_total", "track_total", "compilation")


def _split_pair(value) -> tuple[str, str]:
    """'3/14' -> ('3', '14')."""
    a, _, b = str(value or "").partition("/")
    return a.strip(), b.strip()


def read_extra_tags(file_path: str) -> dict:
    """Membaca detail tambahan langsung dari file. Nilai kosong berarti tag tidak ada."""
    out = {k: "" for k in EXTRA_FIELDS}
    out["compilation"] = False
    try:
        audio = MutagenFile(file_path)
        tags = getattr(audio, "tags", None)
        if not tags:
            return out

        def first(key):
            if key not in tags:
                return ""
            v = tags[key]
            v = getattr(v, "text", v)
            return v[0] if isinstance(v, list) and v else v

        if isinstance(audio, MP4):
            for name, (_, atom, _v) in EXTRA_TEXT.items():
                out[name] = str(first(atom))
            out["comment"] = str(first("\xa9cmt"))
            out["bpm"] = str(first("tmpo") or "")
            out["compilation"] = bool(tags.get("cpil", False))
            for atom, no_key, total_key in (("disk", "disc_no", "disc_total"), ("trkn", None, "track_total")):
                if tags.get(atom):
                    no, total = tags[atom][0]
                    if no_key:
                        out[no_key] = str(no or "")
                    out[total_key] = str(total or "")
        elif isinstance(tags, ID3):
            for name, (frame, _, _v) in EXTRA_TEXT.items():
                out[name] = str(first(frame.__name__))
            comment_key = next((k for k in tags.keys() if k.startswith("COMM::")), None)
            out["comment"] = str(first(comment_key)) if comment_key else ""
            out["bpm"] = str(first("TBPM"))
            out["compilation"] = str(first("TCMP")) == "1"
            out["disc_no"], out["disc_total"] = _split_pair(first("TPOS"))
            out["track_total"] = _split_pair(first("TRCK"))[1]
        else:
            for name in ("composer", "grouping", "comment", "bpm"):
                out[name] = str(first(name))
            out["compilation"] = str(first("compilation")) == "1"
            out["disc_no"], total = _split_pair(first("discnumber"))
            out["disc_total"] = str(first("disctotal")) or total
            out["track_total"] = str(first("tracktotal")) or _split_pair(first("tracknumber"))[1]
    except Exception:
        logger.warning("Gagal membaca detail tag %s", file_path, exc_info=True)
    return out


def _number(value) -> int:
    v = str(value or "").strip()
    return int(v) if v.isdigit() and int(v) < 65536 else 0


def _apply_extra(audio, tags, extra: dict, track_no):
    """Menulis hanya kunci yang ada di `extra`; nilai kosong menghapus tag."""
    is_mp4, is_id3 = isinstance(audio, MP4), isinstance(tags, ID3)

    def put(key, value):
        if value:
            tags[key] = value
        elif key in tags:
            del tags[key]

    for name, (frame, atom, vorbis) in EXTRA_TEXT.items():
        if name in extra:
            v = extra[name]
            if is_id3:
                put(frame.__name__, frame(encoding=3, text=v) if v else None)
            else:
                put(atom if is_mp4 else vorbis, [v] if v else None)
    if "comment" in extra:
        v = extra["comment"]
        if is_id3:
            # Hanya komentar utama; komentar berdeskripsi (mis. iTunNORM) dibiarkan.
            for key in [k for k in tags.keys() if k.startswith("COMM::")]:
                del tags[key]
            if v:
                tags.add(COMM(encoding=3, lang="eng", desc="", text=v))
        else:
            put("\xa9cmt" if is_mp4 else "comment", [v] if v else None)
    if "bpm" in extra:
        v = _number(extra["bpm"])
        if is_id3:
            put("TBPM", TBPM(encoding=3, text=str(v)) if v else None)
        else:
            put("tmpo" if is_mp4 else "bpm", ([v] if is_mp4 else [str(v)]) if v else None)
    if "compilation" in extra:
        v = bool(extra["compilation"])
        if is_id3:
            put("TCMP", TCMP(encoding=3, text="1") if v else None)
        elif is_mp4:
            tags["cpil"] = v
        else:
            put("compilation", ["1"] if v else None)
    track = track_no if track_no and track_no != 999 else 0
    if "track_total" in extra:
        total = _number(extra["track_total"])
        if is_mp4:
            put("trkn", [(track, total)] if track or total else None)
        elif is_id3:
            if track:
                tags["TRCK"] = TRCK(encoding=3, text=f"{track}/{total}" if total else str(track))
        else:
            put("tracktotal", [str(total)] if total else None)
            if track:
                tags["tracknumber"] = [str(track)]
    if "disc_no" in extra or "disc_total" in extra:
        disc, total = _number(extra.get("disc_no")), _number(extra.get("disc_total"))
        if is_mp4:
            put("disk", [(disc, total)] if disc or total else None)
        elif is_id3:
            text = f"{disc}/{total}" if disc and total else (str(disc) if disc else "")
            put("TPOS", TPOS(encoding=3, text=text) if text else None)
        else:
            put("discnumber", [str(disc)] if disc else None)
            put("disctotal", [str(total)] if total else None)


def _with_existing_numbers(file_path: str, extra: dict | None) -> dict:
    """Total trek/disc yang sudah ada tidak boleh hilang saat nomor trek ditulis ulang."""
    old = read_extra_tags(file_path)
    merged = dict(extra or {})
    if old["track_total"]:
        merged.setdefault("track_total", old["track_total"])
    if "disc_no" in merged or "disc_total" in merged:
        merged.setdefault("disc_no", old["disc_no"])
        merged.setdefault("disc_total", old["disc_total"])
    return merged


def _id3_apply(tags, title, artist, album, genre, year, track_no, lyrics_text,
               update_cover, cover_bytes, album_artist):
    def put(key, cls, value):
        if value:
            tags[key] = cls(encoding=3, text=value)
        else:
            tags.delall(key)

    tags["TIT2"] = TIT2(encoding=3, text=title)
    put("TPE1", TPE1, artist)
    if album_artist is not None:
        put("TPE2", TPE2, album_artist)
    put("TALB", TALB, album)
    put("TCON", TCON, genre)
    put("TDRC", TDRC, year)
    if track_no and track_no != 999:
        tags["TRCK"] = TRCK(encoding=3, text=str(track_no))
    if lyrics_text is not None:
        tags.delall("USLT")
        if lyrics_text.strip():
            tags.add(USLT(encoding=3, lang="eng", desc="", text=lyrics_text))
    if update_cover:
        tags.delall("APIC")
        if cover_bytes:
            mime = "image/png" if cover_bytes.startswith(b"\x89PNG") else "image/jpeg"
            tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=cover_bytes))


def _dict_put(audio, key, value, wrap_list: bool):
    if value:
        audio[key] = [value] if wrap_list else value
    elif key in audio:
        del audio[key]


def _write_audio_metadata_inplace(
    file_path: str,
    title: str,
    artist: str,
    album: str,
    genre: str,
    year: str,
    track_no: int | None = None,
    cover_bytes: bytes | None = None,
    update_cover: bool = False,
    lyrics_text: str | None = None,
    album_artist: str | None = None,
    extra: dict | None = None
) -> tuple[bool, str, list[str]]:
    """
    Menulis perubahan ke tag fisik file audio.

    Mengembalikan (berhasil, pesan_error, bagian_yang_dilewati):
      - (True, "", [])            -> semua tersimpan.
      - (True, "", ["lyrics"...]) -> tersimpan, tetapi format file ini tidak mendukung bagian tersebut.
      - (False, "<error>", [])    -> TIDAK tersimpan (mis. file terkunci/read-only/format tidak didukung).
    """
    ext = Path(file_path).suffix.lower()
    artist, album, genre = real_tag_value(artist), real_tag_value(album), real_tag_value(genre)
    if album_artist is not None:
        album_artist = real_tag_value(album_artist)
    skipped: list[str] = []

    try:
        extra = _with_existing_numbers(file_path, extra)
        if ext == ".mp3":
            try:
                tags = ID3(file_path)
            except ID3NoHeaderError:
                tags = ID3()
            _id3_apply(tags, title, artist, album, genre, year, track_no, lyrics_text,
                       update_cover, cover_bytes, album_artist)
            _apply_extra(None, tags, extra, track_no)
            tags.save(file_path, v2_version=3)
            return True, "", skipped

        if ext in (".wav", ".aif", ".aiff"):
            audio = WAVE(file_path) if ext == ".wav" else AIFF(file_path)
            if audio.tags is None:
                audio.add_tags()
            _id3_apply(audio.tags, title, artist, album, genre, year, track_no, lyrics_text,
                       update_cover, cover_bytes, album_artist)
            _apply_extra(audio, audio.tags, extra, track_no)
            audio.save()
            return True, "", skipped

        if ext == ".flac":
            audio = FLAC(file_path)
            audio["title"] = title
            _dict_put(audio, "artist", artist, False)
            if album_artist is not None:
                _dict_put(audio, "albumartist", album_artist, False)
            _dict_put(audio, "album", album, False)
            _dict_put(audio, "genre", genre, False)
            _dict_put(audio, "date", year, False)
            if track_no and track_no != 999:
                audio["tracknumber"] = str(track_no)
            if lyrics_text is not None:
                _dict_put(audio, "lyrics", lyrics_text if lyrics_text.strip() else "", False)
            if update_cover:
                audio.clear_pictures()
                if cover_bytes:
                    pic = Picture()
                    pic.type = 3
                    pic.mime = "image/png" if cover_bytes.startswith(b"\x89PNG") else "image/jpeg"
                    pic.desc = "Cover"
                    pic.data = cover_bytes
                    audio.add_picture(pic)
            _apply_extra(audio, audio, extra, track_no)
            audio.save()
            return True, "", skipped

        if ext in (".m4a", ".alac", ".aac"):
            audio = MP4(file_path)
            audio["\xa9nam"] = [title]
            _dict_put(audio, "\xa9ART", artist, True)
            if album_artist is not None:
                _dict_put(audio, "aART", album_artist, True)
            _dict_put(audio, "\xa9alb", album, True)
            _dict_put(audio, "\xa9gen", genre, True)
            _dict_put(audio, "\xa9day", year, True)
            if track_no and track_no != 999:
                audio["trkn"] = [(track_no, 0)]
            if lyrics_text is not None:
                _dict_put(audio, "\xa9lyr", lyrics_text if lyrics_text.strip() else "", True)
            if update_cover:
                if cover_bytes:
                    fmt = MP4Cover.FORMAT_PNG if cover_bytes.startswith(b"\x89PNG") else MP4Cover.FORMAT_JPEG
                    audio["covr"] = [MP4Cover(cover_bytes, imageformat=fmt)]
                elif "covr" in audio:
                    del audio["covr"]
            _apply_extra(audio, audio, extra, track_no)
            audio.save()
            return True, "", skipped

        # Format lain (ogg, opus, wv, ape, ...): tag dasar via antarmuka "easy".
        audio = MutagenFile(file_path, easy=True)
        if audio is None:
            return False, "format file tidak dikenali", skipped
        if audio.tags is None:
            audio.add_tags()
        audio["title"] = [title]
        _dict_put(audio, "artist", artist, True)
        if album_artist is not None:
            _dict_put(audio, "albumartist", album_artist, True)
        _dict_put(audio, "album", album, True)
        _dict_put(audio, "genre", genre, True)
        _dict_put(audio, "date", year, True)
        if track_no and track_no != 999:
            audio["tracknumber"] = [str(track_no)]
        if lyrics_text is not None:
            try:
                _dict_put(audio, "lyrics", lyrics_text if lyrics_text.strip() else "", True)
            except Exception:
                skipped.append("lyrics")
        if update_cover:
            skipped.append("cover")
        _apply_extra(audio, audio, extra, track_no)
        audio.save()
        return True, "", skipped
    except Exception as exc:
        logger.warning("Gagal menulis tag ke %s", file_path, exc_info=True)
        return False, f"{type(exc).__name__}: {exc}", []


def write_audio_metadata(
    file_path: str,
    title: str,
    artist: str,
    album: str,
    genre: str,
    year: str,
    track_no: int | None = None,
    cover_bytes: bytes | None = None,
    update_cover: bool = False,
    lyrics_text: str | None = None,
    album_artist: str | None = None,
    extra: dict | None = None
) -> tuple[bool, str, list[str]]:
    """
    Menulis tag dengan aman: perubahan dikerjakan pada SALINAN sementara, diverifikasi, lalu menggantikan
    file asli secara atomik (os.replace). File asli tidak pernah setengah-tertulis. Bila file sedang dipakai
    (mis. lagu yang sedang diputar di Windows) dan penggantian ditolak, dipakai penulisan langsung dengan
    cadangan sementara yang otomatis dipulihkan jika penulisan gagal.
    Nilai kembalian sama dengan _write_audio_metadata_inplace.
    """
    kwargs = dict(
        title=title, artist=artist, album=album, genre=genre, year=year, track_no=track_no,
        cover_bytes=cover_bytes, update_cover=update_cover, lyrics_text=lyrics_text, album_artist=album_artist,
        extra=extra,
    )
    path = Path(file_path)
    if not path.is_file():
        return False, "file tidak ditemukan", []
    if not os.access(file_path, os.W_OK):
        return False, "file tidak dapat ditulis (read-only atau sedang dikunci)", []

    tmp_path = str(path.with_name(f"{path.stem}{TEMP_MARK}tmp{path.suffix}"))
    bak_path = str(path.with_name(f"{path.stem}{TEMP_MARK}bak{path.suffix}"))
    keep_backup = False
    try:
        shutil.copy2(file_path, tmp_path)
        ok, err, skipped = _write_audio_metadata_inplace(tmp_path, **kwargs)
        if not ok:
            return False, err, skipped
        try:
            verified = MutagenFile(tmp_path) is not None and os.path.getsize(tmp_path) > 0
        except Exception:
            verified = False
        if not verified:
            return False, "verifikasi hasil penulisan gagal; file asli tidak diubah", []
        try:
            os.replace(tmp_path, file_path)
            return True, "", skipped
        except OSError:
            logger.info("Penggantian atomik ditolak (file sedang dipakai?), memakai penulisan langsung: %s", file_path)

        shutil.copy2(file_path, bak_path)
        ok, err, skipped = _write_audio_metadata_inplace(file_path, **kwargs)
        if ok:
            return True, "", skipped
        try:
            shutil.copyfile(bak_path, file_path)
        except OSError:
            keep_backup = True
            logger.error("Pemulihan file asli gagal; salinan asli ada di %s", bak_path, exc_info=True)
            return False, f"{err} (pemulihan otomatis gagal; salinan asli: {bak_path})", []
        return False, err, []
    except Exception as exc:
        logger.warning("Gagal menulis tag ke %s", file_path, exc_info=True)
        return False, f"{type(exc).__name__}: {exc}", []
    finally:
        for leftover in ([tmp_path] if keep_backup else [tmp_path, bak_path]):
            try:
                if os.path.exists(leftover):
                    os.remove(leftover)
            except OSError:
                logger.debug("Tidak bisa menghapus file sementara %s", leftover, exc_info=True)
