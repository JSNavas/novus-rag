"""The hermetic retrieval benchmark and its defect regression.

The benchmark builds its own temporary LanceDB index and uses a local hash
embedder, so these tests never touch the real DB, a provider or the network.
"""
import asyncio
import os
import re
import tempfile

import pytest

import novus_mcp

_ENV_KEYS = ("NOVUS_EMBED_PROVIDER", "NOVUS_EMBED_MODEL", "NOVUS_EMBED_DIM",
             "NOVUS_RETRIEVAL_VECTOR_LAYER", "NOVUS_RRF_SUMMARY_WEIGHT",
             "NOVUS_RRF_CODE_WEIGHT", "NOVUS_PATH_BOOST")
# Hostile values for every retrieval knob: any one leaking into the benchmark
# would move the ranking away from the clean measurement.
_CONTAMINATED = {
    "NOVUS_RETRIEVAL_VECTOR_LAYER": "none",
    "NOVUS_RRF_SUMMARY_WEIGHT": "9.0",
    "NOVUS_RRF_CODE_WEIGHT": "9.0",
    "NOVUS_PATH_BOOST": "9.0",
}


@pytest.fixture
def bench():
    """Import the benchmark in isolation: it sets env vars and patches the embedder."""
    saved_env = {key: os.environ.get(key) for key in _ENV_KEYS}
    saved_embedder = novus_mcp.get_embedding_async
    import bench.real_retrieval_bench as module
    # The module patches the embedder at import time; re-apply it because an
    # earlier test's teardown restored the original coroutine.
    novus_mcp.get_embedding_async = module._embedding
    try:
        yield module
    finally:
        novus_mcp.get_embedding_async = saved_embedder
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_ground_truth_is_verifiable_and_questions_have_no_paths(bench):
    with tempfile.TemporaryDirectory() as tmp:
        table = bench.build_index(tmp)
        bench.verify_cases(table)
        indexed = {row["path"] for row in table.search().where(bench.WHERE).limit(500).to_list()}
    for question, gold in bench.CASES:
        assert gold in bench.CODE or gold in bench.ROUTES
        assert gold in indexed
        assert gold.lower() not in question.lower()
        assert "/" not in question
        assert not re.search(r"\b(GET|POST|PUT|PATCH|DELETE)\b", question, re.IGNORECASE)


def test_real_retrieval_recovers_every_gold_path_in_top_five(bench):
    report = bench.run()
    assert report["corpus"]["questions"] == len(bench.CASES)
    production = report["configs"]["production"]
    assert production["recall_at_k"] == 1.0
    assert production["mrr"] == 1.0


def _measure(bench, weight: str | None) -> dict:
    with bench._isolated_env():
        if weight is None:
            os.environ.pop("NOVUS_RRF_SUMMARY_WEIGHT", None)
        else:
            os.environ["NOVUS_RRF_SUMMARY_WEIGHT"] = weight
        with tempfile.TemporaryDirectory() as tmp:
            return asyncio.run(bench.measure(bench.build_index(tmp)))


def test_default_summary_prior_does_not_invert_retriever_agreement(bench):
    """3x let a broad summary outrank an exact ROUTES contract; 2x does not."""
    old = _measure(bench, "3.0")
    old_route_ranks = [row["rank"] for row in old["results"]
                       if row["gold"] in bench.ROUTES]
    assert old["recall_at_1"] < 1.0
    assert any(rank > 1 for rank in old_route_ranks)

    fixed = _measure(bench, None)
    assert fixed["recall_at_1"] == 1.0
    assert fixed["mrr"] == 1.0


def test_measurement_is_deterministic_with_contaminated_environment(bench):
    """All four retrieval knobs are isolated, not only the two under test."""
    clean = bench.run()
    saved = {key: os.environ.get(key) for key in _CONTAMINATED}
    try:
        for key, value in _CONTAMINATED.items():
            os.environ[key] = value
        assert bench.run() == clean
        # PATH_BOOST alone happens not to move this corpus, so check the
        # isolation itself too: every knob must be hidden inside the run.
        with bench._isolated_env():
            assert all(key not in os.environ for key in _CONTAMINATED)
        # The ambient values survive the run instead of being silently dropped.
        for key, value in _CONTAMINATED.items():
            assert os.environ.get(key) == value
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
