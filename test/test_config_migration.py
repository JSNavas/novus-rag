"""Retired config sections load, are ignored and never rewrite or reactivate behaviour."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

import novus_config
import novus_mcp as M
import novus_setup

OLD_CONFIG = '''[output]
language = "en"

[llm]
provider = "opencode"
model = "opencode-go/hy4-flash"
fallback_models = ["opencode-go/deepseek-v4.1-flash"]

[embeddings]
provider = "nomic-local"
model = "nomic-embed-text"

[workflow]
mode = "full"
plans = true
reviews = true
probes = true
memory = true
hooks = true

[executors]
primary = ["opencode-go/hy4-flash"]
fallback = ["opencode-go/deepseek-v4.1-flash"]
max_parallel = 8
'''


def _isolate(monkeypatch, tmp_path, user_toml, project_toml=None):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (home / "workspaces").mkdir(exist_ok=True)
    config = home / "config.toml"
    config.write_text(user_toml, encoding="utf-8")
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.delenv("NOVUS_WORKSPACE", raising=False)
    monkeypatch.setattr(novus_config, "USER_DIR", str(home))
    monkeypatch.setattr(novus_config, "USER_CONFIG", str(config))
    monkeypatch.setattr(novus_config, "WORKSPACES_DIR", str(home / "workspaces"))
    monkeypatch.setattr(novus_config, "ENV_FILE", str(home / ".env"))
    novus_config.load_state.cache_clear()
    proj = None
    if project_toml is not None:
        proj = tmp_path / "proj"
        proj.mkdir(exist_ok=True)
        (proj / ".novus-rag.toml").write_text(project_toml, encoding="utf-8")
    return config, (proj if proj is not None else tmp_path)


def test_old_workflow_and_executors_load_ignored_and_file_is_untouched(monkeypatch, tmp_path):
    config, proj = _isolate(monkeypatch, tmp_path, OLD_CONFIG)
    before_bytes = config.read_bytes()
    before_mtime = config.stat().st_mtime_ns

    state = novus_config.load_state()
    assert state["llm"]["model"] == "opencode-go/hy4-flash"
    assert state["embeddings"]["model"] == "nomic-embed-text"
    assert novus_config.ignored_legacy_sections() == ["workflow", "executors"]
    assert novus_config.ignored_legacy_sections(str(proj)) == ["workflow", "executors"]
    assert novus_config.memory_enabled() is False
    assert not hasattr(novus_config, "workflow_enabled")

    assert config.read_bytes() == before_bytes
    assert config.stat().st_mtime_ns == before_mtime

    # Project and workspace layers are detected read-only too, in stable order.
    project_file = proj / ".novus-rag.toml"
    project_file.write_text("[executors]\nmax_parallel = 2\n", encoding="utf-8")
    project_before = project_file.read_bytes()
    assert novus_config.ignored_legacy_sections(str(proj)) == ["workflow", "executors"]
    assert novus_config.ignored_legacy_sections() == ["workflow", "executors"]
    assert project_file.read_bytes() == project_before
    novus_config.load_state.cache_clear()


def test_legacy_values_do_not_reactivate_memory_tools_or_delegation(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path, OLD_CONFIG)
    assert novus_config.memory_enabled() is False
    assert not hasattr(novus_config, "workflow_enabled")
    assert not hasattr(M, "_WORKFLOW_DISABLED")
    for name in ("register_plan", "update_subtask", "plan_status"):
        assert not hasattr(M, name)
    for coro in (M.remember("task", "x"), M.forget("task", "x"), M.project_memory("p")):
        out = asyncio.run(coro)
        assert "disabled" in out.lower() or "desactiv" in out.lower(), out
    assert novus_config.ignored_legacy_sections(tmp_path) == ["workflow", "executors"]
    novus_config.load_state.cache_clear()


def test_memory_only_follows_explicit_memory_section(monkeypatch, tmp_path):
    cases = [
        ('[workflow]\nmemory = true\n', False),
        ('[workflow]\nmemory = true\n[executors]\nmax_parallel = 4\n', False),
        ('[workflow]\nmemory = true\n[memory]\nenabled = false\n', False),
        ('[workflow]\nmemory = true\n[memory]\nenabled = true\n', True),
        ('[memory]\nenabled = true\n[workflow]\nmode = "evidence"\nmemory = false\n', True),
    ]
    for toml, expected in cases:
        _isolate(monkeypatch, tmp_path, toml)
        assert novus_config.memory_enabled() is expected, toml
    novus_config.load_state.cache_clear()


def test_llm_embeddings_and_query_helpers_keep_behaviour(monkeypatch, tmp_path):
    for var in ("NOVUS_LLM_PROVIDER", "NOVUS_LLM_MODEL", "NOVUS_LLM_FALLBACK_MODELS",
                "NOVUS_EMBED_PROVIDER", "NOVUS_EMBED_MODEL"):
        monkeypatch.delenv(var, raising=False)
    _isolate(monkeypatch, tmp_path, OLD_CONFIG)

    state = novus_config.load_state()
    assert state["llm"] == {
        "provider": "opencode",
        "model": "opencode-go/hy4-flash",
        "fallback_models": ["opencode-go/deepseek-v4.1-flash"],
        "primary_timeout": None,
    }
    assert state["embeddings"] == {"provider": "nomic-local", "model": "nomic-embed-text"}

    novus_config.apply_environment()
    assert os.environ["NOVUS_LLM_PROVIDER"] == "opencode"
    assert os.environ["NOVUS_LLM_MODEL"] == "opencode-go/hy4-flash"
    assert os.environ["NOVUS_LLM_FALLBACK_MODELS"] == "opencode-go/deepseek-v4.1-flash"
    assert os.environ["NOVUS_EMBED_PROVIDER"] == "nomic-local"
    assert os.environ["NOVUS_EMBED_MODEL"] == "nomic-embed-text"

    # Query intent modes are unchanged and need no index, network or LLM.
    assert M._detect_intent("FantasyTeamService createTeam") is None
    plain, note = M._resolve_intent("FantasyTeamService createTeam", "auto")
    assert plain is None
    assert "búsqueda libre" in note.lower() or "busqueda libre" in note.lower()
    forced, forced_note = M._resolve_intent("conventions and naming of the project", "conventions")
    assert forced == "conventions" and forced_note == ""
    assert M._resolve_intent("show the stack of FantasyTeamService", "code")[0] == "snippets"
    payload = {"b": "á", "a": [1, 2]}
    assert M._serialize_context_hit(payload) == json.dumps(
        payload, ensure_ascii=False, sort_keys=True)
    novus_config.load_state.cache_clear()


def test_cli_config_show_and_notice_report_ignored_sections(monkeypatch, tmp_path, capsys):
    import novus_cli

    _isolate(monkeypatch, tmp_path, OLD_CONFIG)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(novus_cli, "cfg", novus_config)
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    rc = novus_cli.cmd_config(argparse.Namespace(
        accion="show", clave=None, valor=None, exclude=None, remove=None))
    out = capsys.readouterr().out
    assert rc == 0
    assert "Obsolete sections ignored" in out
    assert "[workflow]" in out and "[executors]" in out
    assert "no longer used" in out
    assert "[workflow]\nmode = \"full\"" in out  # file content still shown

    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    es = novus_cli._legacy_sections_notice(str(tmp_path))
    assert "Secciones obsoletas ignoradas" in es and "[workflow]" in es and "[executors]" in es
    assert novus_cli._legacy_sections_notice(str(tmp_path), "en").startswith("⚠️ Obsolete")
    _isolate(monkeypatch, tmp_path, "[memory]\nenabled = false\n")
    monkeypatch.chdir(tmp_path)
    assert novus_cli._legacy_sections_notice(str(tmp_path), "en") == ""
    novus_config.load_state.cache_clear()


def test_new_cli_template_has_memory_optin_and_no_retired_sections(monkeypatch, tmp_path, capsys):
    import novus_cli

    template = novus_cli._TEMPLATE
    assert "[workflow]" not in template and "[executors]" not in template
    assert "[memory]" in template
    mem_block = template.split("[memory]", 1)[1].split("\n[", 1)[0]
    assert "enabled = false" in mem_block

    _isolate(monkeypatch, tmp_path, "")
    Path(novus_config.USER_CONFIG).unlink()
    monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "nomic-local")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(novus_cli, "cfg", novus_config)
    monkeypatch.setattr(novus_cli, "_print_skill_summary", lambda *a, **k: None)
    rc = novus_cli.cmd_init(argparse.Namespace(defaults=True))
    assert rc == 0
    written = Path(novus_config.USER_CONFIG).read_text(encoding="utf-8")
    assert "[workflow]" not in written and "[executors]" not in written
    assert "[memory]" in written and "enabled = false" in written
    assert "[memory]" in written
    novus_config.load_state.cache_clear()


def test_reconfiguring_old_config_drops_retired_sections_and_asks_memory_default_off(monkeypatch, tmp_path):
    config, _ = _isolate(monkeypatch, tmp_path, OLD_CONFIG + '\n[pack]\nignore_extra = ["**/old/**"]\n')
    prompts = []

    def preguntar(text, default=""):
        prompts.append(text)
        low = text.lower()
        if "existe" in low or "already exists" in low:
            return "y" if "already" in low else "s"
        if "hooks" in low:
            return "n"
        return default

    data = novus_setup.assistant(preguntar=preguntar, secreto=lambda _t: "",
                                 salida=lambda *a: None, interactivo=True)
    raw = config.read_text(encoding="utf-8")
    loaded = novus_config._load_toml(str(config))
    assert "[workflow]" not in raw and "[executors]" not in raw
    assert "workflow" not in loaded and "executors" not in loaded
    assert "workflow" not in data and "executors" not in data
    assert loaded["llm"]["model"] == "opencode-go/hy4-flash"
    assert loaded["embeddings"]["model"] == "nomic-embed-text"
    assert loaded["pack"]["ignore_extra"] == ["**/old/**"]
    assert novus_config.memory_enabled() is False
    joined = " ".join(prompts).lower()
    for retired in ("workflow", "executor", "ejecutor", "sub-agent", "subagente",
                    "max_parallel", "evidence", "solo/multi"):
        assert retired not in joined, retired
    # The installer now asks about Engram explicitly; legacy workflow.memory does not opt in,
    # so the default answer keeps it disabled (already asserted above).
    assert any("Engram" in p for p in prompts)
    novus_config.load_state.cache_clear()
