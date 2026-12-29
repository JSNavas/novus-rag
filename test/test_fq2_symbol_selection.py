"""FQ.2 — recommendation of edit symbols must rest on a valid declaration.

Regression tests written BEFORE the product change (they fail on the code as of
88c61e6/51b0295): a Python call (`print(...)`), a keyword/handler (`except`)
and a keyword inside a string must not be promoted to "símbolo principal a
editar". They must, however, stay visible in the map as calls/keywords — the
fix distinguishes them from declarations, it does not erase them.

Evidence: bench/reproductions/q1-2026-12-07 (Q1A-01, negative guards).
"""
import pytest

import implementation_plan as ip
import novus_mcp as mcp

# Anonymous Python snippet: one real declaration, two non-definitions.
CTX = """## 📦 SNIPPETS
`formatter.py:65` `print`
```python
print("skip: not a number")
```
`handler.py:204` `except`
```python
except (TypeError, ValueError):
    logger.warning("skip")
```
`formatter.py:12` `compute_total`
```python
def compute_total(items):
    return sum(items)
```
`notes.txt:3` `print`
```text
use except for errors and print for output
```
"""


def test_strategy_classification_in_both_languages():
    assert mcp._is_strategy_request("Arma un plan para conseguir estrellas y ser trending")
    assert mcp._is_strategy_request("Plan a launch strategy to get GitHub stars")
    assert mcp._is_strategy_request("How do we get more stars?")
    assert not mcp._is_strategy_request("Rename the rating field of reviews to stars, in the database too.")
    assert not mcp._is_strategy_request("Muestra las estrellas de cada reseña en el listado")
    assert not mcp._is_strategy_request("Add a retry strategy class to payments")
    assert not mcp._is_strategy_request("Fix the parser in index_project.py")
    assert not mcp._is_strategy_request("Arregla la función y agrega un test")


def test_cross_project_file_is_not_promoted_to_symbol():
    result = ip.plantilla("Fix the gateway", "p", "", "", [], "", "", "",
                          file_candidates=[(90, "gateway/config.json:1", "config.json")])
    principal = next(line for line in result.splitlines() if "Símbolo principal" in line)
    assert "config.json" not in principal
    assert "`gateway/config.json`" in result


def test_explicit_candidate_disproved_by_literal_call_is_not_promoted():
    ctx = "`service.py:1` `save`\n```python\nsave()\n```\n"
    result = ip.plantilla("fix save", "p", ctx, "", [], "", "", "",
                          candidatos=[(10, "service.py:1", "save")])
    principal = next(line for line in result.splitlines() if "Símbolo principal" in line)
    assert "`save`" not in principal


def test_python_call_and_keyword_are_not_edit_candidates():
    cands = ip.update_candidates(CTX, "hay que arreglar print y except")
    names = {sym for _score, _ref, sym in cands}
    assert "print" not in names
    assert "except" not in names


def test_keyword_inside_a_string_is_not_a_candidate():
    cands = ip.update_candidates(CTX, 'use except for errors and print for output')
    names = {sym for _score, _ref, sym in cands}
    assert "print" not in names
    assert "except" not in names


def test_real_declaration_stays_a_candidate():
    cands = ip.update_candidates(CTX, "compute_total")
    assert any(sym == "compute_total" for _score, _ref, sym in cands)


def test_plan_never_promotes_a_non_symbol_when_only_non_symbols_match():
    out = ip.plantilla("hay que arreglar print y except", "p", CTX, "", [], "", "", "")
    principal = next(line for line in out.splitlines() if "Símbolo principal" in line)
    assert "`print`" not in principal
    assert "`except`" not in principal
    assert "NO_DATA" in principal or "no es un cambio de código" in principal


def test_calls_are_classified_but_not_deleted_from_the_map():
    # The extractor must still be able to report that print is a call and
    # except is a handler; it must simply not call them editable declarations.
    from novus_symbol_selection import classify_symbol_occurrence

    assert classify_symbol_occurrence("print('x')", "print", ".py") == "call"
    assert classify_symbol_occurrence("except (TypeError, ValueError):", "except", ".py") == "keyword"
    assert classify_symbol_occurrence("def compute_total(items):", "compute_total", ".py") == "declaration"
    assert classify_symbol_occurrence("class Ledger:", "Ledger", ".py") == "declaration"
    assert classify_symbol_occurrence("use print for output", "print", ".txt") == "text"


def test_js_ts_calls_are_not_promoted_but_declarations_are():
    from novus_symbol_selection import is_editable_declaration

    assert is_editable_declaration("function lineOf(row) {", "lineOf", ".ts") is True
    assert is_editable_declaration("const v6Records = computed(() => 1);", "v6Records", ".vue") is True
    assert is_editable_declaration("this.service.fetchNotes(id);", "fetchNotes", ".ts") is False
    assert is_editable_declaration("if (ready) {", "ready", ".ts") is False
    assert is_editable_declaration("try {", "try", ".ts") is False
    assert is_editable_declaration("console.log('x');", "console", ".ts") is False
    assert is_editable_declaration("public function save($value) {", "save", "service.php") is True
    assert is_editable_declaration("func (s *Service) Save() {", "Save", "service.go") is True


def test_real_technical_tasks_keep_their_declaration_symbol():
    ctx_ts = ("## 📦 SNIPPETS\n"
              "`src/orders/orders.service.ts:42` `completeOrder`\n"
              "```ts\nasync completeOrder(id) {\n  return this.repo.save(id);\n}\n```\n")
    assert any(sym == "completeOrder" for _s, _r, sym in
               ip.update_candidates(ctx_ts, "complete the order"))

    ctx_py = ("## 📦 SNIPPETS\n"
              "`src/core/compute.py:12` `compute_total`\n"
              "```python\ndef compute_total(items):\n    return sum(items)\n```\n")
    assert any(sym == "compute_total" for _s, _r, sym in
               ip.update_candidates(ctx_py, "compute_total de los items"))


