import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo raiz: los tests viven en test/
"""El porton de intent y el type_filter explicito (V11.9.107).

Habia dos capas y solo una hacia caso al parametro: la de recuperacion
respetaba `type_filter`, la de presentacion lo ignoraba y decidia la seccion
por keyword de la query. No era "gana una capa": las dos se CONTRADECIAN —
el motor traia chunks CODE y el prompt pedia una seccion CONVENTIONS.
"""
import novus_mcp as m


def test_cada_tipo_del_indice_tiene_intent():
    """Si se anade un tipo a VALID_TYPES sin mapearlo, un type_filter valido
    volveria a no implicar intencion y el REJECT reaparece en silencio."""
    faltan = m.VALID_TYPES - set(m._TYPE_TO_INTENT)
    assert not faltan, f"tipos sin intent: {sorted(faltan)}"
    # y al contrario: no mapear tipos que el indice no tiene
    sobran = set(m._TYPE_TO_INTENT) - m.VALID_TYPES
    assert not sobran, f"intents de tipos inexistentes: {sorted(sobran)}"


def test_los_intents_derivados_existen_en_el_catalogo():
    assert set(m._TYPE_TO_INTENT.values()) <= set(m._INTENT_KEYWORDS)


def test_auto_y_all_no_implican_intent():
    for tf in ("auto", "all", "", None, "inventado"):
        assert m._intent_de_type_filter(tf) is None, tf


def test_query_sin_keyword_pero_con_type_filter_no_se_rechaza():
    q = "FantasyTeamService createTeam"
    assert m._detect_intent(q) is None            # el porton viejo rechazaba
    intent, nota = m._resolve_intent(q, "code")
    assert intent == "snippets"
    assert "derivado de type_filter" in nota


def test_query_sin_keyword_y_sin_type_filter_sigue_rechazada():
    """La decision A (fail-fast) sigue en pie donde importa."""
    intent, nota = m._resolve_intent("FantasyTeamService createTeam", "auto")
    assert intent is None
    assert nota == ""


def test_el_explicito_gana_a_la_keyword_y_lo_dice():
    """El caso real: type_filter='code' devolvia la seccion CONVENTIONS
    porque la query llevaba la palabra `stack`."""
    q = "show the stack of FantasyTeamService"
    assert m._detect_intent(q) == "conventions"
    intent, nota = m._resolve_intent(q, "code")
    assert intent == "snippets"
    assert "SOBREESCRITO" in nota
    assert "conventions" in nota and "code" in nota


def test_sin_discrepancia_no_hay_ruido():
    q = "conventions and naming of the project"
    intent, nota = m._resolve_intent(q, "conventions")
    assert intent == "conventions"
    assert nota == ""


def test_solo_keyword_se_comporta_como_antes():
    q = "architecture of FantasyTeamService"
    assert m._resolve_intent(q, "auto") == (m._detect_intent(q), "")


def test_la_nota_no_contamina_la_respuesta_cuando_esta_vacia():
    assert m._con_nota("", "RESPUESTA") == "RESPUESTA"
    assert m._con_nota("ℹ️ x", "RESPUESTA") == "RESPUESTA\nℹ️ x"
    assert m._con_nota("nota", "HEADER\ncuerpo") == "HEADER\nnota\ncuerpo"


def test_el_mensaje_de_error_documenta_el_atajo():
    msg = m._intent_error_message()
    assert "type_filter" in msg and "ATAJO" in msg
    for tipo in ("code", "db_impact", "dependencies", "business_rule"):
        assert tipo in msg


# ============================================================
# La TERCERA capa: el fast-path de conventions
# ============================================================

def test_fastpath_conventions_no_secuestra_un_type_filter_explicito():
    """El caso real medido: query con la palabra `stack` + type_filter='code'
    devolvia CONVENTIONS FAST (el catalogo del proyecto) en vez del codigo,
    saltandose el summarizer entero."""
    assert m._quiere_conventions("show the stack of InvoiceController",
                                 intent="snippets", resolved_type="code") is False


def test_fastpath_conventions_salta_cuando_de_verdad_se_piden():
    assert m._quiere_conventions("conventions of the project",
                                 intent="conventions", resolved_type="conventions")
    # type_filter explicito sin keyword
    assert m._quiere_conventions("InvoiceController",
                                 intent="conventions", resolved_type="conventions")
    # resolved_type manda aunque el intent sea otro (auto-deteccion de tipo)
    assert m._quiere_conventions("x", intent="snippets", resolved_type="conventions")


def test_fastpath_conventions_por_keyword_solo_sin_intent():
    """intent=None es el camino legacy (multi/analyze_feature): ahi la keyword
    sigue siendo la unica senal disponible."""
    assert m._quiere_conventions("naming and stack", intent=None, resolved_type=None)
    assert m._quiere_conventions("InvoiceController", intent=None, resolved_type=None) is False


def test_fastpath_conventions_no_salta_con_otro_intent_declarado():
    for intent in ("snippets", "tables", "deps", "architecture", "business", "gaps"):
        assert m._quiere_conventions("stack naming variables", intent=intent,
                                     resolved_type="code") is False, intent
