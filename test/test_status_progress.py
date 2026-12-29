"""Regression tests for the CLI audit: preflight, structure-only, status and doctor."""
import argparse
import os
import shutil
import subprocess
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

import index_project as ip
import novus_cli


def _isolate(monkeypatch, tmp_path, *, lang="es"):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    user_dir = home / ".novus-rag"
    user_dir.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NOVUS_HOME", str(user_dir))
    for key in list(os.environ):
        if key.startswith(("OPENCODE_API_KEY", "NOVUS_EMBED_", "NOVUS_LLM_",
                           "NOVUS_ACCOUNT", "NOVUS_OPENROUTER", "OPENROUTER_")):
            monkeypatch.delenv(key, raising=False)
    for key in ("NOVUS_STRUCTURE_ONLY", "GRAPHIFY_NO_SEMANTIC", "NOVUS_DEMO",
                "NOVUS_REINDEX_MANAGED"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", lang)
    monkeypatch.setattr(novus_cli.cfg, "USER_DIR", str(user_dir))
    monkeypatch.setattr(novus_cli.cfg, "USER_CONFIG", str(user_dir / "config.toml"))
    monkeypatch.setattr(novus_cli.cfg, "secrets", dict)
    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: lang)
    novus_cli.cfg.load_state.cache_clear()
    return home


def _local_embeddings():
    return SimpleNamespace(provider="nomic-local", base_url="http://localhost:11434/v1",
                           model="nomic-embed-text", dim=768, api_key="ollama")


def _missing_embeddings():
    return SimpleNamespace(provider="openrouter", base_url="https://openrouter.ai/api/v1",
                           model="text-embedding-3-small", dim=1536, api_key=None)


def _sync_args(**overrides):
    values = dict(proyecto="proj", force=False, wait=False, no_hints=True,
                  structure_only=False, verbose=False)
    values.update(overrides)
    return SimpleNamespace(**values)


def _stub_sync_runtime(monkeypatch, *, branch=True):
    monkeypatch.setattr(novus_cli, "_never_indexed", lambda *_: False)
    import novus_banner
    import novus_hooks

    monkeypatch.setattr(novus_banner, "display", lambda *a, **k: None)
    monkeypatch.setattr(novus_hooks, "global_instalado", lambda: False)
    if branch:
        monkeypatch.setattr(novus_cli, "_require_branch", lambda: "main")
    monkeypatch.setattr(novus_cli, "cmd_clean", lambda *a, **k: 0)
    monkeypatch.setattr(novus_cli, "cmd_graph_build", lambda *a, **k: 0)


