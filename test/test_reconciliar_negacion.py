import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo raiz: los tests viven en test/
"""Dos secciones de la misma respuesta con datos distintos (V11.9.108).

La superficie se pide a LanceDB APARTE y se pega despues del summarizer, asi
que el summarizer puede negar con toda honestidad un simbolo que la seccion de
abajo lista en primera posicion. No es invencion: la respuesta se contradice
sola. Y el badge decia "indexed desde: <el chunk mas viejo>", que se leia como
la fecha del indice.
"""
import novus_mcp as m

CONTRATOS = [
    {"text": "CONTRACT: Method _resolve_intent(query: str, type_filter: str | None) -> tuple [novus_mcp.py]",
     "path": "novus_mcp.py"},
    {"text": "CONTRACT: Function _quiere_conventions(query, intent, resolved_type) -> bool [novus_mcp.py]",
     "path": "novus_mcp.py"},
    {"text": "ROUTES: GET /api/x [routes/api.php]", "path": "routes/api.php"},
]

NEGACION = (
    "### 📦 SNIPPETS\n\n"
    "NO_DATA — la query intent=snippets no halló chunks suficientes.\n\n"
    "`_resolve_intent` no aparece en el METHOD INDEX, ni en el CODE INDEX, "
    "ni en ningún chunk del contexto. No hay firma ni cuerpo que mostrar.\n"
)


# ---------- simbolos de la superficie ----------

def test_extrae_method_function_e_interface_y_omite_routes():
    simbolos = m._simbolos_de_superficie(CONTRATOS)
    assert simbolos["_resolve_intent"] == "novus_mcp.py"
    assert "_quiere_conventions" in simbolos
    assert not any(k.startswith("GET") for k in simbolos)


def test_superficie_vacia_no_rompe():
    assert m._simbolos_de_superficie([]) == {}
    assert m._simbolos_de_superficie([{"text": "", "path": ""}]) == {}


# ---------- la reconciliacion ----------

def test_corrige_el_caso_medido():
    out = m._reconciliar_negacion(NEGACION, "_resolve_intent", CONTRATOS)
    assert "CORRECCIÓN DEL ÍNDICE" in out
    assert "`_resolve_intent` — CONTRACT indexado en `novus_mcp.py`" in out
    assert 'body of _resolve_intent implementation' in out
    # no borra la respuesta original: la contradice a la vista
    assert NEGACION in out


def test_no_toca_una_respuesta_sin_negacion():
    ok = "### 📦 SNIPPETS\n\n**`_resolve_intent(query)`**\n\n```python\ndef _resolve_intent(q): pass\n```"
    assert m._reconciliar_negacion(ok, "_resolve_intent", CONTRATOS) == ok


def test_no_corrige_un_simbolo_cuyo_cuerpo_si_entrego():
    """Si el cuerpo esta en un bloque de codigo, la negacion es de OTRA cosa."""
    texto = (NEGACION.replace("_resolve_intent", "_otra_cosa")
             + "\n```python\ndef _resolve_intent(q, t): return q\n```")
    out = m._reconciliar_negacion(texto, "_resolve_intent", CONTRATOS)
    assert "CORRECCIÓN DEL ÍNDICE" not in out


def test_no_corrige_simbolos_que_la_query_no_pidio():
    out = m._reconciliar_negacion(NEGACION, "_resolve_intent", CONTRATOS)
    assert "_quiere_conventions" not in out


def test_simbolo_inexistente_de_verdad_sigue_siendo_NO_DATA():
    texto = NEGACION.replace("_resolve_intent", "metodoQueNoExiste")
    out = m._reconciliar_negacion(texto, "metodoQueNoExiste", CONTRATOS)
    assert "CORRECCIÓN DEL ÍNDICE" not in out


def test_sin_contratos_no_inventa_nada():
    assert m._reconciliar_negacion(NEGACION, "_resolve_intent", []) == NEGACION


# ---------- el badge de frescura ----------

def test_badge_con_una_sola_fecha_la_dice_tal_cual():
    b = m._badge_frescura(["2026-11-24T10:00:58Z"])
    assert "chunks indexados: 2026-11-24T10:00:58Z" in b
    assert "entre" not in b


def test_badge_con_fechas_distintas_da_el_rango_y_lo_explica():
    b = m._badge_frescura(["2026-11-24T10:00:58Z", "2026-11-11T18:56:42Z",
                           "2026-11-24T10:00:58Z"])
    assert "2026-11-11T18:56:42Z" in b and "2026-11-24T10:00:58Z" in b
    assert "incremental" in b
    # lo que se leia como "la fecha del indice" ya no aparece solo
    assert "indexed desde" not in b


def test_badge_sin_fechas_lo_declara():
    assert "desconocida" in m._badge_frescura([])
    assert "desconocida" in m._badge_frescura(["", None])


def test_badge_sigue_diciendo_fresco():
    for ts in ([], ["2026-11-24T10:00:58Z"], ["a", "b"]):
        assert "RAG FRESCO — fuente de verdad" in m._badge_frescura(ts)


# ============================================================
# La redaccion real que se escapo al primer arreglo
# ============================================================
# La v1 de _NEGACION_MARCAS no cubria "ausente" ni "firma no disponible", y el
# bug sobrevivio al arreglo: el fix pasaba los tests y en vivo no disparaba.
# El summarizer redacta la negacion como quiere.

