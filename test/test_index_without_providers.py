"""Indexing with no providers: no LLM configured and no reachable embeddings.

The indexer must never confuse "no provider configured" with "the provider
failed":

* No LLM: the structural index is published, every LLM phase (summaries,
  graph, conventions) is skipped with ONE notice, and the run exits 0 in
  every mode (full, --progressive, --progressive --wait, --smart-all and
  --llm-continuation). It must not abort and must not launch a continuation.
* Embeddings unreachable: the endpoint is probed once; the rows keep the
  zero-vector placeholder, the single notice says semantic search is disabled,
  and a later sync fills them.
* An LLM that IS configured but down keeps the existing abort protection: the
  previous index is preserved instead of being degraded silently.
* Embedding auth and dimension failures stay visible: they are never degraded
  to a zero vector.

Everything here is offline: a local git repo under `tmp_path`, a refused
`127.0.0.1:1` endpoint for "unreachable", and in-process fakes for "available".
No real database, no Ollama, no external network.
"""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import index_project as ip
import llm
import novus_embeddings

ROOT = Path(__file__).resolve().parents[1]
INDEXER = ROOT / "index_project.py"
PROJECT = "repo"
BRANCH = "main"

NO_LLM_NOTICE = ("⚠️ [Index] No LLM configured: file summaries, graph "
                 "communities and written conventions are skipped. Structure, "
                 "routes, schemas and naming patterns are indexed.")
EMBED_NOTICE = ("⚠️ Embeddings unavailable: semantic search is disabled until "
                "embeddings are available; `novus-rag sync` fills them later.")


@pytest.fixture(autouse=True)
def _clean_provider_flags():
    """Leave per-execution provider flags as the next test expects them."""
    yield
    ip._reset_provider_flags()


# ── isolated subprocess fixtures (no real DB, no provider keys) ─────────────

def _clean_env(tmp_path):
    """Environment with every NOVUS_*/provider key removed and data in tmp_path."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("NOVUS_", "OPENCODE", "OPENROUTER"))}
    env.update({
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "PYTHONPATH": str(ROOT),
        "NOVUS_HOME": str(home),
        "NOVUS_RAG_DB": str(tmp_path / "db"),
        "NOVUS_RAG_HASHES": str(home / "hashes.json"),
        "NOVUS_EMBED_CACHE": str(home / "embeddings.json"),
        "NOVUS_SUMMARIZER_CACHE": str(home / "summarizer.json"),
        # Explicit providers, but no usable credential/endpoint for the LLM and
        # a refused local endpoint for the embeddings.
        "NOVUS_LLM_PROVIDER": "opencode",
        "NOVUS_EMBED_PROVIDER": "test-local",
        "NOVUS_EMBED_BASE_URL": "http://127.0.0.1:1/v1",
        "NOVUS_EMBED_MODEL": "test-embed",
        "NOVUS_EMBED_DIM": str(ip.EMBED_DIM),
        "NOVUS_EMBED_PROBE_TIMEOUT": "0.3",
        "NOVUS_NO_BANNER": "1",
        "NOVUS_OUTPUT_LANGUAGE": "en",
    })
    return env


def _make_repo(tmp_path):
    repo = tmp_path / PROJECT
    repo.mkdir()
    git = ["git", "-c", "core.hooksPath=/dev/null",
           "-c", "user.email=test@example.com", "-c", "user.name=test"]
    subprocess.run([*git, "init", "-q", "-b", BRANCH], cwd=repo, check=True)
    (repo / "main.py").write_text("def main():\n    return 1\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text("[project]\nname = 'sample'\n",
                                         encoding="utf-8")
    subprocess.run([*git, "add", "."], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-qm", "initial"], cwd=repo, check=True)
    return repo


def _run_indexer(repo, env, *args, timeout=180):
    return subprocess.run([sys.executable, str(INDEXER), *args],
                          cwd=repo, env=env, capture_output=True, text=True,
                          timeout=timeout, check=False)


def _python(repo, env, code, timeout=120):
    result = subprocess.run([sys.executable, "-c", code], cwd=repo, env=env,
                            capture_output=True, text=True, timeout=timeout,
                            check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Traceback" not in result.stderr, result.stderr
    return result.stdout


_INSPECT = """
import json
import lancedb
import index_project as ip

