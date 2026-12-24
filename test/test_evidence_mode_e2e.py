"""Evidence-only mode end to end: real config file, public tools, no mocks of load_state."""
import asyncio

import novus_config as cfg
import novus_mcp as M
import novus_setup

ROWS = [{"path": "src/a.ts", "text": "export function alpha() { return 1; }",
         "type": "code"}]


class _Query:
    def where(self, *_a):
        return self

    def select(self, *_a):
        return self

    def limit(self, *_a):
        return self

    def list_to(self):
        return ROWS

    to_list = list_to


class _Table:
    def search(self):
        return _Query()


def _isolated_config(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (home / "workspaces").mkdir(exist_ok=True)
    monkeypatch.setattr(cfg, "USER_DIR", str(home))
    monkeypatch.setattr(cfg, "USER_CONFIG", str(home / "config.toml"))
    monkeypatch.setattr(cfg, "WORKSPACES_DIR", str(home / "workspaces"))
    monkeypatch.setattr(cfg, "ENV_FILE", str(home / ".env"))
    # Pin English so the literal assertions below do not depend on the host
    # config or NOVUS_OUTPUT_LANGUAGE; monkeypatch restores it after each test.
    monkeypatch.setattr(cfg, "output_language", lambda: "en")
    (home / "config.toml").write_text(
        '[output]\nlanguage = "en"\n'
        '[workflow]\nmode = "evidence"\nplans = false\nreviews = false\n'
        'probes = false\nmemory = false\nhooks = false\n', encoding="utf-8")
    cfg.load_state.cache_clear()
    monkeypatch.setattr(M, "_get_table", lambda: _Table())

    async def _branch(_project):
        return "main"
    monkeypatch.setattr(M, "_latest_branch", _branch)
    return home


def test_evidence_tools_still_work(tmp_path, monkeypatch):
    _isolated_config(tmp_path, monkeypatch)
    out = asyncio.run(M.search_novus_knowledge("show src/a.ts", projects=["demo"]))
    assert "src/a.ts" in out and "alpha" in out
    assert "no summarizer" in out
    contract = asyncio.run(M.novus_rag_contract())
    assert "CONTRACT" in contract or "RAG" in contract


def test_retired_tools_absent_memory_disabled_review_and_verify_stay_available(
        tmp_path, monkeypatch):
    _isolated_config(tmp_path, monkeypatch)
    import novus_probes as P
    import qa_review
    import task_resolver

    project_root = tmp_path / "proj"
    project_root.mkdir()
    (project_root / "src").mkdir()
    (project_root / "src" / "a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    monkeypatch.chdir(project_root)
    monkeypatch.setattr(P, "PROBES_ROOT", str(tmp_path / "probes"))
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_probe_index_version", lambda *a, **k: "proj:main:x")
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_changed_lines", lambda *a, **k: {1})
    monkeypatch.setattr(task_resolver, "revisar", lambda *a, **k: [])
    monkeypatch.setattr(qa_review, "revisar", lambda *a, **k: [])

    async def _verify(_path):
        return "[VERIFY_OK]"

    monkeypatch.setattr(M, "verify_file", _verify)
    for retired in ("register_plan", "update_subtask", "plan_status"):
        assert not hasattr(M, retired)
    for coro in (M.remember("task", "x"), M.forget("task", "x"), M.project_memory("proj")):
        out = asyncio.run(coro)
        assert "disabled" in out.lower() or "desactiv" in out.lower(), out

    review = asyncio.run(M.review_change(["src/a.ts"], project="proj"))
    assert "[VERIFY_OK]" in review
    assert "disabled" not in review.lower() and "desactiv" not in review.lower()

    async def _branch(_project):
        return "main"

    async def _ui(_project, _branch):
        return "unknown"

    monkeypatch.setattr(M, "_latest_branch", _branch)
    monkeypatch.setattr(M, "_project_ui_kind", _ui)
    created = asyncio.run(M.verify_task(
        "vol", checks=[{"kind": "command", "run": "true", "expect": ""}],
        project="proj"))
    assert "sonda" in created.lower()
    assert "disabled" not in created and "desactiv" not in created
    out = asyncio.run(M.verify_task("vol", project="proj"))
    assert "PASS" in out
    assert "disabled" not in out and "desactiv" not in out


def test_init_extras_keep_hooks_and_only_offer_memory_on_optin(tmp_path, monkeypatch):
    _isolated_config(tmp_path, monkeypatch)
    monkeypatch.delenv("NOVUS_NO_EXTRAS", raising=False)
    calls, asked = [], []

    def answer(text, default=""):
        asked.append(text)
        return "s"

    novus_setup.extras(answer, lambda *_a: None, novus_setup.T["en"],
                       instalar_hooks=lambda: calls.append("hooks"),
                       instalar_engram=lambda: calls.append("engram"))
    assert calls == ["hooks"]
    assert not any("Engram" in q for q in asked)
    assert cfg.memory_enabled() is False
