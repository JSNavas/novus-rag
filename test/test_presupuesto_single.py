import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo raiz: los tests viven en test/
"""El presupuesto de tamaño en la query SINGLE (V11.9.110).

Medido en monorepo-app (122.050 chunks): `architecture` salia a
99 KB y `surface of <fichero>` a 120 KB, por encima del limite de resultado
de tool del cliente. Los topes por CONTEO (48 ficheros x 30 simbolos) son 4 KB
en un repo pequeño y 107 KB aqui; lo que manda es el reparto del tope.
"""
import novus_mcp as M


def _superficie(n_ficheros: int, n_simbolos: int = 30, pre: str = "pkg") -> str:
    _l = [f"\n\n{M._CAB_SUPERFICIE} (literal del índice)",
          "_Firmas indexadas por fichero._"]
    for _i in range(n_ficheros):
        _l.append(f"  {pre}/mod{_i}/fichero{_i}.ts")
        for _j in range(n_simbolos):
            _l.append(f"      simbolo{_j}(value: Record<string, unknown>, "
                      f"opts: Partial<Options{_j}>) -> Promise<Result | null>")
    return "\n".join(_l)


def _rutas(n: int) -> str:
    return (f"\n\n{M._CAB_RUTAS} (literal del índice)\n_Orden._\n"
            + "\n".join(f"  GET /api/recurso{_i}/:id en server/routes{_i}.ts"
                        for _i in range(n)))


# ---------------------------------------------------------------- lo que cabe

def test_lo_que_cabe_no_se_toca():
    _sup = _superficie(3, 4)
    _fijo = "cabecera\nprosa corta"
    _out = M._presupuesto_single(_fijo, {"superficie": _sup}, "q", "snippets")
    assert _out == _fijo + _sup


def test_sin_bloques_devuelve_solo_lo_fijo():
    assert M._presupuesto_single("solo prosa", {}, "q", None) == "solo prosa"


# ------------------------------------------------- el caso medido en vivo

def test_el_caso_de_la_flota_entra_en_el_tope():
    # 46 ficheros x 30 simbolos ~= 107 KB, que es lo que se midio.
    _sup = _superficie(46)
    assert len(_sup) > 100_000, len(_sup)
    _out = M._presupuesto_single("cab\nprosa", {"superficie": _sup},
                                 "architecture and modules map", "architecture")
    assert len(_out) <= M._TOPE_ANALYZE


def test_el_recorte_se_declara_y_dice_como_pedirlo():
    _out = M._presupuesto_single("cab", {"superficie": _superficie(46)},
                                 "architecture map", "architecture")
    assert "omitidas por presupuesto" in _out
    assert "type_filter=\"contract\"" in _out


def test_los_tres_bloques_juntos_tambien_entran():
    _out = M._presupuesto_single(
        "cab\nprosa",
        {"esquema": "\n\n" + M._CAB_ESQUEMA + " (x)\n_n_\n" + "  fila\n" * 2000,
         "rutas": _rutas(800), "superficie": _superficie(46)},
        "architecture map", "architecture")
    assert len(_out) <= M._TOPE_ANALYZE
    # Y ninguno desaparece entero: un bloque ausente se lee como inexistente.
    for _cab in (M._CAB_ESQUEMA, M._CAB_RUTAS, M._CAB_SUPERFICIE):
        assert _cab in _out


# ------------------------------------------------------------------ el foco

def test_la_query_que_nombra_un_fichero_enfoca_la_superficie():
    _sup = _superficie(46)
    _out = M._presupuesto_single("cab", {"superficie": _sup},
                                 "surface of fichero7.ts", "snippets")
    # Las firmas del que se pidio estan; las de otro fichero, colapsadas.
    assert "pkg/mod7/fichero7.ts" in _out
    _i = _out.index("pkg/mod7/fichero7.ts")
    assert "simbolo0(" in _out[_i:_i + 400]
    assert "Firmas completas solo de los ficheros" in _out


def test_enfocar_no_borra_los_paths_de_los_demas():
    """Colapsar es cambiar 300 chars por un puntero, no tirar el fichero."""
    _out = M._presupuesto_single("cab", {"superficie": _superficie(20)},
                                 "surface of fichero3.ts", "snippets")
    assert "pkg/mod11/fichero11.ts" in _out


def test_sin_fichero_nombrado_no_se_enfoca():
    """Un foco vacio es 'no se nombro ninguno', no 'ninguno interesa'."""
    _sup = _superficie(46)
    _out = M._presupuesto_single("cab", {"superficie": _sup},
                                 "architecture map", "architecture")
    assert "Firmas completas solo de los ficheros" not in _out


def test_el_foco_tambien_sale_de_la_prosa():
    _fijo = "cab\nLa lógica vive en `pkg/mod5/fichero5.ts` y valida la entrada."
    _out = M._presupuesto_single(_fijo, {"superficie": _superficie(46)},
                                 "code", "snippets")
    _i = _out.index("pkg/mod5/fichero5.ts", len(_fijo) - 10)
    assert "simbolo0(" in _out[_i:_i + 400]


# ---------------------------------------------------------- _foco_de_paths

