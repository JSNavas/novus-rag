import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo raiz: los tests viven en test/
"""El pilar de contratos, lenguaje por lenguaje (V11.9.109).

Dos agujeros encontrados al verificar en vivo, de la misma familia que el
nodo `name` de PHP: el extractor hablaba TypeScript y el lector esperaba el
formato de TypeScript.

  1. PYTHON no tenia rama en `_extract_contract`: 0 de 306 contratos de este
     propio repo llevaban parametros. `CONTRACT: Method _resolve_intent() in
     novus_mcp.py` — una lista de nombres, que es justo lo que NO sirve: el
     agente que va a llamar algo necesita la firma, y sin ella vuelve al
     fichero.
  2. PHP si tiene rama, pero emite `CONTRACT: store(...)` SIN el prefijo
     `Method `, y el regex del lector lo exigia: 0 de 400 contratos de clinic-app
     casaban, con 2.049 indexados. La superficie salia vacia para todo PHP.
"""
# novus_mcp PRIMERO: carga las claves del .zshrc al importarse, e
# index_project crea su cliente al importarse. Al reves, este fichero
# solo pasaba si otro test habia importado novus_mcp antes.
import novus_mcp as m
import index_project as ip


def _contratos(path, src, lang):
    return ip.extract_all_chunks(path, src, lang)["contracts"]


# ============================================================
# 1. Python
# ============================================================

PY_SRC = '''
def simple(a, b):
    pass

def tipada(query: str, type_filter: str | None) -> tuple[str | None, str]:
    pass

def con_defecto(cache_key: str = "", map_only: bool = False):
    pass

def splats(a, *args, kw_only: int = 3, **kwargs) -> bool:
    pass

def sin_nada() -> str:
    pass

class K:
    def metodo(self, q: list[str] | None = None):
        pass
'''


def test_python_publica_parametros_y_tipos():
    c = _contratos("x.py", PY_SRC, "python")
    firmas = "\n".join(c)
    assert "tipada(query: str, type_filter: str | None) -> tuple[str | None, str]" in firmas
    assert "simple(a, b)" in firmas


def test_python_publica_los_valores_por_defecto():
    """El defecto es parte del contrato: dice que el parametro es opcional."""
    firmas = "\n".join(_contratos("x.py", PY_SRC, "python"))
    assert 'con_defecto(cache_key: str = "", map_only: bool = False)' in firmas


def test_python_no_pierde_args_ni_kwargs():
    firmas = "\n".join(_contratos("x.py", PY_SRC, "python"))
    assert "splats(a, *args, kw_only: int = 3, **kwargs) -> bool" in firmas


def test_python_sin_parametros_sigue_siendo_valido():
    firmas = "\n".join(_contratos("x.py", PY_SRC, "python"))
    assert "sin_nada() -> str" in firmas


def test_python_metodo_de_clase_lleva_su_scope():
    c = [x for x in _contratos("x.py", PY_SRC, "python") if "metodo" in x]
    assert c and "in K" in c[0]
    assert "q: list[str] | None = None" in c[0]


def test_ningun_contrato_python_queda_sin_firma():
    """La regresion exacta: 0 de 306 con parametros."""
    c = _contratos("x.py", PY_SRC, "python")
    con_params = [x for x in c if "()" not in x.split(" in ")[0]]
    assert len(con_params) == 5, c  # todas menos sin_nada()


# ============================================================
# 2. El lector: PHP, Python y TypeScript en la misma superficie
# ============================================================

def test_la_superficie_acepta_el_formato_de_php():
    rows = [
        {"text": "CONTRACT: store($input: array, $id: int): void [app/Actions/A.php]",
         "path": "app/Actions/A.php"},
        {"text": "CONTRACT: __construct($doctor: Doctor) [app/Events/D.php]",
         "path": "app/Events/D.php"},
    ]
    por_fichero, _ = m._group_contracts(rows)
    assert "app/Actions/A.php" in por_fichero
    assert "store($input: array, $id: int): void" in por_fichero["app/Actions/A.php"]


def test_la_superficie_sigue_aceptando_method_y_function():
    rows = [
        {"text": "CONTRACT: Method findAll(q: string) -> Note[] in a.ts [a.ts]", "path": "a.ts"},
        {"text": "CONTRACT: Function Comp({ a, b }: Props) in b.tsx [b.tsx]", "path": "b.tsx"},
    ]
    por_fichero, _ = m._group_contracts(rows)
    assert len(por_fichero) == 2


