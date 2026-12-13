import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: the tests live in test/
"""The contracts pillar, language by language (V11.9.109).

Two holes found while verifying live, of the same family as the PHP `name`
node: the extractor spoke TypeScript and the reader expected the TypeScript
format.

  1. PYTHON had no branch in `_extract_contract`: 0 of 306 contracts in this
     very repo carried parameters. `CONTRACT: Method _resolve_intent() in
     novus_mcp.py` — a list of names, which is exactly what does NOT help: the
     agent about to call something needs the signature, and without it goes
     back to the file.
  2. PHP does have a branch, but it emits `CONTRACT: store(...)` WITHOUT the
     `Method ` prefix, and the reader's regex required it: 0 of 400
     clinic-app contracts matched, with 2,049 indexed. The surface came out
     empty for all of PHP.
"""
# novus_mcp FIRST: it loads the keys from .zshrc when imported, and
# index_project creates its client when imported. The other way around, this
# file only passed if another test had imported novus_mcp before.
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


def test_python_publishes_parameters_and_types():
    c = _contratos("x.py", PY_SRC, "python")
    signatures = "\n".join(c)
    assert "tipada(query: str, type_filter: str | None) -> tuple[str | None, str]" in signatures
    assert "simple(a, b)" in signatures


def test_python_publishes_default_values():
    """The default is part of the contract: it says the parameter is optional."""
    signatures = "\n".join(_contratos("x.py", PY_SRC, "python"))
    assert 'con_defecto(cache_key: str = "", map_only: bool = False)' in signatures


def test_python_does_not_lose_args_or_kwargs():
    signatures = "\n".join(_contratos("x.py", PY_SRC, "python"))
    assert "splats(a, *args, kw_only: int = 3, **kwargs) -> bool" in signatures


def test_python_without_parameters_is_still_valid():
    signatures = "\n".join(_contratos("x.py", PY_SRC, "python"))
    assert "sin_nada() -> str" in signatures


def test_python_class_method_carries_its_scope():
    c = [x for x in _contratos("x.py", PY_SRC, "python") if "metodo" in x]
    assert c and "in K" in c[0]
    assert "q: list[str] | None = None" in c[0]


def test_no_python_contract_is_left_without_a_signature():
    """The exact regression: 0 of 306 with parameters."""
    c = _contratos("x.py", PY_SRC, "python")
    with_params = [x for x in c if "()" not in x.split(" in ")[0]]
    assert len(with_params) == 5, c  # all except sin_nada()


# ============================================================
# 2. The reader: PHP, Python and TypeScript on the same surface
# ============================================================

def test_the_surface_accepts_the_php_format():
    rows = [
        {"text": "CONTRACT: store($input: array, $id: int): void [app/Actions/A.php]",
         "path": "app/Actions/A.php"},
        {"text": "CONTRACT: __construct($doctor: Doctor) [app/Events/D.php]",
         "path": "app/Events/D.php"},
    ]
    by_file, _ = m._group_contracts(rows)
    assert "app/Actions/A.php" in by_file
    assert "store($input: array, $id: int): void" in by_file["app/Actions/A.php"]


def test_the_surface_still_accepts_method_and_function():
    rows = [
        {"text": "CONTRACT: Method findAll(q: string) -> Note[] in a.ts [a.ts]", "path": "a.ts"},
        {"text": "CONTRACT: Function Comp({ a, b }: Props) in b.tsx [b.tsx]", "path": "b.tsx"},
    ]
    by_file, _ = m._group_contracts(rows)
    assert len(by_file) == 2


def test_routes_do_not_count_as_a_signature():
    rows = [{"text": "ROUTES: GET /api/x", "path": "routes/api.php"}]
    by_file, routes_only = m._group_contracts(rows)
    assert by_file == {} and routes_only == ["routes/api.php"]


def test_symbols_come_out_of_php_too():
    rows = [{"text": "CONTRACT: store($input: array): void [app/Actions/A.php]",
             "path": "app/Actions/A.php"}]
    pairs = m._simbolos_y_firmas(rows)
    assert pairs["store"] == ("app/Actions/A.php", "store($input: array): void")


