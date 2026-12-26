"""Explicit memory writes fail when memory is disabled; reads and hooks stay no-op."""
import argparse
import builtins
import io
import os
import sys

import pytest

import novus_cli


def _args(accion, resto=()):
    return argparse.Namespace(accion=accion, resto=list(resto), project="shop-api",
                              status=None, until=None, why=None, rule=None, detail=None,
                              files=None, replace=False)


@pytest.fixture
def disabled_engram(tmp_path, monkeypatch):
    marker = tmp_path / "engram-called"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "engram"
    fake.write_text("#!/bin/sh\ntouch \"$ENGRAM_MARKER\"\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("ENGRAM_MARKER", str(marker))
    db = tmp_path / "engram.db"
    db.write_bytes(b"decoy-engram-db")
    before = (db.read_bytes(), db.stat().st_mtime_ns)
    monkeypatch.setenv("NOVUS_ENGRAM_DB", str(db))
    monkeypatch.setattr(novus_cli, "_memory_enabled_safe", lambda: False)
    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "en")
    real_import = builtins.__import__

    def guard(name, *a, **k):
        if name == "novus_memory":
            raise AssertionError("novus_memory must not be imported with memory disabled")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", guard)
    monkeypatch.setattr(novus_cli.subprocess, "run",
                        lambda *a, **k: pytest.fail("subprocess.run called"))
    monkeypatch.setattr(novus_cli.subprocess, "Popen",
                        lambda *a, **k: pytest.fail("subprocess.Popen called"))
    yield marker, db, before


@pytest.mark.parametrize("accion,resto", [
    ("add", ["task", "Nueva tarea"]),
    ("done", ["task", "Tarea antigua"]),
    ("forget", ["task", "Tarea antigua"]),
])
def test_disabled_explicit_write_fails_with_actionable_error(disabled_engram, capsys, accion, resto):
    marker, db, before = disabled_engram
    rc = novus_cli.cmd_memory(_args(accion, resto))
    out = capsys.readouterr().out
    assert rc == 1
    assert "disabled" in out.lower()
    assert "[memory] enabled = true" in out
    assert "nothing was written" in out.lower()
    assert not marker.exists()
    assert (db.read_bytes(), db.stat().st_mtime_ns) == before


def test_disabled_write_message_in_spanish(disabled_engram, monkeypatch, capsys):
    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "es")
    rc = novus_cli.cmd_memory(_args("add", ["task", "Nueva tarea"]))
    out = capsys.readouterr().out
    assert rc == 1
    assert "desactivada" in out.lower()
    assert "[memory] enabled = true" in out
    assert "no se escribió nada" in out.lower()


@pytest.mark.parametrize("accion,resto,stdin_data", [
    ("show", [], ""),
    ("close-merged", [], ""),
    ("push-state", [], "refs/heads/main abc refs/heads/main def\n"),
])
def test_disabled_read_and_hook_commands_remain_clean_noops(disabled_engram, monkeypatch, capsys,
                                                             accion, resto, stdin_data):
    marker, db, before = disabled_engram

    class TrackingStdin(io.StringIO):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.read_called = False

        def read(self, *a, **k):
            self.read_called = True
            return super().read(*a, **k)

    stdin = TrackingStdin(stdin_data)
    monkeypatch.setattr(sys, "stdin", stdin)
    rc = novus_cli.cmd_memory(_args(accion, resto))
    out = capsys.readouterr().out
    assert rc == 0
    assert "disabled" in out.lower()
    if accion == "push-state":
        assert stdin.read_called
    assert not marker.exists()
    assert (db.read_bytes(), db.stat().st_mtime_ns) == before