def test_strategy_question_does_not_force_a_symbol():
    out = ip.plantilla(
        "¿qué estrategia conviene para mejorar el manejo de errores y el logging?",
        "p", CTX, "", [], "", "", "")
    principal = next(line for line in out.splitlines() if "Símbolo principal" in line)
    assert "`print`" not in principal and "`except`" not in principal
    assert "NO_DATA" in principal or "no es un cambio de código" in principal


def test_calls_remain_visible_as_non_declaration_occurrences():
    found = ip.call_occurrences(CTX, "hay que arreglar print y except")
    kinds = {(sym, kind) for kind, sym, _ref in found}
    assert ("print", "call") in kinds
    assert ("except", "keyword") in kinds


# Anonymous TS fixture: a generic method whose signature spans several lines,
# with a decorator and an object-typed parameter. No benchmark path or symbol.
MULTILINE_TS = """public applyGuard<T = any>(
  @Req() ctx: T,
  options: { retry: number; label: string },
): boolean {
  return this.pipeline.run(ctx, options);
}"""


def test_js_ts_multiline_generic_signature_is_a_declaration():
    from novus_symbol_selection import (
        classify_symbol_occurrence,
        is_editable_declaration,
    )

    assert classify_symbol_occurrence(MULTILINE_TS, "applyGuard", "guard.ts") == "declaration"
    assert is_editable_declaration(MULTILINE_TS, "applyGuard", "guard.ts") is True


def test_multiline_calls_and_lookalikes_are_not_declarations():
    from novus_symbol_selection import is_editable_declaration

    # A real multiline call, including an object and an arrow as arguments.
    call = ("applyGuard(\n"
            "  { key: value },\n"
            "  () => run(ctx),\n"
            ");\n")
    assert is_editable_declaration(call, "applyGuard", "guard.ts") is False
    # A comment and a string that merely look like the signature.
    comment = "// public applyGuard<T = any>(\n//   ctx: T,\n// ): boolean {\n"
    assert is_editable_declaration(comment, "applyGuard", "guard.ts") is False
    literal = 'const note = "applyGuard(\\n ctx: T\\n): boolean {";'
    assert is_editable_declaration(literal, "applyGuard", "guard.ts") is False
    # Control-flow keywords stay keywords, never declarations.
    assert is_editable_declaration("if (ready) {\n  run();\n}", "if", "guard.ts") is False
    assert is_editable_declaration("for (const x of xs) {\n  run(x);\n}", "for", "guard.ts") is False
    assert is_editable_declaration("try {\n  run();\n} catch (e) {\n  log(e);\n}", "catch", "guard.ts") is False
    # A different symbol is not declared by this snippet.
    assert is_editable_declaration(MULTILINE_TS, "otherGuard", "guard.ts") is False
    # An ambiguous truncated snippet has no balanced signature and no body.
    truncated = "public applyGuard<T = any>(\n  ctx: T,\n"
    assert is_editable_declaration(truncated, "applyGuard", "guard.ts") is False


# Regression for a behaviour the base already accepted: a single-line method
# signature whose default value contains a parenthesis inside a string. The
# multiline change must not reclassify it as a call. Anonymous fixture only.
SINGLE_LINE_PAREN_IN_STRING = (
    'public applyGuard(value: string = "("): boolean { return true; }')


def test_single_line_paren_inside_string_stays_a_declaration():
    """A `(` in a string is not syntax: keep the single-line declaration."""
    from novus_symbol_selection import (
        classify_symbol_occurrence,
        is_editable_declaration,
    )

    assert classify_symbol_occurrence(
        SINGLE_LINE_PAREN_IN_STRING, "applyGuard", "guard.ts") == "declaration"
    assert is_editable_declaration(
        SINGLE_LINE_PAREN_IN_STRING, "applyGuard", "guard.ts") is True


@pytest.mark.parametrize("snippet", [
    'public applyGuard(value: string = ")"): boolean { return true; }',
    'public applyGuard(v: string = "("): boolean { return v === "("; }',
    'public applyGuard(/* keep ( open */ v: string): boolean { return true; }',
    'public applyGuard(v: string = build(1)): boolean { return true; }',
    ('public applyGuard(\n  v: string = "(", // note ( not syntax\n): boolean {\n'
     '  return true;\n}'),
])
def test_single_line_and_multiline_signature_variants_stay_declarations(snippet):
    """Quotes, comments and nested calls in the parameters keep the balance."""
    from novus_symbol_selection import is_editable_declaration

    assert is_editable_declaration(snippet, "applyGuard", "guard.ts") is True


@pytest.mark.parametrize("snippet", [
    'applyGuard("(");',
    'applyGuard({ key: value }, () => run(ctx));',
    'applyGuard(\n  { key: value },\n  () => run(ctx),\n);',
    'const note = "applyGuard( ctx: T ): boolean {";',
    '// public applyGuard(v: string = "("): boolean {',
    'public applyGuard(v: string = "(":',
])
def test_calls_comments_and_truncated_signatures_are_not_declarations(snippet):
    """Existing negatives stay negative after the compatibility fast path."""
    from novus_symbol_selection import is_editable_declaration

    assert is_editable_declaration(snippet, "applyGuard", "guard.ts") is False
