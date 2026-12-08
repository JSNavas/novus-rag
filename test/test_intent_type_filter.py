import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: the tests live in test/
"""The intent gate and the explicit type_filter (V11.9.107).

There were two layers and only one honoured the parameter: retrieval respected
`type_filter`, presentation ignored it and chose the section by query keyword.
It was not "one layer wins": the two CONTRADICTED each other — the engine
brought CODE chunks and the prompt asked for a CONVENTIONS section.
"""
import novus_mcp as m


def test_every_index_type_has_an_intent():
    """If a type is added to VALID_TYPES without mapping it, a valid
    type_filter would stop implying an intention and the REJECT reappears
    silently."""
    missing = m.VALID_TYPES - set(m._TYPE_TO_INTENT)
    assert not missing, f"types without intent: {sorted(missing)}"
    # and the other way around: do not map types the index does not have
    extra = set(m._TYPE_TO_INTENT) - m.VALID_TYPES
    assert not extra, f"intents for non-existent types: {sorted(extra)}"


def test_derived_intents_exist_in_the_catalogue():
    assert set(m._TYPE_TO_INTENT.values()) <= set(m._INTENT_KEYWORDS)


def test_auto_and_all_do_not_imply_intent():
    for tf in ("auto", "all", "", None, "inventado"):
        assert m._intent_de_type_filter(tf) is None, tf


def test_query_without_keyword_but_with_type_filter_is_not_rejected():
    q = "FantasyTeamService createTeam"
    assert m._detect_intent(q) is None            # the old gate rejected it
    intent, note = m._resolve_intent(q, "code")
    assert intent == "snippets"
    assert "derivado de type_filter" in note


def test_plain_question_without_keyword_is_free_search_not_a_rejection():
    """A user asking in normal words must get an answer, not the contract."""
    intent, note = m._resolve_intent("FantasyTeamService createTeam", "auto")
    assert intent is None
    assert "búsqueda libre" in note.lower() or "busqueda libre" in note.lower()


def test_explicit_wins_over_keyword_and_says_so():
    """The real case: type_filter='code' returned the CONVENTIONS section
    because the query carried the word `stack`."""
    q = "show the stack of FantasyTeamService"
    assert m._detect_intent(q) == "conventions"
    intent, note = m._resolve_intent(q, "code")
    assert intent == "snippets"
    assert "SOBREESCRITO" in note
    assert "conventions" in note and "code" in note


def test_no_discrepancy_means_no_noise():
    q = "conventions and naming of the project"
    intent, note = m._resolve_intent(q, "conventions")
    assert intent == "conventions"
    assert note == ""


def test_keyword_only_behaves_as_before():
    q = "architecture of FantasyTeamService"
    assert m._resolve_intent(q, "auto") == (m._detect_intent(q), "")


def test_note_does_not_pollute_the_answer_when_empty():
    assert m._con_nota("", "RESPUESTA") == "RESPUESTA"
    assert m._con_nota("ℹ️ x", "RESPUESTA") == "RESPUESTA\nℹ️ x"
    assert m._con_nota("nota", "HEADER\ncuerpo") == "HEADER\nnota\ncuerpo"


def test_error_message_documents_the_shortcut():
    msg = m._intent_error_message()
    assert "type_filter" in msg and "ATAJO" in msg
    for tipo in ("code", "db_impact", "dependencies", "business_rule"):
        assert tipo in msg


# ============================================================
# The THIRD layer: the conventions fast-path
# ============================================================

def test_fastpath_conventions_does_not_hijack_an_explicit_type_filter():
    """The measured real case: a query with the word `stack` + type_filter='code'
    returned CONVENTIONS FAST (the project catalogue) instead of the code,
    skipping the whole summarizer."""
    assert m._wants_conventions("show the stack of InvoiceController",
                                 intent="snippets", resolved_type="code") is False


def test_fastpath_conventions_fires_when_actually_requested():
    assert m._wants_conventions("conventions of the project",
                                 intent="conventions", resolved_type="conventions")
    # explicit type_filter without keyword
    assert m._wants_conventions("InvoiceController",
                                 intent="conventions", resolved_type="conventions")
    # resolved_type wins even if the intent is another (auto-detected type)
    assert m._wants_conventions("x", intent="snippets", resolved_type="conventions")


def test_fastpath_conventions_by_keyword_only_without_intent():
    """intent=None is the legacy path (multi/analyze_feature): there the keyword
    is still the only available signal."""
    assert m._wants_conventions("naming and stack", intent=None, resolved_type=None)
    assert m._wants_conventions("InvoiceController", intent=None, resolved_type=None) is False


def test_fastpath_conventions_does_not_fire_with_another_declared_intent():
    for intent in ("snippets", "tables", "deps", "architecture", "business", "gaps"):
        assert m._wants_conventions("stack naming variables", intent=intent,
                                     resolved_type="code") is False, intent
