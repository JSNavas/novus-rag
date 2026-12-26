"""With memory disabled (default or legacy workflow.memory), nothing touches Engram."""
import os
import sqlite3
import subprocess

import pytest

import novus_config
import novus_memory
import task_resolver


def _configure(monkeypatch, tmp_path, config_toml):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    config = home / "config.toml"
    config.write_text(config_toml, encoding="utf-8")
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.delenv("NOVUS_WORKSPACE", raising=False)
    monkeypatch.setattr(novus_config, "USER_CONFIG", str(config))
    monkeypatch.setattr(novus_config, "WORKSPACES_DIR", str(home / "workspaces"))
    novus_config.load_state.cache_clear()
    novus_memory._CACHE.clear()


@pytest.fixture
def decoy_db(tmp_path, monkeypatch):
    db = tmp_path / "decoy" / "engram.db"
    db.parent.mkdir()
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE observations (id INTEGER PRIMARY KEY, type TEXT, title TEXT, content TEXT, "
                "project TEXT, topic_key TEXT, updated_at TEXT, deleted_at TEXT)")
    con.execute("INSERT INTO observations (type,title,content,project,topic_key,updated_at,deleted_at) "
                "VALUES ('task','Tarea antigua','STATUS: pending','shop-api',"
                "'novus/shop-api/task/tarea-antigua','2026-11-27 10:00:00',NULL)")
    con.commit()
    con.close()
    monkeypatch.setenv("NOVUS_ENGRAM_DB", str(db))
    before = (db.read_bytes(), db.stat().st_mtime_ns)
    yield db, before
    novus_memory._CACHE.clear()
    novus_config.load_state.cache_clear()


@pytest.mark.parametrize("config_toml", [
    "",                                         # default: [memory] enabled = false
    "[memory]\nenabled = false\n",
    "[workflow]\nmemory = true\n",              # old config: does not opt in
    '[memory]\nenabled = "true"\n',              # not the exact bool
])
def test_disabled_memory_never_touches_engram(tmp_path, monkeypatch, config_toml, decoy_db):
    db, (before_bytes, before_mtime) = decoy_db
    _configure(monkeypatch, tmp_path, config_toml)

    marker = tmp_path / "engram-was-executed"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "engram"
    fake.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 0\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")

    calls = []

    def fail_run(*args, **kwargs):
        calls.append(args)
        raise AssertionError("subprocess.run must not be called with memory disabled")

    def fail_popen(*args, **kwargs):
        calls.append(args)
        raise AssertionError("subprocess.Popen must not be called with memory disabled")

    monkeypatch.setattr(subprocess, "run", fail_run)
    monkeypatch.setattr(subprocess, "Popen", fail_popen)
    monkeypatch.setattr(novus_memory.shutil, "which",
                        lambda *a, **k: pytest.fail("shutil.which must not be called"))
    monkeypatch.setattr(novus_memory.sqlite3, "connect",
                        lambda *a, **k: pytest.fail("sqlite3.connect must not be called"))

    assert novus_memory.available() is False
    assert novus_memory.read("shop-api") == []
    assert novus_memory.state("shop-api").startswith("_Memoria desactivada")
    assert novus_memory.state("shop-api", "tarea").startswith("_Memoria desactivada")
    assert novus_memory.candidates("shop-api") == []
    assert novus_memory.related("shop-api", "tarea antigua") == []
    assert novus_memory.task_warning("shop-api", "tarea antigua") == ""
    assert novus_memory.conventions("shop-api") == []
    assert novus_memory.user_rules("shop-api") == {}
    assert novus_memory.from_files("shop-api", ["src/a.ts"]) == []
    assert novus_memory.files_warning("shop-api", ["src/a.ts"]) == []
    assert novus_memory.conflicts("shop-api", "convention", "Código en inglés", "lang=en") == []
    assert novus_memory.forget("shop-api", "task", "Tarea antigua") == 0
    assert novus_memory.close_on_merge("shop-api", cwd=str(tmp_path)) == []
    assert novus_memory.state_on_push("refs/heads/main abc refs/heads/main def\n", str(tmp_path)) == ""
    with pytest.raises(RuntimeError, match="disabled"):
        novus_memory.save("shop-api", "task", "Nueva tarea", status="pending")
    with pytest.raises(RuntimeError, match="disabled"):
        novus_memory.save("shop-api", "convention", "Nueva regla", rule="lang=en")
    # Backwards-compatible aliases share the same barrier.
    assert novus_memory.disponible() is False
    assert novus_memory.leer("shop-api") == []
    assert novus_memory.olvidar("shop-api", "task", "Tarea antigua") == 0

    fake_state = {"project": "shop-api", "metodos": [{"name": "crearUsuario", "path": "src/a.ts"}],
                  "codigo": [], "bd": [], "rutas": [], "tests": {}, "cruces": [], "eventos": []}
    monkeypatch.setattr(task_resolver, "load_state", lambda table, project: fake_state)
    pats = task_resolver.project_patterns(fake_state)
    assert "metodos" in pats
    assert task_resolver.revisar(None, "shop-api", {})

    assert calls == []
    assert not marker.exists()
    assert db.read_bytes() == before_bytes
    assert db.stat().st_mtime_ns == before_mtime


