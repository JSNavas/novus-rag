"""Exercise incremental cleanup and commit resealing against an isolated real LanceDB."""
import os
import subprocess
import sys
from pathlib import Path


def test_update_removes_existing_build_copies_and_reseals_unchanged_commit(tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    source = Path(__file__).resolve().parents[1]
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("NOVUS_", "OPENCODE_API_KEY", "OPENROUTER_API_KEY"))}
    env.update({"PYTHONPATH": str(source),
           "NOVUS_HOME": str(home), "NOVUS_RAG_DB": str(tmp_path / "db"),
           "NOVUS_RAG_HASHES": str(home / "hashes.json"),
           "NOVUS_EMBED_CACHE": str(home / "embeddings.json"),
           "NOVUS_LLM_BASE_URL": "http://127.0.0.1:1",
           "NOVUS_NO_BANNER": "1"})

    def run(args):
        result = subprocess.run(args, cwd=repo, env=env, capture_output=True,
                                text=True, timeout=30, check=False)
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    def git(*args):
        return run(["git", "-c", "core.hooksPath=/dev/null",
                    "-c", "user.email=test@example.com", "-c", "user.name=test", *args])

    git("init", "-q", "-b", "main")
    (repo / "main.py").write_text("value = 1\n")
    (repo / "pyproject.toml").write_text("[project]\nname = 'sample'\n")
    (repo / "build/lib").mkdir(parents=True)
    (repo / "build/lib/main.py").write_text("value = 0\n")
    git("add", ".")
    git("commit", "-qm", "initial")
    run([sys.executable, "-c", """
from pathlib import Path
import index_project as ip
import lancedb
table = ip._open_or_create_table(lancedb.connect(ip.DB_PATH))
rows = []
for path in ("main.py", "build/lib/main.py"):
    rows.append(ip.CodeIndex(
        vector=[0.0] * ip.EMBED_DIM, text="code",
        path=path, project="project", branch="main", type="code",
        indexed_at="2026-12-05T00:00:00Z", commit_sha="old",
        file_hash=ip.get_file_hash(Path(path).read_text())))
table.add(rows)
ip.save_hashes({ip.branch_hash_key('p', 'main'): {}}, ip.branch_hash_key('p', 'main'))
"""])
    graph_result = run([sys.executable, "-c", """
import novus_cli
novus_cli.cmd_graph_build = lambda: 0
novus_cli._graph_hash = lambda: "changed"
raise SystemExit(novus_cli._refresh_graph("project", "main"))
"""])
    assert "No graph.json" in graph_result
    assert "Requesting summaries" not in graph_result
    result = run([sys.executable, str(source / "index_project.py"), "--smart-all"])
    assert "1 deleted" in result
    git("commit", "--allow-empty", "-qm", "docs: metadata only")
    result = run([sys.executable, str(source / "index_project.py"), "--smart-all"])
    assert "Everything in sync" in result
    run([sys.executable, "-c", """
import index_project as ip
import lancedb
table = lancedb.connect(ip.DB_PATH).open_table("code_index")
rows = table.search().limit(100).to_list()
assert {r["path"] for r in rows} == {"main.py"}
assert {r["commit_sha"] for r in rows} == {ip.current_commit_sha()}
"""])

    # Exercise the real CLI fast path, including a valid graph cache, without
    # any reachable provider. This is a local fixture, not the production index.
    run([sys.executable, "-c", """
import json
from pathlib import Path
import novus_cli as cli
Path("graph.json").write_text('{"nodes": [], "edges": []}')
stamp = Path(cli._graph_stamp("project", "main"))
stamp.parent.mkdir(parents=True, exist_ok=True)
stamp.write_text(cli._graph_hash())
Path(str(stamp) + ".sources").write_text(json.dumps({
    "source": cli._graph_source_hash(), "graph": cli._graph_hash()}))
"""])
    import time
    started = time.perf_counter()
    result = run([sys.executable, "-c", "import novus_cli, types; "
                  "raise SystemExit(novus_cli.cmd_update(types.SimpleNamespace(verbose=True)))"])
    elapsed = time.perf_counter() - started
    assert "Source unchanged" in result
    assert "Everything in sync" in result
    assert "Requesting summaries" not in result
    print(f"\nNO_CHANGE_UPDATE_SECONDS={elapsed:.3f} (isolated real CLI + LanceDB)")
