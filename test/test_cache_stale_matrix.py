"""Matriz Fase 10 — worktrees, caché obsoleta y fallos de caché (hermético).

Reutiliza ``novus_context_cache`` con ámbitos y reloj inyectados; nunca toca el
HOME real, la red ni Engram. Cada fila de la matriz de Fase 10 tiene aquí su
prueba de integración concreta (ver ``bench/evidence/mcp-neutral/phase-10/matrix.json``).
"""
from __future__ import annotations

import asyncio
import errno
import json
import os

import pytest

import novus_context_cache as cc
import novus_mcp as M


@pytest.fixture(autouse=True)
def _hermetic_cache(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(tmp_path / "cache"))
    cc.reset_counters()
    yield tmp_path
    cc.reset_counters()


def _indexes(stamp="s1", generation=1, status="ok", name="proj"):
    return {
        name: {
            "stamp": stamp,
            "generation": generation,
            "status": status,
            "date": "2026-01-01",
        }
    }


def _local_scope(tmp_path, **overrides):
    params = {
        "user": "alice",
        "indexes": _indexes(),
        "config": {"lang": "es"},
        "embeddings": {"model": "m1"},
        "permissions": {"read": True},
        "worktree_root": tmp_path / "wt1",
        "gitdir": tmp_path / "wt1" / ".git",
        "branch": "main",
        "dirty": "clean",
        "memory": "disabled",
    }
    params.update(overrides)
    return cc.make_local_scope(**params)


def _common_scope(tmp_path, worktree=None, **overrides):
    params = {
        "user": "alice",
        "repo_id": "repo-1",
        "indexes": _indexes(),
        "config": {"lang": "es"},
        "embeddings": {"model": "m1"},
        "permissions": {"read": True},
        "authorized_worktrees": [tmp_path / "wt1", tmp_path / "wt2"],
        "worktree_root": tmp_path / "wt1" if worktree is None else worktree,
    }
    params.update(overrides)
    return cc.make_common_scope(**params)


def _save(scope, **overrides):
    params = {
        "query": "que hace esto",
        "params": {"k": 1},
        "contract_version": "c1",
        "config_version": "v1",
        "scope": scope,
        "sections": {
            "answer": {"content": "evidencia local", "citations": ["src/a.py:1"]},
            "extra": {"content": "segunda parte", "citations": ["src/b.py:2"]},
        },
        "symbols": {"foo": {"content": "def foo(): return 1", "citations": ["src/a.py:1"]}},
        "citations": ["src/a.py:1"],
        "freshness": {"age": 1},
    }
    params.update(overrides)
    return cc.save_context(**params)


def _reason(cid, scope, now=1_000_001.0):
    res = cc.get_context(cid, scope, now=now)
    return "hit" if res["status"] == "hit" else res["reason"]


def test_worktrees_autorizados_reutilizan_evidencia_comun_y_aislan_lo_local(tmp_path):
    common1 = _common_scope(tmp_path, tmp_path / "wt1")
    common2 = _common_scope(tmp_path, tmp_path / "wt2")
    for local_only in ("worktree_root", "branch", "dirty", "memory", "gitdir"):
        assert local_only not in common1
    assert cc.scope_fingerprint(common1) == cc.scope_fingerprint(common2)
    cid = _save(common1, sections={"answer": {"content": "inmutable", "citations": ["x:1"]}})
    assert cid
    assert _reason(cid, common2) == "hit"

    with pytest.raises(PermissionError):
        _common_scope(tmp_path, tmp_path / "wt-unauthorized")
    for kwargs in (
        {"authorized_worktrees": []},
        {"authorized_worktrees": None},
        {"worktree_root": None},
    ):
        with pytest.raises(ValueError, match="scope_unproven"):
            _common_scope(tmp_path, **kwargs)

    local = _local_scope(tmp_path)
    cid_local = _save(local)
    assert cid_local and cid_local != cid
    assert _reason(cid_local, _common_scope(tmp_path)) == "SCOPE_MISMATCH"
    assert _reason(cid, local) == "SCOPE_MISMATCH"
    for change, expected in (
        ({"worktree_root": tmp_path / "wt3"}, "SCOPE_MISMATCH"),
        ({"gitdir": tmp_path / "wt1" / "othergit"}, "SCOPE_MISMATCH"),
        ({"branch": "dev"}, "SCOPE_MISMATCH"),
        ({"dirty": "hash-dirty"}, "SCOPE_MISMATCH"),
        ({"memory": "memhash"}, "MEMORY_CHANGED"),
        ({"permissions": {"read": False}}, "SCOPE_MISMATCH"),
    ):
        other = _local_scope(tmp_path, **change)
        assert _reason(cid_local, other) == expected
        assert _save(other) != cid_local