table = lancedb.connect(ip.DB_PATH).open_table("code_index")
rows = table.search().limit(1000).to_list()
state = ip.read_index_state("__PROJECT__", "__BRANCH__")
print(json.dumps({
    "paths": sorted({row["path"] for row in rows}),
    "texts": [row["text"] for row in rows],
    "zero_vectors": all(ip.is_zero_vector(row["vector"]) for row in rows),
    "coverage": ip.semantic_coverage(table, "__PROJECT__", "__BRANCH__"),
    "state": state,
}))"""

_FILL = """
import asyncio
import json
import lancedb
import index_project as ip

async def _embed(_text):
    return [1.0] * ip.EMBED_DIM

ip._reset_provider_flags()
table = lancedb.connect(ip.DB_PATH).open_table("code_index")
replaced = asyncio.run(ip.embed_pending_rows(table, "__PROJECT__",
                                             "__BRANCH__", _embed))
print(json.dumps({
    "replaced": replaced,
    "coverage": ip.semantic_coverage(table, "__PROJECT__", "__BRANCH__"),
    "state": ip.read_index_state("__PROJECT__", "__BRANCH__"),
}))"""


def _script(template):
    return template.replace("__PROJECT__", PROJECT).replace("__BRANCH__", BRANCH)


def _inspect(repo, env):
    return json.loads(_python(repo, env, _script(_INSPECT)))


def _read_state(tmp_path):
    path = tmp_path / "home" / "state" / f"{PROJECT}-{BRANCH}.json"
    return json.loads(path.read_text(encoding="utf-8"))


# ── 1) no LLM: every mode exits 0 without LLM phases ───────────────────────

def test_no_llm_indexing_publishes_structure_in_every_mode(tmp_path):
    repo = _make_repo(tmp_path)
    env = _clean_env(tmp_path)

    for mode, args in (("full", []),
                       ("progressive", ["--progressive"]),
                       ("progressive-wait", ["--progressive", "--wait"]),
                       ("incremental", ["--smart-all"]),
                       ("continuation", ["--llm-continuation"])):
        result = _run_indexer(repo, env, *args)
        out = result.stdout + result.stderr
        assert result.returncode == 0, f"{mode} exited {result.returncode}: {out[-2000:]}"
        assert out.count(NO_LLM_NOTICE) == 1, f"{mode}: expected one no-LLM notice"
        for forbidden in ("Indexado abortado", "LLM no available",
                          "Requesting summaries", "resuming, not restarting",
                          "Traceback", "continue in the background"):
            assert forbidden not in out, f"{mode}: unexpected {forbidden!r}"

        state = _read_state(tmp_path)
        assert state["phase"] == "done", (mode, state["phase"])
        semantic = state["pillars"]["semantic"]
        assert isinstance(semantic["pct"], int) and 0 <= semantic["pct"] <= 100
        assert semantic["total"] >= 1
        assert semantic["status"] == "skipped"
        assert semantic["reason"] == "no_embeddings"
        for pillar in ("summaries", "graph", "conventions"):
            assert state["pillars"][pillar]["status"] == "skipped"
            assert state["pillars"][pillar]["reason"] == "no_llm"

        if mode in ("full", "progressive-wait"):
            # The summary proves the LLM phases were skipped by design.
            assert "Intents (semantic headers) : 0" in out
            assert "Conventions (Pillar 5)      : skipped" in out
            assert "ready for the agent" in out

    inspection = _inspect(repo, env)
    assert {"main.py", "pyproject.toml"} <= set(inspection["paths"])
    assert inspection["zero_vectors"] is True
    coverage = inspection["coverage"]
    assert coverage["pct"] == 0 and coverage["status"] == "running"
    state = inspection["state"]
    assert state["phase"] == "done"
    # The persisted pillar quotes the coverage measured on the real rows.
    assert state["pillars"]["semantic"]["pct"] == coverage["pct"]
    assert state["pillars"]["semantic"]["total"] == coverage["total"]


# ── 2) embeddings unreachable: zero vectors now, filled later ──────────────

def test_unreachable_embeddings_keep_zero_vectors_and_fill_later(tmp_path):
    repo = _make_repo(tmp_path)
    env = _clean_env(tmp_path)

    result = _run_indexer(repo, env)
    out = result.stdout + result.stderr
    assert result.returncode == 0, out[-2000:]
    assert out.count(NO_LLM_NOTICE) == 1
    assert out.count(EMBED_NOTICE) == 1
    assert "Traceback" not in out

    before = _inspect(repo, env)
    assert before["zero_vectors"] is True
    assert before["coverage"]["pct"] == 0
    assert before["coverage"]["status"] == "running"
    assert before["state"]["phase"] == "done"

    filled = json.loads(_python(repo, env, _script(_FILL)))
    assert filled["replaced"] > 0, "pending rows were not embedded by the sync"
    assert filled["coverage"]["pct"] == 100
    assert filled["coverage"]["status"] == "done"
    assert filled["state"]["pillars"]["semantic"]["pct"] == 100


# ── 3) a changed file is reindexed with no LLM, untouched rows stay ────────

def test_changed_file_is_reindexed_without_llm(tmp_path):
    repo = _make_repo(tmp_path)
    env = _clean_env(tmp_path)
    assert _run_indexer(repo, env).returncode == 0

    (repo / "main.py").write_text(
        "def added_marker_fn():\n    return 42\n", encoding="utf-8")
    result = _run_indexer(repo, env, "--smart-all")
    out = result.stdout + result.stderr
    assert result.returncode == 0, out[-2000:]
    assert out.count(NO_LLM_NOTICE) == 1
    assert "Smart-All done" in out
    assert "Traceback" not in out

    inspection = _inspect(repo, env)
    assert any("added_marker_fn" in text for text in inspection["texts"]), (
        "the changed file was not reindexed: " + repr(inspection["texts"]))
    assert "pyproject.toml" in inspection["paths"], "untouched files were dropped"
    assert inspection["state"]["phase"] == "done"


# ── 4) a configured LLM that is down keeps the abort protection ─────────────

def test_configured_llm_down_keeps_abort_protection(tmp_path, monkeypatch):
    monkeypatch.delenv("NOVUS_LLM_PROVIDER", raising=False)
    monkeypatch.delenv("NOVUS_DEMO", raising=False)
    monkeypatch.setenv("NOVUS_LLM_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setattr(ip, "_PROGRESSIVE_SMART", False)

    async def down(*args, **kwargs):
        raise llm.LLMUnavailableError("HTTP 401 unauthorized",
                                      status_code=401)

    async def vector(_text):
        return [0.0] * ip.EMBED_DIM

    monkeypatch.setattr(ip.llm, "complete", down)
    monkeypatch.setattr(ip, "get_embedding_async", vector)
    monkeypatch.setattr(ip, "_INTENTS_REQUESTED", 0)
    monkeypatch.setattr(ip, "_INTENTS_WITHOUT_LLM", 0)

    ip._reset_provider_state()
    assert ip._llm_configured() is True
    assert ip._NO_LLM_MODE is False, "a configured LLM must not enter no-LLM mode"

    table = ip._open_or_create_table(ip.lancedb.connect(str(tmp_path / "db")))
    old = ip.CodeIndex(
        vector=[0.0] * ip.EMBED_DIM, text="old summary", path="README.md",
        project="probe", branch=BRANCH, type="summary",
        indexed_at="2026-12-05T00:00:00Z", file_hash="old")
    table.add([old])
    version = table.version
    source = tmp_path / "README.md"
    source.write_text("# Title\n\nProse.\n", encoding="utf-8")

    with pytest.raises(llm.LLMUnavailableError) as raised:
        asyncio.run(ip._stage_incremental_records(
            table, "probe", BRANCH, "python", code_paths=[str(source)],
            test_paths=[], business_paths=[], hashes={}))

    assert "README.md" in str(raised.value)
    assert table.version == version, "abort mutated the previous index"
    assert table.to_arrow().to_pylist()[0]["text"] == "old summary"


# ── 5) the same empty hash does NOT abort when no LLM is configured ────────

def test_no_llm_mode_publishes_incomplete_hashes_without_abort(tmp_path, monkeypatch):
    monkeypatch.delenv("NOVUS_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("NOVUS_OPENROUTER_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    monkeypatch.delenv("NOVUS_DEMO", raising=False)
    monkeypatch.setattr(ip, "_PROGRESSIVE_SMART", False)

    async def never_called(*args, **kwargs):
        raise AssertionError("no LLM call may be attempted without configuration")

    async def vector(_text):
        return [0.0] * ip.EMBED_DIM

    monkeypatch.setattr(ip.llm, "complete", never_called)
    monkeypatch.setattr(ip, "get_embedding_async", vector)

    ip._reset_provider_state()
    assert ip._NO_LLM_MODE is True
    assert ip._llm_configured() is False

    source = tmp_path / "mod.py"
    source.write_text("def mod():\n    return 1\n", encoding="utf-8")
    table = ip._open_or_create_table(ip.lancedb.connect(str(tmp_path / "db")))
    records, hashes = asyncio.run(ip._stage_incremental_records(
        table, "probe", BRANCH, "python", code_paths=[str(source)],
        test_paths=[], business_paths=[], hashes={}))

    assert records, "the structural chunks must still be prepared"
    assert hashes[str(source)] == "", (
        "without a summary the file keeps no hash so a later sync resumes it")
    assert ip._NO_LLM_MODE is True


# ── 6) embedding auth/dimension errors are never degraded to zero ──────────

def test_embedding_auth_error_surfaces(monkeypatch):
    async def unauthorized(_text):
        raise llm.LLMUnavailableError("HTTP 401 unauthorized: invalid api key",
                                      status_code=401)

    monkeypatch.setattr(ip, "get_embedding_async", unauthorized)
    with pytest.raises(llm.LLMUnavailableError):
        asyncio.run(ip._embed_text_or_zero("some text"))
    assert ip._EMBED_DISABLED is False, "auth failure must not disable embeddings"


def test_embedding_dimension_mismatch_surfaces(monkeypatch):
    async def wrong_size(_text):
        return [1.0] * (ip.EMBED_DIM - 1)

    monkeypatch.setattr(ip, "get_embedding_async", wrong_size)
    with pytest.raises(novus_embeddings.EmbeddingDimensionError):
        asyncio.run(ip._embed_text_or_zero("some text"))
    assert ip._EMBED_DISABLED is False

    async def provider_dimension_error(_text):
        raise novus_embeddings.EmbeddingDimensionError(
            "Embedding dimension mismatch: provider returned 3d")

    monkeypatch.setattr(ip, "get_embedding_async", provider_dimension_error)
    with pytest.raises(novus_embeddings.EmbeddingDimensionError):
        asyncio.run(ip._embed_text_or_zero("some text"))
    assert ip._EMBED_DISABLED is False


# ── 7) only a transport failure degrades, with exactly one notice ──────────

def test_connection_refused_degrades_once_to_zero_placeholder(monkeypatch, capsys):
    async def refused(_text):
        raise ConnectionError("connection refused")

    monkeypatch.setattr(ip, "get_embedding_async", refused)
    first = asyncio.run(ip._embed_text_or_zero("first"))
    assert ip.is_zero_vector(first)
    assert len(first) == ip.EMBED_DIM

    second = asyncio.run(ip._embed_text_or_zero("second"))
    assert ip.is_zero_vector(second)

    out = capsys.readouterr().out
    assert out.splitlines() == [EMBED_NOTICE]
    assert ip._EMBED_DISABLED is True


# ── 8) the notices are single, exact lines ─────────────────────────────────

def test_notices_are_single_exact_lines(monkeypatch, capsys):
    for name in ("NOVUS_LLM_BASE_URL", "NOVUS_LLM_PROVIDER",
                 "NOVUS_OPENROUTER_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    ip._reset_provider_state()
    assert ip._NO_LLM_MODE is True
    ip._announce_no_llm()
    ip._announce_no_llm()
    ip._mark_embeddings_unavailable()
    ip._mark_embeddings_unavailable()

    assert capsys.readouterr().out.splitlines() == [NO_LLM_NOTICE, EMBED_NOTICE]
