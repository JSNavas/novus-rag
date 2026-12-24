"""Hermetic rescue/parity/prewarm checks for the guide cache and context filters.

Everything runs against ``tmp_path``: no real ``~/.novus-rag``, no index, no
LLM, no memory backend and no plan/orchestrator writes.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import novus_context_cache as cc
import novus_mcp as m

TASK = "Añade prioridad a la API de notas (alta, media, baja; media por defecto)"
PROJECTS = ["demo-notes"]


@pytest.fixture
def hermetic_env(monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(tmp_path / "context-cache"))
    monkeypatch.setattr(m, "_GUIDE_CACHE_DIR", str(tmp_path / "guides"))
    monkeypatch.setattr(m, "_index_stamp", lambda projects: "fixed-stamp")
    monkeypatch.setattr(m.novus_config, "output_language", lambda: "es")
    monkeypatch.setattr(m.novus_deadlines, "signature", lambda: "fixed-deadline")
    cc.reset_counters()
    yield tmp_path
    cc.reset_counters()


def test_rescued_legacy_entry_roundtrip_exact_content(hermetic_env):
    key = m._guide_cache_key(TASK, PROJECTS)
    legacy = {
        "cuerpo": (
            "# Guía rescatada\n\n"
            "Evidencia literal: `src/notas.py:12` y `src/modelo.py:30`.\n\n"
            "<<NOVUS_MEMORIA>>memoria<<NOVUS_ESTADO>>estado"
        ),
        "estado": "listo",
        "rutas": ["src/notas.py", "src/modelo.py"],
        "frescura": {"stamp": "fixed-stamp", "revision": m._GUIDE_SEMANTICS_REVISION},
    }
    m._save_guide_cache(key, legacy)

    loaded = m._read_guide_cache(key)
    assert loaded == legacy
    assert loaded["cuerpo"] == legacy["cuerpo"]
    assert loaded["estado"] == legacy["estado"]
    assert loaded["rutas"] == legacy["rutas"]
    assert loaded["frescura"] == legacy["frescura"]
    assert set(m._GUIDE_CACHE_FIELDS) <= set(loaded)
    assert m._GUIDE_SEMANTICS_REVISION
    assert m._guide_cache_key(TASK, PROJECTS) == key


def test_incomplete_corrupt_and_cross_key_entries_are_misses(hermetic_env):
    cache_dir = Path(m._GUIDE_CACHE_DIR)
    cache_dir.mkdir(parents=True, exist_ok=True)
    bad_entries = {
        "sin-estado": {"cuerpo": "# Guía", "rutas": []},
        "sin-cuerpo": {"estado": "listo", "rutas": []},
        "sin-rutas": {"cuerpo": "# Guía", "estado": "listo"},
        "tipos": {"cuerpo": 7, "estado": "listo", "rutas": []},
        "rutas-tipo": {"cuerpo": "# Guía", "estado": "listo", "rutas": "x"},
        "lista": ["cuerpo", "estado", "rutas"],
    }
    for name, payload in bad_entries.items():
        (cache_dir / f"{name}.json").write_text(
            json.dumps(payload), encoding="utf-8")
    (cache_dir / "corrupto.json").write_text('{"cuerpo":', encoding="utf-8")
    (cache_dir / "vacio.json").write_text("", encoding="utf-8")
    for name in list(bad_entries) + ["corrupto", "vacio"]:
        assert m._read_guide_cache(name) is None, name

    key = m._guide_cache_key(TASK, PROJECTS)
    entry = {"cuerpo": "# Guía", "estado": "listo", "rutas": ["a.py"]}
    m._save_guide_cache(key, entry)
    assert m._read_guide_cache(key) == entry

    # Other task, project, language or revision does not cross-read this guide.
    assert m._guide_cache_key("Otra tarea", PROJECTS) != key
    assert m._guide_cache_key(TASK, ["otro-proyecto"]) != key
    assert m._read_guide_cache(m._guide_cache_key("Otra tarea", PROJECTS)) is None
    assert m._read_guide_cache(m._guide_cache_key(TASK, ["otro-proyecto"])) is None

    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(m.novus_config, "output_language", lambda: "en")
        en_key = m._guide_cache_key(TASK, PROJECTS)
        assert en_key != key
        assert m._read_guide_cache(en_key) is None
    finally:
        monkeypatch.undo()

    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(m, "_GUIDE_SEMANTICS_REVISION", m._GUIDE_SEMANTICS_REVISION + "-otra")
        other_rev_key = m._guide_cache_key(TASK, PROJECTS)
        assert other_rev_key != key
        assert m._read_guide_cache(other_rev_key) is None
    finally:
        monkeypatch.undo()
    assert m._read_guide_cache(key) == entry


def _wire_cache_hit_response(monkeypatch, tmp_path):
    monkeypatch.setattr(m, "_language_output", lambda: "es")
    monkeypatch.setattr(m, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(m, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(m, "_get_table", lambda: None)
    monkeypatch.setattr(m, "_guide_freshness", lambda project: "")
    monkeypatch.setattr(m, "_freshness_multi_notice", lambda projects: "")
    monkeypatch.setattr(m, "_store_tool_context", lambda *a, **k: None)

    async def _no_plan(project, task):
        return None

    async def _no_impl(project, task):
        return None, ""

    async def _no_memory(projects, text):
        return ""

    monkeypatch.setattr(m, "_existing_plan_notice", _no_plan)
    monkeypatch.setattr(m, "_existing_implementation_scan", _no_impl)
    monkeypatch.setattr(m, "_task_memory", _no_memory)

    class _NoMemoryModule:
        @staticmethod
        def files_warning(project, paths):
            return []

    monkeypatch.setitem(sys.modules, "novus_memory", _NoMemoryModule())

    saved = []
    monkeypatch.setattr(
        m, "_save_guide_cache", lambda key, data: saved.append((key, data)))

    def _build(body, estado="", mem="", prefix="", compact=True, **kwargs):
        return f"{prefix}{body}\n{estado}"

    monkeypatch.setattr(m, "_build_guide", _build)
    return saved


def test_cached_guide_response_has_no_plan_or_role_markers(hermetic_env, monkeypatch):
    tmp_path = hermetic_env
    key = m._guide_cache_key(TASK, PROJECTS)
    body = (
        "# Guía de implementación — demo-notes\n\n"
        "## Evidencia\n\n"
        "- `src/notas.py:12` prioridad por defecto `media`.\n"
        "- `src/api.py:48` expone `prioridad` en la respuesta.\n\n"
        "<<NOVUS_MEMORIA>><<NOVUS_ESTADO>>listo"
    )
    entry = {"cuerpo": body, "estado": "listo", "rutas": ["src/notas.py", "src/api.py"]}
    m._save_guide_cache(key, entry)
    assert m._read_guide_cache(key)["cuerpo"] == body
    saved = _wire_cache_hit_response(monkeypatch, tmp_path)

    out = asyncio.run(m.analyze_implementation_task(TASK, PROJECTS))
    assert "Guía desde caché" in out
    assert "src/notas.py:12" in out
    assert saved == []  # served from the rescued cache entry, not regenerated

    lowered = out.casefold()
    cached_body = m._read_guide_cache(key)["cuerpo"]
    cached_lowered = cached_body.casefold()
    markers = (
        "planner",
        "executor",
        "planificador",
        "ejecutor",
        "subagent",
        "subagente",
        "delegar",
        "delegación",
        "delegacion",
        "15/5/2",
        "15/5",
        "ticket",
        "p1-a",
    )
    for marker in markers:
        assert marker not in lowered, marker
        assert marker not in cached_lowered, marker
    assert cached_body == entry["cuerpo"]
    assert m._read_guide_cache(key) == entry


def test_warm_subtask_guides_only_warms_queries(hermetic_env, monkeypatch):
    tmp_path = hermetic_env
    calls = []

    async def _spy(q, projects):
        calls.append((q, list(projects)))
        key = m._guide_cache_key(q, list(projects))
        m._save_guide_cache(
            key, {"cuerpo": f"# Guía {q}", "estado": "listo", "rutas": []})

    monkeypatch.setattr(m, "analyze_implementation_task", _spy)

    import orchestrator as orchestrator_module

    def _forbidden(*args, **kwargs):
        raise AssertionError("orchestrator must not be called by guide warming")

    monkeypatch.setattr(orchestrator_module, "register_plan", _forbidden)
    monkeypatch.setattr(orchestrator_module, "update_index", _forbidden)

    queries = ["primera consulta", "segunda consulta"]

    async def _scenario():
        m._warm_subtask_guides("demo-notes", queries)
        tasks = list(m._WARMING)
        assert len(tasks) == 1
        await asyncio.gather(*tasks)
        for _ in range(3):
            await asyncio.sleep(0)
        return len(m._WARMING)

    pending = asyncio.run(_scenario())
    assert pending == 0
    assert not m._WARMING
    assert sorted(calls) == sorted((q, ["demo-notes"]) for q in queries)
    assert len(calls) == len(queries)

    for q in queries:
        key = m._guide_cache_key(q, ["demo-notes"])
        cached = m._read_guide_cache(key)
        assert cached is not None and cached["cuerpo"] == f"# Guía {q}"

    # Only the guides directory received files: no plan/ticket/memory writes.
    written = [
        p.relative_to(tmp_path).parts[0]
        for p in tmp_path.rglob("*")
        if p.is_file()
    ]
    assert written and set(written) == {"guides"}


def test_context_filters_sections_and_symbols_are_live(hermetic_env):
    tmp_path = hermetic_env
    scope = cc.make_local_scope(
        user="alice",
        indexes={"proj": {"stamp": "s1", "generation": 1, "status": "ok"}},
        config={"lang": "es"},
        embeddings={"model": "m1"},
        permissions={"read": True},
        worktree_root=tmp_path / "wt",
        gitdir=tmp_path / "wt" / ".git",
        branch="main",
        dirty="clean",
        memory="disabled",
    )
    cid = cc.save_context(
        query="filtros de contexto",
        params={"k": 1},
        contract_version="c1",
        config_version="v1",
        scope=scope,
        sections={
            "overview": {"content": "sección overview", "citations": ["doc.md:1"]},
            "api": {"content": "sección api", "citations": ["api.py:2"]},
        },
        symbols={
            "compute_context_id": {"content": "def compute(): ...", "citations": ["c.py:3"]},
            "get_context": {"content": "def get(): ...", "citations": ["c.py:4"]},
        },
        citations=["top:1"],
        freshness={"age": 1},
        now=1_000_000.0,
    )
    assert cid is not None

    hit = cc.get_context(
        cid,
        scope,
        sections=["api"],
        symbols=["get_context"],
        now=1_000_001.0,
    )
    assert hit["status"] == "hit"
    assert list(hit["sections"]) == ["api"]
    assert list(hit["symbols"]) == ["get_context"]
    assert "sección api" in hit["content"]
    assert "def get(): ..." in hit["content"]
    assert "overview" not in hit["content"]
    assert "compute_context_id" not in hit["content"]
    assert "doc.md:1" not in hit["citations"]
    assert "api.py:2" in hit["citations"]
    assert "c.py:4" in hit["citations"]

    missing_s = cc.get_context(
        cid, scope, sections=["api", "no-existe"], now=1_000_001.0)
    assert missing_s["status"] == "CACHE_MISS"
    assert missing_s["reason"] == "MISSING_SECTION"
    assert missing_s["missing"] == ["no-existe"]

    missing_y = cc.get_context(
        cid, scope, sections=["api"], symbols=["no-symbol"], now=1_000_001.0)
    assert missing_y["status"] == "CACHE_MISS"
    assert missing_y["reason"] == "MISSING_SYMBOL"
    assert missing_y["missing"] == ["no-symbol"]