def test_the_signature_does_not_drag_the_scope():
    rows = [{"text": "CONTRACT: Method _resolve_intent(q: str) -> tuple in novus_mcp.py [novus_mcp.py]",
             "path": "novus_mcp.py"}]
    _p, signature = m._simbolos_y_firmas(rows)["_resolve_intent"]
    assert signature == "_resolve_intent(q: str) -> tuple"
    assert " in novus_mcp.py" not in signature


# ===================================================== Rust, Vue and no parser
# V11.9.112. None of the three was in lang_map: they fell back to blind chunking
# of 3000 chars with `line = i // 80`, without a contract and with invented
# path:line. Measured: 59 .rs in monorepo and 336 .vue (252 clinic-app, 84 PYAPP).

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


def test_rust_publishes_the_full_signature():
    _c = _contratos("src/sesion.rs", _RS, "rust")
    assert any("nueva(id: &str, intentos: u32) -> Result<Self, String> in Sesion" in x
               for x in _c), _c


def test_rust_impl_trait_for_takes_the_type_not_the_trait():
    """`impl fmt::Display for Sesion`: the method belongs to Sesion, not Display."""
    _c = _contratos("src/sesion.rs", _RS, "rust")
    assert any("fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result in Sesion" in x
               for x in _c), _c


def test_rust_struct_and_enum_are_surface():
    _c = _contratos("src/sesion.rs", _RS, "rust")
    assert any(x.startswith("CONTRACT: Struct Sesion {") and "pub id: String" in x
               for x in _c), _c
    assert any(x.startswith("CONTRACT: Enum Estado {") and "Muerta(String)" in x
               for x in _c), _c


def test_rust_a_test_without_parameters_comes_out_bare():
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


def _lines_ok(src: str, chunks: list[dict]) -> list[str]:
    _L = src.split("\n")
    _bad = []
    for _ch in chunks:
        _first = next((l for l in _ch["text"].split("\n")
                       if l.strip() and not l.startswith("[parte")), "").strip()
        _real = _L[_ch["line"] - 1].strip() if 0 < _ch["line"] <= len(_L) else "<fuera>"
        if _first and _first[:25] not in _real and _real[:25] not in _first:
            _bad.append(f"line {_ch['line']}: {_first[:30]!r} vs {_real[:30]!r}")
    return _bad


def test_vue_with_template_first_gives_the_real_lines():
    """The case that failed: template on top, script below. With space padding
    the fallback split the blank and the line landed in the template."""
    _r = ip.extract_all_chunks("C.vue", _VUE, "vue")
    assert _lines_ok(_VUE, _r["chunks"]) == []
    _sumar = next(c for c in _r["chunks"] if "function sumar" in c["text"])
    assert _sumar["line"] == 14


def test_vue_publishes_script_signatures_and_props():
    _c = ip.extract_all_chunks("C.vue", _VUE, "vue")["contracts"]
    assert any("sumar(a: number, b: number)" in x for x in _c), _c
    assert any("Interface Props" in x and "total: number" in x for x in _c), _c


def test_vue_the_template_is_indexed_with_its_line():
    _r = ip.extract_all_chunks("C.vue", _VUE, "vue")
    _t = next(c for c in _r["chunks"] if c["text"].startswith("<template>"))
    assert _t["line"] == 1


def test_vue_without_script_is_template_only():
    _r = ip.extract_all_chunks("P.vue", "<template>\n  <p>hola</p>\n</template>\n", "vue")
    assert _r["chunks"] and _r["contracts"] == []


def test_without_parser_the_lines_are_real():
    """Before: `line = i // 80`. In a JSON of long lines "line 38" could be
    line 4, and the agent edited somewhere else."""
    _src = "\n".join('{"k%d": "%s"}' % (i, "x" * 300) for i in range(200))
    _r = ip.extract_all_chunks("datos.json", _src, None)
    assert _lines_ok(_src, _r["chunks"]) == []
    assert _r["health"] == ""


def test_a_single_extension_map():
    """There were three copies and `novus-rag update` did not see what sync parsed."""
    for _ext in (".rs", ".vue", ".mts", ".cts"):
        assert _ext in ip.CODE_EXTS
    assert ip.LANG_MAP[".mts"] == "typescript"
    assert ip.LANG_MAP[".go"] == "go"


