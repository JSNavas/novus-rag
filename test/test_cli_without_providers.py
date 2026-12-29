"""CLI behavior without configured providers, without an index and in demo mode."""
import argparse
import os
import subprocess
from types import SimpleNamespace

import pytest

import i18n
import novus_cli
import qa_review


def _local_embeddings():
    return SimpleNamespace(provider="nomic-local", base_url="http://localhost:11434/v1",
                           model="nomic-embed-text", dim=768, api_key="ollama")


def _no_providers(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home" / ".novus-rag"))
    for key in list(os.environ):
        if key.startswith("OPENCODE_API_KEY"):
            monkeypatch.delenv(key, raising=False)
    for key in ("NOVUS_LLM_BASE_URL", "NOVUS_LLM_PROVIDER", "NOVUS_EMBED_PROVIDER",
                "NOVUS_EMBED_BASE_URL", "NOVUS_EMBED_MODEL", "NOVUS_EMBED_DIM",
                "NOVUS_EMBED_API_KEY", "NOVUS_OPENROUTER_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(novus_cli.cfg, "secrets", dict)
    monkeypatch.setattr(novus_cli.cfg, "layers", lambda *a, **k: [])
    import novus_embeddings
    monkeypatch.setattr(novus_embeddings, "resolve", lambda provider=None: _local_embeddings())


def _run_sync(monkeypatch, tmp_path, lang="es"):
    import novus_banner
    import novus_hooks
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    monkeypatch.chdir(project)
    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: lang)
    monkeypatch.setattr(novus_banner, "display", lambda *a, **k: None)
    monkeypatch.setattr(novus_cli, "_require_branch", lambda: "main")
    monkeypatch.setattr(novus_cli, "cmd_clean", lambda *a, **k: 0)
    monkeypatch.setattr(novus_cli, "cmd_graph_build", lambda *a, **k: 0)
    monkeypatch.setattr(novus_hooks, "global_instalado", lambda: False)
    calls = []

    def fake_indexer(*args):
        calls.append(args)
        return 0

    monkeypatch.setattr(novus_cli, "_indexer", fake_indexer)
    rc = novus_cli.cmd_sync(SimpleNamespace(proyecto=None, force=False, wait=True, no_hints=True))
    return rc, calls


def _run_update(monkeypatch, tmp_path, lang="es"):
    import novus_banner
    import novus_hooks
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    monkeypatch.chdir(project)
    monkeypatch.setenv("NOVUS_REINDEX_MANAGED", "1")
    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: lang)
    monkeypatch.setattr(novus_banner, "display", lambda *a, **k: None)
    monkeypatch.setattr(novus_cli, "_require_branch", lambda: "main")
    monkeypatch.setattr(novus_cli, "_refresh_graph", lambda *a, **k: 0)
    monkeypatch.setattr(novus_cli, "_never_indexed", lambda *a, **k: False)
    monkeypatch.setattr(novus_hooks, "global_instalado", lambda: False)
    calls = []

    def fake_indexer(*args):
        calls.append(args)
        return 0

    monkeypatch.setattr(novus_cli, "_indexer", fake_indexer)
    rc = novus_cli.cmd_update(SimpleNamespace())
    return rc, calls


def test_sync_without_llm_stops_with_clear_preflight_message(monkeypatch, tmp_path, capsys):
    _no_providers(monkeypatch, tmp_path)
    notice = novus_cli._proveedores_listos()
    assert "❌ Falta el LLM" in notice
    assert "novus-rag init" in notice
    capsys.readouterr()
    rc, calls = _run_sync(monkeypatch, tmp_path)
    out = capsys.readouterr().out
    assert rc == 1
    assert not calls, "sync must stop before indexing without an LLM"
    assert out.count("Falta el LLM") == 1
    assert "novus-rag init" in out


def test_update_without_llm_stops_with_clear_preflight_message(monkeypatch, tmp_path, capsys):
    _no_providers(monkeypatch, tmp_path)
    rc, calls = _run_update(monkeypatch, tmp_path)
    out = capsys.readouterr().out
    assert rc == 1
    assert not calls, "update must stop before indexing without an LLM"
    assert out.count("Falta el LLM") == 1
    assert "novus-rag init" in out


