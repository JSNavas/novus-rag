"""Retired workflow toggles: no workflow gates remain; only [memory] governs memory."""
import asyncio

import novus_config
import novus_mcp as M
import novus_setup


def _config(monkeypatch, tmp_path, body):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    config = home / "config.toml"
    config.write_text(body, encoding="utf-8")
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.setattr(novus_config, "USER_CONFIG", str(config))
    monkeypatch.setattr(novus_config, "WORKSPACES_DIR", str(home / "workspaces"))
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    novus_config.load_state.cache_clear()
    return config


def test_workflow_toggle_api_is_removed():
    assert not hasattr(novus_config, "workflow_enabled")
    assert "workflow" not in novus_config.DEFAULTS
    assert "executors" not in novus_config.DEFAULTS
    assert novus_config.LEGACY_SECTIONS == ("workflow", "executors")
    assert not hasattr(novus_setup, "_workflow_choice")
    assert not hasattr(novus_setup, "_EXECUTORS")


def test_legacy_workflow_flags_do_not_gate_memory_or_review(monkeypatch, tmp_path):
    _config(monkeypatch, tmp_path,
            '[output]\nlanguage = "en"\n'
            '[workflow]\nmode = "evidence"\nplans = false\nreviews = false\n'
            'probes = false\nmemory = false\nhooks = false\n')
    for coro in (M.remember("task", "x"), M.forget("task", "x"), M.project_memory("p")):
        assert "disabled" in asyncio.run(coro).lower()
    assert novus_config.memory_enabled() is False

    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.chdir(workspace)
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_changed_lines", lambda *a, **k: {1})
    import qa_review
    import task_resolver

    monkeypatch.setattr(task_resolver, "revisar", lambda *a, **k: [])
    monkeypatch.setattr(qa_review, "revisar", lambda *a, **k: [])

    async def _verify(_path):
        return "[VERIFY_OK]"

    monkeypatch.setattr(M, "verify_file", _verify)
    out = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "[VERIFY_OK]" in out
    assert "disabled" not in out.lower() and "desactiv" not in out.lower()
    novus_config.load_state.cache_clear()


def test_verify_task_stays_voluntary_with_legacy_workflow_evidence(monkeypatch, tmp_path):
    from pathlib import Path

    import novus_probes as P

    _config(monkeypatch, tmp_path,
            '[output]\nlanguage = "en"\n[workflow]\nmode = "evidence"\nreviews = false\n'
            'probes = false\nmemory = false\n')
    project_root = tmp_path / "proj"
    project_root.mkdir()
    monkeypatch.chdir(project_root)
    monkeypatch.setattr(P, "PROBES_ROOT", str(Path(tmp_path) / "probes"))
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_probe_index_version", lambda *a, **k: "proj:main:x")

    async def _branch(_project):
        return "main"

    async def _ui(_project, _branch):
        return "unknown"

    monkeypatch.setattr(M, "_latest_branch", _branch)
    monkeypatch.setattr(M, "_project_ui_kind", _ui)
    out = asyncio.run(M.verify_task("ticket"))
    assert "desactiv" not in out.lower() and "disabled" not in out.lower()
    assert "sonda" in out.lower()
    novus_config.load_state.cache_clear()


def test_only_memory_section_controls_remember(monkeypatch, tmp_path):
    config = _config(monkeypatch, tmp_path, "[workflow]\nmemory = true\n")
    assert novus_config.memory_enabled() is False
    assert "disabled" in asyncio.run(M.remember("task", "algo")).lower()

    config.write_text("[workflow]\nmemory = true\n[memory]\nenabled = true\n", encoding="utf-8")
    novus_config.load_state.cache_clear()
    assert novus_config.memory_enabled() is True
    import novus_memory

    monkeypatch.setattr(novus_memory, "save", lambda *a, **k: "#1")
    out = asyncio.run(M.remember("task", "algo", project="p"))
    assert "Guardado" in out or "Saved" in out
    assert "disabled" not in out.lower()
    novus_config.load_state.cache_clear()
