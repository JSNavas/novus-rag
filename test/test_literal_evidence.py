"""Literal mode returns indexed evidence in one answer, without an LLM call."""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import novus_config
import novus_mcp as M

ROWS = [
    {"path": "src/a.ts", "text": "export function alpha() { return 1; }", "type": "code"},
    {"path": "src/b.ts", "text": "export function beta() { return 2; }", "type": "code"},
]
CALLS = []


@pytest.fixture(autouse=True)
def _spanish_literal_messages(monkeypatch):
    """Spanish literal messages are the asserted default, host config aside.

    The EN cases override `output_language` inside their own test, so both
    languages stay covered without depending on the machine's NOVUS_HOME.
    """
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")


class _Query:
    def where(self, _where):
        return self

    def select(self, _fields):
        return self

    def limit(self, _n):
        return self

    def list_to(self):
        return ROWS

    to_list = list_to


class _Table:
    def search(self):
        return _Query()


def _install(monkeypatch):
    monkeypatch.setattr(M, "_get_table", lambda: _Table())

    async def _branch(_project):
        return "main"

    monkeypatch.setattr(M, "_latest_branch", _branch)

    async def _complete(*_args, **_kwargs):
        CALLS.append(1)
        raise AssertionError("literal mode must not call the summarizer")

    monkeypatch.setattr(M.llm, "complete", _complete)


def test_literal_mode_returns_only_the_named_file(monkeypatch):
    _install(monkeypatch)
    out = asyncio.run(M.search_novus_knowledge(
        "show src/a.ts", projects=["demo"], literal=True))
    assert "src/a.ts" in out
    assert "alpha" in out
    assert "beta" not in out
    assert "sin resumidor" in out or "no summarizer" in out
    assert CALLS == []


def test_literal_keeps_distinct_bodies_of_the_same_file(monkeypatch):
    """A short CSRF block must survive even when a longer Echo block exists.

    Found in a real review: `bootstrap.js` had the token at line 48 and Echo at
    line 73; literal mode kept only the longest body, so the agent could not see
    the token without opening the file (which breaks the RAG contract).
    """
    rows = [
        {"path": "resources/js/bootstrap.js", "type": "code",
         "text": "FILE: resources/js/bootstrap.js (Line 48)\nconst token = document.head.querySelector('meta[name=\"csrf-token\"]');"},
        {"path": "resources/js/bootstrap.js", "type": "code",
         "text": "FILE: resources/js/bootstrap.js (Line 73)\nwindow.Echo = new Echo({ broadcaster: 'pusher', key: process.env.MIX_PUSHER_APP_KEY });"},
    ]
    monkeypatch.setattr(M, "_get_table", lambda: _TableWith(rows))

    async def _branch(_project):
        return "main"

    monkeypatch.setattr(M, "_latest_branch", _branch)
    out = asyncio.run(M.search_novus_knowledge(
        "show resources/js/bootstrap.js", projects=["demo"], literal=True))
    assert "csrf-token" in out and "Line 48" in out
    assert "Echo" in out and "Line 73" in out


class _TableWith:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        query = _Query()
        query.to_list = lambda: self._rows
        return query


def test_module_paths_are_recognised():
    assert M._LITERAL_PATH_RE.findall(
        "scripts/advance-session.mjs backend/eslint.config.mjs src/a.cjs"
    ) == ["scripts/advance-session.mjs", "backend/eslint.config.mjs", "src/a.cjs"]


def test_config_paths_are_recognised():
    assert M._LITERAL_PATH_RE.findall(
        "show config/settings/gateway.json app/service.ts") == [
            "config/settings/gateway.json", "app/service.ts"]


def test_tool_decides_literal_from_the_query():
    assert M._should_literal("show src/a.ts", None) is True
    assert M._should_literal("explain how src/a.ts works", None) is False
    assert M._should_literal("why does src/a.ts fail?", None) is False
    assert M._should_literal("show src/a.ts", "architecture") is False
    assert M._should_literal("how does the catalog work?", None) is False


