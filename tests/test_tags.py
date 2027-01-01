import os
from pathlib import Path

ORIG = b"ID3-ORIGINAL-AUDIO-BYTES" * 100


def setup(tmp_path):
    d = tmp_path / "music"
    d.mkdir()
    f = d / "lagu.mp3"
    f.write_bytes(ORIG)
    return d, f


def args(f):
    return dict(file_path=str(f), title="t", artist="a", album="b", genre="g", year="2020")


def names(d):
    return sorted(p.name for p in d.iterdir())


def write_ok(calls=None):
    def inplace(path, **kw):
        if calls is not None:
            calls.append(path)
        Path(path).write_bytes(Path(path).read_bytes() + b"[TAG-BARU]")
        return True, "", ["cover"]
    return inplace


def test_success_replaces_atomically_and_leaves_no_temp_files(app, patch, tmp_path):
    d, f = setup(tmp_path)
    calls = []
    patch.set(app, "_write_audio_metadata_inplace", write_ok(calls))
    patch.set(app, "MutagenFile", lambda p: object())
    ok, err, skipped = app.write_audio_metadata(**args(f))
    assert ok and skipped == ["cover"] and f.read_bytes() == ORIG + b"[TAG-BARU]"
    assert calls[0].endswith(".thesave-tmp.mp3") and names(d) == ["lagu.mp3"]


def test_failure_midway_leaves_original_byte_identical(app, patch, tmp_path):
    d, f = setup(tmp_path)
    patch.set(app, "_write_audio_metadata_inplace",
              lambda path, **kw: (Path(path).write_bytes(b"RUSAK"), (False, "OSError: disk penuh", []))[1])
    ok, err, _ = app.write_audio_metadata(**args(f))
    assert not ok and "disk penuh" in err and f.read_bytes() == ORIG and names(d) == ["lagu.mp3"]


def test_failed_verification_keeps_original(app, patch, tmp_path):
    d, f = setup(tmp_path)
    patch.set(app, "_write_audio_metadata_inplace", write_ok())
    patch.set(app, "MutagenFile", lambda p: None)
    ok, err, _ = app.write_audio_metadata(**args(f))
    assert not ok and "verifikasi" in err and f.read_bytes() == ORIG and names(d) == ["lagu.mp3"]


def test_locked_file_falls_back_to_direct_write_with_backup(app, patch, tmp_path):
    d, f = setup(tmp_path)
    patch.set(app, "_write_audio_metadata_inplace", write_ok())
    patch.set(app, "MutagenFile", lambda p: object())
    patch.set(os, "replace", lambda a, b: (_ for _ in ()).throw(PermissionError("dipakai proses lain")))
    ok, err, _ = app.write_audio_metadata(**args(f))
    assert ok and f.read_bytes() == ORIG + b"[TAG-BARU]" and names(d) == ["lagu.mp3"]


def test_failed_direct_write_restores_original_from_backup(app, patch, tmp_path):
    d, f = setup(tmp_path)

    def flaky(path, **kw):
        if ".thesave-tmp" in path:
            return write_ok()(path, **kw)
        Path(path).write_bytes(b"SETENGAH-TERTULIS")
        return False, "OSError: terputus", []

    patch.set(app, "_write_audio_metadata_inplace", flaky)
    patch.set(app, "MutagenFile", lambda p: object())
    patch.set(os, "replace", lambda a, b: (_ for _ in ()).throw(PermissionError("dipakai")))
    ok, err, _ = app.write_audio_metadata(**args(f))
    assert not ok and f.read_bytes() == ORIG and names(d) == ["lagu.mp3"]


def test_missing_and_readonly_files_are_rejected(app, tmp_path):
    d, f = setup(tmp_path)
    ok, err, _ = app.write_audio_metadata(**{**args(f), "file_path": str(d / "hilang.mp3")})
    assert not ok and "tidak ditemukan" in err
    is_root = hasattr(os, "geteuid") and os.geteuid() == 0     # root POSIX mengabaikan izin tulis; Windows tidak punya geteuid
    if not is_root:
        os.chmod(f, 0o444)
        try:
            ok, err, _ = app.write_audio_metadata(**args(f))
        finally:
            os.chmod(f, 0o644)
        assert not ok and "tidak dapat ditulis" in err


def test_temp_marker_is_ignored_by_scanner(app):
    assert app.TEMP_MARK in "lagu.thesave-tmp.mp3"