def test_foco_por_path_entero_y_por_basename():
    _disp = {"a/b/uno.ts", "c/dos.ts", "e/tres.py"}
    assert M._foco_de_paths(["mira a/b/uno.ts"], _disp) == {"a/b/uno.ts"}
    assert M._foco_de_paths(["surface of dos.ts"], _disp) == {"c/dos.ts"}
    assert M._foco_de_paths(["nada que ver"], _disp) == set()
    assert M._foco_de_paths(["x"], set()) == set()


def test_el_foco_reconoce_rust():
    """`.rs` no estaba en _RE_PATH_IN_TEXT: 98 ficheros Rust nunca enfocaban."""
    assert M._foco_de_paths(["surface of engine.rs"],
                            {"src/engine.rs", "src/otro.ts"}) == {"src/engine.rs"}


def test_el_basename_no_arrastra_homonimos_de_otra_carpeta():
    _disp = {"a/format-event.ts", "b/format-event.ts"}
    assert M._foco_de_paths(["a/format-event.ts"], _disp) == {"a/format-event.ts"}


# --------------------------------------------------- a quien va lo que sobra

def test_en_una_query_de_contract_la_superficie_se_queda_lo_que_sobra():
    """Con el tope de anexo (4,5 KB) la respuesta a `type_filter=contract`
    seria inservible: ahi la superficie ES la respuesta, no un apendice."""
    _out = M._presupuesto_single("cab", {"superficie": _superficie(46),
                                         "rutas": _rutas(50)},
                                 "surface of nada.ts", "snippets")
    _sup_out = _out[_out.index(M._CAB_SUPERFICIE):]
    _tope_anexo = M._TOPES_BLOQUE["superficie"][0]
    assert len(_sup_out) > _tope_anexo * 2, len(_sup_out)


def test_en_una_query_de_urls_lo_que_sobra_va_a_las_rutas():
    _out = M._presupuesto_single("cab", {"superficie": _superficie(46),
                                         "rutas": _rutas(900)},
                                 "paths of the server", "urls")
    _i, _j = _out.index(M._CAB_RUTAS), _out.index(M._CAB_SUPERFICIE)
    _rut_out = _out[_i:_j]
    assert len(_rut_out) > M._TOPES_BLOQUE["rutas"][0] * 2, len(_rut_out)
    assert len(_out) <= M._TOPE_ANALYZE


def test_un_intent_desconocido_no_revienta():
    _out = M._presupuesto_single("cab", {"esquema": "\n\n" + M._CAB_ESQUEMA
                                         + " (x)\n_n_\n" + "  fila\n" * 9000},
                                 "q", "no-existe-este-intent")
    assert len(_out) <= M._TOPE_ANALYZE


# -------------------------------------------------------------- el aviso

def test_el_aviso_va_en_la_primera_linea():
    _av = M._aviso_al_limite(99_363)
    assert _av.startswith("⚠️")
    assert "99 KB" in _av


def test_paths_de_superficie_lee_un_path_por_grupo():
    assert M._paths_de_superficie(_superficie(3, 2)) == {
        "pkg/mod0/fichero0.ts", "pkg/mod1/fichero1.ts", "pkg/mod2/fichero2.ts"}


# ------------------------------- el fichero que la query nombra (V11.9.110)
# Bug medido en monorepo-app: `surface of plugin-runtime-sandbox.ts`
# devolvia la superficie de 48 ficheros ajenos y declaraba "[CUERPO NO
# INDEXADO]" de once firmas que estaban en el indice. El fichero estaba en
# `_por_fichero`; se caia del tope de 48 porque medio proyecto casa el token
# `plugin`, el desempate era alfabetico y `server/...` va al final.

def test_el_basename_con_guiones_se_extrae_de_la_query():
    assert M._RE_PATH_IN_TEXT.findall("surface of plugin-runtime-sandbox.ts") \
        == ["plugin-runtime-sandbox.ts"]


def test_los_contratos_sin_parentesis_tambien_agrupan():
    """Un `Interface X { ... }` es superficie: no tiene `(` tras el nombre."""
    _rows = [
        {"path": "a/b.ts",
         "text": "CONTRACT: Interface PluginSandboxOptions { entrypointPath: "
                 "string; timeoutMs?: number } [a/b.ts]"},
        {"path": "a/b.ts",
         "text": "CONTRACT: Method loadPluginModuleInSandbox(options: "
                 "PluginSandboxOptions) -> Promise<LoadedModule> [a/b.ts]"},
    ]
    _pf, _ = M._group_contracts(_rows)
    assert "a/b.ts" in _pf
    assert len(_pf["a/b.ts"]) == 2


def test_un_basename_con_comilla_no_llega_al_sql():
    """El basename va dentro de un string SQL: solo `[\\w.\\-]` pasa."""
    import re
    _sucios = ["a'.ts", 'b".ts', "c;drop.ts", "d .ts"]
    for _s in _sucios:
        assert not re.fullmatch(r"[\w.\-]{3,80}", _s), _s
    assert re.fullmatch(r"[\w.\-]{3,80}", "plugin-runtime-sandbox.ts")
