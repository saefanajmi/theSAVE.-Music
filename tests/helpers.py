"""Pembantu bersama untuk uji: buffer audio palsu, DB palsu, pembuat objek jendela tanpa GUI."""
import types

import numpy as np

import qt_stub as shim

SR = 44100


def tone(n, f=100, ch=2, amp=0.2):
    return np.stack([amp * np.sin(2 * np.pi * f * np.arange(n) / SR)] * ch, axis=1)


class FakeBuf:
    def __init__(self, app, x, kind="int16", rate=SR):
        self._fmt = shim.QAudioFormat()
        self._fmt._rate, self._fmt._ch = rate, x.shape[1]
        self._fmt._fmt = {"int16": 2, "int32": 3, "float32": 4, "uint8": 1}[kind]
        self._raw = app.float_to_pcm(x, kind)
        self._n = x.shape[0]

    def format(self): return self._fmt
    def frameCount(self): return self._n
    def constData(self): return memoryview(self._raw)


def make_engine(app, player_state=1, media_status=5):
    shim.QAudioSink.instances.clear()
    player = shim.QMediaPlayer()
    player._state, player._status = player_state, media_status
    engine = app.EqualizerEngine(player)
    engine.set_buffer_output_available(True)
    out = app.AppAudioOutput(shim.QAudioOutput())
    out.attach_engine(engine)
    return player, engine, out


class FakeDB:
    def __init__(self): self.d, self.writes = {}, []
    def get_setting(self, k, default=""): return self.d.get(k, default)
    def set_setting(self, k, v): self.d[k] = v; self.writes.append(k)


class FakePlayer:
    def __init__(self): self.pos, self.dur, self.calls, self.src = 0, 200000, [], None
    def setSource(self, u): self.src = u; self.calls.append(("src", u))
    def play(self): self.calls.append(("play",))
    def position(self): return self.pos
    def duration(self): return self.dur
    def setPosition(self, p): self.pos = p; self.calls.append(("pos", p))
    def stop(self): self.calls.append(("stop",))


def make_window(app, tracks, db=None, shuffle=False, repeat=0):
    """TheSavePlayer tanpa GUI: metode ASLI dipakai, widget diganti stub."""
    o = app.TheSavePlayer.__new__(app.TheSavePlayer)
    o.db = db or FakeDB(); o._lang = "id"
    o.library = list(tracks); o.track_by_path = {t["path"]: t for t in tracks}; o.existing_paths = {t["path"] for t in tracks}
    o.play_queue, o.current_index, o.current_track_path = [], -1, ""
    o.is_shuffle, o.repeat_mode = shuffle, repeat
    o._shuffle_cycle, o._play_history, o._skip_history_push = set(), [], False
    o._finished_paths = set()
    o.album_infos, o.albums_index, o._active_cards = {}, {}, {}
    o._disliked = set()
    o._pending_seek_ms, o._restored_paused, o._session_queue_sig = 0, False, None
    o._deleted_paths, o._selected_albums, o._album_anchor = set(), set(), None
    o._band_origin, o._band_moved, o._band_base = None, False, set()
    o._is_crossfading, o._crossfade_sec, o._consec_play_errors, o._error_skip_pending = False, 0, 0, False
    o._user_volume = 0.8; o._crossfade_fade_in_timer = shim.QTimer()
    o.audio_output = app.AppAudioOutput(shim.QAudioOutput())
    o.player = FakePlayer()
    o._sync_now_playing_ui = lambda t: None; o._update_windows_smtc = lambda *a, **k: None
    o.stack = types.SimpleNamespace(currentIndex=lambda: 0)
    o.shown = []
    o._show_status_message = lambda t, ms=0: o.shown.append(t)
    return o


def make_tracks(tmp_path, n=10):
    tracks = []
    for i in range(n):
        p = tmp_path / f"t{i}.mp3"
        p.write_bytes(b"x")
        tracks.append({"path": str(p), "title": f"T{i}", "artist": "a", "album": "b"})
    return tracks
