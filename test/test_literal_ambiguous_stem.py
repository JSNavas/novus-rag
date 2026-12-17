"""A bare kebab token is declared as an ambiguous stem, never selected as a file.

The reviewed design inferred filenames from kebab-case tokens. That treats
prose such as ``end-to-end`` as a file and can expose irrelevant code. This
module keeps the honest alternative: explicit paths/routes/symbols keep their
existing selection, while a bare ``http-client`` only NAMES indexed candidate
paths (with their owning project) so the caller can cite one explicitly. No
body is added from a bare token and no confidence about its identity is claimed.
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config
import novus_mcp as M

CALLS = []
QUERY = "orders.ts listOrders getOrder fetchJson http-client API_URL implementation"
MARK = "STEM AMBIGUO, NO INCLUIDO"


@pytest.fixture(autouse=True)
def _spanish_literal_messages(monkeypatch):
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    CALLS.clear()


def _body(path, line, code):
    return {"path": path, "type": "code",
            "text": f"FILE: {path} (Line {line})\n{code}"}


ORDERS = _body(
    "src/api/orders.ts", 12,
    "function listOrders(): Promise<Order[]> {\n"
    "  return fetchJson<Order[]>('/orders');\n}")
HELPER = _body(
    "src/api/http-client.ts", 1,
    "const API_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:3000';\n"
    "export function fetchJson<T>(path: string): Promise<T> { return fetch(path); }")
E2E = _body("src/api/end-to-end.ts", 2,
            "export const E2E_SECRET_NEEDLE = 'do-not-expose-from-prose';")
UNRELATED = _body("src/api/router.ts", 3, "export const router = createRouter();")


class _Query:
    def __init__(self, rows):
        self._rows = rows

    def where(self, _where):
        return self

    def select(self, _fields):
        return self

    def limit(self, _n):
        return self

    def list_to(self):
        return self._rows

    to_list = list_to


class _Table:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return _Query(self._rows)


class _PerProjectQuery(_Query):
    def where(self, clause):
        self._rows = next(
            (rows for project, rows in self._by_project.items()
             if f"project = '{project}'" in clause), [])
        return self


class _PerProjectTable:
    def __init__(self, by_project):
        self._by_project = by_project

    def search(self):
        query = _PerProjectQuery([])
        query._by_project = self._by_project
        return query


def _stub_llm(monkeypatch):
    async def _complete(*_args, **_kwargs):
        CALLS.append(1)
        raise AssertionError("literal mode must not call the summarizer")

    monkeypatch.setattr(M.llm, "complete", _complete)

    async def _branch(_project):
        return "main"

    monkeypatch.setattr(M, "_latest_branch", _branch)


def _install(monkeypatch, rows):
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))
    _stub_llm(monkeypatch)


def _install_per_project(monkeypatch, by_project):
    monkeypatch.setattr(M, "_get_table", lambda: _PerProjectTable(by_project))
    _stub_llm(monkeypatch)


# --- Signal detection --------------------------------------------------------

def test_only_bare_kebab_tokens_are_candidates():
    """A symbol/constant/prose word is never treated as a file signal."""
    assert M._literal_bare_stem_tokens(QUERY) == ["http-client"]
    assert M._literal_bare_stem_tokens(
        "orders.ts getOrder listOrders fetchJson API_URL implementation") == []
    # Explicit citations are excluded by the lookarounds, not guessed from a stem.
    assert M._literal_bare_stem_tokens("show src/api/http-client.ts") == []
    assert M._literal_bare_stem_tokens("bench-web/src/api/http-client") == []
    assert M._literal_bare_stem_tokens("orders.ts end-to-end tests") == ["end-to-end"]


# --- Original case -----------------------------------------------------------

def test_original_case_declares_candidate_without_exposing_its_code(monkeypatch):
    """`orders.ts` is explicit; `http-client` is only declared as ambiguous.

    The caller still gets the explicit file's body and an honest pointer to the
    indexed candidate, but the bare token never pulls `http-client.ts` by itself.
    """
    _install(monkeypatch, [ORDERS, HELPER, UNRELATED])
    out = asyncio.run(M.search_novus_knowledge(QUERY, projects=["bench-web"]))
    assert "src/api/orders.ts" in out
    assert "fetchJson" in out
    assert MARK in out
    assert "bench-web/src/api/http-client.ts" in out
    assert "sin extensión" in out
    assert "no han aportado ningún cuerpo" in out
    # The bare token's own body was NOT selected.
    assert out.count("### ") == 1
    assert "VITE_API_URL" not in out
    assert "http://localhost:3000" not in out
    assert "src/api/router.ts" not in out
    assert CALLS == []


# --- Review blocker: prose `end-to-end` --------------------------------------

def test_end_to_end_prose_does_not_expose_indexed_code(monkeypatch):
    """`end-to-end.ts` existing does not make prose `end-to-end` a file."""
    _install(monkeypatch, [ORDERS, E2E])
    out = asyncio.run(M.search_novus_knowledge(
        "orders.ts end-to-end coverage", projects=["bench-web"], literal=True))
    assert "src/api/orders.ts" in out
    assert MARK in out
    assert "bench-web/src/api/end-to-end.ts" in out
    assert "E2E_SECRET_NEEDLE" not in out  # no irrelevant code was exposed
    assert out.count("### ") == 1
    assert CALLS == []


# --- Review blocker: multi-project homonyms ---------------------------------

def test_unqualified_homonyms_are_each_credited_without_bodies(monkeypatch):
    """An ambiguous stem names every real owner, each with its own project."""
    _install_per_project(monkeypatch, {
        "bench-web": [ORDERS, HELPER],
        "bench-api": [_body("src/api/http-client.ts", 9,
                            "const API_URL = 'foreign-needle';")],
    })
    out = asyncio.run(M.search_novus_knowledge(
        QUERY, projects=["bench-web", "bench-api"], literal=True))
    assert MARK in out
    assert "bench-web/src/api/http-client.ts" in out
    assert "bench-api/src/api/http-client.ts" in out
    assert "foreign-needle" not in out
    assert "VITE_API_URL" not in out
    assert out.count("### ") == 1
    assert CALLS == []


def test_project_qualified_citation_scopes_candidates(monkeypatch):
    """A `project/path` citation must not name a homonym from another project."""
    _install_per_project(monkeypatch, {
        "bench-web": [ORDERS, HELPER],
        "bench-api": [_body("src/api/http-client.ts", 9,
                            "const API_URL = 'foreign-needle';")],
    })
    out = asyncio.run(M.search_novus_knowledge(
        "bench-web/src/api/orders.ts listOrders getOrder fetchJson "
        "http-client API_URL implementation",
        projects=["bench-web", "bench-api"], literal=True))
    assert MARK in out
    assert "bench-web/src/api/http-client.ts" in out
    assert "bench-api/src/api/http-client.ts" not in out
    assert "foreign-needle" not in out
    assert CALLS == []


# --- Unambiguous file cases (preserved selection) ----------------------------

def test_explicit_file_still_includes_its_body(monkeypatch):
    """An explicit path keeps the historical literal selection unchanged."""
    _install(monkeypatch, [ORDERS, HELPER, UNRELATED])
    out = asyncio.run(M.search_novus_knowledge(
        "show src/api/http-client.ts", projects=["bench-web"], literal=True))
    assert "src/api/http-client.ts" in out
    assert "VITE_API_URL" in out
    assert "http://localhost:3000" in out
    assert MARK not in out
    assert out.count("### ") == 1
    assert CALLS == []


def test_unmentioned_stem_is_not_named(monkeypatch):
    """Only a stem the query actually names can become a candidate."""
    _install(monkeypatch, [ORDERS, HELPER])
    out = asyncio.run(M.search_novus_knowledge(
        "orders.ts listOrders getOrder fetchJson API_URL implementation",
        projects=["bench-web"], literal=True))
    assert "src/api/orders.ts" in out
    assert MARK not in out
    assert "http-client" not in out
    assert CALLS == []


def test_unindexed_stem_is_not_invented(monkeypatch):
    """A named stem with no indexed file stays a gap; no path is invented."""
    _install(monkeypatch, [ORDERS])
    out = asyncio.run(M.search_novus_knowledge(
        "orders.ts listOrders missing-helper API_URL implementation",
        projects=["bench-web"], literal=True))
    assert "src/api/orders.ts" in out
    assert MARK not in out
    assert "missing-helper.ts" not in out
    assert out.count("### ") == 1
    assert CALLS == []


# --- Limits and response regression ------------------------------------------

def test_cap_names_omitted_candidates(monkeypatch):
    """Truncation of candidates is explicit; no candidate body is selected."""
    stems = ["alpha-one", "alpha-two", "alpha-three",
             "alpha-four", "alpha-five", "alpha-six"]
    rows = [ORDERS] + [
        _body(f"src/api/{name}.ts", i + 1, f"export const {name} = {i};")
        for i, name in enumerate(stems)]
    _install(monkeypatch, rows)
    out = asyncio.run(M.search_novus_knowledge(
        "orders.ts " + " ".join(stems), projects=["bench-web"], literal=True))
    assert MARK in out
    assert "Omitidas por el límite: 2 ruta(s)" in out
    # The cap keeps the notice bounded; every omitted path is still named.
    candidates = [line for line in out.splitlines() if line.startswith("  - `")]
    assert len(candidates) == 4
    assert any("alpha-five.ts" in line for line in candidates) or \
        any("alpha-six.ts" in line for line in candidates)
    assert out.count("### ") == 1
    assert CALLS == []


def test_plain_literal_answer_is_unchanged(monkeypatch):
    """Response regression: with no bare stem, the answer has no new notice."""
    _install(monkeypatch, [ORDERS, UNRELATED])
    out = asyncio.run(M.search_novus_knowledge(
        "show src/api/orders.ts", projects=["bench-web"], literal=True))
    assert "🚀 [NOVUS RAG LITERAL" in out
    assert MARK not in out
    assert "src/api/orders.ts" in out
    assert "src/api/router.ts" not in out
    assert "FRESCURA NO VERIFICABLE" in out
    # A foreign project has no comparable HEAD: brief neutral note, no verdict.
    assert "Sin HEAD comparable para `bench-web`" in out
    assert "FRESCURA VERIFICADA" not in out
    assert CALLS == []


def test_english_notice_translates_without_inventing_paths(monkeypatch, caplog):
    """The EN notice keeps the same honest, candidate-only wording."""
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    _install(monkeypatch, [ORDERS, HELPER])
    out = asyncio.run(M.search_novus_knowledge(QUERY, projects=["bench-web"]))
    assert "AMBIGUOUS STEM, NOT INCLUDED" in out
    assert "without an extension" in out
    assert "contributed no body" in out
    assert "bench-web/src/api/http-client.ts" in out
    assert "VITE_API_URL" not in out
    assert CALLS == []