def test_routes_sigue_sin_contar_como_firma():
    rows = [{"text": "ROUTES: GET /api/x", "path": "routes/api.php"}]
    por_fichero, solo_rutas = m._group_contracts(rows)
    assert por_fichero == {} and solo_rutas == ["routes/api.php"]


def test_los_simbolos_salen_de_php_tambien():
    rows = [{"text": "CONTRACT: store($input: array): void [app/Actions/A.php]",
             "path": "app/Actions/A.php"}]
    pares = m._simbolos_y_firmas(rows)
    assert pares["store"] == ("app/Actions/A.php", "store($input: array): void")


def test_la_firma_no_arrastra_el_scope():
    rows = [{"text": "CONTRACT: Method _resolve_intent(q: str) -> tuple in novus_mcp.py [novus_mcp.py]",
             "path": "novus_mcp.py"}]
    _p, firma = m._simbolos_y_firmas(rows)["_resolve_intent"]
    assert firma == "_resolve_intent(q: str) -> tuple"
    assert " in novus_mcp.py" not in firma


# ===================================================== Rust, Vue y sin parser
# V11.9.112. Ninguno de los tres estaba en lang_map: caian al troceo ciego de
# 3000 chars con `line = i // 80`, sin un contrato y con path:line inventados.
# Medido: 59 .rs de monorepo y 336 .vue (252 de clinic-app, 84 de PYAPP).

_RS = '''use std::fmt;

pub struct Sesion {
    pub id: String,
    intentos: u32,
}

pub enum Estado { Viva, Muerta(String) }

pub trait Identidad {
    fn identity(&self) -> &str;
}

impl fmt::Display for Sesion {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}", self.id)
    }
}

impl Sesion {
    pub fn nueva(id: &str, intentos: u32) -> Result<Self, String> {
        Ok(Sesion { id: id.to_string(), intentos })
    }
}

#[test]
fn crea_sesion() {
    assert!(Sesion::nueva("a", 1).is_ok());
}
'''


def test_rust_publica_la_firma_completa():
    _c = _contratos("src/sesion.rs", _RS, "rust")
    assert any("nueva(id: &str, intentos: u32) -> Result<Self, String> in Sesion" in x
               for x in _c), _c


def test_rust_impl_trait_for_toma_el_tipo_no_el_trait():
    """`impl fmt::Display for Sesion`: el metodo es de Sesion, no de Display."""
    _c = _contratos("src/sesion.rs", _RS, "rust")
    assert any("fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result in Sesion" in x
               for x in _c), _c


def test_rust_struct_y_enum_son_superficie():
    _c = _contratos("src/sesion.rs", _RS, "rust")
    assert any(x.startswith("CONTRACT: Struct Sesion {") and "pub id: String" in x
               for x in _c), _c
    assert any(x.startswith("CONTRACT: Enum Estado {") and "Muerta(String)" in x
               for x in _c), _c


def test_rust_un_test_sin_parametros_sale_sin_parametros():
    _c = _contratos("src/sesion.rs", _RS, "rust")
    assert any("crea_sesion()" in x for x in _c), _c


_VUE = '''<template>
  <div>
    <tr v-for="item in items">
      <td>{{ item }}</td>
    </tr>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'

interface Props { total: number; etiqueta?: string }

function sumar(a: number, b: number): number {
  return a + b
}
</script>

<style scoped>
.x { color: red; }
</style>
'''


def _lineas_ok(src: str, chunks: list[dict]) -> list[str]:
    _L = src.split("\n")
    _mal = []
    for _ch in chunks:
        _first = next((l for l in _ch["text"].split("\n")
                       if l.strip() and not l.startswith("[parte")), "").strip()
        _real = _L[_ch["line"] - 1].strip() if 0 < _ch["line"] <= len(_L) else "<fuera>"
        if _first and _first[:25] not in _real and _real[:25] not in _first:
            _mal.append(f"linea {_ch['line']}: {_first[:30]!r} vs {_real[:30]!r}")
    return _mal


def test_vue_con_plantilla_primero_da_las_lineas_reales():
    """El caso que fallo: plantilla arriba, script abajo. Con relleno de
    espacios el fallback partia el blanco y la linea caia en la plantilla."""
    _r = ip.extract_all_chunks("C.vue", _VUE, "vue")
    assert _lineas_ok(_VUE, _r["chunks"]) == []
    _sumar = next(c for c in _r["chunks"] if "function sumar" in c["text"])
    assert _sumar["line"] == 14


