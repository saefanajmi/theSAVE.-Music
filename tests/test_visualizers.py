import os
import sys


def viz():
    return sys.modules["thesave.visualizers"]


def tr():
    return sys.modules["thesave.i18n"].tr


# ---------------- daftar gaya ----------------
def test_styles_are_unique_and_default_is_listed():
    v = viz()
    assert len(set(v.VISUALIZER_STYLES)) == len(v.VISUALIZER_STYLES) == 12
    assert v.DEFAULT_STYLE in v.VISUALIZER_STYLES
    assert v.WAVE_STYLES <= set(v.VISUALIZER_STYLES)


def test_normalize_style_falls_back_to_default():
    v = viz()
    assert v.normalize_style("vu") == "vu"
    assert v.normalize_style("ambient") == "terrain3d" and v.normalize_style("particles") == "sphere3d"      # pilihan lama dialihkan
    assert v.normalize_style("tidak-ada") == v.DEFAULT_STYLE and v.normalize_style("") == v.DEFAULT_STYLE


def test_every_style_has_painter_and_names_in_both_languages():
    v = viz()
    names = set()
    for sid in v.VISUALIZER_STYLES:
        assert hasattr(v.VisualizerWidget, f"_paint_{sid}"), sid
        for lang in ("id", "en"):
            assert tr()(lang, f"viz_{sid}") != f"viz_{sid}", (lang, sid)
        names.add(tr()("id", f"viz_{sid}"))
    assert len(names) == len(v.VISUALIZER_STYLES)      # tidak ada nama ganda


def test_viz_settings_texts_exist_in_both_languages():
    for key in ("tab_visual", "lbl_viz_style", "hint_viz_style"):
        assert tr()("id", key) != key and tr()("en", key) != key, key


# ---------------- fungsi murni visualizer ----------------
def test_interpolate_bands_endpoints_and_floor():
    v = viz()
    bands = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
    out = v.interpolate_bands(bands, 40)
    assert len(out) == 40 and abs(out[0] - 0.1) < 1e-9 and abs(out[-1] - 1.0) < 1e-9
    assert all(a <= b + 1e-9 for a, b in zip(out, out[1:]))          # deret naik tetap naik
    assert min(v.interpolate_bands([0.0] * 10, 12)) == 0.04          # lantai


def test_catmull_rom_length_and_passes_through_control_points():
    v = viz()
    vals = [0.2, 0.9, 0.1, 0.6]
    out = v.catmull_rom(vals, 4)
    assert len(out) == (len(vals) - 1) * 4 + 1
    assert [round(out[i * 4], 9) for i in range(len(vals))] == vals
    assert v.catmull_rom([0.5], 4) == [0.5]


def test_band_energy_and_meter_scale_are_bounded_and_monotonic():
    v = viz()
    assert v.band_energy([0.08] * 10, 0, 3) == 0.0 and v.band_energy([1.0] * 10, 0, 3) == 1.0
    assert v.band_energy([0.5] * 10, 5, 5) == 0.0
    assert v.level_to_meter(0.0) == 0.0 and v.level_to_meter(1.0) == 1.0
    levels = [v.level_to_meter(x) for x in (0.005, 0.01, 0.1, 0.5, 1.0)]
    assert levels == sorted(levels) and 0.0 < levels[0] < levels[-1] <= 1.0
    assert v.level_to_meter(0.001) == 0.0            # di bawah -48 dB dianggap senyap


def test_heat_color_alpha_grows_and_vu_segments_change_color():
    v = viz()
    alphas = [v.heat_rgba(x / 10)[3] for x in range(11)]
    assert alphas[0] == 0 and alphas[-1] == 255 and alphas == sorted(alphas)
    assert v.vu_segment_rgb(0.3) == v._VU_GREEN and v.vu_segment_rgb(0.7) == v._VU_YELLOW
    assert v.vu_segment_rgb(0.95) == v._VU_RED


def test_demo_frame_shapes_and_ranges():
    v = viz()
    for t in (0, 17, 400):
        bands, wl, wr, rl, rr = v.demo_frame(t)
        assert len(bands) == 10 and all(0.08 <= b <= 0.95 for b in bands)
        assert len(wl) == len(wr) == v.WAVE_POINTS and all(-1.0 <= x <= 1.0 for x in wl + wr)
        assert 0.0 < rl < 1.0 and 0.0 < rr < 1.0


