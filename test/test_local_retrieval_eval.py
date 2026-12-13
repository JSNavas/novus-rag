"""Hermetic behavioral checks for the isolated local-retrieval evaluation harness."""

from __future__ import annotations

import hashlib
import json
import runpy
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench"))

import eval_local_retrieval as ev


def _dataset(tmp_path: Path, digest: str) -> tuple[Path, Path]:
    """Write a tiny audited dataset and its public corpus copy."""
    data = {
        "schema": "novus-demo-impact/v1",
        "source_files": {"bench-api/src/x.ts": digest},
        "cases": [{
            "id": "q-mini",
            "question": "Where is x?",
            "expected_paths": ["bench-api/src/x.ts"],
            "expected_references": [
                {"alternatives": [{"line": 1, "anchor": "anchor-x"}]},
            ],
        }],
    }
    dataset = tmp_path / "dataset.json"
    dataset.write_text(json.dumps(data))
    corpus = tmp_path / "bench-projects"
    for name in ("bench-api", "bench-web"):
        source = corpus / name / "src"
        source.mkdir(parents=True, exist_ok=True)
        (source / "x.ts").write_text("anchor-x\n")
    return dataset, corpus


def _argv(tmp_path: Path) -> list[str]:
    return ["eval_local_retrieval.py", "--root", str(tmp_path / "root"), "--skip-index"]


def _ready_main(monkeypatch, tmp_path: Path, *, digest: str) -> None:
    """Wire a hermetic main() run: valid pins, ready Ollama, no real corpus work."""
    dataset, corpus = _dataset(tmp_path, digest)
    monkeypatch.setattr(ev, "DATASET", dataset)
    monkeypatch.setattr(ev, "SOURCE", corpus)
    monkeypatch.setattr(ev, "ollama_ready", lambda: (True, ""))
    projects = tmp_path / "projects"
    source = projects / "bench-api" / "src"
    source.mkdir(parents=True, exist_ok=True)
    (source / "x.ts").write_text("anchor-x\n")
    monkeypatch.setattr(ev, "prepare_corpus", lambda root: projects)
    monkeypatch.setattr(sys, "argv", _argv(tmp_path))


def run_good_json(code: str, *, cwd, env, args=None, log=None) -> dict:
    if "embed_pending_rows" in code:
        return {"embedded": {"bench-api": 1, "bench-web": 1}}
    if "zero_vectors" in code:
        return {
            "rows": 1, "by_project_type": {}, "embedding_models": ["nomic-local"],
            "zero_vectors": 0, "semantic_coverage": 1.0,
        }
    if "_ask_candidates" in code or "query_type" in code:
        return {"rows": [{"project": "bench-api", "path": "src/x.ts",
                          "text": "anchor-x"}]}
    raise AssertionError(f"unexpected channel code: {code[:60]}")


def test_build_env_points_every_data_path_inside_root(tmp_path):
    env = ev.build_env(tmp_path, "/usr/bin/python3")
    for key in ("NOVUS_HOME", "NOVUS_RAG_DB", "NOVUS_RAG_HASHES",
                "NOVUS_MCP_LOG", "NOVUS_SUMMARIZER_CACHE", "NOVUS_ENGRAM_DB",
                "ENGRAM_DATA_DIR", "NOVUS_EMBED_CACHE"):
        assert str(tmp_path) in env[key], key
    assert env["NOVUS_EMBED_PROVIDER"] == "nomic-local"
    assert env["NOVUS_EMBED_DIM"] == "768"
    assert env["NOVUS_DEMO"] == "1"
    assert not [k for k in env if k.startswith("OPENCODE_API_KEY")]
    assert not [k for k in env if k.startswith("NOVUS_") and k.endswith("_DB")
                and str(tmp_path) not in env[k]]
    assert ev.llm_available(env) is False