def test_vue_publica_firmas_y_props_del_script():
    _c = ip.extract_all_chunks("C.vue", _VUE, "vue")["contracts"]
    assert any("sumar(a: number, b: number)" in x for x in _c), _c
    assert any("Interface Props" in x and "total: number" in x for x in _c), _c


def test_vue_la_plantilla_se_indexa_con_su_linea():
    _r = ip.extract_all_chunks("C.vue", _VUE, "vue")
    _t = next(c for c in _r["chunks"] if c["text"].startswith("<template>"))
    assert _t["line"] == 1


def test_vue_sin_script_es_solo_plantilla():
    _r = ip.extract_all_chunks("P.vue", "<template>\n  <p>hola</p>\n</template>\n", "vue")
    assert _r["chunks"] and _r["contracts"] == []


def test_sin_parser_las_lineas_son_reales():
    """Antes: `line = i // 80`. En un JSON de lineas largas la "linea 38"
    podia ser la 4, y el agente editaba donde no era."""
    _src = "\n".join('{"k%d": "%s"}' % (i, "x" * 300) for i in range(200))
    _r = ip.extract_all_chunks("datos.json", _src, None)
    assert _lineas_ok(_src, _r["chunks"]) == []
    assert _r["health"] == ""


def test_un_solo_mapa_de_extensiones():
    """Habia tres copias y `novus-rag update` no veia lo que el sync parseaba."""
    for _ext in (".rs", ".vue", ".mts", ".cts"):
        assert _ext in ip.CODE_EXTS
    assert ip.LANG_MAP[".mts"] == "typescript"


def test_el_lector_entiende_struct_y_enum():
    """No basta el extractor: el lector los tiraba, y _simbolos_de_superficie
    creia que el simbolo se llamaba "Struct"."""
    _rows = [
        {"path": "src/s.rs", "text": "CONTRACT: Struct Sesion { pub id: String } [src/s.rs]"},
        {"path": "src/s.rs", "text": "CONTRACT: Enum Estado { Viva; Muerta(String) } [src/s.rs]"},
    ]
    _pf, _ = m._group_contracts(_rows)
    assert _pf["src/s.rs"] == ["Sesion { pub id: String }", "Estado { Viva; Muerta(String) }"]
    assert set(m._simbolos_de_superficie(_rows)) == {"Sesion", "Estado"}


def test_los_paths_mts_y_rs_entran_al_foco():
    assert m._RE_PATH_IN_TEXT.findall("a.mts b.cts c.rs") == ["a.mts", "b.cts", "c.rs"]


# ------------------------------------------- Vue: la API del componente (.113)

def _api(src):
    return [x for x in ip.extract_all_chunks("src/Caja.vue", src, "vue")["contracts"]
            if "Props {" in x or "Emits {" in x]


def test_vue_options_api_publica_sus_props():
    """clinic-app `InvoiceModal.vue`: sin metodos, cero contratos, y el agente
    abria el fichero para ver `props: { invoice: Object, loading: Boolean }`."""
    _src = ("<template><div/></template>\n<script>\nexport default {\n"
            "  props: { invoice: Object, loading: { type: Boolean, required: true } },\n"
            "  emits: ['close'],\n};\n</script>\n")
    assert _api(_src) == [
        "CONTRACT: Interface CajaProps { invoice: Object; loading: Boolean (required) } [src/Caja.vue]",
        "CONTRACT: Interface CajaEmits { close } [src/Caja.vue]",
    ]


def test_vue_define_props_con_tipo():
    _src = ('<script setup lang="ts">\n'
            "const p = defineProps<{ value: string; tone?: 'pos' | 'neg' }>()\n"
            "</script>\n")
    assert _api(_src) == [
        "CONTRACT: Interface CajaProps { value: string; tone?: 'pos' | 'neg' } [src/Caja.vue]"]


def test_vue_define_props_con_objeto():
    _src = ("<script setup>\nconst p = defineProps({ id: Number, nombre: String })\n</script>\n")
    assert _api(_src) == ["CONTRACT: Interface CajaProps { id: Number; nombre: String } [src/Caja.vue]"]


def test_vue_un_props_anidado_no_es_la_api():
    _src = ("<script>\nexport default {\n  data() { return { cfg: { props: { x: 1 } } } },\n};\n</script>\n")
    assert _api(_src) == []


