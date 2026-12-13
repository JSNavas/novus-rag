"""The version announced by the CLI must be the version declared for the wheel."""
import contextlib
import io
import tomllib
from pathlib import Path

import novus_help
from _version import NOVUS_RAG_VERSION

ROOT = Path(__file__).resolve().parent.parent


def get_wheel_version() -> str:
    with (ROOT / "pyproject.toml").open("rb") as fh:
        return tomllib.load(fh)["project"]["version"]


def test_announced_version_matches_wheel_metadata():
    assert NOVUS_RAG_VERSION == "V" + get_wheel_version()


def test_help_announces_wheel_version(monkeypatch):
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    monkeypatch.setenv("NOVUS_NO_BANNER", "1")
    monkeypatch.setattr("sys.argv", ["novus-rag"])
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        novus_help.main()
    assert "V" + get_wheel_version() in buf.getvalue()
