import random
import types

import qt_stub as shim
from helpers import make_tracks, make_window


# ---------------- Shuffle & riwayat ----------------
def test_shuffle_plays_each_track_once_then_stops_without_repeat(app, tmp_path):
    random.seed(7)
    tracks = make_tracks(tmp_path)
    o = make_window(app, tracks, shuffle=True)
    W = app.TheSavePlayer
    W._start_playback_from_list(o, tracks, 0)
    played = [o.current_track_path]
    while o._has_next_track():
        W.play_next(o)
        played.append(o.current_track_path)
    assert len(played) == 10 and len(set(played)) == 10
    assert not o._has_next_track()
    last = o.current_track_path
    W.play_next(o)                      # tombol manual setelah siklus habis: siklus baru
    assert o.current_track_path != last
    o.repeat_mode = 1
    o._shuffle_cycle = set(played)
    assert o._has_next_track()


def test_shuffle_repeat_all_has_no_early_repeats(app, tmp_path):
    tracks = make_tracks(tmp_path)
    W = app.TheSavePlayer
    random.seed(11)
    for _ in range(100):
        o = make_window(app, tracks, shuffle=True, repeat=1)
        W._start_playback_from_list(o, tracks, 0)
        seq = [o.current_track_path]
        for _ in range(19):
            W.play_next(o)
            seq.append(o.current_track_path)
        assert len(set(seq[:10])) == 10 and len(set(seq[9:19])) == 10 and seq[10] != seq[9]


def test_previous_in_shuffle_follows_real_history(app, tmp_path):
    random.seed(3)
    tracks = make_tracks(tmp_path)
    W = app.TheSavePlayer
    o = make_window(app, tracks, shuffle=True)
    W._start_playback_from_list(o, tracks, 4)
    seq = [o.current_track_path]
    for _ in range(3):
        W.play_next(o)
        seq.append(o.current_track_path)
    o.player.pos = 0
    for expected in (seq[2], seq[1], seq[0]):
        W.play_prev(o)
        assert o.current_track_path == expected
    W.play_prev(o)                      # riwayat habis: ulang lagu ini
    assert o.current_track_path == seq[0] and o.player.calls[-1] == ("pos", 0)
    W.play_next(o)
    assert o.current_track_path not in seq


def test_previous_without_shuffle_steps_back_one_index(app, tmp_path):
    tracks = make_tracks(tmp_path)
    o = make_window(app, tracks)
    app.TheSavePlayer._start_playback_from_list(o, tracks, 5)
    o.player.pos = 0
    app.TheSavePlayer.play_prev(o)
    assert o.current_index == 4


def test_history_survives_removed_tracks(app, tmp_path):
    tracks = make_tracks(tmp_path)
    W = app.TheSavePlayer
    o = make_window(app, tracks, shuffle=True)
    W._start_playback_from_list(o, tracks, 0)
    W.play_next(o)
    gone = o._play_history[-1]
    o.play_queue = [t for t in o.play_queue if t["path"] != gone]
    o.player.pos = 0
    W.play_prev(o)
    assert o.current_track_path != gone


def test_toggle_shuffle_restarts_cycle_from_current_track(app, tmp_path):
    tracks = make_tracks(tmp_path)
    o = make_window(app, tracks)
    app.TheSavePlayer._start_playback_from_list(o, tracks, 2)
    app.TheSavePlayer.toggle_shuffle(o)
    assert o.is_shuffle and o._shuffle_cycle == {o.current_track_path}


# ---------------- Lewati lagu rusak ----------------
def window_for_errors(app, idx=0, n=5, repeat=0):
    o = types.SimpleNamespace()
    o.status = []
    o.current_track_path, o.current_index = f"/m/{idx}.mp3", idx
    o.play_queue = [{"path": f"/m/{i}.mp3"} for i in range(n)]
    o.repeat_mode, o.is_shuffle, o._consec_play_errors, o._error_skip_pending, o._lang = repeat, False, 0, False, "id"
    o._restored_paused, o._pending_seek_ms = False, 0
    o.lbl_now_artist = types.SimpleNamespace(setText=lambda t: None)
    o.player = types.SimpleNamespace(stop=lambda: o.status.append("stop"))
    o._show_status_message = lambda t, ms=0: o.status.append("msg:" + t)
    o._show_stopped_ui = lambda: o.status.append("icon:play")
    o._skip_failed_track = lambda p, n: app.TheSavePlayer._skip_failed_track(o, p, n)
    o.play_next = lambda: o.status.append("next")
    o._hide_missing_track = lambda p: o.status.append("hide:" + p)
    o._has_next_track = lambda: bool(o.play_queue) and (o.repeat_mode == 1 or o.current_index < len(o.play_queue) - 1)
    return o