def test_fit_wave_pads_and_truncates():
    v = viz()
    assert len(v.fit_wave([0.1] * 5)) == v.WAVE_POINTS and v.fit_wave([0.1] * 5)[:5] == [0.1] * 5
    assert len(v.fit_wave([0.2] * 500)) == v.WAVE_POINTS


def test_frame_levels_rms():
    f = sys.modules["thesave.fft"].frame_levels
    assert f([], []) == (0.0, 0.0)
    l, r = f([0.5, -0.5, 0.5, -0.5], [1.0, -1.0])
    assert abs(l - 0.5) < 1e-9 and abs(r - 1.0) < 1e-9


def test_project_3d_perspective_and_depth():
    v = viz()
    sx, sy, z = v.project_3d(0.0, 0.0, 0.0, 0.0, 0.0, 3.0)
    assert (round(sx, 9), round(sy, 9), round(z, 9)) == (0.0, 0.0, 0.0)
    near = v.project_3d(1.0, 0.0, -1.0, 0.0, 0.0, 3.0)
    far = v.project_3d(1.0, 0.0, 1.0, 0.0, 0.0, 3.0)
    assert near[0] > far[0] and near[2] < far[2]                      # yang dekat tampak lebih lebar dan berkedalaman kecil
    up = v.project_3d(0.0, 1.0, 0.0, 0.0, 0.5, 3.0)
    assert up[1] > 0.0                                                # y positif = ke atas layar
    back = v.project_3d(0.0, 0.0, 1.0, 0.0, 0.5, 3.0)
    assert back[1] > 0.0                                              # titik jauh naik di layar saat kamera menunduk


def test_fit_view_fits_points_inside_box_and_limits_stretch():
    v = viz()
    pts = [(-1.0, -0.5), (1.0, -0.5), (1.0, 0.5), (-1.0, 0.5)]
    kx, ky, ox, oy = v.fit_view(pts, 400.0, 100.0)
    for sx, sy in pts:
        px, py = ox + sx * kx, oy - sy * ky
        assert 0.0 <= px <= 400.0 and 0.0 <= py <= 100.0
    assert kx <= ky * 2.2 + 1e-9
    kx2, ky2, _, _ = v.fit_view(pts, 100.0, 400.0)
    assert ky2 <= kx2 * 2.2 + 1e-9


def test_sphere_helpers():
    v = viz()
    assert v.sphere_radius(0.0) == 1.0 and abs(v.sphere_radius(1.0) - 1.55) < 1e-9
    assert v.mirror_index(0, 32, 24) == 0 and v.mirror_index(16, 32, 24) == 23
    assert all(v.mirror_index(m, 32, 24) == v.mirror_index(32 - m, 32, 24) for m in range(1, 32))      # simetris


# ---------------- pengaturan di jendela utama ----------------
def test_viz_style_change_is_saved_and_applied(app):
    from helpers import make_window
    calls = []
    o = make_window(app, [])
    o.hero_spectrum = type("H", (), {"set_style": lambda self, s: calls.append(s)})()
    app.TheSavePlayer._on_viz_style_changed(o, "circular")
    assert o.db.d["viz_style"] == "circular" and o._viz_style == "circular" and calls == ["circular"]
    app.TheSavePlayer._on_viz_style_changed(o, "ngawur")
    assert o._viz_style == viz().DEFAULT_STYLE and o.db.d["viz_style"] == viz().DEFAULT_STYLE


# ---------------- mesin keadaan visualizer (tanpa menggambar) ----------------
def _settle(w, max_ticks=600):
    for n in range(max_ticks):
        if not w._moving():
            return n
        w._tick()
    return None


def test_tick_runs_for_every_style_and_settles_after_stop():
    v = viz()
    for sid in v.VISUALIZER_STYLES:
        w = v.VisualizerWidget(style=sid)
        w.set_playing(True)
        for _ in range(40):                      # tanpa data nyata: bingkai demo mengisi semua keadaan
            w._tick()
        assert max(w._vals) > 0.1 and max(abs(x) for x in w._wave_l) > 0.05, sid
        assert w._lvl[0] > 0.05 and w._energy[0] > 0.0, sid
        w.set_playing(False)
        assert _settle(w) is not None, f"gaya {sid} tidak pernah berhenti (timer akan jalan terus saat idle)"
        assert max(w._vals) < 0.1 and max(w._lvl) < 0.01, sid