def _install_sentinel(tmp_path, monkeypatch):
    marker = tmp_path / "engram-was-executed"
    bindir = tmp_path / "bin-surface"
    bindir.mkdir(exist_ok=True)
    fake = bindir / "engram"
    fake.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 0\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    return marker


def _forbid_engram_import(monkeypatch):
    import builtins
    real_import = builtins.__import__

    def guarded(name, *args, **kwargs):
        if name == "novus_memory":
            raise AssertionError("novus_memory must not be imported with memory disabled")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded)


def test_mcp_memory_tools_and_preflight_are_disabled_without_access(tmp_path, monkeypatch, decoy_db):
    import asyncio

    import novus_mcp as M

    _configure(monkeypatch, tmp_path, "[workflow]\nmemory = true\n")
    marker = _install_sentinel(tmp_path, monkeypatch)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("subprocess.run called"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("subprocess.Popen called"))
    monkeypatch.setattr(novus_memory.sqlite3, "connect", lambda *a, **k: pytest.fail("sqlite3.connect called"))
    monkeypatch.setattr(M, "_language_output", lambda: "en")
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    _forbid_engram_import(monkeypatch)

    for out in (
        asyncio.run(M.remember("task", "Nueva tarea", status="pending")),
        asyncio.run(M.remember("task", "Otra", status="postponed")),
        asyncio.run(M.forget("task", "Tarea antigua")),
        asyncio.run(M.project_memory("shop-api")),
    ):
        assert "disabled" in out.lower(), out
        assert "Guardado" not in out and "Olvidado" not in out and "Tarea antigua" not in out
    assert asyncio.run(M._task_memory(["shop-api"], "tarea antigua")) == ""
    assert asyncio.run(M._engram_seeds("shop-api", "tarea antigua", "main")) == ([], [])
    assert asyncio.run(M._engram_get_cached_map(None, "tag", 1)) is None
    assert asyncio.run(M._engram_save_map(None, "tag", "body", "shop-api")) is False

    assert not marker.exists()


def test_mcp_memory_tools_message_in_spanish(tmp_path, monkeypatch, decoy_db):
    import asyncio

    import novus_mcp as M

    _configure(monkeypatch, tmp_path, "")
    monkeypatch.setattr(M, "_language_output", lambda: "es")
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    _forbid_engram_import(monkeypatch)
    for coro in (M.remember("task", "x"), M.forget("task", "x"), M.project_memory("shop-api")):
        out = asyncio.run(coro)
        assert "desactiv" in out.lower(), out


@pytest.mark.parametrize("accion,resto,rc_esperado", [
    ("show", [], 0),
    ("add", ["task", "Nueva tarea"], 1),
    ("done", ["task", "Tarea antigua"], 1),
    ("forget", ["task", "Tarea antigua"], 1),
    ("close-merged", [], 0),
    ("push-state", [], 0),
])
def test_cli_memory_disabled_subcommands_are_clean_noops(tmp_path, monkeypatch, decoy_db, capsys,
                                                         accion, resto, rc_esperado):
    import argparse
    import io
    import sys as _sys

    import novus_cli

    db, (before_bytes, before_mtime) = decoy_db
    _configure(monkeypatch, tmp_path, "[workflow]\nmemory = true\n")
    marker = _install_sentinel(tmp_path, monkeypatch)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("subprocess.run called"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("subprocess.Popen called"))
    monkeypatch.setattr(novus_memory.sqlite3, "connect", lambda *a, **k: pytest.fail("sqlite3.connect called"))
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    monkeypatch.setattr(novus_cli, "_memory_enabled_safe", lambda: novus_config.memory_enabled())
    monkeypatch.setattr(novus_cli, "cfg", novus_config)
    monkeypatch.setattr(_sys, "stdin", io.StringIO("refs/heads/main abc refs/heads/main def\n"))
    _forbid_engram_import(monkeypatch)
    a = argparse.Namespace(accion=accion, resto=resto, project="shop-api", status=None,
                           until=None, why=None, rule=None, detail=None, files=None, replace=False)
    rc = novus_cli.cmd_memory(a)
    captured = capsys.readouterr()
    out = captured.out
    err = captured.err
    assert rc == rc_esperado
    assert "disabled" in out.lower()
    if rc_esperado:
        mensaje = (out + err).lower()
        assert "nothing was written" in mensaje
        assert "enabled = true" in mensaje
    assert not marker.exists()
    assert db.read_bytes() == before_bytes
    assert db.stat().st_mtime_ns == before_mtime
