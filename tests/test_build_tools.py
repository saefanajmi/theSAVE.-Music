"""Alat build: info versi, pembuat .ico, mode portabel, dan pemeriksaan statis build_windows.bat / installer."""
import importlib.util
import re
import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PUBLISHER = "Saef Media Publication"


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def png(size):
    """PNG RGBA valid minimal berukuran size x size (tanpa Pillow)."""
    raw = b"".join(b"\x00" + b"\x20\x20\x28\xff" * size for _ in range(size))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


# ---------------- Versi ----------------
def test_version_helpers():
    info = load_tool("build_info")
    assert info.read_version() == "0.2.0"
    assert info.numeric_version("19-beta") == "19.0.0.0"
    assert info.numeric_version("19.1.2-rc3") == "19.1.2.0"
    assert info.numeric_version("1.2.3.4") == "1.2.3.4"
    assert info.numeric_version("beta") == "0.0.0.0"


def test_version_file_carries_publisher_and_is_valid_ascii():
    info = load_tool("build_info")
    text = info.version_file_text("19-beta", year=2026)
    text.encode("ascii")                                # PyInstaller membacanya sebagai teks; hindari karakter non-ASCII
    captured = {}

    class Rec:
        def __init__(self, *a, **k): self.a, self.k = a, k

    names = {n: Rec for n in ("VSVersionInfo", "FixedFileInfo", "StringFileInfo", "StringTable", "StringStruct",
                              "VarFileInfo", "VarStruct")}
    result = eval(text.split("\n", 1)[1], {"__builtins__": {}}, names)
    assert isinstance(result, Rec)
    assert f"'CompanyName', '{PUBLISHER}'" in text and f"Copyright (C) 2026 {PUBLISHER}" in text
    assert "filevers=(19, 0, 0, 0)" in text and "'OriginalFilename', 'theSAVE.exe'" in text
    assert captured == {}


# ---------------- Ikon ----------------
def test_ico_builder_produces_valid_multi_size_icon():
    mk = load_tool("make_icon")
    images = {s: png(s) for s in mk.SIZES}
    ico = mk.build_ico(images)
    reserved, kind, count = struct.unpack_from("<HHH", ico, 0)
    assert (reserved, kind, count) == (0, 1, len(mk.SIZES))
    seen = []
    for i in range(count):
        w, h, colors, _, planes, bpp, size, offset = struct.unpack_from("<BBBBHHII", ico, 6 + 16 * i)
        real = 256 if w == 0 else w
        seen.append(real)
        assert w == h and planes == 1 and bpp == 32
        assert ico[offset:offset + size] == images[real] and ico[offset:offset + 8] == b"\x89PNG\r\n\x1a\n"
    assert seen == sorted(mk.SIZES) and seen[-1] == 256
    try:
        from PIL import Image
        import io
        assert set(Image.open(io.BytesIO(ico)).info["sizes"]) >= {(16, 16), (256, 256)}
    except ImportError:
        pass


# ---------------- Mode portabel ----------------
def test_portable_flag_moves_data_next_to_the_program(app, tmp_path):
    exe_dir, home = tmp_path / "prog", tmp_path / "home"
    exe_dir.mkdir()
    assert app.resolve_app_data_dir(exe_dir, home) == home / ".thesave_studio"        # tanpa flag: profil pengguna
    (exe_dir / app.PORTABLE_FLAG).write_text("portable")
    assert app.resolve_app_data_dir(exe_dir, home) == exe_dir / "data"                # dengan flag: di samping program
    assert (exe_dir / "data").is_dir()


def test_portable_falls_back_to_profile_when_folder_is_not_writable(app, tmp_path):
    blocker = tmp_path / "bukan_folder"
    blocker.write_text("x")
    assert app._is_writable(blocker / "data") is False
    exe_dir = tmp_path / "prog"
    exe_dir.mkdir()
    (exe_dir / app.PORTABLE_FLAG).write_text("portable")
    (exe_dir / "data").write_text("menghalangi pembuatan folder data")
    assert app.resolve_app_data_dir(exe_dir, tmp_path / "home") == tmp_path / "home" / ".thesave_studio"


