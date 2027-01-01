"""Pembantu build (tanpa dependensi): versi aplikasi dan berkas informasi versi untuk PyInstaller.

Pemakaian:
  python tools/build_info.py version                 -> 0.1.0
  python tools/build_info.py numeric                 -> 0.1.0.0
  python tools/build_info.py versionfile <keluaran>  -> menulis berkas version-info (CompanyName, dll.)
"""
import datetime
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PUBLISHER = "Saef Media Publication"
PRODUCT = "theSAVE."
DESCRIPTION = "theSAVE. Music"
EXE_NAME = "theSAVE.exe"


def read_version(root: Path = ROOT) -> str:
    text = (root / "thesave" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not m:
        raise SystemExit("__version__ tidak ditemukan di thesave/__init__.py")
    return m.group(1)


def numeric_parts(version: str) -> tuple[int, int, int, int]:
    """'19-beta' -> (19, 0, 0, 0); '19.1.2-rc3' -> (19, 1, 2, 0). Windows mewajibkan empat angka."""
    m = re.match(r"^\s*(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?", version)
    if not m:
        return (0, 0, 0, 0)
    return tuple(int(g) if g else 0 for g in m.groups())  # type: ignore[return-value]


def numeric_version(version: str) -> str:
    return ".".join(str(n) for n in numeric_parts(version))


def version_file_text(version: str, year: int | None = None) -> str:
    """Isi berkas version-info format PyInstaller (ASCII murni agar aman di semua versi)."""
    year = year or datetime.date.today().year
    a, b, c, d = numeric_parts(version)
    return f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({a}, {b}, {c}, {d}),
    prodvers=({a}, {b}, {c}, {d}),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
    ),
  kids=[
    StringFileInfo(
      [
      StringTable(
        '040904B0',
        [StringStruct('CompanyName', '{PUBLISHER}'),
        StringStruct('FileDescription', '{DESCRIPTION}'),
        StringStruct('FileVersion', '{version}'),
        StringStruct('InternalName', 'theSAVE'),
        StringStruct('LegalCopyright', 'Copyright (C) {year} {PUBLISHER}'),
        StringStruct('OriginalFilename', '{EXE_NAME}'),
        StringStruct('ProductName', '{PRODUCT}'),
        StringStruct('ProductVersion', '{version}')])
      ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    cmd = argv[0]
    version = read_version()
    if cmd == "version":
        print(version)
    elif cmd == "numeric":
        print(numeric_version(version))
    elif cmd == "versionfile" and len(argv) == 2:
        out = Path(argv[1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(version_file_text(version), encoding="ascii")
        print(f"Menulis {out}")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
