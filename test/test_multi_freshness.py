"""A multi map keeps real freshness alerts visible and never caches them.

The fixtures feed REAL `_run_single` output — with the badge `_freshness_badge`
actually emits — through the real multi path. Only the I/O boundaries (inner
RAG call, local context cache capture, logs, cross-project section) are replaced.
"""
import asyncio
import os
import re
import socket

import pytest

import llm
import novus_config
import novus_context_cache as cc
import novus_mcp as M


# These assertions target the Spanish multi-project notices; the host's
# NOVUS_HOME/config default (EN) must not decide whether they pass. No test here
# needs an EN answer, so pinning ES per test keeps the module deterministic.
@pytest.fixture(autouse=True)
def _spanish_multi_notices(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")


_PROVIDER_KEY_NAMES = (
    "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY",
    "OPENROUTER_API_KEY", "AZURE_OPENAI_API_KEY", "NOVUS_API_KEY",
    "DEEPSEEK_API_KEY", "HF_TOKEN", "OPENCODE_API_KEY", "OPENCODE_API_KEY_2",
    "OPENCODE_API_KEY_3", "NOVUS_EMBED_API_KEY",
)


@pytest.fixture
def offline_guard(monkeypatch, tmp_path):
    """Fail-closed I/O boundary, installed before the code under test runs.

    Provider keys are removed and HOME/NOVUS_HOME point at an empty temporary
    directory. Synthesis, embeddings and network primitives raise instead of
    reaching a provider; the returned counters must stay empty. Only I/O is
    replaced: intent detection, the multi wrapper and `_run_single` stay real.
    """
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NOVUS_HOME", str(home / ".novus-rag"))
    for name in _PROVIDER_KEY_NAMES:
        monkeypatch.delenv(name, raising=False)

    calls = {"synthesis": [], "network": []}

    def blocked(bucket, label):
        def _blocked(*args, _label=label, **kwargs):
            calls[bucket].append(_label)
            raise AssertionError(f"fail-closed: {_label}")
        return _blocked

    for module in (llm, M):
        for name in ("complete", "embed", "embedding", "embeddings", "aembed"):
            if callable(getattr(module, name, None)):
                monkeypatch.setattr(module, name, blocked(
                    "synthesis", f"{module.__name__}.{name}"))
    for name in ("create_connection", "getaddrinfo"):
        monkeypatch.setattr(socket, name, blocked("network", f"socket.{name}"))
    monkeypatch.setattr(socket.socket, "connect", blocked("network", "socket.connect"))

    yield calls

    assert calls["synthesis"] == [], calls["synthesis"]
    assert calls["network"] == [], calls["network"]


# Long, content-like and free of every failure marker: a healthy block.
_LONG_BLOCK = "📂 Bloque arquitectónico de ejemplo con texto suficiente para ser útil. " * 8

_FRESHNESS_MARKERS = (
    "RAG FRESCO", "OTRA RAMA", "STALE", "ANTIGÜEDAD NO JUZGABLE",
    "Esto mide la antigüedad", "índice de hace",
)

_STALE_BADGE = (
    "\n🔴 [STALE — COTEJO LOCAL OBLIGATORIO] Archivos modificados:\n"
    "  ⚠️  uno.py\n"
    "  ⚠️  dos.py\n"
    "  Relee uno.py y dos.py antes de editar.\n"
)
_OTHER_BRANCH_BADGE = (
    "\n🌿 [OTRA RAMA — verificado contra el índice, no contra tu disco]\n"
    "  Estás en 'feature'; esto describe 'main'.\n"
    "  Si ya mergeaste, corré `novus-rag sync` antes de confiar en esto.\n"
)


def _badged_inner(project="alpha"):
    """A realistic single answer: header + the badge `_freshness_badge` emits."""
    return (
        "🚀 [NOVUS RAG - TITAN TURBO | type=architecture | branch=main]"
        + M._freshness_badge(["2026-12-12"], project=project, branch="main")
        + "\n" + _LONG_BLOCK
    )


def _run_multi(monkeypatch, tmp_path, *, cached=None, inners=None,
               projects=("alpha", "beta"), save_result=True, cap=None,
               query="architecture of payments", real_intent=False,
               public=False, cross_section=""):
    """Drive the real multi path with real `_run_single` and only I/O mocked.

    `real_intent=True` leaves `_resolve_intent` untouched so keyword detection
    is the product's own. `public=True` goes through the MCP entrypoint and
    returns its final answer instead of the implementation's raw payload.
    """
    calls = {"save": [], "single": [], "kwargs": [], "cross": []}
    inners = inners if inners is not None else [_badged_inner(p) for p in projects]

    monkeypatch.setattr(M, "_mcp_log", lambda *a, **k: None)
    monkeypatch.setattr(M, "_search_timeout", lambda: None)
    if not real_intent:
        monkeypatch.setattr(M, "_resolve_intent", lambda q, tf: (None, ""))
    monkeypatch.setattr(M, "_index_stamp", lambda p: "stamp")
    monkeypatch.setattr(M, "_CACHE_HIT_THROTTLE_MS", 0)
    monkeypatch.setattr(M, "_await_model", lambda coro, timeout=None: coro)
    monkeypatch.setattr(M, "_semantic_partial_note", lambda project, branch=None: "")
    if cap is not None:
        monkeypatch.setattr(M, "_TOPE_ANALYZE", cap)

    async def fake_inner(query, type_filter, projects, **kwargs):
        idx = len(calls["single"])
        calls["single"].append(projects[0])
        calls["kwargs"].append({
            "map_only": kwargs.get("map_only"),
            "intent": kwargs.get("intent"),
            "multi_block": list(kwargs.get("multi_block") or []),
        })
        return inners[idx]

    async def cross(valid):
        calls["cross"].append(list(valid))
        return cross_section

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", fake_inner)
    monkeypatch.setattr(M, "_build_cross_project_section", cross)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(tmp_path / "context-cache"))
    cc.reset_counters()

    def fake_context_git(args, cwd=None):
        if args[:2] == ["rev-parse", "--show-toplevel"]:
            return f"{tmp_path}\n"
        if args[:2] == ["rev-parse", "--absolute-git-dir"]:
            return f"{tmp_path / '.git'}\n"
        if args[:2] == ["rev-parse", "--git-dir"]:
            return ".git\n"
        if args[:2] == ["rev-parse", "--abbrev-ref"]:
            return "main\n"
        if args[:2] == ["status", "--porcelain"]:
            return ""
        return None

    monkeypatch.setattr(M, "_context_git", fake_context_git)

    if cached is not None:
        _mi, _ = M._resolve_intent(query, "auto")
        _si = _mi if _mi in {"snippets", "deps", "urls", "tables", "gaps"} else None
        req = M._search_cache_request(
            list(projects), query, "auto", mode="multi", intent=_si,
            candidates=None, depth="normal", full=False)
        assert req is not None
        seeded = cc.save_context(
            query=req["query"],
            params=req["params"],
            contract_version=req["contract_version"],
            config_version=req["config_version"],
            scope=req["scope"],
            sections={"answer": {"content": cached, "citations": []}},
            symbols=None,
            citations=[],
        )
        assert seeded is not None

    real_save_context = cc.save_context

    def capture_cache_write(**kwargs):
        if (kwargs.get("scope") or {}).get("layer") == "local":
            section = (kwargs.get("sections") or {}).get("answer") or {}
            calls["save"].append((
                kwargs.get("query"), section.get("content", ""), kwargs.get("params")))
        if not save_result:
            return None
        return real_save_context(**kwargs)

    monkeypatch.setattr(cc, "save_context", capture_cache_write)
    if public:
        monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
        out = asyncio.run(M.search_novus_knowledge(
            query, "auto", list(projects), literal=False))
    else:
        out = asyncio.run(M._search_novus_knowledge_public_impl(
            query, "auto", list(projects)))
    return out, calls