# ---------------- Pemeriksaan statis build_windows.bat ----------------
def bat_text():
    return (ROOT / "build_windows.bat").read_bytes()


def test_bat_is_ascii_crlf_and_has_every_required_step():
    raw = bat_text()
    raw.decode("ascii")
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")       # CRLF murni (LF saja bisa merusak label/goto)
    text = raw.decode("ascii")
    for needle in (PUBLISHER, "PyInstaller", "--icon", "--version-file", "--windowed", "--collect-submodules thesave",
                   "tests\\run_tests.py", "tools\\make_icon.py", "tools\\build_info.py",
                   "ISCC", "installer\\theSAVE.iss", "SIGN_PFX", "signtool",
                   "requirements-optional.txt", "theSAVE-Setup-", "theSAVE-Portable-", "portable.flag", "Compress-Archive", "--reuse-build", ":pyi_done"):
        assert needle in text, needle
    for choice in ("[1] Portable", "[2] Installer", "[3] Keduanya", "[0] Batal"):
        assert choice in text, choice


def test_bat_labels_are_all_defined():
    text = bat_text().decode("ascii")
    defined = set(re.findall(r"^:(\w+)", text, re.M))
    used = set(re.findall(r"(?:goto|call)\s+:(\w+)", text, re.I)) - {"eof"}
    assert used <= defined, used - defined


def test_bat_parentheses_are_balanced_and_rem_lines_have_no_redirection():
    text = bat_text().decode("ascii")
    depth = 0
    for n, line in enumerate(text.splitlines(), 1):
        if re.match(r"\s*rem\b", line, re.I):
            assert not re.search(r"[<>|&]", line), f"baris rem {n} mengandung karakter pengalih"
            continue
        bare = re.sub(r'"[^"]*"', "", line)       # isi dalam tanda kutip bukan sintaks
        bare = re.sub(r"\^.", "", bare)           # ^( dan ^) adalah karakter literal
        depth += bare.count("(") - bare.count(")")
        assert depth >= 0, f"kurung tutup berlebih di baris {n}: {line.strip()}"
    assert depth == 0


def test_requirements_keep_winsdk_optional():
    assert "winsdk" not in (ROOT / "requirements.txt").read_text()
    assert "winsdk" in (ROOT / "requirements-optional.txt").read_text()


# ---------------- Pemeriksaan statis installer ----------------
def test_installer_script_has_publisher_icon_desktop_shortcut_and_stable_id():
    raw = (ROOT / "installer" / "theSAVE.iss").read_bytes()
    raw.decode("ascii")
    text = raw.decode("ascii")
    assert f"#define AppPublisher \"{PUBLISHER}\"" in text and "AppPublisher={#AppPublisher}" in text
    assert "VersionInfoCompany={#AppPublisher}" in text
    # Inno mewajibkan nilai versi file berupa angka (x.x.x.x); "19-beta" ditolak kompilator.
    assert "VersionInfoVersion={#AppVersionNumeric}" in text and "VersionInfoProductVersion={#AppVersionNumeric}" in text
    assert re.search(r"AppId=\{\{[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}\}", text)
    assert "SetupIconFile=..\\assets\\theSAVE.ico" in text and "UninstallDisplayIcon={app}\\{#AppExeName}" in text
    assert 'Name: "desktopicon"' in text and "unchecked" not in text            # shortcut desktop aktif secara bawaan
    assert '{autodesktop}\\{#AppName}' in text and '{autoprograms}\\{#AppName}' in text
    assert "Source: \"..\\dist\\theSAVE\\*\"" in text and "recursesubdirs" in text
    assert "portable.flag" not in text                                          # installer memakai data profil pengguna
    assert "PrivilegesRequired=lowest" in text and "ArchitecturesInstallIn64BitMode=x64compatible" in text
    assert text.count("[Setup]") == 1 and "[Code]" in text and "CurUninstallStepChanged" in text
