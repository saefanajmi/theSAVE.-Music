import json
import os
import types

import qt_stub as shim
from helpers import FakeDB, make_tracks, make_window


def build_ui(o):
    o.btn_mute = types.SimpleNamespace(set_icon_type=lambda t: o.shown.append("mute:" + t))
    o.btn_shuffle = types.SimpleNamespace(set_active=lambda v: o.shown.append(f"shuffle:{v}"))
    o.btn_repeat = types.SimpleNamespace(setToolTip=lambda t: None,
                                         set_active=lambda v, badge="": o.shown.append(f"repeat:{v}:{badge}"))
    o.btn_play = types.SimpleNamespace(set_icon_type=lambda t: o.shown.append("play:" + t))
    o.mini_eq = o.hero_spectrum = o.mini_window = o.side_drawer = shim.Anything()
    return o


def test_save_session_writes_state_and_queue_only_when_changed(app, tmp_path):
    tracks = make_tracks(tmp_path)
    db = FakeDB()
    o = make_window(app, tracks, db=db, shuffle=True, repeat=2)
    o._user_volume = 0.35
    app.TheSavePlayer._start_playback_from_list(o, tracks, 6)
    o.player.pos = 73500
    app.TheSavePlayer._save_session_state(o)
    assert json.loads(db.d["session_state"]) == {
        "volume": 35, "shuffle": True, "repeat": 2, "track": tracks[6]["path"], "position": 73500}
    assert json.loads(db.d["session_queue"]) == [t["path"] for t in tracks]
    db.writes.clear()
    app.TheSavePlayer._save_session_state(o)
    assert db.writes == ["session_state"]


def saved_db(app, tmp_path, tracks):
    db = FakeDB()
    o = make_window(app, tracks, db=db, shuffle=True, repeat=2)
    o._user_volume = 0.35
    app.TheSavePlayer._start_playback_from_list(o, tracks, 6)
    o.player.pos = 73500
    app.TheSavePlayer._save_session_state(o)
    return db


def test_restore_loads_last_track_paused_at_saved_position(app, tmp_path):
    tracks = make_tracks(tmp_path)
    db = saved_db(app, tmp_path, tracks)
    o = build_ui(make_window(app, tracks, db=db))
    o._session = app.TheSavePlayer._read_session_state(o)
    assert o._session == {"volume": 35, "shuffle": True, "repeat": 2, "track": tracks[6]["path"], "position": 73500}
    o.is_shuffle, o.repeat_mode, o._user_volume = True, 2, 0.35
    app.TheSavePlayer._restore_session(o)
    assert o.current_index == 6 and len(o.play_queue) == 10
    assert ("play",) not in o.player.calls and o._restored_paused and o._pending_seek_ms == 73500
    assert "play:play" in o.shown and "shuffle:True" in o.shown and "repeat:True:1" in o.shown
    app.TheSavePlayer._on_media_status_changed(o, app.QMediaPlayer.LoadedMedia)
    assert o.player.calls[-1] == ("pos", 73500) and o._pending_seek_ms == 0


def test_position_too_close_to_end_is_not_restored(app, tmp_path):
    o = make_window(app, make_tracks(tmp_path))
    o._pending_seek_ms = 199000
    app.TheSavePlayer._on_media_status_changed(o, app.QMediaPlayer.LoadedMedia)
    assert ("pos", 199000) not in o.player.calls


def test_deleted_last_track_restores_queue_without_autoplay(app, tmp_path):
    tracks = make_tracks(tmp_path)
    db = saved_db(app, tmp_path, tracks)
    os.remove(tracks[6]["path"])
    o = build_ui(make_window(app, tracks, db=db))
    o._session = app.TheSavePlayer._read_session_state(o)
    app.TheSavePlayer._restore_session(o)
    assert o.current_index == -1 and not o.player.calls and len(o.play_queue) == 10


def test_error_on_restored_track_does_not_skip_or_autoplay(app, tmp_path):
    shim.QTimer.singles.clear()
    o = make_window(app, make_tracks(tmp_path))
    o._restored_paused, o._pending_seek_ms = True, 5000
    o.current_track_path = str(tmp_path / "t0.mp3")
    o.lbl_now_artist = shim.Anything()
    o.btn_play = o.mini_eq = o.hero_spectrum = o.mini_window = shim.Anything()
    app.TheSavePlayer._on_player_error(o, 1, "rusak")
    assert not shim.QTimer.singles and o._pending_seek_ms == 0


def test_corrupt_or_out_of_range_session_data_is_sanitised(app, tmp_path):
    db = FakeDB()
    o = make_window(app, make_tracks(tmp_path), db=db)
    defaults = {"volume": 80, "shuffle": False, "repeat": 0, "track": "", "position": 0}
    db.d["session_state"] = "{bukan json"
    assert app.TheSavePlayer._read_session_state(o) == defaults
    db.d["session_state"] = json.dumps({"volume": 999, "repeat": 9, "position": -5})
    r = app.TheSavePlayer._read_session_state(o)
    assert r["volume"] == 100 and r["repeat"] == 2 and r["position"] == 0


def test_window_geometry_roundtrip(app, tmp_path):
    o = make_window(app, make_tracks(tmp_path))
    raw, restored = b"\x01\xd9\xd0\xcb\x00\x03geometri", {}
    o.saveGeometry = lambda: shim.QByteArray(raw)
    o.restoreGeometry = lambda ba: restored.setdefault("g", bytes(ba.data()))
    app.TheSavePlayer._save_window_geometry(o)
    assert o.db.d["window_geometry"] == raw.hex()
    app.TheSavePlayer._restore_window_geometry(o)
    assert restored["g"] == raw
