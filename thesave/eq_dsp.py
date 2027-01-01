"""DSP Equalizer 10-band: filter FIR fase-linear (numpy) dan konversi PCM. Tanpa ketergantungan Qt."""


try:
    import numpy as np
except ImportError:  # Equalizer dinonaktifkan tanpa numpy; pemutaran normal tetap jalan.
    np = None


# =========================================================
# MESIN EQUALIZER 10-BAND (DSP FIR via numpy)
# =========================================================
EQ_BAND_FREQS = [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
EQ_PCM_KINDS = {
    "int16": ("<i2", 32768.0),
    "int32": ("<i4", 2147483648.0),
    "float32": ("<f4", 1.0),
    "uint8": ("u1", 128.0),
}


def _next_pow2(n: int) -> int:
    p = 1
    while p < n:
        p <<= 1
    return p


def pcm_to_float(raw: bytes, kind: str, channels: int):
    """Byte PCM interleaved -> array float64 berbentuk (frame, kanal) bernilai -1..1."""
    dtype, scale = EQ_PCM_KINDS[kind]
    arr = np.frombuffer(raw, dtype=np.dtype(dtype))
    frames = arr.size // channels
    arr = arr[: frames * channels].reshape(frames, channels)
    if kind == "uint8":
        return (arr.astype(np.float64) - 128.0) / 128.0
    return arr.astype(np.float64) / scale


def soft_limit(x, knee: float = 0.92):
    """Pembatas lembut: nilai di atas 'knee' dilengkungkan (tanh) agar tidak pecah/clipping keras."""
    a = np.abs(x)
    over = a > knee
    if not over.any():
        return x
    span = 1.0 - knee
    return np.where(over, np.sign(x) * (knee + span * np.tanh((a - knee) / span)), x)


def float_to_pcm(x, kind: str) -> bytes:
    """Array float (frame, kanal) -> byte PCM interleaved pada format 'kind'."""
    x = soft_limit(x)
    if kind == "int16":
        return np.clip(np.rint(x * 32768.0), -32768, 32767).astype("<i2").tobytes()
    if kind == "int32":
        return np.clip(np.rint(x * 2147483648.0), -2147483648.0, 2147483647.0).astype("<i4").tobytes()
    if kind == "float32":
        return x.astype("<f4").tobytes()
    if kind == "uint8":
        return np.clip(np.rint(x * 128.0 + 128.0), 0, 255).astype("u1").tobytes()
    raise ValueError(f"format PCM tidak didukung: {kind}")


class GraphicEqDSP:
    """
    Equalizer grafis 10-band: filter FIR fase-linear (kurva dB diinterpolasi pada sumbu log-frekuensi),
    diterapkan secara streaming dengan overlap-add FFT. Latensi bawaan filter dikompensasi dengan membuang
    sampel pemanasan di awal aliran dan mengeluarkan ekornya lewat drain() di akhir.
    """

    def __init__(self, sample_rate: int, channels: int):
        self.sample_rate = int(sample_rate)
        self.channels = int(channels)
        taps = int(round(4096 * self.sample_rate / 44100.0)) | 1
        self.taps = max(2047, min(16383, taps))
        self.delay = (self.taps - 1) // 2
        self._gains = [0.0] * 10
        self._preamp = 0.0
        self._bypass = True
        self._h = None
        self._h_fft: dict = {}
        self._tail = np.zeros((self.taps - 1, self.channels), dtype=np.float64)
        self._skip = self.delay

    @property
    def bypass(self) -> bool:
        return self._bypass

    def set_curve(self, gains_db, preamp_db: float = 0.0) -> None:
        g = [float(v) for v in list(gains_db)[:10]]
        g += [0.0] * (10 - len(g))
        was_bypass = self._bypass
        self._gains = g
        self._preamp = float(preamp_db)
        self._bypass = (not any(abs(v) > 1e-9 for v in g)) and abs(self._preamp) < 1e-9
        self._h = None
        self._h_fft.clear()
        if was_bypass != self._bypass:
            self.reset()

    def reset(self) -> None:
        self._tail[:] = 0.0
        self._skip = self.delay

    def _design(self):
        n = self.taps
        nfft = _next_pow2(n * 2)
        freqs = np.fft.rfftfreq(nfft, 1.0 / self.sample_rate)
        log_f = np.log10(np.maximum(freqs, 1.0))
        gain_db = np.interp(log_f, np.log10(EQ_BAND_FREQS), self._gains) + self._preamp
        mag = np.power(10.0, gain_db / 20.0)
        h = np.fft.irfft(mag, nfft)
        h = np.roll(h, self.delay)[:n]
        return h * np.hanning(n)

    def process(self, x):
        """x: float (frame, kanal). Mengembalikan array (frame', kanal); frame' lebih pendek hanya di awal aliran."""
        if self._bypass or x.shape[0] == 0:
            return x
        if self._h is None:
            self._h = self._design()
        n = x.shape[0]
        size = _next_pow2(n + self.taps - 1)
        h_fft = self._h_fft.get(size)
        if h_fft is None:
            h_fft = np.fft.rfft(self._h, size)
            self._h_fft[size] = h_fft
        y = np.fft.irfft(np.fft.rfft(x, size, axis=0) * h_fft[:, None], size, axis=0)
        y[: self.taps - 1] += self._tail
        out = y[:n].copy()
        self._tail = y[n: n + self.taps - 1].copy()
        if self._skip > 0:
            cut = min(self._skip, out.shape[0])
            out = out[cut:]
            self._skip -= cut
        return out

    def drain(self):
        """Ekor filter yang belum keluar (dipakai di akhir lagu agar ujung lagu tidak terpotong)."""
        if self._bypass:
            return np.zeros((0, self.channels), dtype=np.float64)
        tail = self._tail[: self.delay].copy() if self._skip == 0 else np.zeros((0, self.channels))
        self.reset()
        return tail