NEGACION_REAL = (
    "NO_DATA — la query intent=snippets no halló chunks suficientes.\n\n"
    "- `_resolve_intent`: ausente en [METHOD INDEX], [CODE INDEX] y en todos "
    "los chunks CODE/CONTRACT del contexto. Firma no disponible. "
    "[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge(\"x\")]\n\n"
    "GAP: CUERPO NO DISPONIBLE. No hay chunk CODE ni CONTRACT para `_resolve_intent`.\n"
)


def test_corrige_la_redaccion_que_se_vio_en_vivo():
    out = m._reconciliar_negacion(NEGACION_REAL, "_resolve_intent", CONTRATOS)
    assert "CORRECCIÓN DEL ÍNDICE" in out
    # y publica la firma, porque la respuesta decia "Firma no disponible"
    assert "_resolve_intent(query: str, type_filter: str | None) -> tuple" in out


def test_variantes_de_negacion_cubiertas():
    for frase in ("`_resolve_intent` está ausente del contexto.",
                  "Firma no disponible para `_resolve_intent`.",
                  "No hay chunk CODE ni CONTRACT para `_resolve_intent`.",
                  "`_resolve_intent` no aparece en ningún chunk.",
                  "`_resolve_intent` no existe en el índice.",
                  "`_resolve_intent` no se muestra: sin firma."):
        assert "CORRECCIÓN DEL ÍNDICE" in m._reconciliar_negacion(
            frase, "_resolve_intent", CONTRATOS), frase


def test_cuerpo_no_indexado_a_secas_no_es_una_negacion():
    """Esa etiqueta es la CORRECTA cuando hay contrato y falta el cuerpo.
    Si disparara aqui, cada respuesta legitima llevaria una 'correccion'."""
    legitimo = ("**`_resolve_intent(query, type_filter)`**\n\n"
                "[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge(\"x\")]\n")
    assert m._reconciliar_negacion(legitimo, "_resolve_intent", CONTRATOS) == legitimo


def test_la_firma_sale_sin_el_path_del_final():
    pares = m._simbolos_y_firmas(CONTRATOS)
    _path, _firma = pares["_resolve_intent"]
    assert _path == "novus_mcp.py"
    assert _firma.startswith("_resolve_intent(")
    assert "[novus_mcp.py]" not in _firma
    assert not _firma.startswith("CONTRACT:")


def test_un_verbo_de_la_pregunta_no_es_un_simbolo():
    """clinic-app: "store payment for an invoice" -> CORRECCION con el `store()`
    de CreateComment.vue, que no tiene nada que ver."""
    _contratos = [{"path": "resources/js/Components/Comments/CreateComment.vue",
                   "text": "CONTRACT: Method store() in CreateComment.vue [resources/js/Components/Comments/CreateComment.vue]"}]
    _txt = "### GAPS\n- Método `store` de pagos: NO existe en el contexto."
    assert "CORRECCIÓN" not in m._reconciliar_negacion(_txt, "store payment for an invoice", _contratos)
    # Si la query lo marca como codigo, si se corrige
    assert "CORRECCIÓN" in m._reconciliar_negacion(_txt, "body of `store` in comments", _contratos)


def test_la_notacion_de_php_no_dispara_firma_incompleta():
    assert m._params_de("excecute($input: array)", "excecute") == m._params_de(
        "public function excecute(array $input)", "excecute") == ["$input"]
    assert m._params_de("rules($id: int)", "rules") == m._params_de(
        "public static function rules(int $id = null)", "rules") == ["$id"]


def test_un_cuerpo_presente_no_se_declara_no_indexado():
    """proxy, "body of token_for and renew_session": los dos cuerpos al final
    y la prosa diciendo CUERPO NO INDEXADO — Lanzar la misma query. Un bucle."""
    _pres = {"token_for": {"path": "token_proxy.py", "line": 430, "text": "def token_for(alias): ..."}}
    _txt = ('`token_for` — [CUERPO NO INDEXADO — Lanzar: search_novus_knowledge("body of token_for '
            'implementation", type_filter="code", projects=["proxy"])]\n'
            "- CUERPO NO DISPONIBLE — `token_for`: no hay chunk CODE.")
    _out = m._apuntar_cuerpos_presentes(_txt, _pres)
    assert "[CUERPO LITERAL → token_proxy.py:430, código en 📎 CUERPOS LITERALES]" in _out
    assert "Lanzar" not in _out.split("\n")[0]
    assert "CUERPO DISPONIBLE" in _out
    _c = [{"path": "token_proxy.py", "text": "CONTRACT: Method token_for(alias) [token_proxy.py]"}]
    assert "CORRECCIÓN DEL ÍNDICE" not in m._reconciliar_negacion(
        "`token_for`: CUERPO NO DISPONIBLE, no aparece", "body of token_for", _c, presentes={"token_for"})


def test_la_inyeccion_reconoce_declaraciones_de_cada_lenguaje():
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


def test_la_correccion_va_al_sujeto_de_la_linea():
    _pres = {"token_for": {"path": "p.py", "line": 1}}
    _l = "- `_keychain_get` — CUERPO NO DISPONIBLE — solo aparece como referencia en `token_for`."
    assert m._limpiar_no_recuperado(_l, _pres) == _l
