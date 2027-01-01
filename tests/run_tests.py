"""Penjalan uji tanpa pytest:  python tests/run_tests.py [kata_kunci]
Mendukung fixture yang sama dengan conftest.py: app, tmp_path, patch."""
import importlib.util
import inspect
import logging
import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import qt_stub  # noqa: E402


def main(keyword: str = "") -> int:
    # Beberapa tes sengaja memicu error; log aplikasi dibungkam agar keluaran tidak menyesatkan.
    logging.disable(logging.CRITICAL)
    app = qt_stub.load()
    passed, failed = 0, []
    for path in sorted(HERE.glob("test_*.py")):
        spec = importlib.util.spec_from_file_location(path.stem, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for name, fn in inspect.getmembers(mod, inspect.isfunction):
            if not name.startswith("test_") or (keyword and keyword not in f"{path.stem}.{name}"):
                continue
            tmp = Path(tempfile.mkdtemp())
            patcher = qt_stub.Patcher()
            try:
                kwargs = {}
                for p in inspect.signature(fn).parameters:
                    kwargs[p] = {"app": app, "tmp_path": tmp, "patch": patcher}[p]
                fn(**kwargs)
                passed += 1
            except Exception:
                failed.append((f"{path.stem}.{name}", traceback.format_exc()))
            finally:
                patcher.undo()
                shutil.rmtree(tmp, ignore_errors=True)
    for name, tb in failed:
        print(f"GAGAL {name}\n{tb}")
    print(f"\n{passed} lulus, {len(failed)} gagal")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
