"""Stub PySide6/mutagen minimal agar paket `thesave` bisa di-import dan diuji TANPA GUI/Qt/mutagen terpasang.

Hanya untuk uji logika. Pemutaran suara nyata dan tampilan tetap harus diuji manual."""
import os
import sys, types, importlib.util, time

class _Meta(type):
    def __getattr__(cls, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return Anything
    def __or__(cls, other): return Anything
    def __ror__(cls, other): return Anything
    def __call__(cls, *a, **k):
        return super().__call__(*a, **k)

class Anything(metaclass=_Meta):
    def __init__(self, *a, **k): pass
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return Anything()
    def __call__(self, *a, **k): return Anything()
    def __or__(self, o): return Anything()
    def __ror__(self, o): return Anything()
    def mouseReleaseEvent(self, event): pass   # basis widget Qt: no-op agar super().mouseReleaseEvent() aman
    def mousePressEvent(self, event): pass
    def showEvent(self, event): pass
    def eventFilter(self, obj, event): return False

class _Bound:
    def __init__(self): self.slots = []
    def connect(self, f): self.slots.append(f)
    def disconnect(self, f=None):
        if f is None: self.slots.clear()
        else: self.slots.remove(f)
    def emit(self, *a):
        for f in list(self.slots): f(*a)

class Signal:
    def __init__(self, *a): self.name = None
    def __set_name__(self, owner, name): self.name = "_sig_" + name
    def __get__(self, obj, owner):
        if obj is None: return self
        return obj.__dict__.setdefault(self.name, _Bound())

class QObject:
    def __init__(self, parent=None): pass

class Qt(metaclass=_Meta):
    """Hanya konstanta yang perlu dibedakan di uji; sisanya jatuh ke Anything."""
    LeftButton = 1; RightButton = 2
    ShiftModifier = 0x02000000; ControlModifier = 0x04000000; NoModifier = 0

class QEvent(metaclass=_Meta):
    Resize = 14; MouseButtonPress = 2; MouseButtonRelease = 3; MouseMove = 5

class QByteArray:
    def __init__(self, raw=b""): self.raw = bytes(raw)
    @staticmethod
    def fromHex(h): return QByteArray(bytes.fromhex(bytes(h).decode()))
    def toHex(self): return QByteArray(self.raw.hex().encode())
    def data(self): return self.raw

class QTimer(QObject):
    timeout = Signal()
    singles = []
    def __init__(self, parent=None):
        super().__init__(parent); self.running = False; self.interval = 0
    def setInterval(self, ms): self.interval = ms
    def setSingleShot(self, v): pass
    def start(self, *a): self.running = True
    def stop(self): self.running = False
    def isActive(self): return self.running
    @staticmethod
    def singleShot(ms, fn): QTimer.singles.append(fn)

class QMediaPlayer(QObject):
    NoError = 0; PlayingState = 1; PausedState = 2; StoppedState = 0
    LoadedMedia = 3; BufferedMedia = 5; EndOfMedia = 7
    def __init__(self, parent=None):
        super().__init__(parent); self._state = 0; self._status = 0; self.calls = []
    def playbackState(self): return self._state
    def mediaStatus(self): return self._status
    def setPosition(self, p): self.calls.append(("pos", p))
    def setSource(self, s): self.calls.append(("src", s))
    def stop(self): self.calls.append(("stop",)); self._state = 0

class QAudioFormat:
    Int16, Int32, Float, UInt8 = 2, 3, 4, 1
    def __init__(self, other=None):
        self._rate = getattr(other, "_rate", 44100); self._ch = getattr(other, "_ch", 2)
        self._fmt = getattr(other, "_fmt", 2)
    def sampleRate(self): return self._rate
    def channelCount(self): return self._ch
    def sampleFormat(self): return self._fmt
    def setSampleFormat(self, f): self._fmt = f
    def bytesPerFrame(self): return {1: 1, 2: 2, 3: 4, 4: 4}[self._fmt] * self._ch

class FakeDevice:
    supported = None
    def isFormatSupported(self, fmt):
        return True if FakeDevice.supported is None else fmt.sampleFormat() in FakeDevice.supported

class QMediaDevices:
    audioOutputsChanged = Signal()
    def __init__(self, parent=None): pass
    @staticmethod
    def defaultAudioOutput(): return FakeDevice()
    @staticmethod
    def audioOutputs(): return []

class QAudio:
    class State:
        ActiveState, SuspendedState, StoppedState, IdleState = 0, 1, 2, 3
    class Error:
        NoError, OpenError, IOError, UnderrunError, FatalError = 0, 1, 2, 3, 4

class FakeIO:
    def __init__(self, sink): self.sink = sink
    def write(self, data):
        n = min(len(data), self.sink.bytesFree())
        self.sink.written += bytes(data[:n])
        self.sink.free -= n
        return n

class QAudioSink:
    instances = []
    stateChanged = Signal()
    def __init__(self, device, fmt, parent=None):
        self.fmt = fmt; self.free = 0; self.written = b""; self.volume = 1.0
        self.buffer_size = 0; self.started = 0; self.stopped = 0
        self._state = QAudio.State.StoppedState; self._error = QAudio.Error.NoError; self.deleted = False
        QAudioSink.instances.append(self)
    def state(self): return self._state
    def error(self): return self._error
    def deleteLater(self): self.deleted = True
    def setBufferSize(self, n): self.buffer_size = n; self.free = n
    def setVolume(self, v): self.volume = v
    def start(self): self.started += 1; self._state = QAudio.State.IdleState; return FakeIO(self)
    def stop(self): self.stopped += 1; self.free = self.buffer_size; self._state = QAudio.State.StoppedState
    def bytesFree(self): return self.free

class QAudioOutput:
    def __init__(self): self._v = 1.0; self._m = False
    def volume(self): return self._v
    def setVolume(self, v): self._v = v
    def setMuted(self, m): self._m = m
    def setDevice(self, d): self.dev = d

def _mod(name, **attrs):
    m = types.ModuleType(name)
    m.__getattr__ = lambda n: Anything if not n.startswith("__") else (_ for _ in ()).throw(AttributeError(n))
    for k, v in attrs.items(): setattr(m, k, v)
    sys.modules[name] = m
    return m

class AppNS:
    """Gabungan semua modul paket: membaca nama dari modul pemiliknya; menulis nama ke SEMUA modul yang mengikatnya
    (agar tambalan uji berlaku walau nama diimpor ke beberapa modul)."""
    def __init__(self, mods): object.__setattr__(self, "_mods", mods)
    def __getattr__(self, name):
        for mod in self._mods:
            if name in vars(mod): return getattr(mod, name)
        raise AttributeError(name)
    def __setattr__(self, name, value):
        hit = False
        for mod in self._mods:
            if name in vars(mod): setattr(mod, name, value); hit = True
        if not hit: object.__setattr__(self, name, value)

class QFile:
    """Tiruan Recycle Bin: cukup menghapus file sementara milik uji."""
    def __init__(self, path):
        self.path = path

    def moveToTrash(self):
        os.remove(self.path)
        return True


def load(pkg_dir=None):
    import os
    pkg_dir = pkg_dir or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    import importlib
    _mod("PySide6")
    _mod("PySide6.QtCore", QObject=QObject, Signal=Signal, QTimer=QTimer, QByteArray=QByteArray, QFile=QFile, Qt=Qt, QEvent=QEvent)
    _mod("PySide6.QtGui"); _mod("PySide6.QtWidgets")
    _mod("PySide6.QtMultimedia", QMediaPlayer=QMediaPlayer, QAudioFormat=QAudioFormat, QAudioSink=QAudioSink,
         QMediaDevices=QMediaDevices, QAudioOutput=QAudioOutput, QAudio=QAudio)
    _mod("mutagen"); _mod("mutagen.id3"); _mod("mutagen.flac"); _mod("mutagen.mp4"); _mod("mutagen.wave"); _mod("mutagen.aiff")
    if pkg_dir not in sys.path: sys.path.insert(0, pkg_dir)
    for name in [n for n in sys.modules if n == "thesave" or n.startswith("thesave.") or n == "thesave_music"]:
        del sys.modules[name]
    entry = importlib.import_module("thesave_music")
    names = ["config", "theme", "i18n", "fft", "eq_dsp", "audio_engine", "media_utils", "tags", "library_db",
             "release_notes", "icons", "widgets", "dialogs", "panels", "workers", "main_window"]
    mods = [importlib.import_module("thesave." + n) for n in names] + [entry]
    return AppNS(mods)


class Patcher:
    """Tambalan sementara yang dibatalkan otomatis; menambal nama di SEMUA modul yang mengikatnya."""
    def __init__(self): self._undo = []
    def set(self, target, name, value):
        if isinstance(target, AppNS):
            for mod in target._mods:
                if name in vars(mod):
                    self._undo.append((mod, name, vars(mod)[name])); setattr(mod, name, value)
        else:
            self._undo.append((target, name, getattr(target, name))); setattr(target, name, value)
    def undo(self):
        for obj, name, val in reversed(self._undo): setattr(obj, name, val)
        self._undo.clear()
