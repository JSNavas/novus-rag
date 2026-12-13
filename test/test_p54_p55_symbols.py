"""P54/P55 — real symbols only, and a literal body from the answer's symbols.

P54: `_feature_caller_symbols` used to take prose words (`filtro`, `cliente`,
`state`, `notas`) as edit-point symbols because they came backticked in the
answer or inside a drafted declaration, and the feature ended with callers for
a word that exists in no index. Only code-shaped identifiers (CamelCase,
snake_case with 2+ parts, dotted `Class.method`) or names the answer's
surface/contracts publish are accepted.

P55: `_ensure_feature_literal_block` used to leave 📎 CUERPOS LITERALES with
omission lines and no fence when the ordered rescue missed the top symbol.
The symbols the answer names are retried by name (`_rescue_bodies`) and at
least one whole fenced body is emitted whenever the index has it.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_synth_budget as _synth

import novus_config
import novus_mcp as M

# --------------------------------------------------------------------- P54

def test_spanish_prose_words_are_never_caller_symbols():
    symbols = M._feature_caller_symbols(
        "filtro por state en clientes",
        ("El `filtro` por `cliente` y `state` mira las `notas`.",))

    assert symbols == []


def test_spanish_feature_with_no_identifiers_states_it_honestly():
    out = M._callers_section_for_symbols([], [])

    assert "sin símbolos de edición en esta feature" in out
    assert "filtro" not in out


def test_camelcase_named_in_the_answer_is_a_caller_symbol():
    symbols = M._feature_caller_symbols(
        "modal para gestionar notas del cliente",
        ("El componente `AddNotes` usa `StatusTag`.",))

    assert symbols == ["AddNotes", "StatusTag"]


def test_snake_dotted_and_indexed_names_are_accepted():
    assert M._feature_caller_symbols("x", ("`note_add`",)) == ["note_add"]
    assert M._feature_caller_symbols("x", ("`Note.save`",)) == ["Note.save"]
    # Plain lowercase is a symbol only when the index publishes it.
    assert M._feature_caller_symbols("x", ("`update`",)) == []
    assert M._feature_caller_symbols(
        "x", ("`update`",), known_symbols={"update"}) == ["update"]


def test_capitalised_prose_is_not_pascalcase():
    assert M._feature_caller_symbols("x", ("`Cliente` `Filtro`",)) == []


# --------------------------------------------------------------------- P55

_ADD_NOTES_BODY = ("export function AddNotes(props: Props) {\n"
                   "  return <div />;\n}")


def test_literal_block_keeps_a_real_fenced_body():
    expected = {"AddNotes": {
        "path": "src/notes/AddNotes.tsx", "line": "12",
        "text": _ADD_NOTES_BODY}}

    out = M._ensure_feature_literal_block(
        "El modal `AddNotes` vive ahí.\n", expected, 8_000,
        mandatory_heads=(), ordered=["AddNotes"])

    assert "### 📎 CUERPOS LITERALES" in out
    assert "```" in out
    assert _ADD_NOTES_BODY in out
    assert "AddNotes" in M._emitted_literal_bodies(out)
    assert M._literal_fence_violations(out) == []


def test_a_location_without_body_stays_an_omission_not_an_empty_fence():
    expected = {"AddNotes": {
        "path": "src/notes/AddNotes.tsx", "line": "12", "text": ""}}

    out = M._ensure_feature_literal_block(
        "El modal `AddNotes` vive ahí.\n", expected, 8_000,
        mandatory_heads=(), ordered=["AddNotes"])

    assert "### 📎 CUERPOS LITERALES" in out
    assert "```" not in out
    assert "body of AddNotes" in out


def _install(monkeypatch, answer, rescue):
    M._ANALYZE_FEATURE_CACHE.clear()
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    _synth._instalar_mocks(monkeypatch)

    async def _search(_q, _mode, **kw):
        return f"## {kw.get('intent')}\n\n{answer}"

    monkeypatch.setattr(M, "_search_novus_knowledge_inner", _search)
    monkeypatch.setattr(M, "_rescue_bodies", rescue)

    async def _callers(_project, _branch, symbols):
        return "\n".join(
            f"sin llamadores indexados para `{s}`." for s in symbols)

    monkeypatch.setattr(M, "_feature_callers_section", _callers)


def test_feature_in_spanish_lists_no_prose_caller(monkeypatch):
    async def _rescue(_project, _symbols, **_kw):
        return {}

    _install(monkeypatch,
             "El `filtro` por `state` usa `cliente` y `notas`.", _rescue)

    out = asyncio.run(M.analyze_feature("filtro por state en clientes", mode="full"))

    assert "sin símbolos de edición en esta feature" in out
    assert "para `filtro`" not in out


def test_feature_naming_add_notes_gets_its_literal_body(monkeypatch):
    async def _rescue(_project, symbols, **kw):
        # The general rescue misses it; only the named retry (P55) recovers it.
        if ("AddNotes" in symbols and kw.get("presupuesto") == 4000):
            return {"AddNotes": {"path": "src/notes/AddNotes.tsx",
                                 "line": "12", "text": _ADD_NOTES_BODY,
                                 "otros": []}}
        return {}

    _install(monkeypatch, "El modal `AddNotes` del cliente.", _rescue)

    out = asyncio.run(
        M.analyze_feature("modal para gestionar notas del cliente", mode="full"))

    assert "### 📎 CUERPOS LITERALES" in out
    assert "```" in out
    assert _ADD_NOTES_BODY in out
    assert "AddNotes" in M._emitted_literal_bodies(out)
    assert M._literal_fence_violations(out) == []
