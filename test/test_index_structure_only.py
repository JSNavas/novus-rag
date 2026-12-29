"""`--structure-only` / NOVUS_STRUCTURE_ONLY=1 indexing.

The indexer must make no LLM, embedding or probe call of any kind even when
provider keys are configured, persist the same skipped state as a no-provider
run but with reason `structure_only`, skip unchanged files on a second run,
and let a later normal update complete summaries, embeddings, graph and
conventions. Naming patterns measured from code must still be available.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEXER = ROOT / "index_project.py"
PROJECT = "repo"
BRANCH = "main"


def _make_repo(tmp_path):
    repo = tmp_path / PROJECT
    repo.mkdir()
    git = ["git", "-c", "core.hooksPath=/dev/null",
           "-c", "user.email=test@example.com", "-c", "user.name=test"]
    subprocess.run([*git, "init", "-q", "-b", BRANCH], cwd=repo, check=True)
    (repo / "main.py").write_text(
        "def create_user(name):\n"
        "    return name\n\n"
        "def get_user(user_id):\n"
        "    return user_id\n\n"
        "def list_users():\n"
        "    return []\n\n"
        "def update_user(user_id, name):\n"
        "    return user_id, name\n\n"
        "def delete_user(user_id):\n"
        "    return user_id\n\n"
        "def validate_user(user_id):\n"
        "    return bool(user_id)\n\n"
        "def send_email(address):\n"
        "    return address\n\n"
        "def calculate_total(items):\n"
        "    return sum(items)\n\n"
        "def process_order(order):\n"
        "    return order\n",
        encoding="utf-8",
    )
    (repo / "pyproject.toml").write_text("[project]\nname = 'sample'\n",
                                         encoding="utf-8")
    # A graph with one community of >= 5 members so the graph phase has work.
    nodes = [
        {"id": str(i), "label": label, "community": 1}
        for i, label in enumerate(
            ("create_user", "get_user", "list_users", "update_user", "delete_user"),
            start=1,
        )
    ]
    (repo / "graph.json").write_text(
        json.dumps({"nodes": nodes, "links": []}), encoding="utf-8")
    subprocess.run([*git, "add", "."], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-qm", "initial"], cwd=repo, check=True)
    return repo


def _clean_env(tmp_path):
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
        "NOVUS_LLM_PROVIDER": "opencode",
        "NOVUS_EMBED_PROVIDER": "test-local",
        "NOVUS_EMBED_BASE_URL": "http://127.0.0.1:1/v1",
        "NOVUS_EMBED_MODEL": "test-embed",
        "NOVUS_EMBED_DIM": "1536",
        "NOVUS_EMBED_PROBE_TIMEOUT": "0.3",
        "NOVUS_NO_BANNER": "1",
        "NOVUS_OUTPUT_LANGUAGE": "en",
    })
    return env


_STRUCTURE_DRIVER = r"""
import asyncio, json, sys
import index_project as ip
import lancedb
import task_resolver

PROJECT, BRANCH = "__PROJECT__", "__BRANCH__"

def forbidden(*args, **kwargs):
    raise AssertionError("provider probe called in structure-only mode")

async def forbidden_async(*args, **kwargs):
    raise AssertionError("provider call made in structure-only mode")

ip.llm.complete = forbidden_async
ip.get_embedding_async = forbidden_async
ip.embedder.embed = forbidden_async
ip._tcp_reachable = forbidden
ip.novus_embeddings.resolve = forbidden
ip._spawn_llm_continuation = forbidden

real_process_file = ip.process_file
processed = []

async def counting_process_file(path, *args, **kwargs):
    processed.append(path)
    return await real_process_file(path, *args, **kwargs)

ip.process_file = counting_process_file
sys.argv = [ip.__file__, *__ARGS__]
rc = asyncio.run(ip.index_project())

table = lancedb.connect(ip.DB_PATH).open_table("code_index")
rows = table.search().limit(1000).to_list()
types = {}
for row in rows:
    types[row["type"]] = types.get(row["type"], 0) + 1
data = task_resolver.load_state(table, PROJECT)
patterns = task_resolver.project_patterns(data).get("metodos", {})
py_pattern = patterns.get("Python") or {}
print("RESULT:" + json.dumps({
    "rc": rc,
    "processed": processed,
    "llm_configured_after": ip._llm_configured(),
    "state": ip.read_index_state(PROJECT, BRANCH),
    "types": types,
    "all_zero_vectors": all(ip.is_zero_vector(row["vector"]) for row in rows),
    "coverage": ip.semantic_coverage(table, PROJECT, BRANCH),
    "naming": {
        "family_count": len(patterns),
        "total": py_pattern.get("total"),
        "order": py_pattern.get("order"),
        "lang": py_pattern.get("lang"),
        "case": py_pattern.get("case"),
    },
    "hashes": ip.get_indexed_hashes(table, PROJECT, BRANCH),
}))
"""

_NORMAL_DRIVER = r"""
import asyncio, json, sys
import index_project as ip
import lancedb
import llm

