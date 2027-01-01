"""Blok seleksi (seret mouse) di grid album dan klik area kosong untuk membatalkan pilihan."""
import types

import qt_stub as shim
from helpers import make_tracks, make_window

KEYS = [("artis", f"album {i}") for i in range(12)]


class Pt:
    def __init__(self, x, y): self._x, self._y = x, y
    def x(self): return self._x
    def y(self): return self._y
    def toPoint(self): return self


class Ev:
    def __init__(self, kind, x=0, y=0, button=1, gy=None):
        self.kind, self.pt, self.btn = kind, Pt(x, y), button
        self.gpt = Pt(x, y if gy is None else gy)
    def type(self): return self.kind
    def button(self): return self.btn
    def position(self): return self.pt
    def globalPosition(self): return self.gpt


class Card:
    def __init__(self): self.selected = False
    def set_selected(self, v): self.selected = v


def grid_window(app, patch, tmp_path, child_at=None, held=False):
    o = make_window(app, make_tracks(tmp_path, 1))
    o.visible_album_keys = list(KEYS)
    o._grid_cols, o._grid_row_h, o._grid_card_w, o._grid_side_margin = 4, 220, 150, 20
    o._active_cards = {k: Card() for k in KEYS}
    o.log = []
    o.grid_container = types.SimpleNamespace(childAt=lambda p: child_at, width=lambda: 700)
    o._band = types.SimpleNamespace(
        setGeometry=lambda *a: o.log.append(("band", a)), show=lambda: o.log.append("show"),
        hide=lambda: o.log.append("hide"), raise_=lambda: None)
    bar = types.SimpleNamespace(value=lambda: 100, setValue=lambda v: o.log.append(("scroll", v)))
    viewport = types.SimpleNamespace(mapFromGlobal=lambda p: p, height=lambda: 500)
    o.scroll_area = types.SimpleNamespace(viewport=lambda: viewport, verticalScrollBar=lambda: bar)
    o._announce_selection = lambda: o.log.append("announce")
    o._clear_all_selection = lambda: (o.log.append("clear"), o._selected_albums.clear())
    patch.set(app, "multi_select_held", lambda: held)
    patch.set(app, "QApplication", types.SimpleNamespace(startDragDistance=lambda: 10))
    return o


def test_rectangle_selects_exactly_the_cards_it_touches(app, patch, tmp_path):
    o = grid_window(app, patch, tmp_path)
    W = app.TheSavePlayer
    # kolom x: 20-170, 184-334, 348-498, 512-662 ; baris y: 8-208, 228-428, 448-648
    assert W._albums_in_rect(o, 190, 10, 360, 100) == {KEYS[1], KEYS[2]}
    assert W._albums_in_rect(o, 0, 0, 700, 10) == set(KEYS[:4])
    assert W._albums_in_rect(o, 30, 150, 190, 300) == {KEYS[0], KEYS[1], KEYS[4], KEYS[5]}
    assert W._albums_in_rect(o, 0, 5000, 700, 6000) == set()                  # di bawah semua kartu
    assert W._albums_in_rect(o, 172, 10, 180, 100) == set()                   # tepat di celah antar kartu
    assert len(W._albums_in_rect(o, 0, 0, 700, 5000)) == 12


def test_drag_from_empty_space_selects_with_live_highlight(app, patch, tmp_path):
    o = grid_window(app, patch, tmp_path)
    W = app.TheSavePlayer
    assert W._handle_grid_mouse(o, Ev(app.QEvent.MouseButtonPress, 180, 215)) is True and o._band_origin == (180, 215)
    assert W._handle_grid_mouse(o, Ev(app.QEvent.MouseMove, 184, 218)) is True and not o._band_moved   # < ambang geser
    assert o._selected_albums == set() and "show" not in o.log
    W._handle_grid_mouse(o, Ev(app.QEvent.MouseMove, 360, 300))
    assert o._band_moved and ("show" in o.log) and o._selected_albums == {KEYS[5], KEYS[6]}
    assert o.log[-1] != "announce" and o._active_cards[KEYS[5]].selected and not o._active_cards[KEYS[0]].selected
    W._handle_grid_mouse(o, Ev(app.QEvent.MouseMove, 40, 300))                                          # menyusut/berbalik arah
    assert o._selected_albums == {KEYS[4]}                       # tepi kanan 180 belum mencapai kartu berikutnya (x=184)
    assert W._handle_grid_mouse(o, Ev(app.QEvent.MouseButtonRelease, 40, 300)) is True
    assert o._band_origin is None and "hide" in o.log and o.log[-1] == "announce" and "clear" not in o.log


