import random
import time

import numpy as np

SR = 44100


def sine(freq, secs=1.5, ch=2, amp=0.1):
    t = np.arange(int(SR * secs)) / SR
    return np.stack([amp * np.sin(2 * np.pi * freq * t)] * ch, axis=1)


def run(dsp, x, chunk):
    outs = [dsp.process(x[i:i + chunk]) for i in range(0, len(x), chunk)]
    outs.append(dsp.drain())
    return np.concatenate(outs, axis=0)


def rms_db(a):
    return 20 * np.log10(np.sqrt(np.mean(a ** 2)) + 1e-12)


def test_frequency_response_matches_curve(app):
    pre, gains = app.EQ_PRESETS["Bass Boost"]
    for f in (32, 64, 125, 250, 1000, 4000, 8000, 16000):
        d = app.GraphicEqDSP(SR, 2)
        d.set_curve(gains, pre)
        x = sine(f)
        y = run(d, x, 2048)
        mid = slice(int(SR * 0.4), int(SR * 1.2))
        got = rms_db(y[mid]) - rms_db(x[mid])
        want = float(np.interp(np.log10(f), np.log10(app.EQ_BAND_FREQS), gains)) + pre
        assert abs(got - want) < 1.0, (f, got, want)


def test_output_length_equals_input(app):
    d = app.GraphicEqDSP(SR, 2)
    d.set_curve([3] * 10, 0)
    x = sine(1000, 1.0)
    assert len(run(d, x, 1500)) == len(x)


def test_result_independent_of_chunk_size(app):
    pre, gains = app.EQ_PRESETS["Bass Boost"]
    x = np.random.default_rng(1).uniform(-0.3, 0.3, (SR * 2, 2))
    d1, d2 = app.GraphicEqDSP(SR, 2), app.GraphicEqDSP(SR, 2)
    d1.set_curve(gains, pre)
    d2.set_curve(gains, pre)
    whole = run(d1, x, len(x))
    rnd, i, outs = random.Random(2), 0, []
    while i < len(x):
        n = rnd.choice([1, 7, 256, 441, 1024, 4096, 9000])
        outs.append(d2.process(x[i:i + n]))
        i += n
    outs.append(d2.drain())
    assert np.abs(whole - np.concatenate(outs)).max() < 1e-9


def test_impulse_stays_time_aligned(app):
    d = app.GraphicEqDSP(SR, 1)
    d.set_curve([6.0206] * 10, 0)  # ~x2
    x = np.zeros((20000, 1))
    x[5000, 0] = 0.25
    y = run(d, x, 3000)
    assert abs(int(np.argmax(np.abs(y[:, 0]))) - 5000) <= 1
    assert abs(y[:, 0].max() - 0.5) < 0.02


def test_reset_does_not_leak_old_audio(app):
    pre, gains = app.EQ_PRESETS["Bass Boost"]
    d = app.GraphicEqDSP(SR, 2)
    d.set_curve(gains, pre)
    d.process(sine(100, 0.3))
    d.reset()
    assert np.abs(d.process(np.zeros((8192, 2)))).max() < 1e-12


def test_pcm_codec_roundtrip(app):
    base = np.linspace(-0.8, 0.8, 1000).reshape(500, 2)
    for kind, tol in (("int16", 1e-4), ("int32", 1e-6), ("float32", 1e-6), ("uint8", 1 / 100)):
        back = app.pcm_to_float(app.float_to_pcm(base, kind), kind, 2)
        assert np.abs(back - base).max() < tol, kind


def test_soft_limiter_bounds_and_passes_quiet_signal(app):
    hot = np.array([[2.0, -3.0], [0.5, -0.5]])
    lim = app.soft_limit(hot)
    assert np.abs(lim).max() <= 1.0
    assert np.allclose(lim[1], hot[1])
    assert np.frombuffer(app.float_to_pcm(hot, "int16"), "<i2").max() <= 32767


def test_flat_curve_is_bypass(app):
    d = app.GraphicEqDSP(SR, 2)
    d.set_curve([0] * 10, 0)
    x = sine(500, 0.2)
    assert d.bypass and d.process(x) is x


def test_cpu_budget(app):
    pre, gains = app.EQ_PRESETS["Bass Boost"]
    d = app.GraphicEqDSP(SR, 2)
    d.set_curve(gains, pre)
    x = np.random.default_rng(3).uniform(-.3, .3, (SR * 10, 2))
    t = time.perf_counter()
    run(d, x, 2048)
    assert time.perf_counter() - t < 3.0   # 10 dtk audio harus jauh lebih cepat dari waktu nyata
