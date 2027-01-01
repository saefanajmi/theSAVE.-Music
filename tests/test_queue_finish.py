"""Lagu selesai keluar dari antrean, dan tanda "baru" hilang saat lagu diputar."""
import types

import qt_stub as shim
from helpers import FakeDB, make_tracks, make_window


def setup(app, tmp_path, n=4, **kw):
    tracks = make_tracks(tmp_path, n)
    o = make_window(app, tracks, **kw)
    o.side_drawer = shim.Anything()
    o.btn_play = o.mini_eq = o.hero_spectrum = o.mini_window = shim.Anything()
    o.eq_engine = shim.Anything()
    return app.TheSavePlayer, o, tracks


def finish(app, o):
    app.TheSavePlayer._on_media_status_changed(o, app.QMediaPlayer.EndOfMedia)


def paths(tracks):
    return [t["path"] for t in tracks]


def test_finished_tracks_leave_queue_until_empty(app, tmp_path):
    W, o, t = setup(app, tmp_path)
    W._start_playback_from_list(o, t, 0)
    for i in range(1, 4):
        finish(app, o)
        assert paths(o.play_queue) == paths(t[i:]) and o.current_index == 0
        assert o.current_track_path == t[i]["path"]
    finish(app, o)
    assert o.play_queue == [] and o.current_index == -1


def test_previous_brings_back_finished_track(app, tmp_path):
    for shuffle in (False, True):
        W, o, t = setup(app, tmp_path, shuffle=shuffle)
        W._start_playback_from_list(o, t, 0)
        finish(app, o)
        o.player.pos = 0
        W.play_prev(o)
        assert o.current_track_path == t[0]["path"] and len(o.play_queue) == 4
        assert o.play_queue[o.current_index] is t[0]


def test_manual_next_and_repeat_modes_keep_queue(app, tmp_path):
    W, o, t = setup(app, tmp_path)
    W._start_playback_from_list(o, t, 0)
    W.play_next(o)
    assert len(o.play_queue) == 4
    for repeat in (1, 2):
        o.repeat_mode = repeat
        finish(app, o)
        assert len(o.play_queue) == 4


def test_leftover_queue_is_not_replaced_after_last_track(app, tmp_path):
    W, o, t = setup(app, tmp_path)
    W._start_playback_from_list(o, t, 3)
    finish(app, o)
    assert paths(o.play_queue) == paths(t[:3]) and o.current_index == -1
    W._enqueue_many(o, [t[3]], False)
    assert paths(o.play_queue) == paths(t) and o.current_track_path == t[3]["path"]


def test_new_badge_cleared_only_when_enqueued_album_plays(app, tmp_path):
    seen = []
    db = FakeDB()
    db.mark_seen = seen.extend
    W, o, t = setup(app, tmp_path, db=db)
    t[2]["album"] = t[3]["album"] = "baru"
    key = app.get_track_album_key(t[2])
    o.albums_index, o.album_infos = {key: t[2:]}, {key: {"is_new": True}}
    badge = []
    o._active_cards = {key: types.SimpleNamespace(set_new=badge.append)}
    W._start_playback_from_list(o, t[:2], 0)
    W._enqueue_many(o, t[2:], False)
    assert not seen and o.album_infos[key]["is_new"]
    finish(app, o)
    finish(app, o)
    assert seen == paths(t[2:]) and badge == [False] and not o.album_infos[key]["is_new"]