# --- freshness notice: presentation, never a cwd-based guarantee ---

def test_single_project_has_no_multi_notice():
    assert M._freshness_multi_notice(["a"]) == ""


def test_notice_never_claims_a_cwd_verification(monkeypatch, tmp_path):
    here = tmp_path / os.path.basename(os.getcwd())
    here.mkdir()
    monkeypatch.chdir(here)
    out = M._freshness_multi_notice([os.path.basename(os.getcwd()), "other"])
    assert "no verificable" in out
    assert "verificada solo para" not in out


def test_multi_notice_says_freshness_is_not_verifiable():
    assert "no verificable" in M._freshness_multi_notice(["a", "b"])


def test_guide_for_another_repo_says_it_cannot_verify(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert "no verificable" in M._guide_freshness("not-here")


# --- the single guard is untouched; the multi guard reads the original payload ---

def test_single_guard_keeps_previous_head_only_semantics():
    clean = "texto sano " * 60
    # A late failure beyond byte 300 is still cached by the single guard, as
    # before these commits. The multi guard rejects the very same text.
    late = clean + "\n⚠️ [TIMEOUT 5s]"
    assert M._is_cacheable_response(late) is True
    assert M._is_cacheable_multi_payload(late) is False
    # Empty answers and head failures are rejected by both.
    assert M._is_cacheable_response("") is False
    assert M._is_cacheable_response("⚠️ [TIMEOUT 5s] " + "x" * 300) is False


def test_multi_guard_rejects_every_real_freshness_badge():
    clean = "texto sano " * 60
    for late in ("⚠️ [TIMEOUT 5s]", "NO_DATA: sin chunks",
                 "⚠️ cobertura semántica: 60%", "⚠️ [Frescura no verificable]",
                 "omitido por presupuesto", "🔴 [STALE — COTEJO LOCAL]",
                 "🌿 [OTRA RAMA — verificado contra el índice]",
                 M._freshness_badge(["2026-12-12"])):
        assert M._is_cacheable_multi_payload(clean + "\n" + late) is False, late
    # Real badges always carry a freshness claim/caution, so no multi map with
    # a badge can be cached: the fallback keeps caching off instead of taking
    # the risk. A claim-free payload is still accepted.
    assert M._is_cacheable_multi_payload(clean + "\ntexto sano final") is True


# --- the strip belongs to the cache copy only ---

def test_strip_removes_claims_from_a_cache_copy():
    badges = (
        M._freshness_badge(["2026-12-12"], project="alpha", branch="main"),
        _OTHER_BRANCH_BADGE,
        _STALE_BADGE,
        "\n⚠️ [ANTIGÜEDAD NO JUZGABLE — no hay chunks con `indexed_at` legible.]\n",
    )
    for badge in badges:
        cleaned = M._strip_freshness_claims(_LONG_BLOCK + "\n" + badge + "\n" + _LONG_BLOCK)
        assert not any(m in cleaned for m in _FRESHNESS_MARKERS)
        assert "texto suficiente" in cleaned
        assert M._is_cacheable_multi_payload(cleaned) is True


def test_strip_keeps_genuine_failure_markers():
    cleaned = M._strip_freshness_claims(
        _badged_inner("alpha") + "\n⚠️ [TIMEOUT 5s] subquery a 'alpha'")
    assert "⚠️ [TIMEOUT 5s]" in cleaned
    assert M._is_cacheable_multi_payload(cleaned) is False


def test_run_single_keeps_badges_for_multi_callers(monkeypatch):
    """The boundary that used to strip: a real STALE alert must pass through."""
    monkeypatch.setattr(M, "_await_model", lambda coro, timeout=None: coro)
    monkeypatch.setattr(M, "_semantic_partial_note", lambda project, branch=None: "")

    async def fake_inner(query, type_filter, projects, **kwargs):
        return _badged_inner(projects[0]) + _STALE_BADGE

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", fake_inner)
    _proj, out = asyncio.run(M._run_single(
        "q", "auto", "alpha", None, todos=["alpha", "beta"]))
    assert "STALE" in out
    assert "uno.py" in out
    assert M._is_cacheable_multi_payload(out) is False


# --- a truly healthy multi, with real badges, is cached and retrieved ---

def test_real_badges_block_the_save_and_keep_the_alerts_visible(monkeypatch, tmp_path):
    """Fallback: a real badge cannot be proven safe on a later hit, so no map
    is written; the previous behaviour (no cache) is preserved and reported."""
    out, calls = _run_multi(monkeypatch, tmp_path)
    assert calls["single"] == ["alpha", "beta"]
    assert calls["save"] == []
    assert "No cacheado" in out
    assert "save falló" not in out
    assert "RAG FRESCO" in out


def test_delivered_multi_answer_keeps_badges_details_and_the_notice(monkeypatch, tmp_path):
    out, _calls = _run_multi(monkeypatch, tmp_path)
    assert "Frescura multi-proyecto" in out
    assert "no verificable" in out
    assert "RAG FRESCO" in out
    assert "texto suficiente" in out
    assert "No cacheado" in out


def test_attempted_save_failure_is_reported(monkeypatch, tmp_path):
    """A claim-free payload still exercises the real save path, so a failed
    write is distinguished from a guard rejection."""
    out, calls = _run_multi(monkeypatch, tmp_path,
                            inners=[_LONG_BLOCK, _LONG_BLOCK * 2], save_result=False)
    assert len(calls["save"]) == 1
    assert "save falló" in out


def test_claim_free_payload_is_saved_without_claims(monkeypatch, tmp_path):
    out, calls = _run_multi(monkeypatch, tmp_path,
                            inners=[_LONG_BLOCK, _LONG_BLOCK * 2])
    assert len(calls["save"]) == 1
    assert "Cacheado en caché local" in out
    assert re.search(r"context_id: ctx_[0-9a-f]{64}", out)
    _query, content, _params = calls["save"][0]
    assert "PROYECTO: alpha" in content
    assert "PROYECTO: beta" in content
    for marker in _FRESHNESS_MARKERS + ("Frescura multi-proyecto", "💾"):
        assert marker not in content
    assert M._is_cacheable_multi_payload(content) is True


# --- real STALE / OTRA RAMA alerts: visible, with details, and never cached ---

def test_stale_and_other_branch_alerts_stay_visible_and_block_the_save(monkeypatch, tmp_path):
    inners = [_badged_inner("alpha") + _STALE_BADGE,
              _badged_inner("beta") + _OTHER_BRANCH_BADGE]
    out, calls = _run_multi(monkeypatch, tmp_path, inners=inners)
    assert calls["save"] == []
    assert "No cacheado" in out
    assert "save falló" not in out
    for marker in ("🔴 [STALE", "uno.py", "dos.py", "🌿 [OTRA RAMA",
                   "Estás en 'feature'", "novus-rag sync"):
        assert marker in out, marker
    assert "Frescura multi-proyecto" in out


def test_baseline_strip_lost_the_alert_but_the_fixed_flow_keeps_it(monkeypatch, tmp_path):
    """Baseline comparison: the pre-fix strip at the single boundary deleted
    the real alert from what the caller saw; the fixed flow keeps it."""
    raw = _badged_inner("alpha") + _STALE_BADGE
    baseline = M._strip_freshness_claims(raw)
    assert "STALE" not in baseline
    assert "uno.py" not in baseline
    out, calls = _run_multi(monkeypatch, tmp_path,
                            inners=[raw, _badged_inner("beta")])
    assert "STALE" in out
    assert "uno.py" in out
    assert calls["save"] == []


# --- failures, partial coverage and cap are never cached ---

def test_late_timeout_in_a_second_block_blocks_the_save(monkeypatch, tmp_path):
    inners = [_badged_inner("alpha"), _badged_inner("beta") + "\n⚠️ [TIMEOUT 5s] subquery a 'beta'"]
    out, calls = _run_multi(monkeypatch, tmp_path, inners=inners)
    assert calls["save"] == []
    assert "No cacheado" in out
    assert "⚠️ [TIMEOUT 5s]" in out
    assert "save falló" not in out


def test_late_no_data_in_a_second_block_blocks_the_save(monkeypatch, tmp_path):
    inners = [_badged_inner("alpha"), _badged_inner("beta") + "\nNO_DATA: sin chunks suficientes"]
    out, calls = _run_multi(monkeypatch, tmp_path, inners=inners)
    assert calls["save"] == []
    assert "No cacheado" in out
    assert "NO_DATA" in out


def test_partial_coverage_in_one_block_blocks_the_save(monkeypatch, tmp_path):
    inners = [_badged_inner("alpha") + "\n⚠️ cobertura semántica: 60% (3/5 chunks)",
              _badged_inner("beta")]
    out, calls = _run_multi(monkeypatch, tmp_path, inners=inners)
    assert calls["save"] == []
    assert "No cacheado" in out
    assert "cobertura semántica" in out


def test_capped_skeleton_is_not_cached(monkeypatch, tmp_path):
    out, calls = _run_multi(monkeypatch, tmp_path,
                            inners=[_LONG_BLOCK * 12] * 2, cap=3000)
    assert calls["save"] == []
    assert "No cacheado" in out
    assert "save falló" not in out


def test_guard_rejection_reports_no_save_attempt(monkeypatch, tmp_path):
    monkeypatch.setattr(M, "_is_cacheable_multi_payload", lambda result: False)
    out, calls = _run_multi(monkeypatch, tmp_path)
    assert calls["save"] == []
    assert "save falló" not in out
    assert "No cacheado" in out


# --- previous hits ---

def test_cache_hit_skips_subqueries_resave_and_regenerates_notice(monkeypatch, tmp_path):
    out, calls = _run_multi(monkeypatch, tmp_path, cached=_LONG_BLOCK)
    assert calls["single"] == []
    assert calls["save"] == []
    assert "CACHÉ LOCAL" in out
    assert "ENGRAM" not in out
    assert re.search(r"context_id: ctx_[0-9a-f]{64}", out)
    assert "Frescura multi-proyecto" in out
    assert "no verificable" in out


def test_cache_hit_keeps_legacy_alerts(monkeypatch, tmp_path):
    """Old entries saved with per-project badges carry real alerts: a hit
    delivers them verbatim instead of deleting a warning."""
    legacy = _badged_inner("alpha") + _STALE_BADGE + _OTHER_BRANCH_BADGE
    out, calls = _run_multi(monkeypatch, tmp_path, cached=legacy)
    assert calls["single"] == []
    assert calls["save"] == []
    assert "CACHÉ LOCAL" in out
    for marker in ("STALE", "uno.py", "OTRA RAMA", "Estás en 'feature'"):
        assert marker in out, marker
    assert "Frescura multi-proyecto" in out


def test_cached_notice_does_not_depend_on_the_retrieval_worktree(monkeypatch, tmp_path):
    out, _calls = _run_multi(monkeypatch, tmp_path, cached=_LONG_BLOCK)
    assert "no verificable" in out
    assert "verificada solo para" not in out

    here = tmp_path / "alpha"
    here.mkdir()
    out, _calls = _run_multi(monkeypatch, here, cached=_LONG_BLOCK)
    assert "no verificable" in out
    assert "verificada solo para" not in out


def test_multi_cache_tag_changes_with_the_index(monkeypatch):
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "first")
    first = M._engram_cache_tag(["alpha", "beta"], "auto", query="mapa de pagos")
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "second")
    second = M._engram_cache_tag(["alpha", "beta"], "auto", query="mapa de pagos")
    assert first != second
    assert "-idx-first" in first and "-idx-second" in second


