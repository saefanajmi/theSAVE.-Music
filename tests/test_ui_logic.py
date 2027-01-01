import sys
import types

import qt_stub as shim
from helpers import make_tracks, make_window


class Btn:
    def __init__(self): self.checked, self.enabled = True, True
    def setChecked(self, v): self.checked = v
    def setEnabled(self, v): self.enabled = v


class Sld:
    def __init__(self): self.v, self.blocked, self.enabled = 0, False, True
    def blockSignals(self, b): self.blocked = b
    def setValue(self, v): self.v = v
    def setEnabled(self, v): self.enabled = v


class Lbl:
    def __init__(self): self.t = ""
    def setText(self, t): self.t = t


def make_dialog(app):
    dlg = app.StudioSettingsDialog.__new__(app.StudioSettingsDialog)
    dlg._eq_preset, dlg._eq_preamp, dlg._eq_gains = "Flat", 0, [0] * 10
    dlg._preset_btns = {n: Btn() for n in app.EQ_PRESETS}
    dlg._band_sliders = [Sld() for _ in range(10)]
    dlg._band_val_labels = [Lbl() for _ in range(10)]
    dlg.slider_preamp, dlg.lbl_preamp_val, dlg._btn_reset_eq, dlg.lbl_eq_note = Sld(), Lbl(), Btn(), Lbl()
    dlg.emitted = []
    dlg.eq_changed.connect(lambda p, a, g: dlg.emitted.append((p, a, list(g))))
    return dlg


def test_preamp_slider_switches_to_custom_preset(app):
    dlg = make_dialog(app)
    app.StudioSettingsDialog._on_preamp_moved(dlg, -5)
    assert dlg.emitted[-1] == ("Custom", -5, [0] * 10)
    assert dlg.lbl_preamp_val.t == "-5 dB" and not any(b.checked for b in dlg._preset_btns.values())


def test_preset_syncs_preamp_slider_and_label(app):
    dlg = make_dialog(app)
    pre, gains = app.EQ_PRESETS["Bass Boost"]
    app.StudioSettingsDialog._apply_preset(dlg, "Bass Boost")
    assert dlg.emitted[-1] == ("Bass Boost", pre, list(gains))
    assert dlg.slider_preamp.v == pre and dlg.lbl_preamp_val.t == f"{pre:+d} dB" and not dlg.slider_preamp.blocked
    app.StudioSettingsDialog._on_band_moved(dlg, 0, 9)
    assert dlg.emitted[-1][0] == "Custom" and dlg.emitted[-1][1] == pre


def test_preamp_slider_is_disabled_together_with_eq(app):
    dlg = make_dialog(app)
    app.StudioSettingsDialog.set_eq_available(dlg, False, "catatan")
    assert dlg.slider_preamp.enabled is False and dlg.lbl_eq_note.t == "catatan"
    app.StudioSettingsDialog.set_eq_available(dlg, True)
    assert dlg.slider_preamp.enabled is True


def test_missing_track_is_hidden_from_views_but_not_database(app):
    tracks = [{"path": f"/x/{i}.mp3", "title": f"T{i}"} for i in range(3)]
    o = make_window(app, tracks)
    calls = []
    o._rebuild_albums_index_and_cards = lambda *a, **k: calls.append("rebuild")
    o.refresh_views = lambda **k: calls.append("refresh")
    o._update_empty_state = lambda: calls.append("empty")
    app.TheSavePlayer._hide_missing_track(o, "/x/1.mp3")
    assert [t["path"] for t in o.library] == ["/x/0.mp3", "/x/2.mp3"]
    assert "/x/1.mp3" not in o.track_by_path and "/x/1.mp3" not in o.existing_paths
    assert calls == ["rebuild", "refresh", "empty"]
    calls.clear()
    app.TheSavePlayer._hide_missing_track(o, "/x/1.mp3")
    assert not calls                                   # idempoten


def test_leftover_backup_notice_is_shown_but_plain_cleanup_is_silent(app, tmp_path):
    o = make_window(app, make_tracks(tmp_path))
    app.TheSavePlayer._on_temp_cleanup(o, 1, ["/m/d.thesave-bak.mp3"])
    assert "1 salinan cadangan" in o.shown[0] and "d.thesave-bak.mp3" in o.shown[0]
    o.shown.clear()
    app.TheSavePlayer._on_temp_cleanup(o, 3, [])
    assert not o.shown


def test_eq_texts_exist_in_both_languages(app):
    for lang in ("id", "en"):
        for key in ("eq_preamp_label", "eq_fail_note", "eq_active_note", "eq_no_numpy_note", "eq_inactive_note",
                    "temp_bak_notice", "play_file_missing", "play_skipped", "play_error_stop", "scan_progress"):
            assert app.tr(lang, key) != key, (lang, key)


def test_artist_view_signature_detects_changes_but_ignores_identical_data(app):
    sig = sys.modules["thesave.panels"].ArtistView._groups_signature
    t1 = {"path": "a.mp3", "title": "A", "artist": "X", "album": "Alb", "track_no": 1, "cover_hash": "h1", "is_favorite": False}
    g = [(("alb", "x"), "Alb", "X", [t1])]
    assert sig(g) == sig([(("alb", "x"), "Alb", "X", [dict(t1)])])           # salinan identik: tidak perlu bangun ulang
    assert sig(g) != sig([(("alb", "x"), "Alb", "X", [dict(t1, cover_hash="h2")])])   # sampul berubah: harus dibangun ulang
    assert sig(g) != sig([(("alb", "x"), "Alb", "X", [dict(t1, is_favorite=True)])])