def test_the_reader_understands_struct_and_enum():
    """The extractor is not enough: the reader dropped them, and
    _simbolos_de_superficie thought the symbol was called "Struct"."""
    _rows = [
        {"path": "src/s.rs", "text": "CONTRACT: Struct Sesion { pub id: String } [src/s.rs]"},
        {"path": "src/s.rs", "text": "CONTRACT: Enum Estado { Viva; Muerta(String) } [src/s.rs]"},
    ]
    _pf, _ = m._group_contracts(_rows)
    assert _pf["src/s.rs"] == ["Sesion { pub id: String }", "Estado { Viva; Muerta(String) }"]
    assert set(m._simbolos_de_superficie(_rows)) == {"Sesion", "Estado"}


def test_mts_and_rs_paths_enter_the_focus():
    assert m._RE_PATH_IN_TEXT.findall("a.mts b.cts c.rs") == ["a.mts", "b.cts", "c.rs"]


# ------------------------------------------- Vue: the component API (.113)

def _api(src):
    return [x for x in ip.extract_all_chunks("src/Caja.vue", src, "vue")["contracts"]
            if "Props {" in x or "Emits {" in x]


def test_vue_options_api_publishes_its_props():
    """clinic-app `InvoiceModal.vue`: no methods, zero contracts, and the agent
    opened the file to see `props: { invoice: Object, loading: Boolean }`."""
    _src = ("<template><div/></template>\n<script>\nexport default {\n"
            "  props: { invoice: Object, loading: { type: Boolean, required: true } },\n"
            "  emits: ['close'],\n};\n</script>\n")
    assert _api(_src) == [
        "CONTRACT: Interface CajaProps { invoice: Object; loading: Boolean (required) } [src/Caja.vue]",
        "CONTRACT: Interface CajaEmits { close } [src/Caja.vue]",
    ]


def test_vue_define_props_with_type():
    _src = ('<script setup lang="ts">\n'
            "const p = defineProps<{ value: string; tone?: 'pos' | 'neg' }>()\n"
            "</script>\n")
    assert _api(_src) == [
        "CONTRACT: Interface CajaProps { value: string; tone?: 'pos' | 'neg' } [src/Caja.vue]"]


def test_vue_define_props_with_object():
    _src = ("<script setup>\nconst p = defineProps({ id: Number, nombre: String })\n</script>\n")
    assert _api(_src) == ["CONTRACT: Interface CajaProps { id: Number; nombre: String } [src/Caja.vue]"]


def test_vue_a_nested_props_is_not_the_api():
    _src = ("<script>\nexport default {\n  data() { return { cfg: { props: { x: 1 } } } },\n};\n</script>\n")
    assert _api(_src) == []


# --------------------------- model code presented as literal (.113)

def test_a_fence_copied_from_the_context_is_not_flagged():
    _ctx = "FILE: a.ts (Line 3)\nfunction f(x) {\n  return x + 1\n}\n"
    _txt = "```ts\n// a.ts:3\nfunction f(x) {\n  return x + 1\n}\n```"
    assert "CÓDIGO DEL MODELO" not in m._marcar_cuerpos_del_llm(_txt, {}, "el índice", contexto=_ctx)


def test_a_rewritten_fence_is_flagged_even_without_literal_bodies():
    """The InvoiceModal template rewritten with `<!-- Reason: -->` that does not
    exist in the file came out as code, with no warning."""
    _ctx = '<div class="modal fade">\n  <span>x</span>\n</div>\n'
    _txt = ('```vue\n<!-- Reason: tres estados -->\n<div class="modal fade">\n'
            "  <span>x</span>\n</div>\n```")
    assert "CÓDIGO DEL MODELO" in m._marcar_cuerpos_del_llm(_txt, {}, "el índice", contexto=_ctx)


def test_a_fence_identical_to_a_literal_body_is_not_flagged():
    """Measured live: `export default { props }` came out with the MODEL CODE
    warning right above the same body in LITERAL BODIES."""
    _lit = {"x": {"path": "a.vue", "line": 296,
                  "text": "export default {\n    props: { invoice: Object },\n};"}}
    _txt = "```js\nexport default {\n    props: { invoice: Object },\n};\n```"
    assert "CÓDIGO DEL MODELO" not in m._marcar_cuerpos_del_llm(_txt, _lit, "x")


