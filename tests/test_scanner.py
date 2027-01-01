import os
import time


def test_scan_progress_is_two_numbers_and_text_follows_language(app, patch, tmp_path):
    d = tmp_path / "lib"
    d.mkdir()
    for i in range(100):
        (d / f"s{i}.mp3").write_bytes(b"x")
    patch.set(app, "extract_metadata_worker_safe", lambda p: {"path": p})
    w = app.LibraryScannerWorker([str(d)], {}, is_folder=True, silent=False)
    got, fin = [], []
    w.progress.connect(lambda i, t: got.append((i, t)))
    w.finished_scan.connect(fin.append)
    w.batch_ready.connect(lambda b: None)
    w.run()
    assert got == [(40, 100), (80, 100)] and fin == [100]
    assert app.tr("id", "scan_progress", idx=40, total=100) == "Memindai 40 / 100 lagu…"
    assert app.tr("en", "scan_progress", idx=40, total=100) == "Scanning 40 / 100 tracks…"


def test_stale_temp_files_cleaned_but_backup_copy_is_never_deleted(app, patch, tmp_path):
    d = tmp_path / "lib"
    d.mkdir()
    (d / "a.mp3").write_bytes(b"x")
    old = d / "b.thesave-tmp.mp3"
    old.write_bytes(b"x")
    long_ago = time.time() - 7200
    os.utime(old, (long_ago, long_ago))
    fresh = d / "c.thesave-tmp.mp3"
    fresh.write_bytes(b"x")
    bak = d / "d.thesave-bak.mp3"
    bak.write_bytes(b"ASLI")
    os.utime(bak, (long_ago, long_ago))
    (d / "catatan.thesave-tmp.txt").write_bytes(b"x")
    patch.set(app, "extract_metadata_worker_safe", lambda p: {"path": p})
    w = app.LibraryScannerWorker([str(d)], {}, is_folder=True, silent=True)
    batches, cleaned, fin = [], [], []
    w.batch_ready.connect(batches.append)
    w.temp_cleanup.connect(lambda n, b: cleaned.append((n, b)))
    w.finished_scan.connect(fin.append)
    w.run()
    assert not old.exists() and fresh.exists() and bak.read_bytes() == b"ASLI"
    assert cleaned == [(1, [str(bak)])]
    assert [x["path"] for b in batches for x in b] == [str(d / "a.mp3")] and fin == [1]