# --------------------------- codigo del modelo presentado como literal (.113)

def test_un_fence_copiado_del_contexto_no_se_marca():
    _ctx = "FILE: a.ts (Line 3)\nfunction f(x) {\n  return x + 1\n}\n"
    _txt = "```ts\n// a.ts:3\nfunction f(x) {\n  return x + 1\n}\n```"
    assert "CÓDIGO DEL MODELO" not in m._marcar_cuerpos_del_llm(_txt, {}, "el índice", contexto=_ctx)


def test_un_fence_redactado_se_marca_aunque_no_haya_cuerpos_literales():
    """La plantilla de InvoiceModal reescrita con `<!-- Reason: -->` que no
    existe en el fichero salia como codigo, sin aviso."""
    _ctx = '<div class="modal fade">\n  <span>x</span>\n</div>\n'
    _txt = ('```vue\n<!-- Reason: tres estados -->\n<div class="modal fade">\n'
            "  <span>x</span>\n</div>\n```")
    assert "CÓDIGO DEL MODELO" in m._marcar_cuerpos_del_llm(_txt, {}, "el índice", contexto=_ctx)


def test_un_fence_identico_a_un_cuerpo_literal_no_se_marca():
    """Medido en vivo: `export default { props }` salia con el aviso de
    CODIGO DEL MODELO justo encima del mismo cuerpo en CUERPOS LITERALES."""
    _lit = {"x": {"path": "a.vue", "line": 296,
                  "text": "export default {\n    props: { invoice: Object },\n};"}}
    _txt = "```js\nexport default {\n    props: { invoice: Object },\n};\n```"
    assert "CÓDIGO DEL MODELO" not in m._marcar_cuerpos_del_llm(_txt, _lit, "x")


def test_body_to_pointer_sin_simbolos_tambien_marca():
    """`_body_to_pointer` salia en `if not literales` antes de marcar nada."""
    _txt = "```html\n<!-- ... -->\n<div v-if=\"loading\">\n</div>\n```"
    assert "CÓDIGO DEL MODELO" in m._body_to_pointer(_txt, {}, "x", contexto="<p>otro</p>")


def test_las_lineas_de_ubicacion_del_modelo_no_cuentan():
    for _l in ("// a/b.ts:36", "// resources/js/X.vue (Line 296)", "<!-- X.vue (Line 1) -->",
               "# FILE: a.py (Line 3-9)", "// a.ts:3-9"):
        assert m._RE_LINEA_UBICACION.match(_l), _l
    # un comentario de verdad SI cuenta: si no esta en el fichero, es inventado
    assert not m._RE_LINEA_UBICACION.match("<!-- billing / invoiced-to -->")
    _ctx = "export default {\n    props: { a: Object },\n};"
    _txt = "```js\n// src/X.vue (Line 296)\nexport default {\n    props: { a: Object },\n};\n```"
    assert "CÓDIGO DEL MODELO" not in m._marcar_cuerpos_del_llm(_txt, {}, "x", contexto=_ctx)


# ============================ SQL: la forma, no la palabra · Supabase (.114)

def _db(src, lang="typescript", path="src/x.ts"):
    return ip.extract_all_chunks(path, src, lang)["db_impact"]


def test_un_mensaje_de_error_no_es_sql():
    """PYAPP: `update football_prediction: ${upErr.message}` salia como
    DB_IMPACT con tabla, en el bloque que se presenta como literal."""
    _src = ("import pg from 'pg'\nclass S {\n  async f() {\n"
            "    throw new Error(`update football_prediction: ${e.message}`)\n  }\n}\n")
    assert _db(_src) == []


def test_texto_de_ayuda_no_es_sql():
    _src = ("import pg from 'pg'\nfunction reg(p) {\n"
            "  p.command('x').description('Update current auth profile')\n"
            "  p.command('y').description('Select the backend from the list')\n}\n")
    assert _db(_src) == []


def test_on_conflict_do_update_set_no_es_una_tabla():
    _src = ("import pg from 'pg'\nfunction set(k, v) {\n  db.prepare(`INSERT INTO settings (key, value) "
            "VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value`).run(k, v)\n}\n")
    _d = _db(_src)
    assert len(_d) == 1 and "tables=[settings]" in _d[0] and "SET" not in _d[0].split("tables=")[1][:12]