def test_body_to_pointer_without_symbols_also_flags():
    """`_body_to_pointer` returned early in `if not literales` before flagging anything."""
    _txt = "```html\n<!-- ... -->\n<div v-if=\"loading\">\n</div>\n```"
    assert "CÓDIGO DEL MODELO" in m._body_to_pointer(_txt, {}, "x", contexto="<p>otro</p>")


def test_the_model_location_lines_do_not_count():
    for _l in ("// a/b.ts:36", "// resources/js/X.vue (Line 296)", "<!-- X.vue (Line 1) -->",
               "# FILE: a.py (Line 3-9)", "// a.ts:3-9"):
        assert m._RE_LINEA_UBICACION.match(_l), _l
    # a real comment DOES count: if it is not in the file, it is invented
    assert not m._RE_LINEA_UBICACION.match("<!-- billing / invoiced-to -->")
    _ctx = "export default {\n    props: { a: Object },\n};"
    _txt = "```js\n// src/X.vue (Line 296)\nexport default {\n    props: { a: Object },\n};\n```"
    assert "CÓDIGO DEL MODELO" not in m._marcar_cuerpos_del_llm(_txt, {}, "x", contexto=_ctx)


# ============================ SQL: the shape, not the word · Supabase (.114)

def _db(src, lang="typescript", path="src/x.ts"):
    return ip.extract_all_chunks(path, src, lang)["db_impact"]


def test_an_error_message_is_not_sql():
    """PYAPP: `update football_prediction: ${upErr.message}` came out as
    DB_IMPACT with a table, in the block presented as literal."""
    _src = ("import pg from 'pg'\nclass S {\n  async f() {\n"
            "    throw new Error(`update football_prediction: ${e.message}`)\n  }\n}\n")
    assert _db(_src) == []


def test_help_text_is_not_sql():
    _src = ("import pg from 'pg'\nfunction reg(p) {\n"
            "  p.command('x').description('Update current auth profile')\n"
            "  p.command('y').description('Select the backend from the list')\n}\n")
    assert _db(_src) == []


def test_on_conflict_do_update_set_is_not_a_table():
    _src = ("import pg from 'pg'\nfunction set(k, v) {\n  db.prepare(`INSERT INTO settings (key, value) "
            "VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value`).run(k, v)\n}\n")
    _d = _db(_src)
    assert len(_d) == 1 and "tables=[settings]" in _d[0] and "SET" not in _d[0].split("tables=")[1][:12]


def test_real_sql_still_comes_out_and_so_do_the_set_columns():
    _src = ("import pg from 'pg'\nfunction mover(id) {\n  db.prepare(`UPDATE jobs SET location_kind = 'remote', "
            "home_country = NULL WHERE id = ?`).run(id)\n}\n")
    _d = _db(_src)
    assert "tables=[jobs]" in _d[0] and "columns=[location_kind, home_country]" in _d[0]


def test_on_update_no_action_of_a_fk_is_not_an_update():
    _src = ("import pg from 'pg'\nasync function up(q) {\n  await q.query(`ALTER TABLE a ADD CONSTRAINT f "
            "FOREIGN KEY (b) REFERENCES b(id) ON DELETE CASCADE ON UPDATE NO ACTION`)\n}\n")
    assert not any("UPDATE" in x and "tables=[NO]" in x for x in _db(_src))


def test_supabase_js_gives_table_columns_and_where():
    """PYAPP: 381 methods with a table where there used to be 19."""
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


def test_a_nested_filter_is_not_lost():
    """A condition that disappears makes you believe the read returns rows it
    does not return."""
    _acc = ip._supabase_accesos(".from('p').select('*').eq('x', f(a, g(b))).gte('d', since)")
    assert _acc == [("select", "p", [], ["x = f(a, g(b))", "d >= since"])]