def test_build_env_passes_query_glossary_only_when_requested(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVUS_QUERY_GLOSSARY", "1")
    monkeypatch.setenv("NOVUS_UNRELATED_FLAG", "x")
    off = ev.build_env(tmp_path, "/usr/bin/python3")
    assert "NOVUS_QUERY_GLOSSARY" not in off
    assert "NOVUS_UNRELATED_FLAG" not in off
    on = ev.build_env(tmp_path, "/usr/bin/python3", glossary=True)
    assert on["NOVUS_QUERY_GLOSSARY"] == "1"
    assert "NOVUS_UNRELATED_FLAG" not in on


def test_verify_corpus_reports_missing_and_sha_mismatches(tmp_path):
    dataset = {"source_files": {"bench-api/x.ts": "0" * 64}}
    missing = ev.verify_corpus(tmp_path, dataset)
    assert missing["exact"] is False
    assert missing["mismatches"] == [{"path": "bench-api/x.ts", "reason": "missing"}]
    target = tmp_path / "bench-api" / "x.ts"
    target.parent.mkdir(parents=True)
    target.write_text("x")
    wrong = ev.verify_corpus(tmp_path, dataset)
    assert wrong["mismatches"][0]["reason"] == "sha256 mismatch"
    dataset["source_files"]["bench-api/x.ts"] = hashlib.sha256(b"x").hexdigest()
    assert ev.verify_corpus(tmp_path, dataset)["exact"] is True


def test_score_case_uses_paths_and_literal_anchors_only():
    case = {
        "expected_paths": ["bench-api/src/a.ts", "bench-web/src/b.ts"],
        "expected_references": [
            {"alternatives": [{"anchor": "async findAll("}]},
            {"alternatives": [{"anchor": "API_URL"}]},
        ],
    }
    paths = ["src/other.ts:3", "bench-api/src/a.ts:12", "bench-web/src/b.ts:9"]
    text = "async findAll() { } and API_URL here"
    result = ev.score_case(case, paths, text)
    assert result["recall_top5"] == 1.0
    assert result["literal_references_hit"] == 2
    assert result["literal_references_total"] == 2
    assert result["path_order_mrr"] == 0.5
    assert result["retrieved_paths"] == 3
    assert result["window"] == ev.EVAL_WINDOW


def test_score_case_dedupes_paths_and_limits_window():
    case = {"expected_paths": ["bench-api/src/hit.ts"], "expected_references": []}
    paths = [f"bench-api/src/noise{i}.ts" for i in range(12)]
    paths += ["bench-api/src/hit.ts", "bench-api/src/hit.ts"]
    result = ev.score_case(case, paths, "")
    assert result["retrieved_paths"] == ev.EVAL_WINDOW
    assert result["path_order_mrr"] == 0.0
    assert result["recall_top10"] == 0.0


def test_bare_citation_only_matches_unambiguous_path():
    shared = ["bench-api/src/shared.ts", "bench-web/src/shared.ts"]
    assert ev.score_case({"expected_paths": shared, "expected_references": []},
                         ["src/shared.ts"], "")["recall_top10"] == 0.0
    only = ["bench-api/src/only.ts"]
    assert ev.score_case({"expected_paths": only, "expected_references": []},
                         ["src/only.ts"], "")["recall_top10"] == 1.0
    assert ev.score_case({"expected_paths": shared, "expected_references": []},
                         ["bench-api/src/shared.ts"], "")["recall_top10"] == 0.5


def test_dataset_ground_truth_is_verbatim_and_pinned():
    dataset = json.loads((ROOT / "evaluation" / "demo-impact.json").read_text())
    assert len(dataset["cases"]) == 3
    assert dataset["schema"] == "novus-demo-impact/v1"
    for case in dataset["cases"]:
        assert case["expected_paths"]
        for ref in case["expected_references"]:
            lines = (ROOT / "bench-projects" / ref["path"]).read_text().splitlines()
            for alt in ref["alternatives"]:
                idx = alt["line"] - 1
                assert 0 <= idx < len(lines), (case["id"], ref["path"], alt["line"])
                assert alt["anchor"] in lines[idx], (case["id"], ref["path"], alt["line"])


def test_corpus_prerequisites_fail_closed(tmp_path, monkeypatch):
    dataset, corpus = _dataset(tmp_path, "0" * 64)
    monkeypatch.setattr(ev, "DATASET", dataset)
    monkeypatch.setattr(ev, "SOURCE", tmp_path / "missing")
    assert "corpus source" in ev.corpus_prerequisite_error()
    monkeypatch.setattr(ev, "SOURCE", corpus)
    data = json.loads(dataset.read_text())
    data["cases"] = []
    dataset.write_text(json.dumps(data))
    assert "cases" in ev.corpus_prerequisite_error()


def test_ollama_ready_handles_missing_cli_and_model(monkeypatch):
    def _missing(*_a, **_k):
        raise FileNotFoundError("ollama")

    monkeypatch.setattr(ev.subprocess, "run", _missing)
    ok, reason = ev.ollama_ready()
    assert not ok and "CLI" in reason

    monkeypatch.setattr(ev.subprocess, "run",
                        lambda *_a, **_k: subprocess.CompletedProcess([], 0, "other", ""))
    ok, reason = ev.ollama_ready()
    assert not ok and ev.EMBED_MODEL in reason

    monkeypatch.setattr(ev.subprocess, "run",
                        lambda *_a, **_k: subprocess.CompletedProcess(
                            [], 0, f"{ev.EMBED_MODEL}:latest  id", ""))
    assert ev.ollama_ready() == (True, "")


def test_main_fails_on_invalid_pins(tmp_path, monkeypatch):
    _ready_main(monkeypatch, tmp_path, digest="0" * 64)
    assert ev.main() == 3
    assert not (tmp_path / "root" / "report.json").exists()


def test_main_fails_when_ollama_is_missing(tmp_path, monkeypatch):
    digest = hashlib.sha256(b"anchor-x\n").hexdigest()
    _ready_main(monkeypatch, tmp_path, digest=digest)
    monkeypatch.setattr(ev, "ollama_ready", lambda: (False, "ollama CLI unavailable"))

    def _unexpected(*_a, **_k):
        raise AssertionError("must not prepare the corpus")

    monkeypatch.setattr(ev, "prepare_corpus", _unexpected)
    assert ev.main() == 3


def test_main_marks_mcp_not_comparable_without_llm(tmp_path, monkeypatch):
    digest = hashlib.sha256(b"anchor-x\n").hexdigest()
    _ready_main(monkeypatch, tmp_path, digest=digest)
    monkeypatch.setattr(ev, "_json_run", run_good_json)
    assert ev.main() == 0
    report = json.loads((tmp_path / "root" / "report.json").read_text())
    mcp = report["channels"]["mcp"]
    assert mcp["status"] == "not_comparable"
    assert "recall_top10" not in mcp
    assert report["environment"]["llm_available"] is False
    assert report["channels"]["cli"][0]["recall_top10"] == 1.0


def test_main_records_query_glossary_flag(tmp_path, monkeypatch):
    digest = hashlib.sha256(b"anchor-x\n").hexdigest()
    _ready_main(monkeypatch, tmp_path, digest=digest)
    monkeypatch.setattr(sys, "argv", _argv(tmp_path) + ["--glossary"])
    monkeypatch.setattr(ev, "_json_run", run_good_json)
    assert ev.main() == 0
    report = json.loads((tmp_path / "root" / "report.json").read_text())
    assert report["environment"]["query_glossary"] == "on"


def test_cli_code_ranks_second_project_hit_inside_window(tmp_path, monkeypatch, capsys):
    """q3 is answered in bench-web; one ask ranking must keep its hit in window."""
    case = next(c for c in json.loads(
        (ROOT / "evaluation" / "demo-impact.json").read_text())["cases"]
        if c["id"] == "q3-web-orders-contract")
    web_rows = [
        {"project": "bench-web", "path": "src/api/http-client.ts",
         "text": "export const API_URL = import.meta.env.VITE_API_URL"},
        {"project": "bench-web", "path": "src/api/orders.ts",
         "text": "fetchJson<Order[]>('/orders')"},
    ]
    api_noise = [
        {"project": "bench-api", "path": f"src/noise{i}.ts", "text": ""}
        for i in range(ev.EVAL_WINDOW)
    ]
    calls = []

    class _FakeCli:
        @staticmethod
        def _table():
            return "table"

        @staticmethod
        async def _ask_candidates(table, task, where, *, rephrase=True):
            calls.append((table, task, where, rephrase))
            if "bench-api" in where and "bench-web" in where:
                return [web_rows[0], api_noise[0], web_rows[1]]
            # A per-project ask returns a full first-project page before the
            # web rows: the old concatenation buries q3 past the eval window.
            if "bench-api" in where:
                return api_noise
            return web_rows

    # Execute the shipped CLI_CODE verbatim, as the subprocess does, without exec.
    code_path = tmp_path / "cli_code.py"
    code_path.write_text(ev.CLI_CODE)
    monkeypatch.setitem(sys.modules, "novus_cli", _FakeCli)
    monkeypatch.setattr(sys, "argv", [str(code_path), case["question"], "bench-api,bench-web"])
    runpy.run_path(str(code_path), run_name="__main__")
    payload = ev._json_from(capsys.readouterr().out)

    # One integrated CLI ask/FTS call: no concatenation, no rephrase.
    assert len(calls) == 1
    assert calls[0][2] == "(project = 'bench-api') OR (project = 'bench-web')"
    assert calls[0][3] is False

    # Behavioral check of the CLI ranking; no MCP/CLI agreement is asserted.
    rows = payload["rows"][:ev.EVAL_WINDOW]
    paths = [f"{row['project']}/{row['path']}" for row in rows]
    text = "\n".join(row["text"] for row in rows)
    scored = ev.score_case(case, paths, text)
    assert [row["project"] for row in payload["rows"]] == ["bench-web", "bench-api", "bench-web"]
    assert scored["recall_top5"] == 1.0
    assert scored["recall_top10"] == 1.0
    assert scored["path_order_mrr"] == 1.0
    assert scored["literal_references_hit"] == 2


def test_main_fails_when_a_channel_errors(tmp_path, monkeypatch):
    digest = hashlib.sha256(b"anchor-x\n").hexdigest()
    _ready_main(monkeypatch, tmp_path, digest=digest)

    def _broken(code: str, *, cwd, env, args=None, log=None) -> dict:
        if "embed_pending_rows" in code:
            return {"embedded": {"bench-api": 1, "bench-web": 1}}
        if "zero_vectors" in code:
            return {"rows": 1, "zero_vectors": 0, "embedding_models": [],
                    "by_project_type": {}, "semantic_coverage": 1.0}
        raise ValueError("channel exploded")

    monkeypatch.setattr(ev, "_json_run", _broken)
    assert ev.main() == 4
    report = json.loads((tmp_path / "root" / "report.json").read_text())
    assert report["channels"]["cli"][0]["error"].startswith("ValueError")


def test_extended_dataset_ground_truth_is_verbatim_and_pinned():
    dataset = json.loads((ROOT / "evaluation" / "demo-impact-extended.json").read_text())
    assert dataset["schema"] == "novus-demo-impact/v1"
    assert dataset["base_dataset"] == "demo-impact.json"
    assert len(dataset["cases"]) > 3
    for rel, digest in dataset["source_files"].items():
        path = ROOT / "bench-projects" / rel
        assert path.is_file(), rel
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, rel
    for case in dataset["cases"]:
        assert case["expected_paths"]
        for ref in case["expected_references"]:
            lines = (ROOT / "bench-projects" / ref["path"]).read_text().splitlines()
            for alt in ref["alternatives"]:
                idx = alt["line"] - 1
                assert 0 <= idx < len(lines), (case["id"], ref["path"], alt["line"])
                assert alt["anchor"] in lines[idx], (case["id"], ref["path"], alt["line"])


def test_extended_dataset_selection_is_hermetic(tmp_path, monkeypatch):
    digest = hashlib.sha256(b"anchor-x\n").hexdigest()
    dataset, corpus = _dataset(tmp_path, digest)
    projects = tmp_path / "projects"
    source = projects / "bench-api" / "src"
    source.mkdir(parents=True, exist_ok=True)
    (source / "x.ts").write_text("anchor-x\n")
    monkeypatch.setattr(ev, "DATASET", tmp_path / "unused-base.json")
    monkeypatch.setattr(ev, "EXTENDED_DATASET", dataset)
    monkeypatch.setattr(ev, "SOURCE", corpus)
    monkeypatch.setattr(ev, "ollama_ready", lambda: (True, ""))
    monkeypatch.setattr(ev, "prepare_corpus", lambda root: projects)
    monkeypatch.setattr(ev, "_json_run", run_good_json)
    monkeypatch.setattr(sys, "argv", _argv(tmp_path) + ["--dataset", "extended"])
    assert ev.main() == 0
    report = json.loads((tmp_path / "root" / "report.json").read_text())
    assert report["dataset"] == {
        "selection": "extended", "path": "dataset.json", "cases": 1,
    }
    assert report["channels"]["cli"][0]["recall_top10"] == 1.0


def test_p11d_dataset_is_audited_diversified_and_natural():
    dataset = json.loads((ROOT / "evaluation" / "demo-impact-p11d.json").read_text())
    parent = json.loads((ROOT / "evaluation" / "demo-impact-extended.json").read_text())
    assert dataset["schema"] == "novus-p11d-qa/v1"
    assert dataset["version"] == "1.0.0"
    assert dataset["parent_dataset"] == "demo-impact-extended.json"
    assert dataset["source_files"] == parent["source_files"]
    assert len(dataset["cases"]) == 50
    for rel, digest in dataset["source_files"].items():
        path = ROOT / "bench-projects" / rel
        assert path.is_file(), rel
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, rel

    categories = {}
    languages = {}
    ids = set()
    for case in dataset["cases"]:
        assert case["id"] not in ids
        ids.add(case["id"])
        categories[case["category"]] = categories.get(case["category"], 0) + 1
        languages[case["lang"]] = languages.get(case["lang"], 0) + 1
        question = case["question"]
        assert not any(token in question for token in (
            "/", "src/", "docs/", "migrations/", ".ts", ".vue", ".md", ".sql")), case["id"]
        assert case["expected_paths"]
        for path in case["expected_paths"]:
            assert path in dataset["source_files"], (case["id"], path)
        for item in case["expected_references"]:
            assert item["path"] in case["expected_paths"], (case["id"], item["path"])
            lines = (ROOT / "bench-projects" / item["path"]).read_text().splitlines()
            for alt in item["alternatives"]:
                idx = alt["line"] - 1
                assert 0 <= idx < len(lines), (case["id"], item["path"], alt["line"])
                assert alt["anchor"] in lines[idx], (case["id"], item["path"], alt["line"])
                assert alt["anchor"] not in question, case["id"]
    assert categories == {"route": 12, "rule": 10, "code": 16, "multi": 12}
    assert languages == {"en": 25, "es": 25}


def test_p11d_dataset_selection_is_hermetic(tmp_path, monkeypatch):
    digest = hashlib.sha256(b"anchor-x\n").hexdigest()
    dataset, corpus = _dataset(tmp_path, digest)
    projects = tmp_path / "projects"
    source = projects / "bench-api" / "src"
    source.mkdir(parents=True, exist_ok=True)
    (source / "x.ts").write_text("anchor-x\n")
    monkeypatch.setattr(ev, "DATASET", tmp_path / "unused-base.json")
    monkeypatch.setattr(ev, "EXTENDED_DATASET", tmp_path / "unused-extended.json")
    monkeypatch.setattr(ev, "P11D_DATASET", dataset)
    monkeypatch.setattr(ev, "SOURCE", corpus)
    monkeypatch.setattr(ev, "ollama_ready", lambda: (True, ""))
    monkeypatch.setattr(ev, "prepare_corpus", lambda root: projects)
    monkeypatch.setattr(ev, "_json_run", run_good_json)
    monkeypatch.setattr(sys, "argv", _argv(tmp_path) + ["--dataset", "p11d"])
    assert ev.main() == 0
    report = json.loads((tmp_path / "root" / "report.json").read_text())
    assert report["dataset"] == {
        "selection": "p11d", "path": "dataset.json", "cases": 1,
    }
    assert report["channels"]["cli"][0]["recall_top10"] == 1.0