def test_ctrl_drag_adds_to_the_existing_selection(app, patch, tmp_path):
    o = grid_window(app, patch, tmp_path, held=True)
    o._selected_albums = {KEYS[11]}
    W = app.TheSavePlayer
    W._handle_grid_mouse(o, Ev(app.QEvent.MouseButtonPress, 190, 20))
    W._handle_grid_mouse(o, Ev(app.QEvent.MouseMove, 360, 100))
    assert o._selected_albums == {KEYS[11], KEYS[1], KEYS[2]}


def test_plain_click_on_empty_space_clears_selection_but_ctrl_click_does_not(app, patch, tmp_path):
    W = app.TheSavePlayer
    o = grid_window(app, patch, tmp_path)
    o._selected_albums = {KEYS[0], KEYS[3]}
    W._handle_grid_mouse(o, Ev(app.QEvent.MouseButtonPress, 700, 900))
    W._handle_grid_mouse(o, Ev(app.QEvent.MouseButtonRelease, 700, 900))
    assert "clear" in o.log and o._selected_albums == set()
    o = grid_window(app, patch, tmp_path, held=True)
    o._selected_albums = {KEYS[0]}
    W._handle_grid_mouse(o, Ev(app.QEvent.MouseButtonPress, 700, 900))
    W._handle_grid_mouse(o, Ev(app.QEvent.MouseButtonRelease, 700, 900))
    assert "clear" not in o.log and o._selected_albums == {KEYS[0]}


def test_press_on_a_card_is_left_to_the_card(app, patch, tmp_path):
    o = grid_window(app, patch, tmp_path, child_at=object())
    W = app.TheSavePlayer
    assert W._handle_grid_mouse(o, Ev(app.QEvent.MouseButtonPress, 100, 100)) is False and o._band_origin is None
    assert W._handle_grid_mouse(o, Ev(app.QEvent.MouseButtonRelease, 100, 100)) is False   # klik kartu tetap membuka album
    assert W._handle_grid_mouse(o, Ev(app.QEvent.MouseButtonPress, 100, 100, button=2)) is False


def test_dragging_past_the_edge_scrolls_the_grid(app, patch, tmp_path):
    o = grid_window(app, patch, tmp_path)
    W = app.TheSavePlayer
    W._handle_grid_mouse(o, Ev(app.QEvent.MouseButtonPress, 100, 300))
    W._handle_grid_mouse(o, Ev(app.QEvent.MouseMove, 120, 650, gy=560))          # 60 px di bawah viewport 500
    assert ("scroll", 160) in o.log
    W._handle_grid_mouse(o, Ev(app.QEvent.MouseMove, 120, 100, gy=-30))
    assert ("scroll", 70) in o.log


def test_events_on_other_pages_or_widgets_are_ignored(app, patch, tmp_path):
    o = grid_window(app, patch, tmp_path)
    o.stack = types.SimpleNamespace(currentIndex=lambda: 1)
    o.resize_timer = shim.Anything()
    assert app.TheSavePlayer.eventFilter(o, o.grid_container, Ev(app.QEvent.MouseButtonPress, 5, 5)) is not True
    assert o._band_origin is None


def test_click_on_any_blank_area_of_the_window_clears_selection(app, patch, tmp_path):
    W = app.TheSavePlayer
    o = make_window(app, make_tracks(tmp_path, 1))
    cleared = []
    o._clear_all_selection = lambda: cleared.append(1)
    patch.set(app, "multi_select_held", lambda: False)
    W.mousePressEvent(o, Ev(app.QEvent.MouseButtonPress, button=1))
    W.mousePressEvent(o, Ev(app.QEvent.MouseButtonPress, button=2))              # klik kanan: untuk menu, jangan batalkan
    assert cleared == [1]
    patch.set(app, "multi_select_held", lambda: True)
    W.mousePressEvent(o, Ev(app.QEvent.MouseButtonPress, button=1))              # Ctrl/Shift: sedang menyusun pilihan
    assert cleared == [1]