def test_comments_are_not_interface_fields():
    """PYAPP api/jornada.ts: `Deporte { ...; * vive aquí: la manda el store ...}`."""
    assert ip._fields_de_interfaz(
        "interface A {\n  /** El logo.\n   * Nota: opcional */\n  logo?: string; // url: absoluta\n"
        "  url: 'http://x';\n}") == ["logo?: string", "url: 'http://x'"]


def test_a_path_with_brackets_does_not_stick_to_the_signature():
    """Next/Vercel routes: `api/og/[slug].ts` left `in [slug].ts [api/og/[slug].ts]`."""
    _rows = [{"path": "api/og/[slug].ts",
              "text": "CONTRACT: Method handler(req: Request) -> Promise<Response> in [slug].ts [api/og/[slug].ts]"},
             {"path": "src/a.ts", "text": "CONTRACT: Method findAll(x: Tag[]) -> Tag[] in a.ts [src/a.ts]"}]
    _pf, _ = m._group_contracts(_rows)
    assert _pf == {"api/og/[slug].ts": ["handler(req: Request) -> Promise<Response>"],
                   "src/a.ts": ["findAll(x: Tag[]) -> Tag[]"]}


def test_columns_built_at_runtime_are_not_invented():
    _src = ('import psycopg2\ndef insert_sql(cols):\n'
            '    return f"insert into predictions ({\', \'.join(cols)}) values (%s)"\n')
    _d = _db(_src, "python", "w/p.py")
    assert _d and "tables=[predictions]" in _d[0] and "columns=" not in _d[0], _d


def test_code_flag_does_not_fire_if_the_fence_is_in_another_literal_block():
    _txt = ("### 📦 SNIPPETS\n```ts\nfunction f(a) {\n  return a\n}\n```\n\n"
            "### 🧩 CUERPOS DE LOS FICHEROS DE LA MATRIZ (literal del índice)\n"
            "`a.ts:1`\n```\nfunction f(a) {\n  return a\n}\n```\n")
    _out = m._body_to_pointer(_txt, {}, "x", contexto=m._regiones_literales(_txt))
    assert "CÓDIGO DEL MODELO" not in _out


# ========================= RPC, SQL functions and the schema block (.115)

def test_supabase_rpc_leaves_a_trace():
    """`consensusFor` calls a Postgres function: without this it left no DB
    trace and the summarizer invented a SELECT."""
    _src = ("class S {\n  async consensusFor(ids) {\n"
            "    const { data } = await this.supabase.db.rpc('football_community_consensus', { game_ids: ids })\n"
            "    return data\n  }\n}\n")
    assert any("consensusFor ops=[RPC] rpc=[football_community_consensus]" in x for x in _db(_src)), _db(_src)


def test_sql_function_with_signature_return_and_tables_without_ctes():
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


def test_write_with_public_schema_matches():
    """`public.tg_picks`: the table was read as `public` and never matched."""
    assert ip._sql_writes("insert into public.tg_picks (a) values (1)") == [("insert into", "tg_picks")]
    assert ip._sql_writes("update public.games set x = 1") == [("update", "games")]


def test_the_sql_statement_does_not_escape_its_string():
    """Python f-string: before it came out as `values") rows = [ f" (`."""
    _src = ('import psycopg2\ndef main():\n'
            '    print("insert into elo (team, rating) values")\n'
            '    rows = [ f"  ({t}, {r})" for t, r in x ]\n'
            '    print("update games set elo_applied_at = now()")\n')
    _d = _db(_src, "python", "s/elo.py")
    assert _d and "SQL=[insert into elo (team, rating) values | update games set elo_applied_at = now()]" in _d[0], _d


def test_not_is_is_written_is_not():
    _acc = ip._supabase_accesos(".from('p').select('*').not('graded_at', 'is', null).not('x', 'in', '(1,2)')")
    assert _acc[0][3] == ["graded_at IS NOT null", "x NOT IN '(1,2)'"], _acc