def test_error_skips_to_next_once_without_double_skip(app):
    shim.QTimer.singles.clear()
    o = window_for_errors(app, idx=1)
    app.TheSavePlayer._on_player_error(o, 1, "File rusak")
    app.TheSavePlayer._on_player_error(o, 1, "File rusak (dobel)")
    assert o._error_skip_pending and len(shim.QTimer.singles) == 1
    shim.QTimer.singles.pop()()
    assert "next" in o.status and any(x.startswith("msg:Lagu dilewati") for x in o.status)


def test_error_does_not_skip_if_user_already_moved_on(app):
    shim.QTimer.singles.clear()
    o = window_for_errors(app, idx=1)
    app.TheSavePlayer._on_player_error(o, 1, "x")
    o.current_track_path = "/m/lain.mp3"
    shim.QTimer.singles.pop()()
    assert "next" not in o.status


def test_error_on_last_track_without_repeat_stops(app):
    shim.QTimer.singles.clear()
    o = window_for_errors(app, idx=4)
    app.TheSavePlayer._on_player_error(o, 1, "x")
    assert "stop" in o.status and "icon:play" in o.status and not shim.QTimer.singles


def test_too_many_consecutive_errors_stop_playback(app):
    shim.QTimer.singles.clear()
    o = window_for_errors(app, idx=0, n=20)
    o._consec_play_errors = 5
    app.TheSavePlayer._on_player_error(o, 1, "x")
    assert "stop" in o.status and any("dihentikan" in x for x in o.status) and o._consec_play_errors == 0


def test_no_error_is_ignored_and_missing_file_is_hidden(app):
    o = window_for_errors(app)
    app.TheSavePlayer._on_player_error(o, 0, "ok")
    assert not o.status
    o = window_for_errors(app, idx=1)
    app.TheSavePlayer._on_player_error(o, 1, "x")
    assert "hide:/m/1.mp3" in o.status and any("tidak ditemukan" in x for x in o.status)


# ---------------- Fade antar lagu ----------------
def test_fade_out_then_fade_in_trajectory(app):
    W, A = app.TheSavePlayer, shim.Anything
    out = app.AppAudioOutput(shim.QAudioOutput())
    out.setVolume(0.8)
    timer = shim.QTimer()
    dur = 30000
    s = types.SimpleNamespace(
        audio_output=out, _user_volume=0.8, _is_crossfading=False, _crossfade_sec=5, repeat_mode=0, is_shuffle=False,
        current_index=0, play_queue=[{"path": "a"}, {"path": "b"}], _crossfade_fade_in_timer=timer, _consec_play_errors=0,
        slider_seek=types.SimpleNamespace(isSliderDown=lambda: False, setValue=lambda v: None),
        lbl_elapsed=A(), side_drawer=A(), current_track_path="a", btn_play=A(), mini_eq=A(), hero_spectrum=A(), mini_window=A(), stack=A(),
        _current_table_tracks=[], artist_view=A(), genre_view=A(), _sync_now_playing_ui=lambda t: None,
        _note_track_started=lambda a, b: None, _restored_paused=False, _show_stopped_ui=lambda: None,
        _has_next_track=lambda: True, _pending_seek_ms=0, _update_windows_smtc=lambda *a, **k: None,
        player=types.SimpleNamespace(duration=lambda: dur, setSource=lambda u: None, play=lambda: None),
    )
    loads = []

    def play_next():
        s.current_index = 1
        W._load_and_play(s, s.play_queue[1])
        loads.append(round(out.volume(), 3))

    s.play_next = play_next
    s._finish_current_track = play_next
    s._mark_track_album_seen = lambda t: None
    s._step_crossfade_fade_in = lambda: W._step_crossfade_fade_in(s)
    vols = {}
    for pos in range(0, dur, 100):
        W._on_position_changed(s, pos)
        if pos in (24000, 26000, 28000):
            vols[pos] = round(out.volume(), 2)
        if s.current_index == 1:
            break
    assert vols == {24000: 0.8, 26000: 0.64, 28000: 0.32}      # fade-out linear 5 dtk terakhir
    assert loads == [0.05] and timer.isActive()               # lagu baru mulai pelan
    steps = 0
    while timer.isActive() and steps < 100:
        W._step_crossfade_fade_in(s)
        steps += 1
    assert steps <= 20 and abs(out.volume() - 0.8) < 1e-9 and not s._is_crossfading