def test_preflight_names_missing_llm_embeddings_or_both(monkeypatch, tmp_path):
    _no_providers(monkeypatch, tmp_path)
    import novus_embeddings
    missing_emb = SimpleNamespace(provider="openrouter", base_url="https://openrouter.ai/api/v1",
                                  model="text-embedding-3-small", dim=1536, api_key=None)
    monkeypatch.setattr(novus_embeddings, "resolve", lambda provider=None: missing_emb)
    notice = novus_cli._proveedores_listos()
    assert "Faltan el LLM y los embeddings" in notice
    assert "novus-rag init" in notice

    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "openrouter")
    monkeypatch.setattr(novus_embeddings, "resolve", lambda provider=None: _local_embeddings())
    notice = novus_cli._proveedores_listos()
    assert "Falta el LLM" in notice
    assert "embeddings" not in notice
    assert "novus-rag init" in notice

    monkeypatch.setenv("NOVUS_OPENROUTER_KEY", "test-key")
    monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "opencode")
    missing_opencode = SimpleNamespace(provider="opencode", base_url="https://opencode.ai/zen/v1",
                                       model="opencode-go/gemini-embedding-2", dim=3072, api_key=None)
    monkeypatch.setattr(novus_embeddings, "resolve", lambda provider=None: missing_opencode)
    notice = novus_cli._proveedores_listos()
    assert "Faltan los embeddings" in notice
    assert "LLM" not in notice
    assert "novus-rag init" in notice


def test_sync_preflight_message_is_english_when_language_is_en(monkeypatch, tmp_path, capsys):
    _no_providers(monkeypatch, tmp_path)
    rc, _calls = _run_sync(monkeypatch, tmp_path, lang="en")
    out = capsys.readouterr().out
    assert rc == 1
    assert "Missing the LLM" in out
    assert "Falta el LLM" not in out
    assert "Missing embeddings" not in out


def _setup_review_workspace(monkeypatch, tmp_path, *, staged=False, lang="es"):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home" / ".novus-rag"))
    monkeypatch.chdir(workspace)
    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: lang)
    monkeypatch.setattr(novus_cli, "_repo", lambda: (str(workspace), "proj", "main"))
    import novus_mcp
    monkeypatch.setattr(novus_mcp, "route_consumer_findings", lambda *a: [])
    return workspace


def test_review_without_index_runs_index_free_checks_and_warns(monkeypatch, tmp_path, capsys):
    workspace = _setup_review_workspace(monkeypatch, tmp_path)
    (workspace / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(novus_cli, "_added_lines", lambda raiz, staged: {"a.py": {1}})

    def no_table():
        raise ValueError("Table 'code_index' was not found")

    monkeypatch.setattr(novus_cli, "_table", no_table)
    import task_resolver as tr
    monkeypatch.setattr(tr, "revisar", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("tr.revisar must not run without an index")))
    seen = {"qa": 0, "verify": []}

    def qa_revisar(root, archivos, rama=False):
        seen["qa"] += 1
        assert "a.py" in archivos
        return ["- ⚠️ aviso de qa"]

    monkeypatch.setattr(qa_review, "revisar", qa_revisar)
    import novus_mcp

    async def verify(path):
        seen["verify"].append(path)
        return "[VERIFY_OK]"

    monkeypatch.setattr(novus_mcp, "verify_file", verify)
    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=["a.py"], base=None))
    out = capsys.readouterr().out
    assert rc == 0
    assert seen["qa"] == 1 and seen["verify"]
    assert "no está indexado" in out
    assert "novus-rag sync" in out
    assert "aviso de qa" in out
    assert "Traceback" not in out


def test_review_without_index_warning_is_english(monkeypatch, tmp_path, capsys):
    workspace = _setup_review_workspace(monkeypatch, tmp_path, lang="en")
    (workspace / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(novus_cli, "_added_lines", lambda raiz, staged: {"a.py": {1}})
    monkeypatch.setattr(novus_cli, "_table", lambda: (_ for _ in ()).throw(
        ValueError("Table 'code_index' was not found")))
    import task_resolver as tr
    monkeypatch.setattr(tr, "revisar", lambda *a, **k: [])
    monkeypatch.setattr(qa_review, "revisar", lambda *a, **k: [])
    import novus_mcp

    async def verify(path):
        return "[VERIFY_OK]"

    monkeypatch.setattr(novus_mcp, "verify_file", verify)
    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=["a.py"], base=None))
    out = capsys.readouterr().out
    assert rc == 0
    assert "is not indexed" in out
    assert "Run `novus-rag sync`" in out
    assert "no está indexado" not in out