def test_the_schema_block_sorts_by_the_query():
    """PYAPP: the gradePending read was left out, behind the Python workers'
    reads, because the order was the database's order."""
    _k = m._get_query_relevance("tables written and read by gradePending in football grading")
    _ls = ["DB_READ: _btts_capture ops=[SELECT] tables=[nation_aliases]",
           "DB_READ: gradePending ops=[SELECT] tables=[football_predictions]",
           "DB_READ: fetchMatchups ops=[SELECT] tables=[football_games]"]
    assert sorted(_ls, key=_k)[0].startswith("DB_READ: gradePending")
    # "tables"/"read" come from the question, not the domain: they do not score
    assert _k("DB_READ: x ops=[SELECT] tables=[t]") == (0,)


# ===================== JavaScript parameters and PHP's native signature (.116)

def test_javascript_publishes_its_parameters():
    """clinic-app, budget-app, js-app: 893 of 894 JS methods without parameters.
    The JS grammar has no `required_parameter`."""
    _c = _contratos("s/paymentDraft.js",
                    "export const s = { totalPayment(state) { return 1 }, "
                    "init(invoice, opts = {}, ...rest) {} }\n", "javascript")
    assert any("totalPayment(state)" in x for x in _c), _c
    assert any("init(invoice, opts = {}, ...rest)" in x for x in _c), _c


def test_javascript_destructuring_publishes_the_key():
    _c = _contratos("a.js", "function f({ id: userId, name }, [a, b]) {}\n", "javascript")
    assert "f({ id, name }, [ a, b ])" in _c[0], _c


def test_typescript_publishes_optional_and_default():
    _c = _contratos("a.ts", "function f(a: number, opts: Opts = {}, b?: string): void {}\n", "typescript")
    assert "f(a: number, opts: Opts = {}, b?: string) -> void" in _c[0], _c


def test_php_native_signature_with_default():
    """`rules($id: int)` published an optional parameter as required, and the
    hybrid notation triggered INCOMPLETE SIGNATURE on every typed PHP method."""
    _src = ("<?php\nclass Invoice {\n  public static function rules(int $id = null) {}\n"
            "  public function scopeFilter($query, array $filters): void {}\n"
            "  public function __construct(private readonly Repo $repo, ...$extra) {}\n}\n")
    _c = _contratos("app/Models/Invoice.php", _src, "php")
    assert any("rules(int $id = null)" in x for x in _c), _c
    assert any("scopeFilter($query, array $filters): void" in x for x in _c), _c
    assert any("__construct(private readonly Repo $repo, ...$extra)" in x for x in _c), _c


def test_laravel_migration_down_is_not_schema_and_up_says_what_it_removes():
    """clinic-app: the index published `down ... columns=[payer_id]` and
    `up ... columns=[payable]`, when up() DROPS payer_id and creates
    payable_id + payable_type. The agent concluded the opposite."""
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


def test_laravel_migration_implicit_columns():
    _src = ("<?php\nclass CreatePayments extends Migration {\n  public function up() {\n"
            "    Schema::create('payments', function (Blueprint $table) {\n"
            "      $table->id();\n      $table->char('code', 3);\n      $table->timestamps();\n"
            "      $table->softDeletes();\n    });\n  }\n}\n")
    _d = ip.extract_all_chunks("database/migrations/2019_create_payments.php", _src, "php")["db_impact"]
    assert "columns=[code, created_at, updated_at, deleted_at, id]" in _d[0] or \
        all(c in _d[0] for c in ("id", "code", "created_at", "updated_at", "deleted_at")), _d


def test_the_rollback_of_a_typeorm_migration_is_not_schema():
    """orders: `down ops=[DELETE] tables=[fantasy_scoring_rule]` in the literal block."""
    _src = ("import { MigrationInterface, QueryRunner } from 'typeorm';\n"
            "export class Seed implements MigrationInterface {\n"
            "  public async up(q: QueryRunner): Promise<void> {\n"
            "    await q.query(`INSERT INTO fantasy_scoring_rule (code) VALUES ('A')`);\n  }\n"
            "  public async down(q: QueryRunner): Promise<void> {\n"
            "    await q.query(`DELETE FROM fantasy_scoring_rule`);\n  }\n}\n")
    _d = ip.extract_all_chunks("src/migrations/1700000000000-Seed.ts", _src, "typescript")["db_impact"]
    assert any(x.startswith("DB_IMPACT: up ") for x in _d), _d
    assert not any(x.startswith("DB_IMPACT: down ") for x in _d), _d