def test_cambio_indice_parcial_o_error_en_cualquier_proyecto(tmp_path):
    two = _indexes(stamp="s1", name="alpha")
    two.update(_indexes(stamp="s1", name="beta"))
    scope = _local_scope(tmp_path, indexes=two)
    cid = _save(scope)
    assert _reason(cid, scope) == "hit"

    changed = _indexes(stamp="s1", name="alpha")
    changed.update(_indexes(stamp="s2", name="beta"))
    res = cc.get_context(cid, _local_scope(tmp_path, indexes=changed), now=1_000_001.0)
    assert res["status"] == "CACHE_MISS" and res["reason"] == "INDEX_CHANGED"
    assert "beta" in res["missing"]

    for status in ("partial", "error"):
        bad = _indexes(stamp="s1", name="alpha")
        bad.update(_indexes(stamp="s1", status=status, name="beta"))
        saved = _save(_local_scope(tmp_path, indexes=bad), query=f"q-{status}")
        assert saved is None
        res = cc.get_context(cid, _local_scope(tmp_path, indexes=bad), now=1_000_001.0)
        assert res["reason"] == "INDEX_INCOMPLETE"
        assert "beta" in res["missing"]

    # Una entrada guardada que después queda parcial tampoco se sirve.
    path = cc._entry_path(cid)
    with open(path, encoding="utf-8") as fh:
        record = json.loads(fh.read())
    record["indexes"]["alpha"]["status"] = "partial"
    record["scope"]["indexes"]["alpha"]["status"] = "partial"
    record["scope_fingerprint"] = cc.scope_fingerprint(record["scope"])
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(record, fh)
    assert cc.get_context(cid, scope, now=1_000_001.0)["reason"] == "INDEX_INCOMPLETE"


def test_cambio_rama_config_memoria_tras_crear_contexto(tmp_path):
    scope = _local_scope(tmp_path)
    cid = _save(scope)
    assert _reason(cid, _local_scope(tmp_path, branch="dev")) == "SCOPE_MISMATCH"
    assert _reason(cid, _local_scope(tmp_path, config={"lang": "en"})) == "CONFIG_CHANGED"
    assert _reason(cid, _local_scope(tmp_path, embeddings={"model": "m2"})) == "CONFIG_CHANGED"
    assert _reason(cid, _local_scope(tmp_path, memory="memhash")) == "MEMORY_CHANGED"
    # No se publica nada nuevo durante un miss.
    created_before = cc.counters()["created"]
    cc.get_context(cid, _local_scope(tmp_path, branch="dev"), now=1_000_001.0)
    assert cc.counters()["created"] == created_before


def test_cache_antigua_sin_prueba_o_ambito_invalido_da_scope_unproven_o_mismatch(tmp_path):
    scope = _local_scope(tmp_path)
    cid = _save(scope)
    unproven = dict(scope)
    unproven["layer"] = "unknown"
    assert cc.get_context(cid, unproven, now=1_000_001.0)["reason"] == "SCOPE_UNPROVEN"
    common_no_proof = {
        "layer": "common",
        "user": "alice",
        "repo_id": "r",
        "indexes": _indexes(),
        "config": {},
        "embeddings": {},
        "permissions": {},
    }
    assert cc.get_context(cid, common_no_proof, now=1_000_001.0)["reason"] == "SCOPE_UNPROVEN"
    common = _common_scope(tmp_path)
    assert cc.get_context(cid, common, now=1_000_001.0)["reason"] == "SCOPE_MISMATCH"
    only_one = _common_scope(tmp_path, authorized_worktrees=[tmp_path / "wt1"])
    cid_common = _save(_common_scope(tmp_path))
    assert cc.get_context(cid_common, only_one, now=1_000_001.0)["reason"] == "SCOPE_MISMATCH"