# --- a legacy baked claim is dropped on read, never delivered twice ---

_LEGACY_CLAIM_NOTICE_ES = (
    "⚠️ [Frescura multi-proyecto: verificada solo para `alpha` desde este worktree; "
    "los demás proyectos no se pueden verificar aquí. Relee `path:line` antes de editar.]\n\n"
)
_LEGACY_CLAIM_NOTICE_EN = (
    "⚠️ [Multi-project freshness: verified only for `alpha` desde este worktree; "
    "the other projects cannot be verified here. Re-read `path:line` before editing.]\n\n"
)


def _legacy_cached_map(notice):
    """A cached map written before the notice was split out of the payload."""
    return (
        "🌐 [NOVUS RAG MULTI-PROYECTO 11.9.243 | CACHÉ LOCAL | proyectos: alpha, beta]\n"
        + notice
        + "⚙️ Mapa recuperado de la caché local. Sin llamar al RAG.\n"
        + "📂 Proyectos: ['alpha', 'beta']\n\n"
        + _LONG_BLOCK
        + "\n" + _STALE_BADGE + "\n" + _OTHER_BRANCH_BADGE
    )


def test_legacy_hit_drops_the_old_claim_and_regenerates_the_notice(monkeypatch, tmp_path):
    out, calls = _run_multi(monkeypatch, tmp_path,
                            cached=_legacy_cached_map(_LEGACY_CLAIM_NOTICE_ES))
    assert calls["single"] == []
    assert calls["save"] == []
    assert "CACHÉ LOCAL" in out
    assert "Frescura multi-proyecto no verificable desde el servidor" in out
    assert "verificada solo para" not in out
    assert out.count("Frescura multi-proyecto") == 1
    assert "texto suficiente" in out