PROJECT, BRANCH = "__PROJECT__", "__BRANCH__"
calls = {"llm": [], "embed": 0, "tcp": 0}

CONVENTIONS = (
    "IDIOMA_VARIABLES: inglés — `orderId`, `itemCount`\n"
    "IDIOMA_FUNCIONES: inglés — `createOrder`, `fetchOrder`\n"
    "ESTRUCTURA: app/<module>/<module>.py\n"
    "MANEJO_ERRORES: return None — `return None`\n"
    "NAMING_CLASES: PascalCase — `OrderService`\n"
    "NAMING_ARCHIVOS: snake_case.py — `main.py`\n"
    "PROPOSITO: sample app for indexing tests\n"
    "LOGGING: sin logging\n"
    "TESTS: sin tests"
)

async def complete(prompt, **kwargs):
    phase = kwargs.get("usage_phase")
    calls["llm"].append(phase)
    if phase == "conventions":
        return llm.Completion(CONVENTIONS, "stop", 100)
    if phase == "graph_summaries":
        return llm.Completion("Community summary.", "stop", 10)
    return llm.Completion("Summary of the module.", "stop", 10)

async def embed(_text):
    calls["embed"] += 1
    return [1.0] * ip.EMBED_DIM

def tcp(*_args, **_kwargs):
    calls["tcp"] += 1
    return True

ip.llm.complete = complete
ip.get_embedding_async = embed
ip._tcp_reachable = tcp
sys.argv = [ip.__file__, *__ARGS__]
rc = asyncio.run(ip.index_project())

table = lancedb.connect(ip.DB_PATH).open_table("code_index")
rows = table.search().limit(1000).to_list()
types = {}
for row in rows:
    types[row["type"]] = types.get(row["type"], 0) + 1
