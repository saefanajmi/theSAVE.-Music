"""Membuat assets/theSAVE.ico dari ikon aplikasi itu sendiri (piringan vinil), multi-resolusi 16-256 px.

Pemakaian:  python tools/make_icon.py assets/theSAVE.ico
Butuh PySide6; berjalan tanpa jendela (QT_QPA_PLATFORM=offscreen). Untuk memakai ikon sendiri, cukup letakkan
berkas assets/theSAVE.ico buatan Anda; build_windows.bat tidak akan menimpanya.
"""
import os
import struct
import sys
from pathlib import Path

SIZES = (16, 24, 32, 48, 64, 128, 256)
ROOT = Path(__file__).resolve().parent.parent


def build_ico(images: dict[int, bytes]) -> bytes:
    """Rakit berkas .ico dari gambar PNG per ukuran (PNG di dalam ICO didukung Windows Vista ke atas)."""
    sizes = sorted(images)
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    directory, blobs = b"", b""
    for size in sizes:
        data = images[size]
        dim = 0 if size >= 256 else size            # 0 berarti 256 px
        directory += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        blobs += data
        offset += len(data)
    return header + directory + blobs


def render_png_bytes() -> dict[int, bytes]:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, str(ROOT))
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance() or QGuiApplication([])
    from thesave.media_utils import create_app_icon

    icon = create_app_icon()
    images: dict[int, bytes] = {}
    for size in SIZES:
        raw = QByteArray()
        buf = QBuffer(raw)
        buf.open(QIODevice.WriteOnly)
        if not icon.pixmap(size, size).toImage().save(buf, "PNG"):
            raise SystemExit(f"Gagal merender ikon {size}px")
        images[size] = bytes(raw.data())
    del app
    return images


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    out = Path(argv[0])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(build_ico(render_png_bytes()))
    print(f"Menulis {out} ({out.stat().st_size} byte)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