def test_synthesis_verb_also_overrides_route_and_symbol_triggers():
    """A question that asks WHY/HOW needs the summarizer, not raw rows.

    The synthesis gate used to apply only to explicit file paths. A named
    route or camelCase symbol bypassed it, so "why does onModuleDestroy fail?"
    was routed to literal mode and returned code bodies without an answer.
    """
    assert M._should_literal("why does onModuleDestroy fail?", None) is False
    assert M._should_literal("explain cron/parlay/tick", None) is False
    assert M._should_literal("how does onModuleDestroy work?", None) is False
    # Without a synthesis verb the same triggers still select literal mode.
    assert M._should_literal("show onModuleDestroy", None) is True
    assert M._should_literal("cron/parlay/tick", None) is True
    assert M._should_literal("src/a.ts", None) is True


def test_accented_spanish_and_path_segments_route_correctly():
    """ES/EN parity: accented why/how ask for answers; route segments do not.

    The old ES alternatives were accent-stripped (``cmo`` never matched
    ``cómo``), so "¿cómo funciona onModuleDestroy?" returned raw rows. The
    synthesis words also matched inside a route such as
    ``plan/business/strategy``, which sent a plain path request to the
    summarizer. Both are covered here, along with ``show`` vs ``explain``.
    """
    # ES: accented and unaccented question words override every literal trigger.
    for query in (
        "¿por qué falla onModuleDestroy?",
        "¿cómo funciona onModuleDestroy?",
        "por qué falla onModuleDestroy",
        "cómo funciona onModuleDestroy",
        "¿por qué falla plan/business/strategy?",
        "explica onModuleDestroy",
    ):
        assert M._should_literal(query, None) is False, query
    # EN: the same gate applies with a route or symbol named in the question.
    for query in (
        "why does onModuleDestroy fail?",
        "how does onModuleDestroy work?",
        "explain cron/parlay/tick",
    ):
        assert M._should_literal(query, None) is False, query
    # Path segments and file names that are synthesis words are identifiers.
    for query in (
        "plan/business/strategy",
        "show plan/business/strategy",
        "business/strategy",
        "plan/business/strategy.ts",
    ):
        assert M._should_literal(query, None) is True, query
    # show stays literal; explain stays synthesis, for routes and symbols.
    assert M._should_literal("show cron/parlay/tick", None) is True
    assert M._should_literal("show onModuleDestroy", None) is True
    assert M._should_literal("explain onModuleDestroy", None) is False


def test_typed_causal_and_clitic_es_questions_route_to_synthesis():
    """Typed ES still asks for an answer when accents and spaces are omitted.

    ``por que`` never matches the usual ``porque``, and ``explica`` does not
    match ``explicame``: both slipped into literal mode and returned code
    bodies instead of the explanation the summarizer is for.
    """
    for query in (
        "porque falla onModuleDestroy",
        "¿porque falla onModuleDestroy?",
        "explicame porque falla onModuleDestroy",
        "explícame porque falla onModuleDestroy",
    ):
        assert M._should_literal(query, None) is False, query
    # A path whose name is a synthesis word is still an identifier.
    assert M._should_literal("porque.ts", None) is True


def test_explicit_literal_true_overrides_accented_synthesis_question(monkeypatch):
    """An explicit literal=True is never second-guessed by the gate."""
    _install(monkeypatch)
    CALLS.clear()
    out = asyncio.run(M.search_novus_knowledge(
        "¿por qué falla src/a.ts?", projects=["demo"], literal=True))
    assert "src/a.ts" in out
    assert "alpha" in out
    assert CALLS == []


def test_auto_mode_uses_literal_without_a_callers_override(monkeypatch):
    _install(monkeypatch)
    out = asyncio.run(M.search_novus_knowledge(
        "show src/a.ts", projects=["demo"]))
    assert "src/a.ts" in out
    assert "alpha" in out
    assert CALLS == []