def test_legacy_hit_keeps_stale_and_other_branch_alerts_with_details(monkeypatch, tmp_path):
    out, _calls = _run_multi(monkeypatch, tmp_path,
                             cached=_legacy_cached_map(_LEGACY_CLAIM_NOTICE_ES))
    for marker in ("🔴 [STALE", "uno.py", "dos.py", "Relee uno.py y dos.py",
                   "🌿 [OTRA RAMA", "Estás en 'feature'", "novus-rag sync"):
        assert marker in out, marker
    assert "verificada solo para" not in out
    assert out.count("Frescura multi-proyecto") == 1
    assert "texto suficiente" in out


def test_legacy_english_claim_is_dropped_on_hit(monkeypatch, tmp_path):
    out, _calls = _run_multi(monkeypatch, tmp_path,
                             cached=_legacy_cached_map(_LEGACY_CLAIM_NOTICE_EN))
    assert "verified only for" not in out
    assert "Multi-project freshness" not in out
    assert "Frescura multi-proyecto no verificable desde el servidor" in out
    assert "texto suficiente" in out


def test_unidentifiable_legacy_marker_turns_the_hit_into_a_miss(monkeypatch, tmp_path):
    truncated = ("⚠️ [Frescura multi-proyecto: verificada solo para `alpha` "
                 "desde este worktree; ...]\n\n")
    out, calls = _run_multi(monkeypatch, tmp_path,
                            cached=_legacy_cached_map(truncated))
    assert calls["single"] == ["alpha", "beta"]
    assert "CACHÉ LOCAL" not in out
    assert "Frescura multi-proyecto" in out


