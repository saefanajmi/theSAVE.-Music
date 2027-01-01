"""Catatan rilis: memuat release_notes.json (seluruh riwayat perubahan) dan menyusunnya menjadi HTML. Tanpa Qt."""

import json
import sys
from html import escape
from pathlib import Path

FILE_NAME = "release_notes.json"
DEFAULT_DEVELOPER = "Sm.Project"
DEFAULT_COPYRIGHT = "\u00a9 2026 Saef Media Publication"


def release_notes_path() -> Path:
    """Lokasi berkas. Berdampingan dengan modul ini (juga saat dibekukan PyInstaller); cadangan: sys._MEIPASS/thesave."""
    here = Path(__file__).resolve().parent / FILE_NAME
    if here.is_file():
        return here
    base = getattr(sys, "_MEIPASS", None)
    if base:
        alt = Path(base) / "thesave" / FILE_NAME
        if alt.is_file():
            return alt
    return here


def pick(value, lang: str) -> str:
    """Teks dwibahasa {'id': ..., 'en': ...} -> teks sesuai bahasa; jatuh ke 'id', lalu bahasa apa pun yang ada."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in (lang, "id", "en"):
            if isinstance(value.get(key), str) and value[key].strip():
                return value[key]
        for v in value.values():
            if isinstance(v, str) and v.strip():
                return v
    return ""


def load_release_notes(path=None) -> dict:
    """Membaca dan memvalidasi berkas. Tidak pernah melempar galat: berkas hilang/rusak -> daftar rilis kosong."""
    data: dict = {}
    try:
        raw = json.loads(Path(path or release_notes_path()).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            data = raw
    except (OSError, ValueError):
        data = {}
    releases = []
    for rel in data.get("releases", []) if isinstance(data.get("releases"), list) else []:
        if not isinstance(rel, dict) or not isinstance(rel.get("version"), str) or not rel["version"].strip():
            continue
        sections = []
        for sec in rel.get("sections", []) if isinstance(rel.get("sections"), list) else []:
            if isinstance(sec, dict) and isinstance(sec.get("items"), list):
                sections.append({"title": sec.get("title", ""), "items": list(sec["items"])})
        releases.append({
            "version": rel["version"].strip(),
            "date": str(rel.get("date", "")),
            "title": rel.get("title", ""),
            "summary": rel.get("summary", ""),
            "sections": sections,
        })
    return {
        "app": data.get("app") if isinstance(data.get("app"), str) else "",
        "developer": data.get("developer") if isinstance(data.get("developer"), str) and data["developer"].strip() else DEFAULT_DEVELOPER,
        "copyright": data.get("copyright") if isinstance(data.get("copyright"), str) and data["copyright"].strip() else DEFAULT_COPYRIGHT,
        "releases": releases,
    }


def render_html(data: dict, lang: str, colors: dict, current_version: str = "", current_label: str = "") -> str:
    """Menyusun daftar rilis (terbaru di atas) menjadi HTML ringkas untuk QTextBrowser. Semua teks di-escape."""
    c = {"text": "#e8e8ee", "muted": "#8a8a99", "accent": "#ff4d6a", "border": "#2a2a35"}
    c.update(colors or {})
    parts = [
        f"<body style=\"color:{c['text']};\">"
    ]
    for rel in data.get("releases", []):
        ver = escape(rel["version"])
        badge = ""
        if current_version and rel["version"].lstrip("vV") == current_version.lstrip("vV") and current_label:
            badge = f" <span style=\"color:{c['accent']}; font-size:11px;\">&nbsp;\u25cf {escape(current_label)}</span>"
        date = f" <span style=\"color:{c['muted']}; font-size:12px; font-weight:normal;\">&nbsp;&nbsp;{escape(rel['date'])}</span>" if rel["date"] else ""
        title = pick(rel["title"], lang)
        parts.append(f"<h2 style=\"margin:14px 0 2px 0;\">v{ver}{badge}{date}</h2>")
        if title:
            parts.append(f"<p style=\"margin:0 0 6px 0; color:{c['accent']}; font-weight:bold;\">{escape(title)}</p>")
        summary = pick(rel["summary"], lang)
        if summary:
            parts.append(f"<p style=\"margin:0 0 8px 0; color:{c['muted']};\">{escape(summary)}</p>")
        for sec in rel["sections"]:
            st = pick(sec["title"], lang)
            if st:
                parts.append(f"<p style=\"margin:10px 0 2px 0; font-weight:bold;\">{escape(st)}</p>")
            items = [pick(i, lang) for i in sec["items"]]
            items = [i for i in items if i]
            if items:
                parts.append("<ul style=\"margin:0 0 0 -14px;\">" + "".join(f"<li style=\"margin-bottom:3px;\">{escape(i)}</li>" for i in items) + "</ul>")
        parts.append(f"<hr style=\"color:{c['border']};\">")
    parts.append("</body>")
    return "".join(parts)
