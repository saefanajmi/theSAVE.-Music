import pytest
import qt_stub


@pytest.fixture(scope="session")
def app():
    """Seluruh paket `thesave` dengan Qt/mutagen ter-stub (lihat qt_stub.py)."""
    return qt_stub.load()


@pytest.fixture
def patch():
    p = qt_stub.Patcher()
    yield p
    p.undo()