def test_capped_legacy_hit_keeps_the_new_notice_and_loses_the_old_claim(monkeypatch, tmp_path):
    cached = _legacy_cached_map(_LEGACY_CLAIM_NOTICE_ES).replace(
        _LONG_BLOCK, _LONG_BLOCK * 2)
    out, _calls = _run_multi(monkeypatch, tmp_path, cached=cached, cap=2000)
    assert "CACHÉ LOCAL" in out
    assert "verificada solo para" not in out
    assert out.count("Frescura multi-proyecto") == 1
    assert any(note in out for note in ("acotado", "acotada", "omitido"))
    assert len(out.encode("utf-8")) <= 2000


# --- P1.5: compact intent detection reaches the FINAL public multi answer ---

_CROSS_SENTINEL = "🚧 [SECCIÓN CROSS-PROJECT SIMULADA — sólo en MAPA]"


def _canned_snippet_inner(project):
    """Canned single answer. The SNIPPETS section is injected by this mock.

    The same body is used for the compact and MAPA cases, so a SNIPPETS header
    in MAPA output only proves the mock was passed through — never that MAPA
    promises snippets.
    """
    return (
        "🚀 [NOVUS RAG - TITAN TURBO | type=code | branch=main]\n"
        f"### 📦 SNIPPETS — {project}\n"
        f"FILE: src/{project}/handler.ts (Line 42)\n"
        f"export function handle{project.title()}() {{ return 1; }}\n"
        f"Evidence: src/{project}/handler.ts:42\n"
    )