def test_literal_mode_without_path_does_not_invent_an_answer(monkeypatch):
    _install(monkeypatch)
    out = asyncio.run(M.search_novus_knowledge(
        "how does the catalog work?", projects=["demo"], literal=True))
    assert "Sin ruta explícita" in out or "No explicit path" in out
    assert CALLS == []


def _install_with(monkeypatch, rows):
    monkeypatch.setattr(M, "_get_table", lambda: _TableWith(rows))

    async def _branch(_project):
        return "main"

    monkeypatch.setattr(M, "_latest_branch", _branch)

    async def _complete(*_args, **_kwargs):
        CALLS.append(1)
        raise AssertionError("literal mode must not call the summarizer")

    monkeypatch.setattr(M.llm, "complete", _complete)


def _body(path, line, code):
    return {"path": path, "type": "code",
            "text": f"FILE: {path} (Line {line})\n{code}"}


def test_symbol_token_is_not_parsed_as_a_second_path():
    paths_text, symbol = M._literal_query_parts(
        "show me the snippet of evaluate_answers.py.dedupe in "
        "evaluation/evaluate_answers.py")
    assert symbol == "dedupe"
    assert M._LITERAL_PATH_RE.findall(paths_text) == [
        "evaluation/evaluate_answers.py"]


def test_project_prefix_is_stripped_only_for_the_target_project():
    assert M._literal_path_without_project(
        "synthetic-project/evaluation/evaluate_answers.py", ["synthetic-project"]) == (
            "evaluation/evaluate_answers.py")
    assert M._literal_path_without_project("core/foo.py", ["synthetic-project"]) == (
        "core/foo.py")


def test_symbol_and_path_query_selects_only_the_named_declaration(monkeypatch):
    _install_with(monkeypatch, [
        _body("evaluation/evaluate_answers.py", 163,
              "def dedupe(errors: list[dict]) -> list[dict]:\n    return errors"),
        _body("evaluation/evaluate_answers.py", 170,
              "def load_json(path):\n    return {}"),
        _body("evaluation/evaluate_answers.py", 200,
              "result = dedupe(errors)"),
    ])
    out = asyncio.run(M.search_novus_knowledge(
        "show me the snippet of evaluate_answers.py.dedupe in "
        "evaluation/evaluate_answers.py",
        projects=["synthetic-project"], literal=True))
    assert "def dedupe(" in out
    assert "Line 163" in out
    assert "def load_json(" not in out
    assert "result = dedupe(" not in out
    assert out.count("### ") == 1
    assert CALLS == []


def test_project_qualified_citation_has_a_single_prefix(monkeypatch):
    _install_with(monkeypatch, [
        _body("evaluation/evaluate_answers.py", 163,
              "def dedupe(errors):\n    return errors"),
    ])
    out = asyncio.run(M.search_novus_knowledge(
        "synthetic-project/evaluation/evaluate_answers.py (code)",
        projects=["synthetic-project"], literal=True))
    assert "### synthetic-project/evaluation/evaluate_answers.py (code)" in out
    assert "synthetic-project/synthetic-project" not in out
    assert CALLS == []


def test_homonym_symbol_is_taken_from_the_named_path(monkeypatch):
    _install_with(monkeypatch, [
        _body("a/dedupe.py", 1, "def dedupe(x):\n    return x"),
        _body("b/dedupe.py", 1, "def dedupe(x):\n    return x + 1"),
    ])
    out = asyncio.run(M.search_novus_knowledge(
        "show me the snippet of dedupe.py.dedupe in b/dedupe.py",
        projects=["demo"], literal=True))
    assert "b/dedupe.py" in out
    assert "a/dedupe.py" not in out
    assert "return x + 1" in out
    assert out.count("### ") == 1


def test_path_without_symbol_keeps_the_whole_file_mode(monkeypatch):
    _install_with(monkeypatch, [
        _body("evaluation/evaluate_answers.py", 163,
              "def dedupe(errors):\n    return errors"),
        _body("evaluation/evaluate_answers.py", 170,
              "def load_json(path):\n    return {}"),
    ])
    out = asyncio.run(M.search_novus_knowledge(
        "show evaluation/evaluate_answers.py", projects=["demo"], literal=True))
    assert "def dedupe(" in out
    assert "def load_json(" in out
    assert out.count("### ") == 2
    assert CALLS == []


