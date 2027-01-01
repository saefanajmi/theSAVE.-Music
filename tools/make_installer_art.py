"""Membuat gambar installer (installer/images) dari ikon & warna aplikasi. Jalankan: python tools/make_installer_art.py"""
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter, QRadialGradient

from thesave.media_utils import create_app_icon
from thesave.theme import T

app = QGuiApplication.instance() or QGuiApplication(sys.argv)
OUT = ROOT / "installer" / "images"
OUT.mkdir(parents=True, exist_ok=True)


def side():
    w, h = 492, 942
    img = QImage(w, h, QImage.Format_ARGB32)
    img.fill(QColor(T.SIDEBAR))
    p = QPainter(img)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
    glow = QRadialGradient(QPointF(w * 0.3, h * 0.25), w * 1.1)
    red = QColor(T.ACCENT)
    red.setAlpha(105)
    glow.setColorAt(0, red)
    red.setAlpha(0)
    glow.setColorAt(1, red)
    p.fillRect(img.rect(), glow)
    p.drawPixmap(QRectF(w / 2 - 110, 190, 220, 220).toRect(), create_app_icon().pixmap(256, 256))
    font = QFont("Segoe UI")
    for text, size, color, y, bold in (("theSAVE.", 68, T.TEXT, 440, True), ("M U S I C", 26, T.ACCENT_TEXT, 535, False)):
        font.setPixelSize(size)
        font.setBold(bold)
        p.setFont(font)
        p.setPen(QColor(color))
        p.drawText(QRectF(0, y, w, 100), Qt.AlignHCenter | Qt.AlignTop, text)
    # spektrum dekoratif, seperti visualizer di aplikasi
    bar = QLinearGradient(0, 700, 0, h)
    bar.setColorAt(0, QColor(T.ACCENT_HI))
    bar.setColorAt(1, QColor(T.ACCENT_LO))
    p.setPen(Qt.NoPen)
    p.setBrush(bar)
    for i in range(18):
        bh = 50 + 150 * abs(math.sin(i * 0.7) * math.cos(i * 0.23 + 0.5))
        p.drawRoundedRect(QRectF(31 + i * 24, h - 40 - bh, 14, bh), 7, 7)
    p.end()
    img.save(str(OUT / "wizard_side.png"))


side()
create_app_icon().pixmap(256, 256).save(str(OUT / "wizard_logo.png"))
print("Gambar installer dibuat di", OUT)