def test_ttl_expirado_y_filtros_max_tokens_estrictos(tmp_path):
    scope = _local_scope(tmp_path)
    cid = _save(scope, ttl_hours=1, now=1_000_000.0)
    expired = cc.get_context(cid, scope, now=1_000_000.0 + 3601)
    assert expired["status"] == "CACHE_MISS" and expired["reason"] == "EXPIRED"
    assert not os.path.exists(cc._entry_path(cid))

    cid2 = _save(scope, query="filtros", sections={
        "tiny": {"content": "short", "citations": ["t:1"]},
        "huge": {"content": "x" * 2000, "citations": ["h:1"]},
    }, symbols={})
    hit = cc.get_context(cid2, scope, sections=["tiny"], now=1_000_001.0)
    assert hit["status"] == "hit" and set(hit["sections"]) == {"tiny"}
    miss = cc.get_context(cid2, scope, sections=["nope"], now=1_000_001.0)
    assert miss["reason"] == "MISSING_SECTION" and miss["missing"] == ["nope"]
    budget = 220
    partial = cc.get_context(cid2, scope, max_tokens=budget, now=1_000_001.0)
    assert partial["status"] == "hit" and partial["truncated"] is True
    assert "huge" in partial["omitted"]
    serialized = json.dumps(partial, ensure_ascii=False, sort_keys=True)
    assert cc.estimate_tokens(serialized) <= budget
    too_small = cc.get_context(cid2, scope, max_tokens=5, now=1_001_000.0)
    if too_small["status"] == "hit":
        assert too_small["tokens"] <= 5 and too_small["truncated"] is True
        assert "huge" in too_small["omitted"]
    else:
        assert too_small["reason"] == "BUDGET_TOO_SMALL"


def test_get_cached_context_mcp_respeta_presupuesto_y_fallos_sin_trabajo_implicito(
    tmp_path, monkeypatch
):
    scope = _local_scope(tmp_path)
    monkeypatch.setattr(M, "_context_runtime_scope", lambda projects, **_kw: scope)
    cid = _save(scope)
    assert cid
    hit = json.loads(asyncio.run(M.get_cached_context(cid)))
    assert hit["status"] == "hit" and hit["context_id"] == cid
    filtered = json.loads(asyncio.run(M.get_cached_context(cid, sections=["answer"])))
    assert set(filtered["sections"]) == {"answer"}
    partial = json.loads(asyncio.run(M.get_cached_context(cid, max_tokens=120)))
    if partial["status"] == "hit":
        assert cc.estimate_tokens(json.dumps(partial, ensure_ascii=False, sort_keys=True)) <= 120
    else:
        assert partial["reason"] == "BUDGET_TOO_SMALL"

    def boom(*_a, **_k):
        raise AssertionError("CACHE_MISS no debe ejecutar trabajo implícito")

    monkeypatch.setattr(M, "_get_table", boom)
    monkeypatch.setattr(M.llm, "complete", boom)
    monkeypatch.setattr(M, "get_embedding_async", boom)
    monkeypatch.setattr(M, "_task_memory", boom)
    for call in (
        lambda: M.get_cached_context(cid, sections=["missing"]),
        lambda: M.get_cached_context("ctx_" + "0" * 64),
    ):
        res = json.loads(asyncio.run(call()))
        assert res["status"] == "CACHE_MISS"
    with pytest.raises(ValueError, match="MIN_RESPONSE_TOKENS"):
        asyncio.run(M.get_cached_context(cid, max_tokens=1))