# 1. sync/update preflight: stop before indexing and name what is missing.
def test_preflight_names_missing_llm_embeddings_or_both(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    import novus_embeddings

    monkeypatch.setattr(novus_embeddings, "resolve", lambda provider=None: _missing_embeddings())
    both = novus_cli._proveedores_listos()
    assert "❌ Faltan el LLM y los embeddings" in both
    assert "novus-rag init" in both

    monkeypatch.setattr(novus_embeddings, "resolve", lambda provider=None: _local_embeddings())
    only_llm = novus_cli._proveedores_listos()
    assert "❌ Falta el LLM" in only_llm
    assert "embeddings" not in only_llm
    assert "novus-rag init" in only_llm

    monkeypatch.setenv("NOVUS_LLM_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setattr(novus_embeddings, "resolve", lambda provider=None: _missing_embeddings())
    only_emb = novus_cli._proveedores_listos()
    assert "❌ Faltan los embeddings" in only_emb
    assert "LLM" not in only_emb
    assert "novus-rag init" in only_emb


def test_sync_and_update_stop_at_preflight_exit_one_without_indexing(
        monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    import novus_embeddings

    monkeypatch.setattr(novus_embeddings, "resolve", lambda provider=None: _missing_embeddings())
    _stub_sync_runtime(monkeypatch)
    monkeypatch.setattr(novus_cli, "_refresh_graph", lambda *a, **k: 0)
    for name in ("_indexer", "cmd_clean", "cmd_graph_build", "_refresh_graph"):
        monkeypatch.setattr(novus_cli, name, lambda *a, _n=name, **k: (
            (_ for _ in ()).throw(AssertionError(f"{_n} must not run before preflight"))))

    rc = novus_cli.cmd_sync(_sync_args())
    out = capsys.readouterr().out
    assert rc == 1
    assert out.count("Faltan el LLM y los embeddings") == 1
    assert "novus-rag init" in out

    monkeypatch.setenv("NOVUS_LLM_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("NOVUS_REINDEX_MANAGED", "1")
    rc = novus_cli.cmd_update(SimpleNamespace())
    out = capsys.readouterr().out
    assert rc == 1
    assert out.count("Faltan los embeddings") == 1
    assert "novus-rag init" in out


def test_git_branch_error_comes_first_and_alone(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    _stub_sync_runtime(monkeypatch, branch=False)
    monkeypatch.setattr(novus_cli, "_current_branch", lambda: None)
    monkeypatch.setattr(novus_cli, "_proveedores_listos",
                        lambda: (_ for _ in ()).throw(AssertionError("providers must not be checked")))

    with pytest.raises(SystemExit) as exc:
        novus_cli.cmd_sync(_sync_args())
    out = capsys.readouterr().out
    assert exc.value.code == 1
    assert "No se pudo detectar la rama" in out
    assert "LLM" not in out and "embeddings" not in out

    monkeypatch.setenv("NOVUS_REINDEX_MANAGED", "1")
    with pytest.raises(SystemExit) as exc:
        novus_cli.cmd_update(SimpleNamespace())
    out = capsys.readouterr().out
    assert exc.value.code == 1
    assert "No se pudo detectar la rama" in out
    assert "LLM" not in out and "embeddings" not in out


# 2. --structure-only on sync/update: one notice, env flag, no provider gate or calls.
def test_structure_only_sync_and_update_skip_gate_and_mark_children(
        monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    import llm
    import novus_embeddings

    _stub_sync_runtime(monkeypatch)
    monkeypatch.setattr(novus_cli, "_proveedores_listos",
                        lambda: (_ for _ in ()).throw(AssertionError("preflight must be skipped")))
    monkeypatch.setattr(novus_embeddings, "resolve",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("embeddings consulted")))
    monkeypatch.setattr(llm, "preflight",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("LLM consulted")))
    monkeypatch.setenv("OPENCODE_API_KEY", "fake-key-present")
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "nomic-local")
    monkeypatch.setenv("GRAPHIFY_NO_SEMANTIC", "0")
    seen = []

    def graph():
        seen.append(("graph", os.environ.get("NOVUS_STRUCTURE_ONLY"),
                     os.environ.get("GRAPHIFY_NO_SEMANTIC")))
        return 0

    def indexer(*args):
        seen.append(("indexer", args, os.environ.get("NOVUS_STRUCTURE_ONLY"),
                     os.environ.get("GRAPHIFY_NO_SEMANTIC")))
        return 0

    monkeypatch.setattr(novus_cli, "cmd_graph_build", graph)
    monkeypatch.setattr(novus_cli, "_refresh_graph", lambda *a, **k: 0)
    monkeypatch.setattr(novus_cli, "_indexer", indexer)

    rc = novus_cli.cmd_sync(_sync_args(structure_only=True))
    out = capsys.readouterr().out
    assert rc == 0
    assert out.count("Solo estructura: se omiten los resúmenes y la búsqueda semántica.") == 1
    assert seen[0] == ("graph", "1", "1")
    assert seen[1][0] == "indexer" and seen[1][2:] == ("1", "1")
    assert os.environ.get("NOVUS_STRUCTURE_ONLY") is None
    assert os.environ.get("GRAPHIFY_NO_SEMANTIC") == "0"

    seen.clear()
    monkeypatch.setenv("NOVUS_REINDEX_MANAGED", "1")
    rc = novus_cli.cmd_update(SimpleNamespace(structure_only=True))
    out = capsys.readouterr().out
    assert rc == 0
    assert out.count("Solo estructura: se omiten los resúmenes y la búsqueda semántica.") == 1
    assert seen and seen[0][0] == "indexer" and seen[0][2:] == ("1", "1")
    assert os.environ.get("NOVUS_STRUCTURE_ONLY") is None
    assert os.environ.get("GRAPHIFY_NO_SEMANTIC") == "0"


# 3. demo works without providers through the explicit structure-only path.
def test_demo_without_providers_uses_structure_only_sync(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr(novus_cli.subprocess, "call",
                        lambda cmd, **kwargs: calls.append((list(cmd), kwargs)) or 0)

    rc = novus_cli.cmd_demo(argparse.Namespace(dir=str(tmp_path / "demo")))

    assert rc == 0
    syncs = [(cmd, kwargs) for cmd, kwargs in calls if "sync" in cmd]
    assert len(syncs) == 2
    for cmd, kwargs in syncs:
        assert "--structure-only" in cmd
        assert "--wait" in cmd
        assert kwargs["env"]["NOVUS_STRUCTURE_ONLY"] == "1"


# 4. ask on a structure-only index: clear message, never a traceback or LLM call.
def test_ask_on_structure_only_index_is_clear_and_never_calls_llm(
        monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    ip.write_index_state(
        "proj", "main", phase="done", reset_pillars=True,
        pillars={
            "structural": {"status": "done", "done": 2, "total": 2},
            "summaries": {"status": "skipped", "reason": "structure_only"},
            "semantic": {"status": "skipped", "reason": "structure_only",
                         "done": 0, "total": 2, "pct": 0},
            "graph": {"status": "skipped", "reason": "structure_only"},
            "conventions": {"status": "skipped", "reason": "structure_only"},
        })
    import llm
    monkeypatch.setattr(llm, "preflight",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("LLM must not run")))

    rc = novus_cli.cmd_ask(SimpleNamespace(task="¿qué hace?", projects="proj"))
    captured = capsys.readouterr()
    assert rc == 1
    assert "construyó sin resúmenes ni búsqueda semántica" in captured.err
    assert "novus-rag init" in captured.err and "novus-rag sync" in captured.err
    assert "Traceback" not in captured.err and "Traceback" not in captured.out
    assert captured.out == ""


# 5. status: progress first, other projects, real ETA, no mixed labels or false degraded.
def _write_state(project, branch, state):
    ip.write_index_state(
        project, branch, phase=state["phase"], reset_pillars=True,
        pillars=state["pillars"], pid=state.get("pid"),
        phase_started_at=state.get("phase_started_at"))


def _status_repo(monkeypatch, tmp_path, *, lang="es"):
    home = _isolate(monkeypatch, tmp_path, lang=lang)
    repo = tmp_path / "mi-proyecto"
    repo.mkdir()
    (repo / ".git").mkdir()
    monkeypatch.chdir(repo)
    monkeypatch.setenv("NOVUS_NO_BANNER", "1")
    monkeypatch.setattr(novus_cli, "_require_branch", lambda: "main")
    monkeypatch.setattr(novus_cli, "_live_coverage", lambda *a, **k: None)
    return home, repo


def test_status_progress_first_lines_for_running_finished_and_other_projects(
        monkeypatch, tmp_path, capsys):
    _status_repo(monkeypatch, tmp_path)
    started = (datetime.now(UTC) - timedelta(seconds=320)).isoformat()
    _write_state("mi-proyecto", "main", {
        "phase": "llm-continuation",
        "pid": os.getpid(),
        "phase_started_at": started,
        "pillars": {
            "structural": {"status": "done", "done": 10, "total": 10},
            "summaries": {"status": "partial", "done": 64, "total": 100},
            "semantic": {"status": "done", "done": 10, "total": 10, "pct": 100},
            "graph": {"status": "pending"},
            "conventions": {"status": "pending"},
        },
    })
    _write_state("otro", "dev", {
        "phase": "done",
        "pillars": {
            "structural": {"status": "done", "done": 10, "total": 10},
            "summaries": {"status": "done", "done": 100, "total": 100},
            "semantic": {"status": "done", "done": 10, "total": 10, "pct": 100},
            "graph": {"status": "done"}, "conventions": {"status": "done"},
        },
    })

    rc = novus_cli.cmd_status(SimpleNamespace(proyecto=None, all=True))
    out = capsys.readouterr().out
    assert rc == 0
    lines = out.splitlines()
    assert lines[0].startswith("📊 mi-proyecto · main — indexado al 83 % · faltan ~3 min")
    assert lines[1].startswith("   [████████░░] 83 %")
    assert "   📊 otro · dev — indexado al 100 %" in out
    assert out.index("📊 mi-proyecto") < out.index("📊 otro")
    assert "[Nivel de índice]" in out
    assert "query_timeout sin límite" in out
    assert "[Index level]" not in out
    assert "query_timeout no deadline" not in out
    assert "Milestone: degradado" not in out and "Milestone: degraded" not in out
    # No configured LLM: no llm chain line.
    assert "\n  llm " not in out and "\n  llm url" not in out

    _write_state("mi-proyecto", "main", {
        "phase": "done",
        "pillars": {
            "structural": {"status": "done", "done": 10, "total": 10},
            "summaries": {"status": "done", "done": 100, "total": 100},
            "semantic": {"status": "done", "done": 10, "total": 10, "pct": 100},
            "graph": {"status": "done"}, "conventions": {"status": "done"},
        },
    })
    rc = novus_cli.cmd_status(SimpleNamespace(proyecto=None, all=True))
    out = capsys.readouterr().out
    assert rc == 0
    assert out.splitlines()[0] == "📊 mi-proyecto · main — indexado al 100 %"


def test_status_structure_only_not_indexed_and_stopped_messages(
        monkeypatch, tmp_path, capsys):
    _status_repo(monkeypatch, tmp_path)
    ip.index_state_path("mi-proyecto", "main")
    Path(ip.index_state_path("mi-proyecto", "main")).unlink(missing_ok=True)
    rc = novus_cli.cmd_status(SimpleNamespace(proyecto=None))
    out = capsys.readouterr().out
    assert rc == 0
    assert out.splitlines()[0] == "📊 mi-proyecto · main — sin indexar. Ejecuta: novus-rag sync"

    _write_state("mi-proyecto", "main", {
        "phase": "done",
        "pillars": {
            "structural": {"status": "done", "done": 10, "total": 10},
            "summaries": {"status": "skipped", "reason": "structure_only"},
            "semantic": {"status": "skipped", "reason": "structure_only",
                         "done": 0, "total": 10, "pct": 0},
            "graph": {"status": "skipped", "reason": "structure_only"},
            "conventions": {"status": "skipped", "reason": "structure_only"},
        },
    })
    rc = novus_cli.cmd_status(SimpleNamespace(proyecto=None))
    out = capsys.readouterr().out
    assert rc == 0
    assert out.splitlines()[0] == "📊 mi-proyecto · main — indexado al 100 % (solo estructura)"
    assert "Sin resúmenes ni búsqueda semántica" in out
    assert "`novus-rag init`" in out and "`novus-rag sync`" in out
    assert "Milestone: degradado" not in out and "Milestone: degraded" not in out

    # Even a degraded state intentionally created by structure-only is not a degraded milestone.
    degraded = {
        "project": "mi-proyecto", "branch": "main", "phase": "degraded",
        "pillars": {
            "structural": {"status": "done", "done": 10, "total": 10},
            "summaries": {"status": "skipped", "reason": "structure_only"},
            "semantic": {"status": "skipped", "reason": "structure_only",
                         "done": 0, "total": 10, "pct": 0},
            "graph": {"status": "skipped", "reason": "structure_only"},
            "conventions": {"status": "skipped", "reason": "structure_only"},
        },
    }
    novus_cli._print_index_state(degraded, alive=False)
    detail = capsys.readouterr().out
    assert "Estructura lista para usar." in detail
    assert "Resúmenes: no incluido" in detail
    assert "Fragmentos con búsqueda semántica: no incluido" in detail
    assert "Milestone" not in detail and "queryable" not in detail

    _write_state("mi-proyecto", "main", {
        "phase": "background",
        "pid": 99999999,
        "pillars": {
            "structural": {"status": "done", "done": 10, "total": 10},
            "summaries": {"status": "partial", "done": 40, "total": 100},
            "semantic": {"status": "running", "done": 3, "total": 10, "pct": 30},
            "graph": {"status": "pending"}, "conventions": {"status": "pending"},
        },
    })
    rc = novus_cli.cmd_status(SimpleNamespace(proyecto=None))
    out = capsys.readouterr().out
    assert rc == 0
    assert out.splitlines()[0].startswith(
        "📊 mi-proyecto · main — indexación detenida al 64 %. Ejecuta `novus-rag sync` para reanudar.")
    assert out.splitlines()[1].startswith("   [██████░░░░] 64 %")


def test_status_english_has_no_spanish_mixed_labels(monkeypatch, tmp_path, capsys):
    _status_repo(monkeypatch, tmp_path, lang="en")
    _write_state("mi-proyecto", "main", {
        "phase": "done",
        "pillars": {
            "structural": {"status": "done", "done": 10, "total": 10},
            "summaries": {"status": "done", "done": 100, "total": 100},
            "semantic": {"status": "done", "done": 10, "total": 10, "pct": 100},
            "graph": {"status": "done"}, "conventions": {"status": "done"},
        },
    })
    rc = novus_cli.cmd_status(SimpleNamespace(proyecto=None, all=True))
    out = capsys.readouterr().out
    assert rc == 0
    assert out.splitlines()[0] == "📊 mi-proyecto · main — indexed 100%"
    assert "[Index level]" in out and "[Nivel de índice]" not in out
    assert "query_timeout no deadline" in out and "sin límite" not in out
    assert "Sin resúmenes" not in out and "Milestone: degradado" not in out


# 6. doctor: missing config points to init; Ollama only checked when explicitly used;
#    optional pylance is not reported as an irrelevant missing dependency.
def _doctor_env(monkeypatch, tmp_path, *, emb_provider="nomic-local", explicit=False,
                opencode_key=False):
    home = _isolate(monkeypatch, tmp_path, lang="en")
    repo = tmp_path / "pkg"
    repo.mkdir(exist_ok=True)
    monkeypatch.setattr(novus_cli, "REPO", str(repo))
    fake_py = tmp_path / "python"
    fake_py.write_text("")
    monkeypatch.setattr(novus_cli.cfg, "python_exe", lambda: str(fake_py))
    monkeypatch.setattr(novus_cli, "_graphify", lambda: "/usr/bin/graphify")
    monkeypatch.setattr(shutil, "which", lambda name: None)

    def run_fake(cmd, *args, **kwargs):
        cmd = list(cmd)
        if "--version" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="Python 3.13.0", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(novus_cli.subprocess, "run", run_fake)
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("no network")))
    import novus_embeddings
    if emb_provider == "opencode":
        resolved = SimpleNamespace(provider="opencode", base_url="https://opencode.ai/zen/v1",
                                   model="embed", dim=3072, api_key="fake-key")
        monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "opencode")
        monkeypatch.setenv("OPENCODE_API_KEY_3", "fake-key")
    else:
        resolved = _local_embeddings()
        if explicit:
            monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "nomic-local")
    monkeypatch.setattr(novus_embeddings, "resolve", lambda provider=None: resolved)
    if opencode_key:
        monkeypatch.setenv("NOVUS_LLM_BASE_URL", "http://127.0.0.1:1")
    novus_cli.cfg.load_state.cache_clear()
    return home