def test_review_closing_lines_and_staged_wording(monkeypatch, tmp_path, capsys):
    workspace = _setup_review_workspace(monkeypatch, tmp_path, lang="es")
    (workspace / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(novus_cli, "_added_lines", lambda raiz, staged: {"a.py": {1}})
    monkeypatch.setattr(novus_cli, "_table", lambda: None)
    import task_resolver as tr
    monkeypatch.setattr(tr, "revisar", lambda *a, **k: [
        "- ❌ `a.py:1` usa `console.*`; el proyecto usa su logger. → `console.log(x)`"])
    monkeypatch.setattr(qa_review, "revisar", lambda *a, **k: [])
    import novus_mcp

    async def verify(path):
        return "[VERIFY_OK]"

    monkeypatch.setattr(novus_mcp, "verify_file", verify)
    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=["a.py"], base=None))
    out = capsys.readouterr().out
    assert rc == 1
    assert "❌ La revisión encontró fallos que corregir (los marcados con ❌)." in out
    assert "Commit bloqueado" not in out

    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "en")
    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=["a.py"], base=None))
    out = capsys.readouterr().out
    assert rc == 1
    assert "❌ The review found problems to fix (the ones marked ❌)." in out
    assert "Commit blocked" not in out

    # Staged review keeps the commit wording, with the updated parenthetical.
    repo = tmp_path / "staged-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.py"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=a@b.c", "-c", "user.name=t", "commit", "-qm", "base"],
                   cwd=repo, check=True)
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.py"], cwd=repo, check=True)
    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "es")
    monkeypatch.setattr(novus_cli, "_repo", lambda: (str(repo), "proj", "main"))
    monkeypatch.setattr(novus_cli, "_table", lambda: None)
    monkeypatch.chdir(repo)
    rc = novus_cli.cmd_review(SimpleNamespace(staged=True, paths=[], base=None))
    out = capsys.readouterr().out
    assert rc == 1
    assert ("⛔ Commit bloqueado por NOVUS RAG. Corrige lo de arriba (los marcados con ❌). "
            "Emergencia: git commit --no-verify") in out
    assert "cada ❌ trae" not in out


def test_ask_without_index_returns_clear_message_not_traceback(monkeypatch, tmp_path, capsys):
    _no_providers(monkeypatch, tmp_path)
    import llm

    async def fake_preflight():
        return None

    async def no_index(*a, **k):
        raise RuntimeError("no project indexed yet in /tmp/db. Run `novus-rag sync` inside a project first.")

    monkeypatch.setattr(llm, "preflight", fake_preflight)
    monkeypatch.setattr(novus_cli, "_answer_question", no_index)
    rc = novus_cli.cmd_ask(SimpleNamespace(task="what is this", projects="proj"))
    err = capsys.readouterr().err
    assert rc == 1
    assert "no project indexed yet" in err
    assert "novus-rag sync" in err
    assert "Traceback" not in err


def test_demo_task_but_no_providers_keeps_demo_running_without_traceback(monkeypatch, tmp_path, capsys):
    _no_providers(monkeypatch, tmp_path)
    monkeypatch.setenv("NOVUS_DEMO", "1")
    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "en")
    import novus_mcp

    async def boom(*a, **k):
        raise RuntimeError("LLMUnavailableError: no model configured")

    monkeypatch.setattr(novus_mcp, "_read_guide_cache", lambda key: None)
    monkeypatch.setattr(novus_mcp, "analyze_implementation_task", boom)
    rc = novus_cli.cmd_task(SimpleNamespace(task="a demo task", projects="proj"))
    out = capsys.readouterr().out
    assert rc == 0
    assert "Traceback" not in out
    assert "continued without model/embeddings" in out
    assert "LLMUnavailableError" not in out


def test_qa_review_idor_only_reports_id_like_parameters():
    status_handler = (
        "class OrdersController {\n"
        "  @Get('status/:status')\n"
        "  byStatus(@Param('status') status: string) {\n"
        "    return this.repo.find({ status });\n"
        "  }\n"
        "}\n"
    )
    assert not any("id de la URL" in h for h in qa_review.review_routes(
        {"src/orders.controller.ts": status_handler}))

    for snippet, route in [
        ("  @Get(':id')\n  one() {\n    const @Param() id: string;\n    return this.repo.find(id);\n  }\n", ":id"),
        ("  @Get('by-id')\n  one(@Param('id') id: string) {\n    return this.repo.findById(id);\n  }\n", "by-id"),
        ("  @Get('order')\n  one(@Param('orderId') orderId: string) {\n    return this.repo.findById(orderId);\n  }\n", "order"),
        ("  @Get('item')\n  one(req: any) {\n    return this.repo.findById(req.params.id);\n  }\n", "item"),
    ]:
        code = "class C {\n" + snippet + "}\n"
        findings = qa_review.review_routes({"src/c.controller.ts": code})
        assert any("id de la URL" in h for h in findings), (route, snippet, findings)


def test_empty_provider_with_an_openrouter_key_still_counts_as_configured(monkeypatch):
    """`provider = ""` means OpenRouter in llm.py: an upgrade must not ask to configure it again."""
    for name in list(os.environ):
        if name.startswith(("OPENCODE_API_KEY", "NOVUS_LLM_BASE_URL")):
            monkeypatch.delenv(name)
    monkeypatch.delenv("NOVUS_OPENROUTER_KEY", raising=False)
    monkeypatch.setattr(novus_cli.cfg, "secrets", lambda: {})
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "")
    assert novus_cli._llm_disponible()
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    assert not novus_cli._llm_disponible()