def test_el_sql_real_sigue_saliendo_y_las_columnas_del_set():
    _src = ("import pg from 'pg'\nfunction mover(id) {\n  db.prepare(`UPDATE jobs SET location_kind = 'remote', "
            "home_country = NULL WHERE id = ?`).run(id)\n}\n")
    _d = _db(_src)
    assert "tables=[jobs]" in _d[0] and "columns=[location_kind, home_country]" in _d[0]


def test_on_update_no_action_de_una_fk_no_es_un_update():
    _src = ("import pg from 'pg'\nasync function up(q) {\n  await q.query(`ALTER TABLE a ADD CONSTRAINT f "
            "FOREIGN KEY (b) REFERENCES b(id) ON DELETE CASCADE ON UPDATE NO ACTION`)\n}\n")
    assert not any("UPDATE" in x and "tables=[NO]" in x for x in _db(_src))


def test_supabase_js_da_tabla_columnas_y_where():
    """PYAPP: 381 metodos con tabla donde antes habia 19."""
    _src = ("class G {\n  async backfill(p, consensus) {\n"
            "    await this.supabase.db\n      .from('football_predictions')\n"
            "      .update({ star_level: this.starLevelFor(p, consensus.get(p.game_id)) })\n"
            "      .eq('id', p.id)\n  }\n"
            "  async pending() {\n    return this.db.from('football_predictions').select('*')\n"
            "      .not('graded_at', 'is', null).is('star_level', null)\n  }\n}\n")
    _d = _db(_src)
    assert any("backfill ops=[UPDATE] tables=[football_predictions] columns=[star_level] WHERE=[id = p.id]" in x
               for x in _d), _d
    assert any("pending ops=[SELECT] tables=[football_predictions] "
               "WHERE=[graded_at IS NOT null | star_level IS null]" in x for x in _d), _d


def test_supabase_python():
    _src = ('def apply(sb, gid, x):\n    sb.table("games").update({"elo": x}).eq("id", gid).execute()\n')
    _d = _db(_src, "python", "w/m.py")
    assert any("tables=[games] columns=[elo] WHERE=[id = gid]" in x for x in _d), _d


def test_un_filtro_anidado_no_se_pierde():
    """Una condicion que desaparece hace creer que la lectura devuelve filas
    que no devuelve."""
    _acc = ip._supabase_accesos(".from('p').select('*').eq('x', f(a, g(b))).gte('d', since)")
    assert _acc == [("select", "p", [], ["x = f(a, g(b))", "d >= since"])]


def test_los_comentarios_no_son_campos_de_interfaz():
    """PYAPP api/jornada.ts: `Deporte { ...; * vive aquí: la manda el store ...}`."""
    assert ip._campos_de_interfaz(
        "interface A {\n  /** El logo.\n   * Nota: opcional */\n  logo?: string; // url: absoluta\n"
        "  url: 'http://x';\n}") == ["logo?: string", "url: 'http://x'"]


def test_un_path_con_corchetes_no_se_queda_pegado_a_la_firma():
    """Rutas de Next/Vercel: `api/og/[slug].ts` dejaba `in [slug].ts [api/og/[slug].ts]`."""
    _rows = [{"path": "api/og/[slug].ts",
              "text": "CONTRACT: Method handler(req: Request) -> Promise<Response> in [slug].ts [api/og/[slug].ts]"},
             {"path": "src/a.ts", "text": "CONTRACT: Method findAll(x: Tag[]) -> Tag[] in a.ts [src/a.ts]"}]
    _pf, _ = m._group_contracts(_rows)
    assert _pf == {"api/og/[slug].ts": ["handler(req: Request) -> Promise<Response>"],
                   "src/a.ts": ["findAll(x: Tag[]) -> Tag[]"]}


def test_columnas_armadas_en_runtime_no_se_inventan():
    _src = ('import psycopg2\ndef insert_sql(cols):\n'
            '    return f"insert into predictions ({\', \'.join(cols)}) values (%s)"\n')
    _d = _db(_src, "python", "w/p.py")
    assert _d and "tables=[predictions]" in _d[0] and "columns=" not in _d[0], _d


def test_marca_de_codigo_no_salta_si_el_fence_esta_en_otro_bloque_literal():
    _txt = ("### 📦 SNIPPETS\n```ts\nfunction f(a) {\n  return a\n}\n```\n\n"
            "### 🧩 CUERPOS DE LOS FICHEROS DE LA MATRIZ (literal del índice)\n"
            "`a.ts:1`\n```\nfunction f(a) {\n  return a\n}\n```\n")
    _out = m._body_to_pointer(_txt, {}, "x", contexto=m._regiones_literales(_txt))
    assert "CÓDIGO DEL MODELO" not in _out


