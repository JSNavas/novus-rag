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


def test_workflow_tools_are_disabled_by_config(tmp_path, monkeypatch):
    _isolated_config(tmp_path, monkeypatch)
    calls = [
        M.remember("task", "x"),
        M.forget("task", "x"),
        M.register_plan("p", "t", []),
        M.update_subtask("ticket", status="done"),
        M.plan_status("p"),
        M.verify_task("ticket"),
        M.review_change(["src/a.ts"]),
    ]
    for coro in calls:
        out = asyncio.run(coro)
        assert "disabled" in out, out


def test_init_extras_do_not_install_hooks_or_memory(tmp_path, monkeypatch):
    _isolated_config(tmp_path, monkeypatch)
    monkeypatch.delenv("NOVUS_NO_EXTRAS", raising=False)
    calls = []

    def forbidden(*_a, **_k):
        raise AssertionError("evidence mode must not ask or install extras")

    novus_setup.extras(forbidden, lambda *_a: None, novus_setup.T["en"],
                       instalar_hooks=lambda: calls.append("hooks"),
                       instalar_engram=lambda: calls.append("engram"))
    assert calls == []
