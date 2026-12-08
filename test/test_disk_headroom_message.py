import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_headroom_error_is_actionable():
    import index_project as idx

    exc = idx.DiskHeadroomError(10 * 1024**3, 12 * 1024**3, Path("/tmp/index"))
    assert exc.free == 10 * 1024**3
    assert exc.required == 12 * 1024**3
    text = idx.disk_headroom_message(exc)
    assert "PAUSADA" in text
    assert "LanceDB" in text
    assert "Faltan" in text
    assert "auto-update" in text
    # The original guard message is kept for existing callers and tests.
    assert "LanceDB disk space" in str(exc)


def test_uri_db_has_no_headroom_check(monkeypatch):
    import index_project as idx

    monkeypatch.setattr(idx, "DB_PATH", "file:///tmp/remote-index")
    assert idx._disk_headroom_bytes() == 0
