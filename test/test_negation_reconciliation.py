import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: the tests live in test/
"""Two sections of the same answer with different data (V11.9.108).

The surface is requested from LanceDB SEPARATELY and appended after the
summarizer, so the summarizer can honestly deny a symbol that the section below
lists first. It is not an invention: the answer contradicts itself. And the
badge said "indexed desde: <oldest chunk>", which read as the index date.
"""
import novus_mcp as m

CONTRATOS = [
    {"text": "CONTRACT: Method _resolve_intent(query: str, type_filter: str | None) -> tuple [novus_mcp.py]",
     "path": "novus_mcp.py"},
    {"text": "CONTRACT: Function _wants_conventions(query, intent, resolved_type) -> bool [novus_mcp.py]",
     "path": "novus_mcp.py"},
    {"text": "ROUTES: GET /api/x [routes/api.php]", "path": "routes/api.php"},
]

NEGACION = (
    "### 📦 SNIPPETS\n\n"
    "NO_DATA — la query intent=snippets no halló chunks suficientes.\n\n"
    "`_resolve_intent` no aparece en el METHOD INDEX, ni en el CODE INDEX, "
    "ni en ningún chunk del contexto. No hay firma ni cuerpo que mostrar.\n"
)


# ---------- surface symbols ----------

def test_extracts_method_function_and_interface_and_skips_routes():
    symbols = m._simbolos_de_superficie(CONTRATOS)
    assert symbols["_resolve_intent"] == "novus_mcp.py"
    assert "_wants_conventions" in symbols
    assert not any(k.startswith("GET") for k in symbols)


def test_empty_surface_does_not_break():
    assert m._simbolos_de_superficie([]) == {}
    assert m._simbolos_de_superficie([{"text": "", "path": ""}]) == {}


# ---------- the reconciliation ----------

def test_fixes_the_measured_case():
    out = m._reconcile_negation(NEGACION, "_resolve_intent", CONTRATOS)
    assert "CORRECCIÓN DEL ÍNDICE" in out
    assert "`_resolve_intent` — CONTRACT indexado en `novus_mcp.py`" in out
    assert 'body of _resolve_intent implementation' in out
    # it does not delete the original answer: it contradicts it in plain sight
    assert NEGACION in out


def test_does_not_touch_an_answer_without_negation():
    ok = "### 📦 SNIPPETS\n\n**`_resolve_intent(query)`**\n\n```python\ndef _resolve_intent(q): pass\n```"
    assert m._reconcile_negation(ok, "_resolve_intent", CONTRATOS) == ok


def test_does_not_fix_a_symbol_whose_body_was_delivered():
    """If the body is in a code block, the negation is about SOMETHING ELSE."""
    text = (NEGACION.replace("_resolve_intent", "_something_else")
            + "\n```python\ndef _resolve_intent(q, t): return q\n```")
    out = m._reconcile_negation(text, "_resolve_intent", CONTRATOS)
    assert "CORRECCIÓN DEL ÍNDICE" not in out


def test_does_not_fix_symbols_the_query_did_not_ask_for():
    out = m._reconcile_negation(NEGACION, "_resolve_intent", CONTRATOS)
    assert "_wants_conventions" not in out


def test_a_really_missing_symbol_is_still_NO_DATA():
    text = NEGACION.replace("_resolve_intent", "methodThatDoesNotExist")
    out = m._reconcile_negation(text, "methodThatDoesNotExist", CONTRATOS)
    assert "CORRECCIÓN DEL ÍNDICE" not in out


def test_without_contracts_it_invents_nothing():
    assert m._reconcile_negation(NEGACION, "_resolve_intent", []) == NEGACION


# ---------- the freshness badge ----------

def test_badge_with_a_single_date_states_it_verbatim():
    b = m._freshness_badge(["2026-11-24T10:00:58Z"])
    assert "chunks indexados: 2026-11-24T10:00:58Z" in b
    assert "entre" not in b


def test_badge_with_different_dates_gives_the_range_and_explains_it():
    b = m._freshness_badge(["2026-11-24T10:00:58Z", "2026-11-11T18:56:42Z",
                           "2026-11-24T10:00:58Z"])
    assert "2026-11-11T18:56:42Z" in b and "2026-11-24T10:00:58Z" in b
    assert "incremental" in b
    # what read as "the index date" no longer appears alone
    assert "indexed desde" not in b


def test_badge_without_dates_declares_that_the_age_is_not_judgeable():
    for ts in ([], ["", None]):
        badge = m._freshness_badge(ts)
        assert "no se puede juzgar la antigüedad" in badge
        assert "desconocida" not in badge
        assert "RAG FRESCO" not in badge


def test_badge_still_says_fresh_when_there_are_dates():
    for ts in (["2026-11-24T10:00:58Z"], ["a", "b"]):
        assert "RAG FRESCO — fuente de verdad" in m._freshness_badge(ts)


# ============================================================
# The real wording that escaped the first fix
# ============================================================
# v1 of _NEGACION_MARCAS did not cover "ausente" or "firma no disponible", and
# the bug survived the fix: the fix passed the tests and did not fire live.
# The summarizer words the negation however it likes.

NEGACION_REAL = (
    "NO_DATA — la query intent=snippets no halló chunks suficientes.\n\n"
    "- `_resolve_intent`: ausente en [METHOD INDEX], [CODE INDEX] y en todos "
    "los chunks CODE/CONTRACT del contexto. Firma no disponible. "
    "[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge(\"x\")]\n\n"
    "GAP: CUERPO NO DISPONIBLE. No hay chunk CODE ni CONTRACT para `_resolve_intent`.\n"
)