def test_missing_symbol_is_declared_without_dumping_the_file(monkeypatch):
    _install_with(monkeypatch, [
        _body("evaluation/evaluate_answers.py", 163,
              "def dedupe(errors):\n    return errors"),
        _body("evaluation/evaluate_answers.py", 170,
              "def load_json(path):\n    return {}"),
    ])
    out = asyncio.run(M.search_novus_knowledge(
        "show me the snippet of missing in evaluation/evaluate_answers.py",
        projects=["demo"], literal=True))
    assert "Ningún cuerpo indexado declara `missing`" in out
    assert "def dedupe(" not in out
    assert CALLS == []


class _PerProjectQuery(_Query):
    def __init__(self, by_project):
        self._by_project = by_project
        self._rows = []

    def where(self, clause):
        self._rows = next(
            (rows for project, rows in self._by_project.items()
             if f"project = '{project}'" in clause), [])
        return self

    def list_to(self):
        return self._rows

    to_list = list_to


class _PerProjectTable:
    """A table whose `where` clause selects the rows of a single project."""

    def __init__(self, by_project):
        self._by_project = by_project

    def search(self):
        return _PerProjectQuery(self._by_project)


def _install_per_project(monkeypatch, by_project):
    monkeypatch.setattr(M, "_get_table", lambda: _PerProjectTable(by_project))

    async def _branch(_project):
        return "main"

    monkeypatch.setattr(M, "_latest_branch", _branch)


def test_named_symbol_after_body_limit_is_still_selected(monkeypatch):
    """The symbol filter runs BEFORE distinct[:_LITERAL_MAX_BODIES_PER_PATH]."""
    rows = [
        _body("core/big.py", i * 10, f"def helper_{i}(x):\n    return x + {i}")
        for i in range(M._LITERAL_MAX_BODIES_PER_PATH + 5)
    ]
    rows.append(_body("core/big.py", 999, "def wanted(x):\n    return x"))
    _install_with(monkeypatch, rows)
    out = asyncio.run(M.search_novus_knowledge(
        "show me the snippet of big.py.wanted in core/big.py",
        projects=["demo"], literal=True))
    assert "def wanted(" in out
    assert "Line 999" in out
    assert "Ningún cuerpo indexado declara" not in out
    assert out.count("### ") == 1
    assert CALLS == []


def test_named_symbol_filter_still_honours_the_body_budget(monkeypatch):
    rows = [
        _body("core/big.py", i * 10, "def wanted(x):\n    return x")
        for i in range(M._LITERAL_MAX_BODIES_PER_PATH + 5)
    ]
    _install_with(monkeypatch, rows)
    out = asyncio.run(M.search_novus_knowledge(
        "show me the snippet of big.py.wanted in core/big.py",
        projects=["demo"], literal=True))
    assert out.count("### ") == M._LITERAL_MAX_BODIES_PER_PATH
    assert CALLS == []


def test_missing_symbol_message_is_english_when_output_is_english(monkeypatch):
    import novus_config

    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    _install_with(monkeypatch, [
        _body("evaluation/evaluate_answers.py", 163,
              "def dedupe(errors):\n    return errors"),
    ])
    out = asyncio.run(M.search_novus_knowledge(
        "show me the snippet of missing in evaluation/evaluate_answers.py",
        projects=["demo"], literal=True))
    assert "No indexed body declares `missing`" in out
    assert "Ningún cuerpo indexado" not in out
    assert CALLS == []


