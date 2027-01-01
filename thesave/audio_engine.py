"""Mesin audio: EqualizerEngine (QAudioSink), AppAudioOutput (proksi volume), EqAwarePlayer."""

import time
from collections import deque

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices, QMediaPlayer

from .config import logger
from .eq_dsp import GraphicEqDSP, float_to_pcm, np, pcm_to_float


try:
    from PySide6.QtMultimedia import QAudioBufferOutput
    HAS_BUFFER_OUTPUT = True
except ImportError:
    QAudioBufferOutput = None
    HAS_BUFFER_OUTPUT = False


EQ_MAX_QUEUE_MS = 1500      # antrean keluaran > ini = buffer datang lebih cepat dari real-time -> EQ dimatikan
EQ_WATCHDOG_SEC = 2.0       # tidak ada buffer selama ini saat memutar -> EQ dimatikan, audio asli dipulihkan
EQ_SOFT_FLUSH_WINDOW = 1.0  # detik: jendela "transisi lagu otomatis" (ekor lagu lama tidak dibuang)
EQ_SINK_BUFFER_SEC = 0.4    # buffer QAudioSink: cukup besar agar kebal terhadap thread UI yang sesekali tersendat
EQ_SINK_RESTART_GAP = 0.15  # detik: jarak minimum antar-restart sink (seek beruntun digabung jadi satu restart)
EQ_OVERFLOW_LIMIT = 5       # antrean melebihi batas sebanyak ini dalam EQ_OVERFLOW_WINDOW -> EQ dimatikan
EQ_OVERFLOW_WINDOW = 10.0
EQ_RECOVER_LIMIT = 3        # sink mati & dibuka ulang sebanyak ini dalam EQ_RECOVER_WINDOW -> EQ dimatikan
EQ_RECOVER_WINDOW = 30.0
EQ_QT_SAMPLE_FORMATS = {
    "int16": QAudioFormat.Int16,
    "int32": QAudioFormat.Int32,
    "float32": QAudioFormat.Float,
    "uint8": QAudioFormat.UInt8,
}
EQ_KIND_BY_QT = {enum: kind for kind, enum in EQ_QT_SAMPLE_FORMATS.items()}


