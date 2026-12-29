"""P7 — indexing state per pillar and progressive sync.

Covers: the state file (~/.novus-rag/state/<project>-<branch>.json) that
`novus-rag status` reads, the per-pillar level it prints, and the progressive
`cmd_sync` contract (does not wipe hashes unless --force; launches the indexer
with --progressive; --wait blocks; the purge only when everything finished).
"""
import os

import pytest

import novus_cli
import novus_config as _cfg_mod
from index_project import index_state_path, read_index_state, write_index_state


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    """P7 — the state is written to a temporary USER_DIR, never the real one."""
    fake = str(tmp_path / ".novus-rag")
    monkeypatch.setattr(_cfg_mod, "USER_DIR", fake)
    return fake


# ── state helpers ────────────────────────────────────────────────────────────

def test_index_state_path_sanitize_branch():
    path = index_state_path("mi-proyecto", "feat/x-y")
    assert "feat__x-y" in os.path.basename(path)
    assert path.startswith(_cfg_mod.USER_DIR)


def test_read_state_for_a_missing_file_returns_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert read_index_state("no-existe", "main") == {}


def test_write_read_roundtrip_with_pillars(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    write_index_state("p", "main", phase="background",
                      pillars={"structural": {"status": "done"},
                               "summaries": {"done": 3, "total": 10,
                                             "status": "running"}},
                      pid=123, commit_sha="abc123")
    state = read_index_state("p", "main")
    assert state["project"] == "p"
    assert state["branch"] == "main"
    assert state["phase"] == "background"
    assert state["pid"] == 123
    assert state["commit_sha"] == "abc123"
    assert state["pillars"]["structural"]["status"] == "done"
    assert state["pillars"]["summaries"]["done"] == 3
    assert state["pillars"]["summaries"]["total"] == 10
    assert state["pillars"]["summaries"]["status"] == "running"
    assert state["pillars"]["structural"]["at"]  # per-pillar timestamp


def test_write_merges_pillars_without_losing_previous_ones(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    write_index_state("p", "main", phase="background",
                      pillars={"structural": {"status": "done"}})
    # Second write: only one pillar; the others must survive.
    write_index_state("p", "main", phase="llm-continuation",
                      pillars={"graph": {"status": "running"}})
    state = read_index_state("p", "main")
    assert state["pillars"]["structural"]["status"] == "done"
    assert state["pillars"]["graph"]["status"] == "running"


# ── cmd_status: indexing level ──────────────────────────────────────────────

def _base_state():
    return {"project": "p", "branch": "b", "phase": "background",
            "pid": 999999,  # a pid almost certainly not running
            "updated_at": "2026-12-01T01:00:00",
            "pillars": {"structural": {"status": "done"},
                        "summaries": {"done": 7, "total": 20,
                                      "status": "partial"},
                        "graph": {"status": "running"},
                        "conventions": {"status": "pending"}}}


def test_status_shows_level_per_pillar(capsys, monkeypatch):
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    monkeypatch.setattr(_cfg_mod, "output_language", lambda: "en")
    write_index_state("p", "b", phase="background",
                      pillars=_base_state()["pillars"], pid=999999)
    monkeypatch.setattr(novus_cli, "_require_branch", lambda: "b")
    monkeypatch.setattr(novus_cli, "_continuation_viva", lambda p, r: False)
    rc = novus_cli.cmd_status(type("A", (), {"proyecto": "p", "all": True}))
    output = capsys.readouterr().out
    assert rc == 0
    assert "[Index level] p | branch b" in output
    assert "Structural (AST, schema, business): complete" in output
    assert "Summaries: 7/20 — in progress" in output
    assert "Graph: in progress" in output
    assert "Conventions: pending" in output
    # pid 999999 is not alive and there is no real continuation: it must warn to resume.
    assert "indexing stopped at" in output
    assert "Run novus-rag sync to resume." in output


def test_status_without_state_does_not_blow_up(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    monkeypatch.setattr(_cfg_mod, "output_language", lambda: "en")
    monkeypatch.setenv("HOME", str(tmp_path))
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    monkeypatch.chdir(repo)
    monkeypatch.setattr(novus_cli, "_require_branch", lambda: "main")
    rc = novus_cli.cmd_status(type("A", (), {"proyecto": "sin-state"}))
    output = capsys.readouterr().out
    assert rc == 0
    assert "📊 sin-state — not indexed. Go to its folder and run: novus-rag sync" in output
    assert "No progressive sync state" not in output


# ── progressive cmd_sync: contract ───────────────────────────────────────────

@pytest.fixture
def isolated_sync(monkeypatch, tmp_path):
    """cmd_sync with no real effects: no real clean/graph/pack/indexer/hooks."""
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", "en")
    monkeypatch.setattr(_cfg_mod, "output_language", lambda: "en")
    import novus_pack
    calls = {"clean": 0, "indexer": [], "purges": 0}
    monkeypatch.setattr(novus_cli, "cmd_clean", lambda: None)
    monkeypatch.setattr(novus_cli, "cmd_graph_build", lambda: None)
    monkeypatch.setattr(novus_pack, "empaquetar",
                        lambda *_a, **_k: (_ for _ in ()).throw(
                            AssertionError("legacy repomix pack must not be called")))
    monkeypatch.setattr(novus_cli, "_require_branch", lambda: "main")
    monkeypatch.setattr(novus_cli, "_proveedores_listos", lambda: None)
    monkeypatch.setattr(novus_cli, "_clear_hashes",
                        lambda p, r: calls.__setitem__("clean", calls["clean"] + 1))
    monkeypatch.setattr(novus_cli, "_indexer",
                        lambda *args: calls["indexer"].append(list(args)) or 0)
    monkeypatch.setattr(novus_cli, "_continuation_viva", lambda p, r: False)
    return calls


def test_sync_keeps_hashes_without_force(isolated_sync, capsys, monkeypatch):
    monkeypatch.setenv("HOME", "/tmp")
    args = type("A", (), {"proyecto": "p", "force": False, "wait": False})
    rc = novus_cli.cmd_sync(args)
    assert rc == 0
    assert isolated_sync["clean"] == 0           # does not wipe hashes: resumable
    assert isolated_sync["indexer"] == [["p", "--progressive"]]
    assert "you can start working now" in capsys.readouterr().out


def test_sync_force_wipes_hashes(isolated_sync, capsys, monkeypatch):
    monkeypatch.setenv("HOME", "/tmp")
    args = type("A", (), {"proyecto": "p", "force": True, "wait": False})
    rc = novus_cli.cmd_sync(args)
    assert rc == 0
    assert isolated_sync["clean"] == 1


def test_sync_wait_blocks_and_purges(isolated_sync, capsys, monkeypatch):
    monkeypatch.setenv("HOME", "/tmp")
    args = type("A", (), {"proyecto": "p", "force": False, "wait": True})
    rc = novus_cli.cmd_sync(args)
    assert rc == 0
    assert isolated_sync["indexer"] == [["p", "--progressive", "--wait"]]
    output = capsys.readouterr().out
    assert "you can start working now" not in output
    assert "Run `novus-rag sync` to complete it." in output      # nothing keeps running after --wait


def test_sync_indexer_failure_returns_1(isolated_sync, capsys, monkeypatch):
    monkeypatch.setenv("HOME", "/tmp")
    monkeypatch.setattr(novus_cli, "_indexer", lambda *a: 2)
    args = type("A", (), {"proyecto": "p", "force": False, "wait": False})
    assert novus_cli.cmd_sync(args) == 1


@pytest.mark.parametrize("wait,expected", [
    (False, ["p", "--progressive"]),
    (True, ["p", "--progressive", "--wait"]),
])
def test_sync_uses_native_packer_without_repomix(
        isolated_sync, capsys, monkeypatch, wait, expected):
    import shutil

    import novus_pack

    monkeypatch.setenv("HOME", "/tmp")
    monkeypatch.setattr(novus_pack, "empaquetar",
                        lambda *_a, **_k: (_ for _ in ()).throw(
                            AssertionError("repomix legacy pack called")))
    monkeypatch.setattr(shutil, "which", lambda name: None)
    args = type("A", (), {"proyecto": "p", "force": False, "wait": wait})
    rc = novus_cli.cmd_sync(args)
    output = capsys.readouterr().out
    assert rc == 0
    assert isolated_sync["indexer"] == [expected]
    assert "repomix" not in output.lower()
    assert "AssertionError" not in output