def test_contract_only_mentioning_symbol_is_not_its_declaration(monkeypatch):
    _install_with(monkeypatch, [
        {"path": "core/api.py", "type": "contract",
         "text": "CONTRACT: Method process(payload) -> Result calls "
                 "dedupe(items) in core/api.py [core/api.py]"},
    ])
    out = asyncio.run(M.search_novus_knowledge(
        "show me the snippet of api.py.dedupe in core/api.py",
        projects=["demo"], literal=True))
    assert "Ningún cuerpo indexado declara `dedupe`" in out
    assert "CONTRACT:" not in out
    assert CALLS == []


def test_contract_declaring_symbol_is_selected(monkeypatch):
    _install_with(monkeypatch, [
        {"path": "core/api.py", "type": "contract",
         "text": "CONTRACT: Method dedupe(items) -> list [core/api.py]"},
    ])
    out = asyncio.run(M.search_novus_knowledge(
        "show me the snippet of api.py.dedupe in core/api.py",
        projects=["demo"], literal=True))
    assert "CONTRACT: Method dedupe(" in out
    assert "Ningún cuerpo indexado" not in out
    assert CALLS == []


def test_project_qualified_path_only_matches_its_project(monkeypatch):
    _install_per_project(monkeypatch, {
        "A": [_body("core/api.py", 1, "def dedupe(x):\n    return 'A'")],
        "B": [_body("core/api.py", 1, "def dedupe(x):\n    return 'B'")],
    })
    out = asyncio.run(M.search_novus_knowledge(
        "show me the snippet of api.py.dedupe in A/core/api.py",
        projects=["A", "B"], literal=True))
    assert "### A/core/api.py" in out
    assert "### B/core/api.py" not in out
    assert "return 'A'" in out
    assert "return 'B'" not in out
    assert CALLS == []


def test_qualified_path_does_not_cite_a_nested_homonym(monkeypatch):
    """`A/core/api.py` must not cite A/other/core/api.py under that header.

    A qualified citation normalizes to `core/api.py`. That entry was searched
    with suffix matching, so a nested `other/core/api.py` of the SAME project
    was pulled in and headed `### A/core/api.py` — a citation to a file the
    caller never named. The header must correspond to the real indexed path.
    """
    _install_per_project(monkeypatch, {
        "A": [
            _body("core/api.py", 1, "return 'real api'"),
            _body("other/core/api.py", 1, "return 'nested homonym'"),
        ],
    })
    out = asyncio.run(M.search_novus_knowledge(
        "show A/core/api.py", projects=["A"], literal=True))
    assert "### A/core/api.py (code)" in out
    assert "FILE: core/api.py (Line 1)" in out  # header names the real path
    assert "FILE: other/core/api.py" not in out
    assert "return 'real api'" in out
    assert "return 'nested homonym'" not in out
    assert out.count("### ") == 1
    assert CALLS == []


def test_bare_path_keeps_suffix_match_next_to_a_qualified_homonym(monkeypatch):
    """Exactness is per (path, project), not global to the normalized path.

    Making `core/api.py` exact for project A must not turn the bare citation
    into an exact search in project B, which still finds its nested file.
    """
    _install_per_project(monkeypatch, {
        "A": [_body("core/api.py", 1, "return 'exact in A'")],
        "B": [_body("other/core/api.py", 1, "return 'suffix in B'")],
    })
    out = asyncio.run(M.search_novus_knowledge(
        "show core/api.py and A/core/api.py", projects=["A", "B"],
        literal=True))
    assert "return 'exact in A'" in out
    assert "return 'suffix in B'" in out
    assert CALLS == []


def test_two_explicitly_qualified_paths_keep_both_owners(monkeypatch):
    """`A/core/api.py` and `B/core/api.py` share a normalized path.

    owner_by_path used to keep a single owner per normalized path, so the
    second citation was silently dropped from the answer.
    """
    _install_per_project(monkeypatch, {
        "A": [_body("core/api.py", 1, "def dedupe(x):\n    return 'A'")],
        "B": [_body("core/api.py", 1, "def dedupe(x):\n    return 'B'")],
    })
    out = asyncio.run(M.search_novus_knowledge(
        "show me the snippet of api.py.dedupe in A/core/api.py and "
        "B/core/api.py", projects=["A", "B"], literal=True))
    assert "### A/core/api.py" in out
    assert "### B/core/api.py" in out
    assert "return 'A'" in out
    assert "return 'B'" in out
    assert out.count("### ") == 2
    assert CALLS == []


