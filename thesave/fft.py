"""Analisis spektrum 10-band (FFT murni-Python) dan ekstraksi sampel PCM dari QAudioBuffer."""

import math
import struct

from PySide6.QtMultimedia import QAudioFormat

try:
    import numpy as _np
except ImportError:  # tanpa numpy: jalur Python murni di bawah tetap dipakai
    _np = None


# =========================================================
# PEMROSESAN SPEKTRUM FFT REAL-TIME & PARSER LIRIK .LRC
# =========================================================
_FFT_N = 128
_FFT_HANN = [0.5 - 0.5 * math.cos(2.0 * math.pi * i / (_FFT_N - 1)) for i in range(_FFT_N)]


def _build_fft_tables():
    idx = list(range(_FFT_N))
    j = 0
    for i in range(1, _FFT_N):
        bit = _FFT_N >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j ^= bit
        if i < j:
            idx[i], idx[j] = idx[j], idx[i]
    stages = []
    length = 2
    while length <= _FFT_N:
        half = length >> 1
        tw = [(math.cos(-2.0 * math.pi * k / length), math.sin(-2.0 * math.pi * k / length)) for k in range(half)]
        stages.append((length, half, tw))
        length <<= 1
    return idx, stages


_FFT_BITREV, _FFT_STAGES = _build_fft_tables()
_FFT_BIN_RANGES = [
    (0, 1), (1, 2), (2, 4), (4, 6), (6, 10),
    (10, 16), (16, 24), (24, 35), (35, 48), (48, _FFT_N // 2 - 1)
]


def compute_fft_10_bands(samples: list[float]) -> list[float]:
    """Menghitung energi 10 pita frekuensi dari 128 sampel PCM (radix-2 FFT; tabel dihitung sekali di awal)."""
    n = _FFT_N
    if len(samples) < n:
        samples = samples + [0.0] * (n - len(samples))
    re = [samples[r] * _FFT_HANN[r] for r in _FFT_BITREV]
    im = [0.0] * n

    for length, half, tw in _FFT_STAGES:
        for start in range(0, n, length):
            for k in range(half):
                w_re, w_im = tw[k]
                i1 = start + k
                i2 = i1 + half
                t_re = w_re * re[i2] - w_im * im[i2]
                t_im = w_re * im[i2] + w_im * re[i2]
                re[i2] = re[i1] - t_re
                im[i2] = im[i1] - t_im
                re[i1] += t_re
                im[i1] += t_im

    half_n = n // 2
    mags = [math.hypot(re[i], im[i]) / half_n for i in range(1, half_n)]

    bands = []
    for idx, (b0, b1) in enumerate(_FFT_BIN_RANGES):
        chunk = mags[b0:max(b0 + 1, b1)]
        peak = max(chunk) if chunk else 0.0
        boost = 1.0 + idx * 0.22
        val = min(1.0, math.log1p(peak * 18.0 * boost) / 2.2)
        bands.append(max(0.08, val))
    return bands


def _extract_numpy(raw: bytes, sample_fmt, channels: int, frame_count: int):
    """Jalur cepat: ambil <=128 sampel kanal pertama dengan numpy (tanpa loop struct.unpack per sampel).
    Mengembalikan None bila format tidak dikenali sehingga pemanggil memakai jalur Python murni."""
    specs = {
        QAudioFormat.Int16: ("<i2", 32768.0, 0.0),
        QAudioFormat.Int32: ("<i4", 2147483648.0, 0.0),
        QAudioFormat.Float: ("<f4", 1.0, 0.0),
        QAudioFormat.UInt8: ("u1", 128.0, 128.0),
    }
    spec = specs.get(sample_fmt)
    if spec is None:
        return None
    dtype, scale, offset = spec
    arr = _np.frombuffer(raw, dtype=_np.dtype(dtype))
    frames = min(frame_count, arr.size // channels)
    if frames <= 0:
        return []
    step = max(1, frames // 128)
    picked = arr[: frames * channels : channels][::step][:128].astype(_np.float64)
    out = (picked - offset) / scale
    if sample_fmt == QAudioFormat.Float:
        out = _np.clip(out, -1.0, 1.0)
    return out.tolist()


def extract_pcm_samples_from_buffer(buffer) -> list[float]:
    """Mengekstrak hingga 128 sampel mono ternormalisasi (-1.0..1.0) dari QAudioBuffer."""
    try:
        fmt = buffer.format()
        sample_fmt = fmt.sampleFormat()
        channels = max(1, fmt.channelCount())
        frame_count = buffer.frameCount()
        if frame_count <= 0:
            return []

        raw_view = buffer.constData() if hasattr(buffer, "constData") else buffer.data()
        raw = bytes(raw_view)
        if not raw:
            return []

        if _np is not None:
            fast = _extract_numpy(raw, sample_fmt, channels, frame_count)
            if fast is not None:
                return fast

        step = max(1, frame_count // 128)
        samples: list[float] = []

        if sample_fmt == QAudioFormat.Int16:
            bps = 2 * channels
            for f in range(0, frame_count, step):
                off = f * bps
                if off + 2 <= len(raw):
                    val = struct.unpack_from("<h", raw, off)[0]
                    samples.append(val / 32768.0)
                    if len(samples) >= 128:
                        break
        elif sample_fmt == QAudioFormat.Float:
            bps = 4 * channels
            for f in range(0, frame_count, step):
                off = f * bps
                if off + 4 <= len(raw):
                    val = struct.unpack_from("<f", raw, off)[0]
                    samples.append(max(-1.0, min(1.0, val)))
                    if len(samples) >= 128:
                        break
        elif sample_fmt == QAudioFormat.Int32:
            bps = 4 * channels
            for f in range(0, frame_count, step):
                off = f * bps
                if off + 4 <= len(raw):
                    val = struct.unpack_from("<i", raw, off)[0]
                    samples.append(val / 2147483648.0)
                    if len(samples) >= 128:
                        break
        elif sample_fmt == QAudioFormat.UInt8:
            bps = channels
            for f in range(0, frame_count, step):
                off = f * bps
                if off < len(raw):
                    samples.append((raw[off] - 128) / 128.0)
                    if len(samples) >= 128:
                        break
        return samples
    except Exception:
        return []


# =========================================================
# DATA STEREO UNTUK OSCILLOSCOPE & VU METER
# =========================================================
def frame_levels(left: list[float], right: list[float]) -> tuple[float, float]:
    """RMS kiri & kanan (0..1) dari sampel ternormalisasi. Murni Python, tanpa Qt."""
    def rms(xs: list[float]) -> float:
        return math.sqrt(sum(x * x for x in xs) / len(xs)) if xs else 0.0
    return min(1.0, rms(left)), min(1.0, rms(right))


def extract_stereo_samples_from_buffer(buffer) -> tuple[list[float], list[float], float, float]:
    """Hingga 128 sampel kiri & kanan (-1..1) untuk oscilloscope, plus RMS kiri & kanan dari SELURUH buffer untuk VU meter.
    Sumber mono: kiri = kanan. Mengembalikan ([], [], 0, 0) bila gagal. Tanpa numpy dipakai jalur mono (sampel terdesimasi)."""
    try:
        if _np is not None:
            fmt = buffer.format()
            channels = max(1, fmt.channelCount())
            frames = buffer.frameCount()
            specs = {
                QAudioFormat.Int16: ("<i2", 32768.0, 0.0),
                QAudioFormat.Int32: ("<i4", 2147483648.0, 0.0),
                QAudioFormat.Float: ("<f4", 1.0, 0.0),
                QAudioFormat.UInt8: ("u1", 128.0, 128.0),
            }
            spec = specs.get(fmt.sampleFormat())
            if spec is not None and frames > 0:
                dtype, scale, offset = spec
                raw = bytes(buffer.constData() if hasattr(buffer, "constData") else buffer.data())
                arr = _np.frombuffer(raw, dtype=_np.dtype(dtype))
                frames = min(frames, arr.size // channels)
                if frames > 0:
                    mat = (arr[: frames * channels].reshape(frames, channels).astype(_np.float64) - offset) / scale
                    mat = _np.clip(mat, -1.0, 1.0)
                    left = mat[:, 0]
                    right = mat[:, 1] if channels > 1 else left
                    step = max(1, frames // 128)
                    rl = float(_np.sqrt(_np.mean(left * left)))
                    rr = float(_np.sqrt(_np.mean(right * right)))
                    return left[::step][:128].tolist(), right[::step][:128].tolist(), min(1.0, rl), min(1.0, rr)
        mono = extract_pcm_samples_from_buffer(buffer)
        rl, rr = frame_levels(mono, mono)
        return mono, list(mono), rl, rr
    except Exception:
        return [], [], 0.0, 0.0