print("RESULT:" + json.dumps({
    "rc": rc,
    "calls": calls,
    "state": ip.read_index_state(PROJECT, BRANCH),
    "types": types,
    "coverage": ip.semantic_coverage(table, PROJECT, BRANCH),
    "hashes": ip.get_indexed_hashes(table, PROJECT, BRANCH),
    "pending_prefix": ip._PENDING_SUMMARY_PREFIX,
}))
"""


def _run_driver(repo, env, template, args):
    script = (template
              .replace("__PROJECT__", PROJECT)
              .replace("__BRANCH__", BRANCH)
              .replace("__ARGS__", repr(list(args))))
    result = subprocess.run([sys.executable, "-c", script], cwd=repo,
                            env=env, capture_output=True, text=True,
                            timeout=180, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    lines = [line for line in result.stdout.splitlines()
             if line.startswith("RESULT:")]
    assert lines, result.stdout + result.stderr
    return json.loads(lines[-1][len("RESULT:"):]), result.stdout + result.stderr


def test_structure_only_skips_providers_and_reprocesses_nothing(tmp_path):
    repo = _make_repo(tmp_path)
    env = _clean_env(tmp_path)
    env.update({
        "NOVUS_STRUCTURE_ONLY": "1",
        # Provider keys/endpoints are present on purpose: structure-only ignores them.
        "NOVUS_LLM_BASE_URL": "http://127.0.0.1:1",
        "OPENCODE_API_KEY": "fake-opencode-key",
        "OPENROUTER_API_KEY": "fake-openrouter-key",
        "NOVUS_EMBED_API_KEY": "fake-embedding-key",
    })

    first, first_out = _run_driver(repo, env, _STRUCTURE_DRIVER,
                                   ["--progressive", "--wait"])
    assert first["rc"] in (0, None), first_out[-2000:]
    assert first["processed"], "the first run must index the repository"
    assert first_out.count("Structure only: no summaries, no semantic search.") == 1, first_out[-2000:]
    assert first["llm_configured_after"] is False
    assert first["all_zero_vectors"] is True
    assert first["coverage"]["pct"] == 0
    assert first["types"].get("summary", 0) == 0
    assert first["types"].get("architecture", 0) == 0
    assert first["types"].get("conventions", 0) == 0
    assert first["types"].get("contract", 0) >= 8
    # Point 3: naming patterns are measured from the indexed methods.
    assert first["naming"]["total"] >= 8
    assert first["naming"]["order"] == "first"
    assert first["naming"]["lang"] == "en"
    assert first["naming"]["case"] == "snake_case"

    state = first["state"]
    assert state["phase"] == "done"
    assert state["pillars"]["semantic"]["status"] == "skipped"
    assert state["pillars"]["semantic"]["reason"] == "structure_only"
    for pillar in ("summaries", "graph", "conventions"):
        assert state["pillars"][pillar]["status"] == "skipped"
        assert state["pillars"][pillar]["reason"] == "structure_only"
    # No missing-provider warnings/advice, and no promise of background work.
    assert "No LLM configured" not in first_out
    assert "Embeddings unavailable" not in first_out
    assert "No graph.json" not in first_out
    assert "continue in the background" not in first_out
    assert "MISSING" not in first_out

    # Second structure-only run: unchanged files must not be reprocessed.
    for args in (["--progressive", "--wait"], ["--smart-all"]):
        second, second_out = _run_driver(repo, env, _STRUCTURE_DRIVER, args)
        assert second["rc"] in (0, None), second_out[-2000:]
        assert second["processed"] == [], f"unchanged files were reprocessed by {args}"
        assert "Everything in sync" in second_out
        assert "No LLM configured" not in second_out
        assert "Embeddings unavailable" not in second_out
    state = second["state"]
    assert state["phase"] == "done"
    for pillar in ("semantic", "summaries", "graph", "conventions"):
        assert state["pillars"][pillar]["status"] == "skipped"
        assert state["pillars"][pillar]["reason"] == "structure_only"


def test_structure_only_without_graph_is_silent_about_skipped_enrichment(tmp_path):
    repo = _make_repo(tmp_path)
    (repo / "graph.json").unlink()
    env = _clean_env(tmp_path)
    env.update({
        "NOVUS_STRUCTURE_ONLY": "1",
        "NOVUS_LLM_BASE_URL": "http://127.0.0.1:1",
        "OPENCODE_API_KEY": "fake-opencode-key",
        "NOVUS_EMBED_API_KEY": "fake-embedding-key",
    })
    result, out = _run_driver(repo, env, _STRUCTURE_DRIVER, ["--progressive"])
    assert result["rc"] in (0, None), out[-2000:]
    assert result["processed"]
    assert result["all_zero_vectors"] is True
    assert out.count("Structure only: no summaries, no semantic search.") == 1, out[-2000:]
    for warning in ("No graph.json", "graph-build", "No LLM configured",
                    "Embeddings unavailable", "MISSING",
                    "continue in the background"):
        assert warning not in out
    assert result["state"]["phase"] == "done"
    for pillar in ("semantic", "summaries", "graph", "conventions"):
        assert result["state"]["pillars"][pillar]["status"] == "skipped"
        assert result["state"]["pillars"][pillar]["reason"] == "structure_only"


def test_normal_update_after_structure_only_completes_skipped_work(tmp_path):
    repo = _make_repo(tmp_path)
    env = _clean_env(tmp_path)
    structure_env = dict(env)
    structure_env.update({
        "NOVUS_STRUCTURE_ONLY": "1",
        "NOVUS_LLM_BASE_URL": "http://127.0.0.1:1",
        "OPENCODE_API_KEY": "fake-opencode-key",
        "OPENROUTER_API_KEY": "fake-openrouter-key",
    })
    first, first_out = _run_driver(repo, structure_env, _STRUCTURE_DRIVER,
                                   ["--progressive", "--wait"])
    assert first["rc"] in (0, None), first_out[-2000:]
    assert first["state"]["phase"] == "done"

    normal_env = dict(env)
    normal_env.update({
        "NOVUS_LLM_BASE_URL": "http://127.0.0.1:1",
        "OPENCODE_API_KEY": "fake-opencode-key",
    })
    normal, normal_out = _run_driver(repo, normal_env, _NORMAL_DRIVER,
                                     ["--smart-all"])
    assert normal["rc"] in (0, None), normal_out[-3000:]
    assert normal["calls"]["embed"] > 0, "pending chunks were not embedded"
    assert "file_summaries" in normal["calls"]["llm"]
    assert "conventions" in normal["calls"]["llm"]
    assert "graph_summaries" in normal["calls"]["llm"]
    assert normal["types"].get("summary", 0) > 0
    assert normal["types"].get("architecture", 0) > 0
    assert normal["types"].get("conventions", 0) > 0
    assert normal["coverage"]["pct"] == 100
    assert normal["coverage"]["status"] == "done"
    state = normal["state"]
    assert state["phase"] == "done"
    assert state["pillars"]["semantic"]["status"] == "done"
    assert state["pillars"]["summaries"]["status"] == "done"
    assert state["pillars"]["graph"]["status"] == "done"
    assert state["pillars"]["conventions"]["status"] == "done"
    prefix = normal["pending_prefix"]
    for path, digest in normal["hashes"].items():
        if path in ("graph.json", "project-conventions"):
            continue
        assert digest and not digest.startswith(prefix), (path, digest)