def test_bare_path_keeps_searching_every_project_next_to_a_qualified_one(monkeypatch):
    """An unprefixed citation stays a search across all target projects."""
    _install_per_project(monkeypatch, {
        "A": [_body("core/api.py", 1, "return 'A'")],
        "B": [_body("core/api.py", 1, "return 'B'")],
    })
    out = asyncio.run(M.search_novus_knowledge(
        "show core/api.py and B/core/api.py", projects=["A", "B"],
        literal=True))
    assert "### A/core/api.py" in out
    assert "### B/core/api.py" in out
    assert "return 'A'" in out
    assert "return 'B'" in out
    assert CALLS == []


def test_project_name_colliding_with_a_real_directory_keeps_both_files(monkeypatch):
    """Project `api` is not the same thing as `demo/api/api.py`.

    A bare path whose first segment happens to be a project name must not
    hide the real `api/` directory of another project. Each block still
    carries the real project in its header, so attribution stays correct.
    """
    _install_per_project(monkeypatch, {
        "api": [_body("api.py", 1, "return 'project api'")],
        "demo": [_body("api/api.py", 1, "return 'demo/api'")],
    })
    out = asyncio.run(M.search_novus_knowledge(
        "show api/api.py", projects=["api", "demo"], literal=True))
    assert "### api/api.py" in out
    assert "return 'project api'" in out
    assert "### demo/api/api.py" in out
    assert "return 'demo/api'" in out
    assert CALLS == []


def test_constant_contract_declares_its_symbol(monkeypatch):
    """`CONTRACT: Constant name [path]` is a real declaration format (Vue)."""
    _install_with(monkeypatch, [
        {"path": "src/Comp.vue", "type": "contract",
         "text": "CONTRACT: Constant props [src/Comp.vue]"},
    ])
    out = asyncio.run(M.search_novus_knowledge(
        "show me the snippet of Comp.vue.props in src/Comp.vue",
        projects=["demo"], literal=True))
    assert "CONTRACT: Constant props" in out
    assert "Ningún cuerpo indexado declara" not in out
    assert CALLS == []


def test_signature_only_contract_declares_its_symbol(monkeypatch):
    """PHP contracts have no kind word: `CONTRACT: index($req): Response`."""
    _install_with(monkeypatch, [
        {"path": "src/a.php", "type": "contract",
         "text": "CONTRACT: index(Request $req): JsonResponse [src/a.php]"},
    ])
    out = asyncio.run(M.search_novus_knowledge(
        "show me the snippet of a.php.index in src/a.php",
        projects=["demo"], literal=True))
    assert "CONTRACT: index(" in out
    assert "Ningún cuerpo indexado declara" not in out
    assert CALLS == []


def test_byte_cap_does_not_claim_the_symbol_is_missing(monkeypatch):
    """A declaration dropped by the byte cap exists: do not call it missing."""
    _install_with(monkeypatch, [
        _body("core/api.py", 1, "def dedupe(x):\n    return x"),
    ])
    out = asyncio.run(M._literal_evidence_answer(
        "show me the snippet of api.py.dedupe in core/api.py",
        projects=["demo"], max_bytes=1))
    assert "Ningún cuerpo indexado declara" not in out
    assert "límite de respuesta" in out
    assert CALLS == []


def test_byte_cap_message_is_translated_to_english():
    import i18n

    out = ("⚠️ [NOVUS RAG LITERAL] El cuerpo que declara `dedupe` existe "
           "pero no cabe en el límite de respuesta; pide menos rutas.")
    translated = i18n.traducir(out, "en")
    assert "The body declaring `dedupe`" in translated
    assert "response limit; ask for fewer paths." in translated
    assert "Ningún cuerpo" not in translated