def test_fallos_cuota_permiso_corrupto_y_lock_huerfano_no_dejan_temporales(tmp_path,
                                                                        monkeypatch):
    scope = _local_scope(tmp_path)
    cid = _save(scope)
    assert cid
    cache_dir = cc.cache_dir()
    assert not [n for n in os.listdir(cache_dir) if n.startswith(".tmp-")]

    # Cuota agotada durante replace.
    original_replace = os.replace

    def full(src, dst):
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(os, "replace", full)
    assert _save(scope, query="cuota") is None
    monkeypatch.setattr(os, "replace", original_replace)
    assert cc.counters()["quota_error"] >= 1
    assert _reason(cid, scope) == "hit"

    # Permiso insuficiente al abrir el temporal.
    original_fdopen = os.fdopen

    def denied(*_a, **_k):
        raise PermissionError(errno.EACCES, "denied")

    monkeypatch.setattr(os, "fdopen", denied)
    assert _save(scope, query="permiso") is None
    monkeypatch.setattr(os, "fdopen", original_fdopen)
    assert cc.counters()["permission_error"] >= 1

    # Archivo corrupto: CACHE_MISS explícito, sin excepción.
    corrupt_id = "ctx_" + "a" * 64
    with open(cc._entry_path(corrupt_id), "w", encoding="utf-8") as fh:
        fh.write("{not json")
    res = cc.get_context(corrupt_id, scope, now=1_000_001.0)
    assert res["status"] == "CACHE_MISS" and res["reason"] == "CORRUPT_ENTRY"

    # Lectura concurrente sin permiso: CACHE_MISS con base, no rompe la búsqueda.
    cid_perm = _save(scope, query="lectura-sin-permiso")
    os.chmod(cc._entry_path(cid_perm), 0)
    try:
        denied_res = cc.get_context(cid_perm, scope, now=1_000_001.0)
    finally:
        os.chmod(cc._entry_path(cid_perm), 0o600)
    assert denied_res["status"] == "CACHE_MISS"

    # Lock huérfano (contenido corrupto/PID muerto) se recupera y se elimina.
    os.makedirs(cc._locks_dir(), exist_ok=True)
    orphan = cc._lock_path("orphan-key")
    with open(orphan, "w", encoding="utf-8") as fh:
        fh.write("{bad json")
    with cc.acquire_cache_lock("orphan-key", timeout=1.0) as _:
        pass
    assert not os.path.exists(orphan)
    assert not [n for n in os.listdir(cache_dir) if n.startswith(".tmp-")]
    assert _reason(cid, scope) == "hit"

    # La búsqueda principal sigue respondiendo aunque la caché local falle.
    async def inner(*_a, **_k):
        return "evidencia principal suficiente " * 8

    async def indexed():
        return ["proj"]

    async def note(*_a, **_k):
        return ""

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", inner)
    monkeypatch.setattr(M, "_indexed_project_names", indexed)
    monkeypatch.setattr(M, "_language_search_note", note)
    monkeypatch.setattr(M, "_resolve_intent", lambda q, tf: (None, ""))
    monkeypatch.setattr(cc, "get_context", lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("cache broken")))
    monkeypatch.setattr(cc, "save_context", lambda **k: (_ for _ in ()).throw(
        OSError("disk full")))
    out = asyncio.run(M._search_novus_knowledge_public_impl("consulta", "auto", ["proj"]))
    assert "evidencia principal suficiente" in out


def test_revision_siempre_local_fresca_y_rechaza_symlink_fuera_de_raiz(tmp_path, monkeypatch):
    root = tmp_path / "worktree"
    root.mkdir()
    target = root / "app.py"
    target.write_text("x = 1\n", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("SECRET\n", encoding="utf-8")
    (root / "escape.txt").symlink_to(outside)

    assert cc.validate_review_paths(root, ["app.py"]) == ["app.py"]
    with pytest.raises(ValueError):
        cc.validate_review_paths(root, ["escape.txt"])
    with pytest.raises(ValueError):
        cc.validate_review_paths(root, ["../outside.txt"])

    import qa_review
    import task_resolver

    seen = {"task": [], "verify": 0}
    monkeypatch.chdir(root)
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_changed_lines", lambda *a, **k: {1})

    def task_revisar(table, proj, archivos):
        seen["task"].append(dict(archivos))
        return ["- ✅ sin hallazgos"]

    monkeypatch.setattr(task_resolver, "revisar", task_revisar)
    monkeypatch.setattr(qa_review, "revisar", lambda root_, archivos: [])

    async def verify_ok(path):
        seen["verify"] += 1
        return "[VERIFY_OK]"

    monkeypatch.setattr(M, "verify_file", verify_ok)
    first = asyncio.run(M.review_change(["app.py"], project="proj"))
    target.write_text("x = 2\n", encoding="utf-8")
    second = asyncio.run(M.review_change(["app.py"], project="proj"))
    assert "[VERIFY_OK]" in first and "[VERIFY_OK]" in second
    assert seen["verify"] == 2
    assert seen["task"][0]["app.py"].strip() == "x = 1"
    assert seen["task"][1]["app.py"].strip() == "x = 2"

    escaped = asyncio.run(M.review_change(["escape.txt"], project="proj"))
    assert "escapes" in escaped or "fuera" in escaped
    assert "SECRET" not in escaped
    assert seen["verify"] == 2
