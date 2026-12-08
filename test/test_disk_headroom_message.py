import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import index_project as idx


class _Usage:
    free = 10 * 1024**3


def test_headroom_error_is_actionable(monkeypatch, tmp_path):
    monkeypatch.setattr(idx, "DB_PATH", str(tmp_path))
    monkeypatch.setattr(idx.shutil, "disk_usage", lambda _p: _Usage())
    try:
        idx._require_disk_headroom(12 * 1024**3)
    except idx.DiskHeadroomError as exc:
        assert exc.free == _Usage.free
        assert exc.required == 12 * 1024**3
        text = idx.disk_headroom_message(exc)
        assert "PAUSADA" in text
        assert "LanceDB" in text
        assert "Faltan" in text
        assert "auto-update" in text
    else:
        raise AssertionError("expected DiskHeadroomError")


def test_uri_db_has_no_headroom_check(monkeypatch):
    monkeypatch.setattr(idx, "DB_PATH", "file:///tmp/remote-index")
    assert idx._disk_headroom_bytes() == 0