def test_compact_intent_reaches_the_public_multi_answer(
        monkeypatch, tmp_path, offline_guard):
    """Real `_resolve_intent` + real `_run_single`, I/O boundaries mocked only."""
    out, calls = _run_multi(
        monkeypatch, tmp_path,
        query="snippets of error handling in alpha and beta",
        inners=[_canned_snippet_inner(p) for p in ("alpha", "beta")],
        real_intent=True, public=True, cross_section=_CROSS_SENTINEL,
    )
    assert calls["single"] == ["alpha", "beta"]
    assert calls["kwargs"] == [
        {"map_only": False, "intent": "snippets", "multi_block": ["alpha", "beta"]},
        {"map_only": False, "intent": "snippets", "multi_block": ["alpha", "beta"]},
    ]
    assert "mode=intent=snippets" in out
    assert "⚙️ Modo: intent=snippets" in out
    assert "sin keyword de intent compacto" in out
    assert out.count("📂 PROYECTO:") == 2
    assert out.count("### 📦 SNIPPETS") == 2
    for project in ("alpha", "beta"):
        assert f"📂 PROYECTO: {project}" in out
        assert f"src/{project}/handler.ts:42" in out
        assert f"handle{project.title()}" in out
    assert calls["cross"] == []
    assert _CROSS_SENTINEL not in out
    assert offline_guard["synthesis"] == [], offline_guard["synthesis"]
    assert offline_guard["network"] == [], offline_guard["network"]