class EqualizerEngine(QObject):
    """
    Menyambungkan DSP ke pemutar tanpa mengganti QMediaPlayer: QMediaPlayer tetap mendekode, mengatur posisi/seek,
    tetapi suaranya dibisukan; buffer PCM-nya (QAudioBufferOutput) diproses lalu diputar lewat QAudioSink.
    Bila preset Flat, engine tidak aktif sehingga jalur audio asli dipakai (tanpa risiko).
    Pengaman: bila buffer tidak datang secara real-time, engine mematikan diri dan memulihkan audio asli.
    """
    active_changed = Signal(bool)
    availability_changed = Signal(bool, str)

    def __init__(self, player, parent=None):
        super().__init__(parent)
        self._player = player
        self._has_buffer_output = False
        self._gains = [0.0] * 10
        self._preamp = 0.0
        self._wanted = False
        self._active = False
        self._failed_detail = ""
        self._dsp = None
        self._dsp_key = None
        self._sink = None
        self._io = None
        self._sink_key = None
        self._out_kind = "int16"
        self._bpf = 0
        self._rate = 0
        self._queue: deque = deque()
        self._queued_bytes = 0
        self._device = None
        self._gain = 1.0
        self._soft_until = 0.0
        self._last_activity = time.monotonic()
        self._sink_open_args = None   # (format, in_kind, key) terakhir: dipakai untuk membuka ulang sink
        self._last_restart = float("-inf")
        self._restarting = False
        self._overflows: deque = deque()
        self._recoveries: deque = deque()
        self.last_samples: list[float] = []
        self._pump = QTimer(self)
        self._pump.setInterval(8)
        self._pump.timeout.connect(self._pump_queue)
        self._watchdog = QTimer(self)
        self._watchdog.setInterval(500)
        self._watchdog.timeout.connect(self._check_health)
        # Restart sink akibat seek digabung (debounce): menyeret slider tidak lagi stop/start sink puluhan kali per detik.
        self._restart_timer = QTimer(self)
        self._restart_timer.setSingleShot(True)
        self._restart_timer.setInterval(int(EQ_SINK_RESTART_GAP * 1000))
        self._restart_timer.timeout.connect(self._restart_sink_now)
        # Perangkat output berubah (headset/Bluetooth dicabut): sink milik engine tidak ikut pindah sendiri.
        self._devices = QMediaDevices(self)
        self._devices.audioOutputsChanged.connect(self._on_devices_changed)

    # ---- status ----
    def set_buffer_output_available(self, available: bool) -> None:
        self._has_buffer_output = bool(available)
        self._refresh()

    def unavailable_code(self) -> str:
        """'' = tersedia; 'numpy' | 'buffer' | 'failed' = tidak tersedia."""
        if self._failed_detail:
            return "failed"
        if np is None:
            return "numpy"
        if not self._has_buffer_output:
            return "buffer"
        return ""

    def failed_detail(self) -> str:
        return self._failed_detail

    def is_active(self) -> bool:
        return self._active

    # ---- pengaturan ----
    def set_curve(self, gains, preamp) -> None:
        g = [float(v) for v in list(gains)[:10]]
        g += [0.0] * (10 - len(g))
        self._gains = g
        self._preamp = float(preamp)
        self._wanted = any(abs(v) > 1e-9 for v in g) or abs(self._preamp) > 1e-9
        if self._dsp is not None:
            self._dsp.set_curve(self._gains, self._preamp)
        self._refresh()

    def set_gain(self, gain: float) -> None:
        self._gain = max(0.0, min(1.0, float(gain)))
        if self._sink is not None:
            self._sink.setVolume(self._gain)

    def set_device(self, device) -> None:
        self._device = device
        self.retry()
        if self._sink is not None:
            self._drop_sink()

    def retry(self) -> None:
        """Pengguna mengubah EQ/perangkat: beri engine kesempatan baru setelah sebelumnya dimatikan karena gagal."""
        if self._failed_detail:
            self._failed_detail = ""
            self._overflows.clear()
            self._recoveries.clear()

    def request_soft_flush(self) -> None:
        """Transisi lagu otomatis: ekor lagu lama tetap diputar sampai habis."""
        self._soft_until = time.monotonic() + EQ_SOFT_FLUSH_WINDOW

    # ---- siklus aktif/nonaktif ----
    def _refresh(self) -> None:
        should = self._wanted and self.unavailable_code() == ""
        if should and not self._active:
            self._active = True
            self._last_activity = time.monotonic()
            self._watchdog.start()
            self.active_changed.emit(True)
        elif not should and self._active:
            self._disengage()

    def _disengage(self) -> None:
        self._active = False
        self._watchdog.stop()
        self._pump.stop()
        self._drop_sink()
        self._queue.clear()
        self._queued_bytes = 0
        self.last_samples = []
        self.active_changed.emit(False)

    def _fail(self, detail: str) -> None:
        logger.warning("Equalizer dimatikan: %s", detail)
        self._failed_detail = detail
        if self._active:
            self._disengage()
        self.availability_changed.emit(False, detail)

    def shutdown(self) -> None:
        self._watchdog.stop()
        self._pump.stop()
        self._restart_timer.stop()
        self._drop_sink()
        self._queue.clear()
        self._queued_bytes = 0
        self._active = False

    # ---- sink ----
    def _drop_sink(self) -> None:
        self._restart_timer.stop()
        sink, self._sink, self._io, self._sink_key = self._sink, None, None, None
        if sink is not None:
            try:
                sink.stateChanged.disconnect(self._on_sink_state)
            except Exception:
                pass
            try:
                sink.stop()
            except Exception:
                logger.debug("QAudioSink.stop gagal", exc_info=True)
            try:
                sink.deleteLater()   # dihancurkan lewat event loop, bukan di tengah callback Qt/GC Python
            except Exception:
                pass

    def _open_sink(self, fmt, in_kind: str, key: tuple) -> None:
        self._drop_sink()
        device = self._device if self._device is not None else QMediaDevices.defaultAudioOutput()
        kinds = [in_kind] + [k for k in ("float32", "int16") if k != in_kind]
        chosen_fmt = None
        for kind in kinds:
            enum = EQ_QT_SAMPLE_FORMATS.get(kind)
            if enum is None:
                continue
            candidate = QAudioFormat(fmt)
            candidate.setSampleFormat(enum)
            if device.isFormatSupported(candidate):
                chosen_fmt, self._out_kind = candidate, kind
                break
        if chosen_fmt is None:
            raise RuntimeError("perangkat output tidak mendukung format audio ini")
        self._bpf = chosen_fmt.bytesPerFrame()
        self._rate = chosen_fmt.sampleRate()
        sink = QAudioSink(device, chosen_fmt, self)
        sink.setBufferSize(int(self._rate * self._bpf * EQ_SINK_BUFFER_SEC))
        sink.setVolume(self._gain)
        sink.stateChanged.connect(self._on_sink_state)
        io = sink.start()
        if io is None:
            try:
                sink.stateChanged.disconnect(self._on_sink_state)
            except Exception:
                pass
            sink.deleteLater()
            raise RuntimeError("QAudioSink gagal dimulai")
        self._sink, self._io, self._sink_key = sink, io, key
        self._sink_open_args = (fmt, in_kind, key)
        self._pump.start()

    # ---- pemulihan sink ----
    def _on_sink_state(self, state) -> None:
        # Idle = antrean kosong (normal, hidup lagi saat ditulisi). Stopped saat engine tidak memintanya = sink mati/error.
        if self._restarting or not self._active or self._sink is None:
            return
        if state == QAudio.State.StoppedState:
            QTimer.singleShot(0, self._check_sink)

    def _sink_stopped(self) -> bool:
        try:
            return self._sink is not None and self._sink.state() == QAudio.State.StoppedState
        except Exception:
            return False

    def _check_sink(self) -> None:
        if self._restarting or not self._active or not self._sink_stopped():
            return
        try:
            err = self._sink.error()
        except Exception:
            err = "?"
        self._recover_sink(f"sink berhenti sendiri (error={err})")

    def _recover_sink(self, reason: str) -> None:
        """Buka ulang QAudioSink yang mati. Bila terlalu sering, matikan EQ agar audio asli QMediaPlayer kembali."""
        now = time.monotonic()
        while self._recoveries and now - self._recoveries[0] > EQ_RECOVER_WINDOW:
            self._recoveries.popleft()
        self._recoveries.append(now)
        if len(self._recoveries) > EQ_RECOVER_LIMIT or self._sink_open_args is None:
            self._fail(f"output audio equalizer tidak stabil ({reason})")
            return
        logger.warning("QAudioSink dipulihkan: %s", reason)
        fmt, in_kind, key = self._sink_open_args
        try:
            self._open_sink(fmt, in_kind, key)
        except Exception as exc:
            self._fail(f"{type(exc).__name__}: {exc}")

    def _on_devices_changed(self) -> None:
        if self._device is not None:
            try:
                ids = {bytes(d.id()) for d in QMediaDevices.audioOutputs()}
                if bytes(self._device.id()) not in ids:
                    self._device = None   # perangkat pilihan hilang: ikuti perangkat bawaan
            except Exception:
                self._device = None
        if self._sink is not None:
            self._drop_sink()   # feed() berikutnya membukanya lagi pada perangkat yang valid

    def _pump_queue(self) -> None:
        if self._sink is None or self._io is None or self._bpf <= 0:
            return
        while self._queue:
            free = self._sink.bytesFree()
            chunk = self._queue[0]
            n = min(free, len(chunk))
            n -= n % self._bpf
            if n <= 0:
                break
            written = self._io.write(chunk[:n])
            if written is None or written <= 0:
                break
            self._queued_bytes -= written
            if written >= len(chunk):
                self._queue.popleft()
            else:
                self._queue[0] = chunk[written:]
                break

    # ---- aliran audio ----
    def feed(self, buffer) -> bool:
        """Memproses satu QAudioBuffer dan mengantrikannya ke sink. True bila buffer ini sudah ditangani."""
        if not self._active:
            return False
        try:
            fmt = buffer.format()
            in_kind = EQ_KIND_BY_QT.get(fmt.sampleFormat())
            if in_kind is None:
                self._fail("format sampel audio tidak didukung")
                return False
            rate, channels = fmt.sampleRate(), fmt.channelCount()
            frames = buffer.frameCount()
            if frames <= 0 or channels <= 0:
                return True
            raw = bytes(buffer.constData() if hasattr(buffer, "constData") else buffer.data())
            raw = raw[: frames * fmt.bytesPerFrame()]

            key = (rate, channels, in_kind)
            if self._dsp is None or self._dsp_key != key:
                self._dsp = GraphicEqDSP(rate, channels)
                self._dsp.set_curve(self._gains, self._preamp)
                self._dsp_key = key
            if self._sink is None or self._sink_key != key:
                self._open_sink(fmt, in_kind, key)

            processed = self._dsp.process(pcm_to_float(raw, in_kind, channels))
            self._last_activity = time.monotonic()
            if processed.shape[0] == 0:
                return True
            step = max(1, processed.shape[0] // 128)
            self.last_samples = [float(v) for v in processed[::step, 0][:128]]
            data = float_to_pcm(processed, self._out_kind)
            self._queue.append(data)
            self._queued_bytes += len(data)
            if self._rate and self._bpf:
                queued_ms = self._queued_bytes * 1000.0 / (self._rate * self._bpf)
                if queued_ms > EQ_MAX_QUEUE_MS:
                    if self._note_overflow():
                        self._fail("buffer audio datang lebih cepat dari waktu nyata")
                        return False
                    self._trim_queue()
            self._pump_queue()
            return True
        except Exception as exc:
            logger.warning("Pemrosesan equalizer gagal", exc_info=True)
            self._fail(f"{type(exc).__name__}: {exc}")
            return False

    def _note_overflow(self) -> bool:
        """Catat satu kali antrean meluap. True bila terlalu sering (masalah nyata, bukan lonjakan sesaat)."""
        now = time.monotonic()
        while self._overflows and now - self._overflows[0] > EQ_OVERFLOW_WINDOW:
            self._overflows.popleft()
        self._overflows.append(now)
        return len(self._overflows) >= EQ_OVERFLOW_LIMIT

    def _trim_queue(self) -> None:
        """Buang audio tertua hingga antrean tinggal separuh batas (sekali glitch, bukan EQ mati permanen)."""
        target = int(self._rate * self._bpf * EQ_MAX_QUEUE_MS / 2000.0)
        while self._queue and self._queued_bytes > target:
            self._queued_bytes -= len(self._queue.popleft())

    def flush(self) -> None:
        """Dipanggil saat seek / ganti lagu / stop: buang audio lama agar tidak terdengar sesudah lompatan."""
        soft = time.monotonic() < self._soft_until
        self._soft_until = 0.0
        if self._dsp is None:
            return
        if soft and self._active and self._sink is not None:
            try:
                tail = self._dsp.drain()
                if tail.shape[0] > 0:
                    data = float_to_pcm(tail, self._out_kind)
                    self._queue.append(data)
                    self._queued_bytes += len(data)
            except Exception:
                logger.debug("drain equalizer gagal", exc_info=True)
            return
        self._dsp.reset()
        self._queue.clear()
        self._queued_bytes = 0
        if self._active and self._sink is not None:
            self._request_sink_restart()

    def _request_sink_restart(self) -> None:
        """Buang sisa audio lama di sink. Restart pertama langsung; yang beruntun (seret slider) digabung jadi satu."""
        if time.monotonic() - self._last_restart >= EQ_SINK_RESTART_GAP and not self._restart_timer.isActive():
            self._restart_sink_now()
        else:
            self._restart_timer.start()

    def _restart_sink_now(self) -> None:
        self._last_restart = time.monotonic()
        sink = self._sink
        if not self._active or sink is None:
            return
        self._restarting = True
        try:
            sink.stop()
            self._io = sink.start()
            if self._io is None:
                raise RuntimeError("QAudioSink gagal dimulai ulang")
        except Exception as exc:
            self._fail(f"{type(exc).__name__}: {exc}")
        finally:
            self._restarting = False

    def _check_health(self) -> None:
        now = time.monotonic()
        playing = self._player.playbackState() == QMediaPlayer.PlayingState
        buffered = self._player.mediaStatus() == QMediaPlayer.BufferedMedia
        if not (playing and buffered):
            self._last_activity = now
            return
        if now - self._last_activity > EQ_WATCHDOG_SEC:
            self._fail("pemutar tidak mengirim buffer audio")
            return
        if not self._restarting and self._sink_stopped():
            self._check_sink()


class AppAudioOutput:
    """
    Pembungkus QAudioOutput yang dipakai seluruh logika volume/mute/fade aplikasi. Saat equalizer aktif,
    keluaran asli QMediaPlayer di-nol-kan dan volume diteruskan ke QAudioSink milik engine.
    """

    def __init__(self, qt_output):
        self._qt = qt_output
        self._volume = float(qt_output.volume())
        self._muted = False
        self._engine = None

    def attach_engine(self, engine) -> None:
        self._engine = engine
        engine.active_changed.connect(lambda _active: self._apply())
        self._apply()

    def _eq_active(self) -> bool:
        return self._engine is not None and self._engine.is_active()

    def _apply(self) -> None:
        if self._eq_active():
            self._qt.setMuted(False)
            self._qt.setVolume(0.0)
            self._engine.set_gain(0.0 if self._muted else self._volume)
        else:
            self._qt.setVolume(self._volume)
            self._qt.setMuted(self._muted)

    def setVolume(self, volume: float) -> None:
        self._volume = max(0.0, min(1.0, float(volume)))
        self._apply()

    def volume(self) -> float:
        return self._volume

    def setMuted(self, muted: bool) -> None:
        self._muted = bool(muted)
        self._apply()

    def isMuted(self) -> bool:
        return self._muted

    def setDevice(self, device) -> None:
        self._qt.setDevice(device)
        if self._engine is not None:
            self._engine.set_device(device)


class EqAwarePlayer(QMediaPlayer):
    """QMediaPlayer yang memberi tahu equalizer saat terjadi lompatan audio (seek, ganti sumber, stop)."""
    discontinuity = Signal()

    def setPosition(self, position):
        self.discontinuity.emit()
        super().setPosition(position)

    def setSource(self, source):
        self.discontinuity.emit()
        super().setSource(source)

    def stop(self):
        self.discontinuity.emit()
        super().stop()
