"""Uji ketahanan audio: pemulihan sink, seek beruntun, perangkat dicabut, EQ gagal lalu dicoba lagi, ekstraksi sampel."""
import types

import numpy as np

import qt_stub as shim
from helpers import FakeBuf, make_engine, make_tracks, make_window, tone

QAudioSink = shim.QAudioSink
STOPPED = shim.QAudio.State.StoppedState


def active_engine(app):
    p, e, out = make_engine(app)
    pre, gains = app.EQ_PRESETS["Bass Boost"]
    e.set_curve(gains, pre)
    e.feed(FakeBuf(app, tone(1024)))
    return p, e, out


# ---------------- seek beruntun ----------------
def test_burst_of_seeks_restarts_sink_once_then_trailing(app):
    p, e, out = active_engine(app)
    sink = QAudioSink.instances[-1]
    stops = sink.stopped
    for _ in range(25):                       # seret slider: 25 lompatan beruntun
        e.flush()
    assert sink.stopped == stops + 1          # hanya restart pertama yang langsung
    assert e._restart_timer.isActive()        # sisanya digabung jadi satu restart susulan
    e._restart_timer.timeout.emit()
    assert sink.stopped == stops + 2 and e.is_active()


def test_restart_timer_is_cancelled_when_sink_dropped(app):
    p, e, out = active_engine(app)
    e.flush(); e.flush()
    assert e._restart_timer.isActive()
    e.set_device(None)
    assert not e._restart_timer.isActive() and e._sink is None


# ---------------- sink mati ----------------
def test_dead_sink_is_reopened_and_audio_continues(app):
    p, e, out = active_engine(app)
    old = QAudioSink.instances[-1]
    n = len(QAudioSink.instances)
    old._state = STOPPED
    old.stateChanged.emit(STOPPED)
    shim.QTimer.singles.pop()()               # jadwal singleShot(0) dijalankan
    assert len(QAudioSink.instances) == n + 1 and old.deleted
    assert e.is_active() and e.feed(FakeBuf(app, tone(4096)))   # >latensi filter, jadi ada keluaran
    assert len(QAudioSink.instances[-1].written) + e._queued_bytes > 0


def test_deliberate_restart_is_not_treated_as_failure(app):
    p, e, out = active_engine(app)
    n = len(QAudioSink.instances)
    e.flush()                                 # sink.stop() sengaja saat seek memancarkan Stopped
    QAudioSink.instances[-1].stateChanged.emit(STOPPED)
    assert len(QAudioSink.instances) == n and e.is_active()


def test_watchdog_notices_dead_sink(app):
    p, e, out = active_engine(app)
    n = len(QAudioSink.instances)
    QAudioSink.instances[-1]._state = STOPPED
    e._check_health()                         # player sedang memutar & buffered
    assert len(QAudioSink.instances) == n + 1 and e.is_active()


def test_repeated_sink_deaths_fall_back_to_original_audio(app):
    p, e, out = active_engine(app)
    out.setVolume(0.6)
    for _ in range(app.EQ_RECOVER_LIMIT + 1):
        if not e.is_active():
            break
        QAudioSink.instances[-1]._state = STOPPED
        e._check_sink()
    assert not e.is_active() and "tidak stabil" in e.failed_detail()
    assert out._qt._v == 0.6                  # audio asli QMediaPlayer kembali terdengar


# ---------------- antrean meluap ----------------
def test_single_overflow_is_trimmed_not_fatal(app):
    p, e, out = active_engine(app)
    QAudioSink.instances[-1].free = 0
    for _ in range(20):
        assert e.feed(FakeBuf(app, tone(4096)))
    assert e.is_active() and len(e._overflows) == 1
    assert e._queued_bytes * 1000.0 / (e._rate * e._bpf) <= app.EQ_MAX_QUEUE_MS


# ---------------- coba lagi setelah gagal ----------------
def test_user_change_retries_after_failure(app):
    p, e, out = active_engine(app)
    e._fail("uji")
    assert e.unavailable_code() == "failed"
    e.retry()
    pre, gains = app.EQ_PRESETS["Rock"]
    e.set_curve(gains, pre)
    assert e.unavailable_code() == "" and e.is_active()


# ---------------- perangkat dicabut ----------------
def test_device_removed_falls_back_to_default_and_reopens(app):
    p, e, out = active_engine(app)
    e._device = types.SimpleNamespace(id=lambda: b"hilang", isFormatSupported=lambda f: True)
    e._on_devices_changed()
    assert e._device is None and e._sink is None
    n = len(QAudioSink.instances)
    assert e.feed(FakeBuf(app, tone(1024))) and len(QAudioSink.instances) == n + 1


# ---------------- ekstraksi sampel spektrum ----------------
def test_numpy_extraction_matches_pure_python(app, patch):
    for kind in ("int16", "int32", "float32", "uint8"):
        x = tone(1500, f=440, amp=0.5)
        fast = app.extract_pcm_samples_from_buffer(FakeBuf(app, x, kind=kind))
        patch.set(app, "_np", None)
        slow = app.extract_pcm_samples_from_buffer(FakeBuf(app, x, kind=kind))
        patch.undo()
        assert len(fast) == len(slow) > 0
        assert np.allclose(fast, slow, atol=1e-9), kind


# ---------------- jendela utama ----------------
def test_seek_drag_is_throttled_and_last_position_wins(app, tmp_path):
    o = make_window(app, make_tracks(tmp_path, 2))
    o._seek_target, o._seek_timer = None, shim.QTimer()
    W = app.TheSavePlayer
    for v in (1000, 2000, 3000, 4000, 5000):
        W._on_seek_moved(o, v)
    assert [c for c in o.player.calls if c[0] == "pos"] == [("pos", 1000)]
    W._apply_seek_target(o)                   # timer berakhir / slider dilepas
    assert o.player.calls[-1] == ("pos", 5000)
    o._seek_timer.stop()
    W._on_seek_moved(o, 9000)
    assert o.player.calls[-1] == ("pos", 9000)


def test_buffer_slot_never_raises(app):
    def boom(buf): raise ValueError("rusak")
    o = types.SimpleNamespace(_process_audio_buffer=boom)
    app.TheSavePlayer._on_audio_buffer_received(o, None)
    app.TheSavePlayer._on_audio_buffer_received(o, None)
