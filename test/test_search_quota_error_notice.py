"""A provider 429 must not surface raw JSON in a search_novus_knowledge answer.

Offline reproduction: the embedding provider is replaced by fakes that raise
the three observed shapes (quota, rate, timeout). No index, no network, no LLM
and no reindex: the failure is injected at the provider boundary of the inner
search flow and the final user-facing string is asserted.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config
import novus_mcp as M

RAW_JSON = (
    "Error code: 429 - {'type': 'error', 'error': {'type': 'GoUsageLimitError', "
    "'message': 'OpenCode Go usage limit reached (weekly, resets in 1d 7h). "
    "Turn on Use balance at https://opencode.ai/console/org_SECRET/go?use_balance=1'}, "
    "'metadata': {'workspace': 'org_SECRET', 'limitName': 'weekly'}}"
)


class _ProviderError(RuntimeError):
    def __init__(self, message, *, status_code=None, headers=None):
        super().__init__(message)
        self.status_code = status_code
        self.headers = headers or {}


FAILURES = [
    ("quota", _ProviderError(RAW_JSON, status_code=429)),
    ("rate", _ProviderError(
        "Error code: 429 - {'error': 'rate_limit', 'Retry-After': '3'}",
        status_code=429, headers={"Retry-After": "3"})),
    ("timeout", TimeoutError("timed out after 60s: " + RAW_JSON)),
]


class _Query:
    def where(self, *_args):
        return self

    def select(self, *_args):
        return self

    def limit(self, *_args):
        return self

    def list_to(self):
        return []

    to_list = list_to

    def to_arrow(self):
        return self

    def to_pylist(self):
        return []


class _Table:
    def count_rows(self, _where=""):
        return 1

    def search(self):
        return _Query()

    @property
    def schema(self):
        return ["path", "text", "type", "project", "branch", "indexed_at"]


@pytest.fixture(autouse=True)
def _offline(tmp_path, monkeypatch):
    monkeypatch.setattr(novus_config, "USER_DIR", str(tmp_path / ".novus-rag"))
    monkeypatch.setattr(M, "_get_table", lambda: _Table())
    monkeypatch.setattr(M, "_get_current_branch", lambda: "main")

    async def _branch(_project):
        return "main"

    monkeypatch.setattr(M, "_latest_branch", _branch)
    M._lancedb_cache.clear()
    M._summarizer_cache.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["es", "en"])
@pytest.mark.parametrize("failure", FAILURES, ids=[name for name, _ in FAILURES])
async def test_provider_failure_is_reported_without_raw_details(language, failure, monkeypatch):
    name, error = failure
    monkeypatch.setattr(M, "_language_output", lambda: language)

    async def _failing_embedding(_query):
        raise error

    monkeypatch.setattr(M, "get_embedding_async", _failing_embedding)

    out = await M._search_novus_knowledge_inner("orders create", "code")

    # The probe marker is a contract: eval_rag/novus_probes reject answers that
    # carry it. Keep it literal in both languages, localize only the prose.
    assert out.startswith("⚠️ Error Crítico en modo Turbo")
    for raw in ("GoUsageLimitError", "opencode.ai", "org_SECRET", "weekly",
                "429", "Retry-After", "metadata", "'type':", "timed out after 60s"):
        assert raw not in out, (name, language, raw, out)
    # No cause is claimed: the failure is reported, evidence is not invented.
    for invented in ("cuota agotada", "quota exhausted", "rate limit", "timeout"):
        assert invented not in out, (name, language, invented, out)
    expected = ("No se generó evidencia" if language == "es"
                else "No evidence was generated")
    assert expected in out


@pytest.mark.asyncio
async def test_successful_path_is_unchanged(monkeypatch):
    """Sanitizing the error path must not alter a normal, evidence-bearing answer."""
    monkeypatch.setattr(M, "_language_output", lambda: "es")

    async def _emb(_query):
        return [0.0], True

    async def _search(*_args, **_kwargs):
        return []

    async def _complete(*_args, **_kwargs):
        return type("R", (), {"text": "### 🗄️ TABLAS\n`public.orders`", "completion_tokens": 1,
                              "finish_reason": "stop"})()

    monkeypatch.setattr(M, "get_embedding_async", _emb)
    monkeypatch.setattr(M, "_search_lancedb", _search)
    monkeypatch.setattr(M.llm, "complete", _complete)

    out = await M._search_novus_knowledge_inner("tables of orders", "code")
    assert "Error Crítico" not in out
    assert "NOVUS RAG" in out


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["es", "en"])
@pytest.mark.parametrize("failure", FAILURES, ids=[name for name, _ in FAILURES])
async def test_error_log_carries_only_a_safe_kind(language, failure, monkeypatch):
    """The turbo handler keeps a useful kind but never the upstream body."""
    name, error = failure
    monkeypatch.setattr(M, "_language_output", lambda: language)

    async def _failing_embedding(_query):
        raise error

    monkeypatch.setattr(M, "get_embedding_async", _failing_embedding)
    logs = []
    monkeypatch.setattr(M, "_mcp_log", logs.append)

    await M._search_novus_knowledge_inner("orders create", "code")

    critical = [line for line in logs if "SEARCH_CRITICAL" in line]
    assert critical, logs
    for line in logs:
        for secret in ("GoUsageLimitError", "opencode.ai", "org_SECRET",
                       "weekly", "Retry-After", "Traceback", "429"):
            assert secret not in line, (name, language, secret, line)
    expected = {"quota": "kind=quota", "rate": "kind=rate",
                "timeout": "kind=timeout"}[name]
    assert expected in critical[0], (name, critical)


@pytest.mark.parametrize("error, kind", [
    (_ProviderError(RAW_JSON, status_code=429), "kind=quota"),
    (_ProviderError("Error code: 429 - rate_limit", status_code=429), "kind=rate"),
    (TimeoutError("timed out after 60s: " + RAW_JSON), "kind=timeout"),
])
def test_failure_signature_classifies_without_secrets(error, kind):
    signature = M._safe_failure_signature(error)
    assert kind in signature
    for secret in ("opencode.ai", "org_SECRET", "GoUsageLimitError", "429", "Traceback"):
        assert secret not in signature


def test_failure_signature_omits_unreliable_kind():
    signature = M._safe_failure_signature(RuntimeError("opaque provider failure"))
    assert signature == "RuntimeError"
    assert "kind=" not in signature


@pytest.mark.parametrize("language", ["es", "en"])
def test_failure_notice_never_claims_retained_literal_evidence(language, monkeypatch):
    """The summarizer cannot know the render: intent=tables may discard rows."""
    monkeypatch.setattr(M, "_language_output", lambda: language)
    out = M._failure_notice("Error Summarizer", evidence_retained=True)
    if language == "es":
        assert "el resumen no se generó" in out
        assert "se conserva" not in out
        assert "evidencia literal" not in out
        assert "No se generó evidencia" not in out
        assert "query más específica" in out
    else:
        assert "the summary was not generated" in out
        assert "retained" not in out
        assert "literal evidence" not in out
        assert "No evidence was generated" not in out
        assert "more specific query" in out


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["es", "en"])
async def test_summarizer_failure_keeps_real_literal_evidence(language, monkeypatch):
    """A failed summarizer still delivers the literal code chunk (partial evidence)."""
    monkeypatch.setattr(M, "_language_output", lambda: language)
    monkeypatch.setattr(M, "_validate_answer_files", lambda *_a: ([], [], False, [], ""))

    async def _fail_complete(*_args, **_kwargs):
        raise M.llm.LLMUnavailableError(RAW_JSON, status_code=429)

    async def _emb(_query):
        return [0.0], True

    literal = (
        "FILE: novus_mcp.py (Line 701)\n"
        "def _failure_notice(prefix: str) -> str:\n"
        "    return 'honest'"
    )

    async def _search(*_args, **_kwargs):
        return [{"path": "novus_mcp.py", "type": "code", "project": "synthetic-project",
                 "text": literal}]

    monkeypatch.setattr(M.llm, "complete", _fail_complete)
    monkeypatch.setattr(M, "get_embedding_async", _emb)
    monkeypatch.setattr(M, "_search_lancedb", _search)
    logs = []
    monkeypatch.setattr(M, "_mcp_log", logs.append)

    out = await M._search_novus_knowledge_inner(
        "snippet of _failure_notice", "code", intent="snippets")

    if language == "es":
        assert "el resumen no se generó" in out
        assert "evidencia literal" not in out  # no unverifiable claim
        assert "No se generó evidencia" not in out
    else:
        assert "the summary was not generated" in out
        assert "literal evidence" not in out  # no unverifiable claim
        assert "No evidence was generated" not in out
    # Real partial evidence from the index is still in the answer.
    assert "novus_mcp.py:701" in out
    assert "return 'honest'" in out
    for secret in ("GoUsageLimitError", "opencode.ai", "org_SECRET", "Traceback"):
        assert secret not in out
    assert any("SUMMARIZER_SIN_LLM" in line and "kind=quota" in line for line in logs)
    for line in logs:
        assert "GoUsageLimitError" not in line
        assert "Traceback" not in line


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["es", "en"])
@pytest.mark.parametrize("scope", ["single", "multi"])
async def test_public_handlers_sanitize_unescaped_provider_errors(language, scope, monkeypatch):
    """An error escaping to the single/multi handler is logged without its body."""
    monkeypatch.setattr(M, "_language_output", lambda: language)
    error = _ProviderError(RAW_JSON, status_code=429)

    async def _raise(awaitable, *_args, **_kwargs):
        close = getattr(awaitable, "close", None)
        if close is not None:
            close()
        raise error

    monkeypatch.setattr(M, "_await_model", _raise)
    logs = []
    monkeypatch.setattr(M, "_mcp_log", logs.append)

    projects = ["a", "b"] if scope == "multi" else None
    out = await M._search_novus_knowledge_public_impl("orders create", "code", projects)

    prefix = "Error Crítico multi" if scope == "multi" else "Error Crítico"
    assert out.startswith(f"⚠️ {prefix}")
    for secret in ("GoUsageLimitError", "opencode.ai", "org_SECRET", "Traceback", "429"):
        assert secret not in out
        assert all(secret not in line for line in logs)
    tagged = [line for line in logs
              if line.startswith(("ERROR multi ", "ERROR query="))]
    assert tagged, logs
    assert "kind=quota" in tagged[0]
    assert "query=" in tagged[0] and "dt=" in tagged[0]


# --- Regression: truthful wording + canonical cause (intent=tables) ---------

QUOTA_TIMEOUT = M.llm.LLMUnavailableError(RAW_JSON, status_code=429, cause="timeout")

REAL_TABLE_ROW = {
    "path": "migrations/001_orders.sql",
    "type": "db_impact",
    "project": "synthetic-project",
    "branch": "main",
    "indexed_at": "2026-12-12 00:00:00",
    "text": ("DB_IMPACT: createOrder tables=[public.orders] ops=[INSERT]\n"
             "CREATE TABLE public.orders (id TEXT PRIMARY KEY, total INT);"),
}

SECRETS = ("GoUsageLimitError", "opencode.ai", "org_SECRET", "weekly",
           "429", "Retry-After", "usage limit", "Traceback")


@pytest.mark.parametrize("cause, kind", [
    ("timeout", "timeout"),
    ("rate", "rate"),
    ("quota", "quota"),
])
def test_failure_signature_honors_canonical_cause(cause, kind):
    """`cause` is recorded from the SDK class/status: it wins over the body."""
    error = M.llm.LLMUnavailableError(RAW_JSON, status_code=429, cause=cause)
    assert M._safe_failure_signature(error) == f"LLMUnavailableError kind={kind}"
    for secret in ("opencode.ai", "org_SECRET", "GoUsageLimitError", "429"):
        assert secret not in M._safe_failure_signature(error)


def test_failure_signature_keeps_body_fallback_without_canonical_cause():
    """Body parsing still classifies legacy errors that carry no `cause`."""
    signature = M._safe_failure_signature(_ProviderError(RAW_JSON, status_code=429))
    assert signature == "_ProviderError kind=quota"


def test_failure_signature_detects_wrapped_timeout_with_quota_body():
    """A timeout wrapped in a quota-looking error is reported as a timeout."""
    try:
        try:
            raise TimeoutError("timed out after 60s")
        except TimeoutError as exc:
            raise M.llm.LLMUnavailableError(RAW_JSON, status_code=429) from exc
    except M.llm.LLMUnavailableError as error:
        signature = M._safe_failure_signature(error)
    assert signature == "LLMUnavailableError kind=timeout"
    assert "kind=quota" not in signature
    for secret in ("opencode.ai", "org_SECRET", "429", "Traceback"):
        assert secret not in signature


def test_failure_signature_detects_reason_wrapped_timeout():
    error = M.llm.LLMUnavailableError(RAW_JSON, status_code=429)
    error.reason = TimeoutError("timed out")
    assert M._safe_failure_signature(error) == "LLMUnavailableError kind=timeout"


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["es", "en"])
@pytest.mark.parametrize("rows", [[], [REAL_TABLE_ROW]], ids=["zero-rows", "table-row"])
async def test_tables_failure_never_claims_retained_literal_evidence(
        language, rows, monkeypatch):
    """intent=tables with discarded/zero rows still gets a true notice and kind."""
    monkeypatch.setattr(M, "_language_output", lambda: language)
    monkeypatch.setattr(M, "_validate_answer_files", lambda *_a: ([], [], False, [], ""))

    async def _failing_complete(*_args, **_kwargs):
        raise QUOTA_TIMEOUT

    async def _emb(_query):
        return [0.0], True

    async def _search(*_args, **_kwargs):
        return list(rows)

    monkeypatch.setattr(M.llm, "complete", _failing_complete)
    monkeypatch.setattr(M, "get_embedding_async", _emb)
    monkeypatch.setattr(M, "_search_lancedb", _search)
    logs = []
    monkeypatch.setattr(M, "_mcp_log", logs.append)

    out = await M._search_novus_knowledge_inner(
        "tables of orders", "auto", intent="tables")

    # Marker survives: the assembly special-case keys on this exact prefix.
    assert "Summarizer sin LLM" in out
    if language == "es":
        assert "el resumen no se generó" in out
        assert "evidencia literal" not in out
        assert "No se generó evidencia" not in out
    else:
        assert "the summary was not generated" in out
        assert "literal evidence" not in out
        assert "No evidence was generated" not in out
    for secret in SECRETS:
        assert secret not in out
    tagged = [line for line in logs if "SUMMARIZER_SIN_LLM" in line]
    assert tagged, logs
    assert "kind=timeout" in tagged[0]
    assert "kind=quota" not in tagged[0]
    for line in logs:
        for secret in SECRETS:
            assert secret not in line


@pytest.mark.asyncio
async def test_tables_success_en_has_no_failure_notice(monkeypatch):
    """A successful EN tables answer keeps its row and never claims a failure."""
    monkeypatch.setattr(M, "_language_output", lambda: "en")
    monkeypatch.setattr(M, "_validate_answer_files", lambda *_a: ([], [], False, [], ""))

    async def _emb(_query):
        return [0.0], True

    async def _search(*_args, **_kwargs):
        return [REAL_TABLE_ROW]

    async def _complete(*_args, **_kwargs):
        return type("R", (), {
            "text": "### 🗄️ TABLAS\n`public.orders` is written by createOrder.",
            "completion_tokens": 1, "finish_reason": "stop",
        })()

    monkeypatch.setattr(M.llm, "complete", _complete)
    monkeypatch.setattr(M, "get_embedding_async", _emb)
    monkeypatch.setattr(M, "_search_lancedb", _search)

    out = await M._search_novus_knowledge_inner(
        "tables of orders", "auto", intent="tables")

    assert "NOVUS RAG" in out
    assert "Error Crítico" not in out
    assert "Summarizer sin LLM" not in out
    assert "the summary was not generated" not in out
    assert "No evidence was generated" not in out
