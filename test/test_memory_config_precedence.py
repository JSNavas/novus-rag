"""Memory opt-in precedence and rejection of implicit/legacy activation."""
import os
import sqlite3
import subprocess

import pytest

import novus_config


def _setup(monkeypatch, tmp_path, user_toml, project_toml=None):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    config = home / "config.toml"
    config.write_text(user_toml, encoding="utf-8")
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.delenv("NOVUS_WORKSPACE", raising=False)
    monkeypatch.setattr(novus_config, "USER_CONFIG", str(config))
    monkeypatch.setattr(novus_config, "WORKSPACES_DIR", str(home / "workspaces"))
    novus_config.load_state.cache_clear()
    if project_toml is not None:
        proj = tmp_path / "proj"
        proj.mkdir(exist_ok=True)
        (proj / ".novus-rag.toml").write_text(project_toml, encoding="utf-8")
        return str(proj)
    return None


@pytest.mark.parametrize("user_toml,expected", [
    ("", False),
    ('[output]\nlanguage = "es"\n', False),
    ("[memory]\nenabled = false\n", False),
    ("[memory]\nenabled = true\n", True),
    ('[memory]\nenabled = "true"\n', False),
    ("[memory]\nenabled = 1\n", False),
    ("[memory]\nenabled = 0\n", False),
    ("[memory]\n", False),
    ("[workflow]\nmemory = true\n", False),
    ("[workflow]\nmemory = true\n[memory]\nenabled = false\n", False),
    ("[workflow]\nmemory = true\n[memory]\nenabled = true\n", True),
])
def test_memory_enabled_only_exact_opt_in(monkeypatch, tmp_path, user_toml, expected):
    try:
        _setup(monkeypatch, tmp_path, user_toml)
        assert novus_config.memory_enabled() is expected
    finally:
        novus_config.load_state.cache_clear()


def test_effective_config_precedence_project_over_user(monkeypatch, tmp_path):
    try:
        proj = _setup(monkeypatch, tmp_path, "[memory]\nenabled = true\n",
                      project_toml="[memory]\nenabled = false\n")
        assert novus_config.memory_enabled(proj) is False
        assert novus_config.memory_enabled() is True

        proj = _setup(monkeypatch, tmp_path, "[memory]\nenabled = false\n",
                      project_toml="[memory]\nenabled = true\n")
        assert novus_config.memory_enabled(proj) is True
        assert novus_config.memory_enabled() is False
    finally:
        novus_config.load_state.cache_clear()


def test_env_and_installed_binary_do_not_enable_memory(monkeypatch, tmp_path):
    proj = _setup(monkeypatch, tmp_path, "")
    monkeypatch.setenv("NOVUS_MEMORY", "1")
    monkeypatch.setenv("NOVUS_ENGRAM_ENABLED", "true")
    monkeypatch.setenv("NOVUS_ENGRAM_DB", str(tmp_path / "engram.db"))
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "engram"
    fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("subprocess.run called"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("subprocess.Popen called"))
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: pytest.fail("sqlite3.connect called"))
    try:
        assert novus_config.memory_enabled() is False
        assert novus_config.memory_enabled(proj) is False
        assert novus_config.workflow_enabled("memory") is True  # legacy flag is not the opt-in
    finally:
        novus_config.load_state.cache_clear()
