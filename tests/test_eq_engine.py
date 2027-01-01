import json
import time

import numpy as np

import qt_stub as shim
from helpers import FakeBuf, make_engine, tone

QAudioSink = shim.QAudioSink


def curve(app):
    pre, gains = app.EQ_PRESETS["Bass Boost"]
    return gains, pre


def test_flat_leaves_original_path_untouched(app):
    p, e, out = make_engine(app)
    out.setVolume(0.7)
    assert not e.is_active() and out._qt._v == 0.7
    e.set_curve([0] * 10, 0)
    assert not e.is_active()
    assert e.feed(FakeBuf(app, tone(1024))) is False


def test_active_mutes_player_output_and_forwards_volume(app):
    p, e, out = make_engine(app)
    out.setVolume(0.7)
    e.set_curve(*curve(app))
    assert e.is_active() and out._qt._v == 0.0 and e._gain == 0.7
    assert e.feed(FakeBuf(app, tone(1024)))
    assert e.feed(FakeBuf(app, tone(4096)))
    sink = QAudioSink.instances[-1]
    assert sink.volume == 0.7
    assert len(sink.written) + e._queued_bytes == (1024 + 4096 - e._dsp.delay) * 4
    assert 0 < len(e.last_samples) <= 128


def test_pump_never_loses_or_duplicates_bytes(app):
    p, e, out = make_engine(app)
    e.set_curve(*curve(app))
    e.feed(FakeBuf(app, tone(1024)))
    e.feed(FakeBuf(app, tone(4096)))
    sink = QAudioSink.instances[-1]
    sink.free = 0
    e.feed(FakeBuf(app, tone(2048)))
    assert e._queued_bytes > 0
    sink.free = 1 << 20
    e._pump_queue()
    assert e._queued_bytes == 0 and not e._queue
    assert len(sink.written) == (1024 + 4096 + 2048 - e._dsp.delay) * 4


def test_mute_and_fade_volume_reach_sink(app):
    p, e, out = make_engine(app)
    e.set_curve(*curve(app))
    out.setMuted(True)
    assert e._gain == 0.0 and out._qt._v == 0.0
    out.setMuted(False)
    out.setVolume(0.3)
    assert e._gain == 0.3 and out.volume() == 0.3 and out.isMuted() is False


def test_hard_flush_drops_old_audio(app):
    p, e, out = make_engine(app)
    e.set_curve(*curve(app))
    e.feed(FakeBuf(app, tone(2048)))
    sink = QAudioSink.instances[-1]
    sink.free = 0
    e.feed(FakeBuf(app, tone(2048)))
    assert e._queued_bytes > 0
    stops = sink.stopped
    e.flush()
    assert e._queued_bytes == 0 and not e._queue and sink.stopped == stops + 1 and sink.started >= 2


def test_soft_flush_keeps_tail_of_finished_track(app):
    p, e, out = make_engine(app)
    e.set_curve(*curve(app))
    e.feed(FakeBuf(app, tone(1024)))
    sink = QAudioSink.instances[-1]
    sink.free = 1 << 20
    e.feed(FakeBuf(app, tone(4096)))
    e._pump_queue()
    e.request_soft_flush()
    stops = sink.stopped
    e.flush()
    assert sink.stopped == stops and e._queued_bytes > 0


def test_watchdog_disables_eq_and_restores_original_audio(app):
    p, e, out = make_engine(app)
    out.setVolume(0.6)
    e.set_curve(*curve(app))
    assert out._qt._v == 0.0
    fails = []
    e.availability_changed.connect(lambda ok, d: fails.append((ok, d)))
    e._last_activity = time.monotonic() - 5
    e._check_health()
    assert not e.is_active() and fails and fails[0][0] is False
    assert out._qt._v == 0.6 and e.unavailable_code() == "failed"
    e.set_curve([1] * 10, 0)
    assert not e.is_active()          # tidak menyala lagi pada sesi yang sama


def test_watchdog_stays_quiet_while_paused_or_loading(app):
    p, e, out = make_engine(app)
    e.set_curve(*curve(app))
    p._state = 2
    e._last_activity = time.monotonic() - 99
    e._check_health()
    assert e.is_active()
    p._state, p._status = 1, 2
    e._last_activity = time.monotonic() - 99
    e._check_health()
    assert e.is_active()


def test_backlog_over_limit_disables_eq(app):
    p, e, out = make_engine(app)
    e.set_curve(*curve(app))
    e.feed(FakeBuf(app, tone(1024)))
    QAudioSink.instances[-1].free = 0
    ok = True
    for _ in range(80):
        ok = e.feed(FakeBuf(app, tone(4096)))
        if not ok:
            break
    assert not ok and not e.is_active() and "waktu nyata" in e.failed_detail()


def test_output_format_fallback_and_safe_failure(app):
    p, e, out = make_engine(app)
    e.set_curve(*curve(app))
    shim.FakeDevice.supported = {4}      # hanya float32
    try:
        assert e.feed(FakeBuf(app, tone(2048), kind="int32")) is True and e._out_kind == "float32"
        p, e, out = make_engine(app)
        e.set_curve(*curve(app))
        shim.FakeDevice.supported = set()
        assert e.feed(FakeBuf(app, tone(2048))) is False
        assert not e.is_active() and out._qt._v == out._volume
    finally:
        shim.FakeDevice.supported = None


def test_sample_rate_change_reopens_sink(app):
    p, e, out = make_engine(app)
    e.set_curve(*curve(app))
    e.feed(FakeBuf(app, tone(1024)))
    n = len(QAudioSink.instances)
    e.feed(FakeBuf(app, np.zeros((1024, 2)), rate=48000))
    assert len(QAudioSink.instances) == n + 1


def test_unavailable_codes(app, patch):
    e = app.EqualizerEngine(shim.QMediaPlayer())
    assert e.unavailable_code() == "buffer"
    e.set_curve(*curve(app))
    assert not e.is_active()
    patch.set(app, "np", None)
    e.set_buffer_output_available(True)
    assert e.unavailable_code() == "numpy"