# ========================= RPC, funciones SQL y el bloque de esquema (.115)

def test_supabase_rpc_deja_rastro():
    """`consensusFor` llama a una funcion de Postgres: sin esto no dejaba rastro
    de BD y el summarizer se invento un SELECT."""
    _src = ("class S {\n  async consensusFor(ids) {\n"
            "    const { data } = await this.supabase.db.rpc('football_community_consensus', { game_ids: ids })\n"
            "    return data\n  }\n}\n")
    assert any("consensusFor ops=[RPC] rpc=[football_community_consensus]" in x for x in _db(_src)), _db(_src)


def test_funcion_sql_con_firma_retorno_y_tablas_sin_ctes():
    _sql = ("create or replace function public.consenso(game_ids uuid[])\n"
            "returns table (game_id uuid, votes integer)\nlanguage sql stable as $$\n"
            "  with pick_rows as (select * from public.tg_picks p join tg_events e on e.id = p.event_id),\n"
            "       agg as (select game_id, count(*) votes from pick_rows group by 1)\n"
            "  select a.* from agg a join lateral (select 1) x on true\n$$;\n")
    _d = ip.extract_all_chunks("supabase/migrations/0154_x.sql", _sql, None)["db_impact"]
    _f = [x for x in _d if x.startswith("DB_FUNCTION:")]
    assert len(_f) == 1, _d
    assert _f[0].startswith("DB_FUNCTION: consenso(game_ids uuid[]) RETURNS table (game_id uuid, votes integer)")
    assert "reads=[tg_picks, tg_events]" in _f[0], _f[0]


def test_escritura_con_esquema_publico_casa():
    """`public.tg_picks`: la tabla se leia como `public` y no casaba nunca."""
    assert ip._sql_writes("insert into public.tg_picks (a) values (1)") == [("insert into", "tg_picks")]
    assert ip._sql_writes("update public.games set x = 1") == [("update", "games")]


def test_la_sentencia_sql_no_se_sale_de_su_cadena():
    """f-string de Python: antes salia `values") rows = [ f" (`."""
    _src = ('import psycopg2\ndef main():\n'
            '    print("insert into elo (team, rating) values")\n'
            '    rows = [ f"  ({t}, {r})" for t, r in x ]\n'
            '    print("update games set elo_applied_at = now()")\n')
    _d = _db(_src, "python", "s/elo.py")
    assert _d and "SQL=[insert into elo (team, rating) values | update games set elo_applied_at = now()]" in _d[0], _d


def test_not_is_se_escribe_is_not():
    _acc = ip._supabase_accesos(".from('p').select('*').not('graded_at', 'is', null).not('x', 'in', '(1,2)')")
    assert _acc[0][3] == ["graded_at IS NOT null", "x NOT IN '(1,2)'"], _acc


def test_el_bloque_de_esquema_ordena_por_la_consulta():
    """PYAPP: la lectura de gradePending se quedaba fuera, detras de las de
    los workers Python, porque el orden era el de la base de datos."""
    _k = m._relevancia_por_consulta("tables written and read by gradePending in football grading")
    _ls = ["DB_READ: _btts_capture ops=[SELECT] tables=[nation_aliases]",
           "DB_READ: gradePending ops=[SELECT] tables=[football_predictions]",
           "DB_READ: fetchMatchups ops=[SELECT] tables=[football_games]"]
    assert sorted(_ls, key=_k)[0].startswith("DB_READ: gradePending")
    # "tables"/"read" son de la pregunta, no del dominio: no puntuan
    assert _k("DB_READ: x ops=[SELECT] tables=[t]") == (0,)


# ===================== parametros de JavaScript y la firma nativa de PHP (.116)

def test_javascript_publica_sus_parametros():
    """clinic-app, budget-app, js-app: 893 de 894 metodos JS sin parametros.
    La gramatica de JS no tiene `required_parameter`."""
    _c = _contratos("s/paymentDraft.js",
                    "export const s = { totalPayment(state) { return 1 }, "
                    "init(invoice, opts = {}, ...rest) {} }\n", "javascript")
    assert any("totalPayment(state)" in x for x in _c), _c
    assert any("init(invoice, opts = {}, ...rest)" in x for x in _c), _c