def test_fixes_the_wording_seen_live():
    out = m._reconcile_negation(NEGACION_REAL, "_resolve_intent", CONTRATOS)
    assert "CORRECCIÓN DEL ÍNDICE" in out
    # and it publishes the signature, because the answer said "Firma no disponible"
    assert "_resolve_intent(query: str, type_filter: str | None) -> tuple" in out


def test_negation_variants_cover():
    for phrase in ("`_resolve_intent` está ausente del contexto.",
                   "Firma no disponible para `_resolve_intent`.",
                   "No hay chunk CODE ni CONTRACT para `_resolve_intent`.",
                   "`_resolve_intent` no aparece en ningún chunk.",
                   "`_resolve_intent` no existe en el índice.",
                   "`_resolve_intent` no se muestra: sin firma."):
        assert "CORRECCIÓN DEL ÍNDICE" in m._reconcile_negation(
            phrase, "_resolve_intent", CONTRATOS), phrase


def test_bare_unindexed_body_is_not_a_negation():
    """That label is the CORRECT one when there is a contract and the body is
    missing. If it fired here, every legitimate answer would carry a 'fix'."""
    legit = ("**`_resolve_intent(query, type_filter)`**\n\n"
             "[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge(\"x\")]\n")
    assert m._reconcile_negation(legit, "_resolve_intent", CONTRATOS) == legit


def test_the_signature_comes_out_without_the_trailing_path():
    pairs = m._simbolos_y_firmas(CONTRATOS)
    _path, _signature = pairs["_resolve_intent"]
    assert _path == "novus_mcp.py"
    assert _signature.startswith("_resolve_intent(")
    assert "[novus_mcp.py]" not in _signature
    assert not _signature.startswith("CONTRACT:")


def test_a_verb_from_the_question_is_not_a_symbol():
    """clinic-app: "store payment for an invoice" -> CORRECCION with the `store()`
    from CreateComment.vue, which has nothing to do with it."""
    _contracts = [{"path": "resources/js/Components/Comments/CreateComment.vue",
                   "text": "CONTRACT: Method store() in CreateComment.vue [resources/js/Components/Comments/CreateComment.vue]"}]
    _txt = "### GAPS\n- Método `store` de pagos: NO existe en el contexto."
    assert "CORRECCIÓN" not in m._reconcile_negation(_txt, "store payment for an invoice", _contracts)
    # If the query marks it as code, then it is fixed
    assert "CORRECCIÓN" in m._reconcile_negation(_txt, "body of `store` in comments", _contracts)


def test_php_notation_does_not_trigger_incomplete_signature():
    assert m._params_de("excecute($input: array)", "excecute") == m._params_de(
        "public function excecute(array $input)", "excecute") == ["$input"]
    assert m._params_de("rules($id: int)", "rules") == m._params_de(
        "public static function rules(int $id = null)", "rules") == ["$id"]


def test_a_present_body_is_not_declared_unindexed():
    """proxy, "body of token_for and renew_session": both bodies at the end
    and the prose saying CUERPO NO INDEXADO — Lanzar the same query. A loop."""
    _present = {"token_for": {"path": "token_proxy.py", "line": 430, "text": "def token_for(alias): ..."}}
    _txt = ('`token_for` — [CUERPO NO INDEXADO — Lanzar: search_novus_knowledge("body of token_for '
            'implementation", type_filter="code", projects=["proxy"])]\n'
            "- CUERPO NO DISPONIBLE — `token_for`: no hay chunk CODE.")
    _out = m._apuntar_cuerpos_presentes(_txt, _present)
    assert "[CUERPO LITERAL → token_proxy.py:430, código en 📎 CUERPOS LITERALES]" in _out
    assert "Lanzar" not in _out.split("\n")[0]
    assert "CUERPO DISPONIBLE" in _out
    _c = [{"path": "token_proxy.py", "text": "CONTRACT: Method token_for(alias) [token_proxy.py]"}]
    assert "CORRECCIÓN DEL ÍNDICE" not in m._reconcile_negation(
        "`token_for`: CUERPO NO DISPONIBLE, no aparece", "body of token_for", _c, presentes={"token_for"})


def test_the_injection_recognises_every_language_declaration():
    import re
    _src = open(m.__file__).read()
    _i = _src.index("_DEF_RE_INJECT = re.compile(")
    _expr = _src[_i:_src.index(")\n", _src.index("re.MULTILINE", _i)) + 1]
    _ns = {"re": re}
    exec(_expr, _ns)
    _R = _ns["_DEF_RE_INJECT"]
    for _l, _n in [("def token_for(alias):", "token_for"), ("public function store(Request $r)", "store"),
                   ("pub fn renew() -> Self {", "renew"), ("export default function handler(req) {", "handler"),
                   ("  async findAll(userId) {", "findAll")]:
        assert _R.search(_l).group(1) == _n, _l


def test_the_fix_goes_to_the_subject_of_the_line():
    _present = {"token_for": {"path": "p.py", "line": 1}}
    _l = "- `_keychain_get` — CUERPO NO DISPONIBLE — solo aparece como referencia en `token_for`."
    assert m._limpiar_no_recuperado(_l, _present) == _l
