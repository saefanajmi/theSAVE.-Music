import sys

import pytest
import types

from helpers import make_window


def anim():
    return sys.modules["thesave.animations"]


@pytest.fixture(autouse=True)
def _loaded(app):
    """Muat paket thesave (stub) agar file ini bisa dijalankan sendiri."""


def test_clamp_and_lerp():
    a = anim()
    assert a.clamp01(-0.5) == 0.0 and a.clamp01(1.7) == 1.0 and a.clamp01(0.4) == 0.4
    assert a.lerp(0, 10, 0.25) == 2.5 and a.lerp(4, 2, 1.0) == 2


def test_motion_switch_roundtrip():
    a = anim()
    try:
        a.Motion.set_enabled(False)
        assert a.Motion.enabled is False
        a.Motion.set_enabled(1)
        assert a.Motion.enabled is True
    finally:
        a.Motion.set_enabled(True)


def test_animation_menu_texts_exist_in_both_languages():
    tr = sys.modules["thesave.i18n"].tr
    for key in ("menu_animations", "menu_animations_on", "menu_animations_off"):
        assert tr("id", key) != key and tr("en", key) != key, key
    assert tr("id", "menu_animations") != tr("en", "menu_animations")


def test_set_animations_enabled_saves_choice_and_flips_motion(app):
    a = anim()
    o = make_window(app, [])
    try:
        app.TheSavePlayer._set_animations_enabled(o, False)
        assert o.db.d["animations_enabled"] == "0" and a.Motion.enabled is False and o._animations_enabled is False
        app.TheSavePlayer._set_animations_enabled(o, True)
        assert o.db.d["animations_enabled"] == "1" and a.Motion.enabled is True
    finally:
        a.Motion.set_enabled(True)


class FakeReveal:
    def __init__(self): self.open = False
    def is_open(self): return self.open
    def set_open(self, v): self.open = bool(v)


class FakeBtn:
    def __init__(self): self.active = False
    def set_active(self, v, badge=""): self.active = v


def make_drawer_window(app):
    o = make_window(app, [])
    st = {"idx": 0}
    o.drawer_reveal = FakeReveal()
    o.side_drawer = types.SimpleNamespace(
        drawer_stack=types.SimpleNamespace(currentIndex=lambda: st["idx"]),
        set_tab=lambda i: st.__setitem__("idx", i),
    )
    o.btn_queue, o.btn_lyrics = FakeBtn(), FakeBtn()
    return o


def test_toggle_drawer_opens_closes_and_switches_tab(app):
    o = make_drawer_window(app)
    toggle = app.TheSavePlayer._toggle_drawer
    toggle(o, 0)
    assert o.drawer_reveal.open and o.btn_queue.active and not o.btn_lyrics.active
    toggle(o, 1)   # tab lain: tetap terbuka, hanya berpindah tab
    assert o.drawer_reveal.open and o.btn_lyrics.active and not o.btn_queue.active
    toggle(o, 1)   # tab yang sama: menutup
    assert not o.drawer_reveal.open and not o.btn_lyrics.active and not o.btn_queue.active


def test_settle_grid_layout_repeats_until_metrics_converge(app):
    """Penataan grid awal diulang sampai kolom/lebar kartu stabil (scrollbar muncul -> viewport menyusut),
    supaya tidak ada penataan ulang yang terlihat setelah jendela tampil."""
    o = make_window(app, [])
    passes = []
    results = [(4, 171, 25, 776), (4, 169, 24, 766), (4, 169, 24, 766), (4, 169, 24, 766)]
    state = {}

    def fake_relayout():
        cols, card_w, margin, vp = results[len(passes)]
        passes.append(1)
        o._grid_cols, o._grid_card_w, o._grid_side_margin = cols, card_w, margin
        state["vp"] = vp

    o._relayout_grid = fake_relayout
    o.scroll_area = types.SimpleNamespace(viewport=lambda: types.SimpleNamespace(width=lambda: state["vp"]))
    stopped = []
    o.resize_timer = types.SimpleNamespace(stop=lambda: stopped.append(True))
    app.TheSavePlayer._settle_grid_layout(o)
    assert len(passes) == 3      # 2 penataan untuk konvergen + 1 untuk memastikan hasilnya sama
    assert stopped == [True]     # timer resize dibatalkan agar tidak menata ulang lagi setelah tampil


def test_first_show_runs_settle_only_once(app):
    o = make_window(app, [])
    calls = []
    o._settle_grid_layout = lambda: calls.append(1)
    o._first_show_done = False
    o._startup_pending = False
    o._startup_deadline = 0.0
    o._startup_probe = types.SimpleNamespace(start=lambda: None)
    o.layout = lambda: None
    o.centralWidget = lambda: None
    app.TheSavePlayer.showEvent(o, object())
    app.TheSavePlayer.showEvent(o, object())
    assert len(calls) == 1