def test_history_styles_record_frames_and_settle():
    v = viz()
    for sid in ("terrain3d", "sphere3d"):
        w = v.VisualizerWidget(style=sid)
        w.set_playing(True)
        for _ in range(60):
            w._tick()
        assert len(w._hist) == v.HIST_LEN and max(w._hist[0]) > 0.1, sid       # baris terbaru terisi
        w.set_playing(False)
        assert _settle(w) is not None and max(max(r) for r in w._hist) < 0.06, sid
    w = v.VisualizerWidget(style="terrain3d")
    assert max(max(r) for r in w._hist) == 0.04
    s = v.VisualizerWidget(style="spectrogram")
    s.set_playing(True)
    s._tick()
    s.set_playing(False)
    assert s._spec_idle == v.VisualizerWidget.SPEC_COLS
    assert _settle(s) is not None and s._spec_idle == 0


def test_push_frame_updates_targets_and_marks_live():
    v = viz()
    w = v.VisualizerWidget(style="vu")
    w.set_playing(True)
    w.push_frame([0.9] * 10, [0.5] * 128, [0.25] * 64, 0.4, 0.2)
    assert w._live_ticks == 8 and w._targets[0] > 0.8 and w._lvl_t == [0.4, 0.2]
    assert len(w._wave_tr) == v.WAVE_POINTS and w._wave_tr[0] == 0.25 and w._wave_tr[-1] == 0.0
    w.push_frame([0.1] * 5)                      # kurang dari 10 pita: diabaikan
    assert w._targets[0] > 0.8
    w.set_enabled(False)
    w.push_frame([0.2] * 10)                     # dimatikan: data tidak diterima
    assert w._targets[0] > 0.8
    assert w.needs_wave() is True and v.VisualizerWidget(style="bars").needs_wave() is False


def test_set_style_resets_transient_state():
    v = viz()
    w = v.VisualizerWidget(style="terrain3d")
    w.set_playing(True)
    for _ in range(20):
        w._tick()
    assert max(w._hist[0]) > 0.1
    w.set_style("tidak-ada")
    assert w.style() == v.DEFAULT_STYLE and max(max(r) for r in w._hist) == 0.04


# ---------------- ekstraksi PCM (jalur numpy) dengan buffer palsu ----------------
class FakeFormat:
    def __init__(self, sample_fmt, channels):
        self._f, self._c = sample_fmt, channels
    def sampleFormat(self): return self._f
    def channelCount(self): return self._c


class FakeBuffer:
    def __init__(self, raw: bytes, sample_fmt, channels, frames):
        self._raw, self._fmt, self._frames = raw, FakeFormat(sample_fmt, channels), frames
    def format(self): return self._fmt
    def frameCount(self): return self._frames
    def constData(self): return self._raw


def _int16_stereo(left, right):
    import numpy as np
    arr = np.empty(len(left) * 2, dtype="<i2")
    arr[0::2] = np.round(np.array(left) * 32767)
    arr[1::2] = np.round(np.array(right) * 32767)
    return arr.tobytes()


def test_extract_stereo_samples_splits_channels_and_computes_rms():
    fft = sys.modules["thesave.fft"]
    if fft._np is None:
        return
    fmt16 = fft.QAudioFormat.Int16
    left = [0.5] * 256
    right = [-0.25] * 256
    buf = FakeBuffer(_int16_stereo(left, right), fmt16, 2, 256)
    wl, wr, rl, rr = fft.extract_stereo_samples_from_buffer(buf)
    assert len(wl) == len(wr) == 128
    assert abs(wl[0] - 0.5) < 1e-3 and abs(wr[0] + 0.25) < 1e-3
    assert abs(rl - 0.5) < 1e-3 and abs(rr - 0.25) < 1e-3


def test_extract_stereo_samples_mono_source_duplicates_channel():
    fft = sys.modules["thesave.fft"]
    if fft._np is None:
        return
    import numpy as np
    raw = (np.array([0.4] * 64) * 32767).astype("<i2").tobytes()
    wl, wr, rl, rr = fft.extract_stereo_samples_from_buffer(FakeBuffer(raw, fft.QAudioFormat.Int16, 1, 64))
    assert wl == wr and len(wl) == 64 and abs(rl - 0.4) < 1e-3 and rl == rr


def test_extract_stereo_samples_bad_buffer_returns_empty():
    fft = sys.modules["thesave.fft"]
    assert fft.extract_stereo_samples_from_buffer(object()) == ([], [], 0.0, 0.0)
