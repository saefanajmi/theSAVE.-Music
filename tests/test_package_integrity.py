"""Penjaga struktur paket: tidak ada nama yang belum diimpor, tidak ada siklus impor antarmodul."""
import ast
import builtins
import symtable
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent / "thesave"
ENTRY = PKG.parent / "thesave_music.py"


def sources():
    return [p for p in sorted(PKG.glob("*.py"))] + [ENTRY]


def unresolved_names(path: Path):
    top = symtable.symtable(path.read_text(encoding="utf-8"), str(path), "exec")
    defined = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
    missing = set()

    def walk(tbl):
        for s in tbl.get_symbols():
            nm = s.get_name()
            if tbl.get_type() == "module":
                if s.is_referenced() and nm not in defined:
                    missing.add(nm)
            elif s.is_global() and s.is_referenced() and nm not in defined:
                missing.add(nm)
        for child in tbl.get_children():
            walk(child)

    walk(top)
    return {n for n in missing if not hasattr(builtins, n) and not n.startswith("__")}


def test_every_referenced_name_is_defined_or_imported():
    for path in sources():
        assert not unresolved_names(path), (path.name, sorted(unresolved_names(path)))


def test_no_circular_imports_between_modules():
    graph = {}
    for path in sorted(PKG.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        graph[path.stem] = {n.module for n in ast.walk(tree)
                            if isinstance(n, ast.ImportFrom) and n.level == 1 and n.module}
    state = {}

    def dfs(u, trail):
        state[u] = 1
        for v in graph.get(u, ()):
            assert state.get(v) != 1, " -> ".join(trail + [u, v])
            if state.get(v) is None:
                dfs(v, trail + [u])
        state[u] = 2

    for u in graph:
        if state.get(u) is None:
            dfs(u, [])


def test_pure_logic_modules_do_not_import_qt():
    for name in ("eq_dsp", "config", "i18n", "theme", "release_notes"):
        tree = ast.parse((PKG / f"{name}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("PySide6"), name
            elif isinstance(node, ast.Import):
                assert not any(a.name.startswith("PySide6") for a in node.names), name