def test_javascript_desestructuracion_publica_la_clave():
    _c = _contratos("a.js", "function f({ id: userId, name }, [a, b]) {}\n", "javascript")
    assert "f({ id, name }, [ a, b ])" in _c[0], _c


def test_typescript_publica_opcional_y_defecto():
    _c = _contratos("a.ts", "function f(a: number, opts: Opts = {}, b?: string): void {}\n", "typescript")
    assert "f(a: number, opts: Opts = {}, b?: string) -> void" in _c[0], _c


def test_php_firma_nativa_con_defecto():
    """`rules($id: int)` publicaba como obligatorio un parametro opcional, y la
    notacion hibrida disparaba FIRMA INCOMPLETA en cada metodo PHP con tipos."""
    _src = ("<?php\nclass Invoice {\n  public static function rules(int $id = null) {}\n"
            "  public function scopeFilter($query, array $filters): void {}\n"
            "  public function __construct(private readonly Repo $repo, ...$extra) {}\n}\n")
    _c = _contratos("app/Models/Invoice.php", _src, "php")
    assert any("rules(int $id = null)" in x for x in _c), _c
    assert any("scopeFilter($query, array $filters): void" in x for x in _c), _c
    assert any("__construct(private readonly Repo $repo, ...$extra)" in x for x in _c), _c


def test_migracion_laravel_down_no_es_esquema_y_up_dice_lo_que_quita():
    """clinic-app: el indice publicaba `down ... columns=[payer_id]` y
    `up ... columns=[payable]`, cuando el up() BORRA payer_id y crea
    payable_id + payable_type. El agente concluia lo contrario."""
    _src = ("<?php\nclass AddPayableFieldsToPayments extends Migration {\n"
            "  public function up() {\n    Schema::table('payments', function (Blueprint $table) {\n"
            "      $table->dropForeign(['payer_id']);\n      $table->dropColumn('payer_id');\n"
            "      $table->morphs('payable');\n      $table->renameColumn('notes', 'memo');\n    });\n  }\n"
            "  public function down() {\n    Schema::table('payments', function (Blueprint $table) {\n"
            "      $table->dropColumn('payable_id', 'payable_type');\n"
            "      $table->unsignedBigInteger('payer_id')->nullable();\n    });\n  }\n}\n")
    _d = ip.extract_all_chunks("database/migrations/2020_add_payable.php", _src, "php")["db_impact"]
    assert not any(" down " in x or x.startswith("DB_IMPACT: down") for x in _d), _d
    _up = next(x for x in _d if x.startswith("DB_IMPACT: up"))
    assert "columns=[payable_id, payable_type]" in _up and "dropped=[payer_id]" in _up
    assert "renamed=[notes -> memo]" in _up


def test_migracion_laravel_columnas_implicitas():
    _src = ("<?php\nclass CreatePayments extends Migration {\n  public function up() {\n"
            "    Schema::create('payments', function (Blueprint $table) {\n"
            "      $table->id();\n      $table->char('code', 3);\n      $table->timestamps();\n"
            "      $table->softDeletes();\n    });\n  }\n}\n")
    _d = ip.extract_all_chunks("database/migrations/2019_create_payments.php", _src, "php")["db_impact"]
    assert "columns=[code, created_at, updated_at, deleted_at, id]" in _d[0] or \
        all(c in _d[0] for c in ("id", "code", "created_at", "updated_at", "deleted_at")), _d


def test_el_rollback_de_una_migracion_typeorm_no_es_esquema():
    """orders: `down ops=[DELETE] tables=[fantasy_scoring_rule]` en el bloque literal."""
    _src = ("import { MigrationInterface, QueryRunner } from 'typeorm';\n"
            "export class Seed implements MigrationInterface {\n"
            "  public async up(q: QueryRunner): Promise<void> {\n"
            "    await q.query(`INSERT INTO fantasy_scoring_rule (code) VALUES ('A')`);\n  }\n"
            "  public async down(q: QueryRunner): Promise<void> {\n"
            "    await q.query(`DELETE FROM fantasy_scoring_rule`);\n  }\n}\n")
    _d = ip.extract_all_chunks("src/migrations/1700000000000-Seed.ts", _src, "typescript")["db_impact"]
    assert any(x.startswith("DB_IMPACT: up ") for x in _d), _d
    assert not any(x.startswith("DB_IMPACT: down ") for x in _d), _d
