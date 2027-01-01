"""Catatan rilis: berkas JSON valid, versi sinkron dengan __version__, dan HTML aman."""
import json
import re
from pathlib import Path

import importlib.util

ROOT = Path(__file__).resolve().parent.parent
JSON_PATH = ROOT / "thesave" / "release_notes.json"


def _rn():
    """Modul murni (tanpa Qt): dimuat langsung dari berkasnya."""
    spec = importlib.util.spec_from_file_location("rn_under_test", ROOT / "thesave" / "release_notes.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _current_version():
    return re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / "thesave" / "__init__.py").read_text(encoding="utf-8")).group(1)


def test_json_has_current_version_developer_and_copyright():
    rn = _rn()
    data = rn.load_release_notes(JSON_PATH)
    assert data["developer"] == "Sm.Project"
    assert "2026 Saef Media Publication" in data["copyright"]
    versions = [r["version"] for r in data["releases"]]
    assert _current_version() in versions and versions[0] == _current_version()      # terbaru di paling atas
    assert len(set(versions)) == len(versions)


def test_every_text_has_both_languages():
    raw = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    for rel in raw["releases"]:
        for fld in (rel["title"], rel["summary"]):
            assert fld["id"].strip() and fld["en"].strip()
        for sec in rel["sections"]:
            assert sec["title"]["id"].strip() and sec["title"]["en"].strip()
            for item in sec["items"]:
                assert item["id"].strip() and item["en"].strip()


def test_loader_survives_missing_or_broken_file(tmp_path):
    rn = _rn()
    assert rn.load_release_notes(tmp_path / "tidak_ada.json")["releases"] == []
    bad = tmp_path / "rusak.json"
    bad.write_text("{ bukan json", encoding="utf-8")
    d = rn.load_release_notes(bad)
    assert d["releases"] == [] and d["developer"] == "Sm.Project"
    odd = tmp_path / "aneh.json"
    odd.write_text(json.dumps({"releases": [1, {"version": ""}, {"version": "1.0", "sections": [5, {"items": ["x"]}]}]}), encoding="utf-8")
    d = rn.load_release_notes(odd)
    assert [r["version"] for r in d["releases"]] == ["1.0"] and d["releases"][0]["sections"][0]["items"] == ["x"]


def test_pick_falls_back_between_languages():
    rn = _rn()
    assert rn.pick({"id": "a", "en": "b"}, "en") == "b"
    assert rn.pick({"id": "a"}, "en") == "a"
    assert rn.pick({"en": "b"}, "id") == "b"
    assert rn.pick("polos", "en") == "polos" and rn.pick(None, "id") == ""


def test_render_html_escapes_and_marks_current():
    rn = _rn()
    data = {"releases": [{"version": "0.1.0", "date": "2026-11-26", "title": {"id": "<b>x</b>"}, "summary": "",
                          "sections": [{"title": "T", "items": ["a & b"]}]}]}
    html = rn.render_html(data, "id", {}, current_version="0.1.0", current_label="saat ini")
    assert "&lt;b&gt;x&lt;/b&gt;" in html and "a &amp; b" in html and "<b>x</b>" not in html
    assert "saat ini" in html and "v0.1.0" in html
    full = rn.render_html(rn.load_release_notes(JSON_PATH), "en", {}, current_version=_current_version(), current_label="current")
    assert "First stable release" in full


def test_build_script_bundles_release_notes():
    bat = (ROOT / "build_windows.bat").read_text(encoding="utf-8", errors="ignore")
    assert "release_notes.json;thesave" in bat