def test_mapa_contrast_uses_map_kwargs_and_keeps_cross_section(
        monkeypatch, tmp_path, offline_guard):
    """Same canned bodies: MAPA wiring differs, no snippet promise is inferred."""
    canned = [_canned_snippet_inner(p) for p in ("alpha", "beta")]
    out, calls = _run_multi(
        monkeypatch, tmp_path,
        query="architecture of payments in alpha and beta",
        inners=canned, real_intent=True, public=True,
        cross_section=_CROSS_SENTINEL,
    )
    assert calls["single"] == ["alpha", "beta"]
    assert [c["map_only"] for c in calls["kwargs"]] == [True, True]
    assert [c["intent"] for c in calls["kwargs"]] == [None, None]
    assert all(c["multi_block"] == ["alpha", "beta"] for c in calls["kwargs"])
    assert "mode=MAPA" in out
    assert "⚙️ Modo: MAPA arquitectónico (sin snippets)" in out
    assert calls["cross"] == [["alpha", "beta"]]
    assert _CROSS_SENTINEL in out
    # The header is from the mock in BOTH cases; only the product's mode line
    # says MAPA carries no snippets. No semantic filtering is credited here.
    assert all("### 📦 SNIPPETS" in inner for inner in canned)
    assert "### 📦 SNIPPETS" in out
    assert offline_guard["synthesis"] == [], offline_guard["synthesis"]
    assert offline_guard["network"] == [], offline_guard["network"]