def test_doctor_missing_config_points_to_init_without_ollama_or_pylance_failure(
        monkeypatch, tmp_path, capsys):
    _doctor_env(monkeypatch, tmp_path)

    rc = novus_cli.cmd_doctor()
    out = capsys.readouterr().out
    assert rc == 1
    assert "❌ LLM is not configured" in out
    assert "run `novus-rag init`" in out
    assert "❌ Embeddings are not configured" in out
    assert "Ollama not checked" in out
    assert "Ollama does not respond" not in out
    assert "pylance" not in out.lower()


def test_doctor_ollama_failure_only_when_config_explicitly_uses_it(
        monkeypatch, tmp_path, capsys):
    _doctor_env(monkeypatch, tmp_path, explicit=True, opencode_key=True)
    rc = novus_cli.cmd_doctor()
    out = capsys.readouterr().out
    assert rc == 1
    assert "❌ Ollama does not respond" in out
    assert "Embeddings are not configured" not in out
    assert "pylance" not in out.lower()

    _doctor_env(monkeypatch, tmp_path, emb_provider="opencode", opencode_key=True)
    rc = novus_cli.cmd_doctor()
    out = capsys.readouterr().out
    assert rc == 0
    assert "Ollama" not in out
    assert "pylance" not in out.lower()


# 7. config set accepts the MCP server tuning keys.
def test_config_set_accepts_server_concurrency_keys(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    import novus_setup

    for key, value in (("server.max_concurrent", "4"),
                       ("server.cache_hit_pause_ms", "25")):
        rc = novus_cli.cmd_config(argparse.Namespace(
            accion="set", clave=key, valor=value, exclude=None, remove=None))
        out = capsys.readouterr().out
        assert rc == 0
        assert f"✅ {key} = {value}" in out
        assert str(novus_setup.config_get(key)) == value
    text = Path(novus_cli.cfg.USER_CONFIG).read_text(encoding="utf-8")
    assert "max_concurrent = 4" in text
    assert "cache_hit_pause_ms = 25" in text
