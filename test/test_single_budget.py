import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: the tests live in test/
"""The size budget in the SINGLE query (V11.9.110).

Measured in monorepo-app (122,050 chunks): `architecture` came out at 99 KB and
`surface of <file>` at 120 KB, over the client's tool result limit. The COUNT
caps (48 files x 30 symbols) are 4 KB in a small repo and 107 KB here; what
matters is how the cap is shared out.
"""
import novus_mcp as M


def _surface(n_files: int, n_symbols: int = 30, pre: str = "pkg") -> str:
    _l = [f"\n\n{M._CAB_SUPERFICIE} (literal del índice)",
          "_Firmas indexadas por fichero._"]
    for _i in range(n_files):
        _l.append(f"  {pre}/mod{_i}/fichero{_i}.ts")
        for _j in range(n_symbols):
            _l.append(f"      simbolo{_j}(value: Record<string, unknown>, "
                      f"opts: Partial<Options{_j}>) -> Promise<Result | null>")
    return "\n".join(_l)


def _routes(n: int) -> str:
    return (f"\n\n{M._CAB_RUTAS} (literal del índice)\n_Orden._\n"
            + "\n".join(f"  GET /api/recurso{_i}/:id en server/routes{_i}.ts"
                        for _i in range(n)))


# ---------------------------------------------------------------- what fits

def test_what_fits_is_not_touched():
    _sup = _surface(3, 4)
    _fixed = "cabecera\nprosa corta"
    _out = M._presupuesto_single(_fixed, {"superficie": _sup}, "q", "snippets")
    assert _out == _fixed + _sup


def test_without_blocks_it_returns_only_the_fixed_part():
    assert M._presupuesto_single("solo prosa", {}, "q", None) == "solo prosa"


# ------------------------------------------------- the case measured live

def test_the_fleet_case_fits_the_cap():
    # 46 files x 30 symbols ~= 107 KB, which is what was measured.
    _sup = _surface(46)
    assert len(_sup) > 100_000, len(_sup)
    _out = M._presupuesto_single("cab\nprosa", {"superficie": _sup},
                                 "architecture and modules map", "architecture")
    assert len(_out) <= M._TOPE_ANALYZE


def test_the_cut_is_declared_and_says_how_to_ask_for_it():
    _out = M._presupuesto_single("cab", {"superficie": _surface(46)},
                                 "architecture map", "architecture")
    assert "omitidas por presupuesto" in _out
    assert "type_filter=\"contract\"" in _out


def test_the_three_blocks_together_also_fit():
    _out = M._presupuesto_single(
        "cab\nprosa",
        {"esquema": "\n\n" + M._CAB_ESQUEMA + " (x)\n_n_\n" + "  fila\n" * 2000,
         "rutas": _routes(800), "superficie": _surface(46)},
        "architecture map", "architecture")
    assert len(_out) <= M._TOPE_ANALYZE
    # And none disappears entirely: an absent block reads as non-existent.
    for _header in (M._CAB_ESQUEMA, M._CAB_RUTAS, M._CAB_SUPERFICIE):
        assert _header in _out


# ------------------------------------------------------------------ the focus

def test_the_query_that_names_a_file_focuses_the_surface():
    _sup = _surface(46)
    _out = M._presupuesto_single("cab", {"superficie": _sup},
                                 "surface of fichero7.ts", "snippets")
    # The signatures of the requested one are there; another file's are collapsed.
    assert "pkg/mod7/fichero7.ts" in _out
    _i = _out.index("pkg/mod7/fichero7.ts")
    assert "simbolo0(" in _out[_i:_i + 400]
    assert "Firmas completas solo de los ficheros" in _out


def test_focusing_does_not_erase_the_other_paths():
    """Collapsing is swapping 300 chars for a pointer, not dropping the file."""
    _out = M._presupuesto_single("cab", {"superficie": _surface(20)},
                                 "surface of fichero3.ts", "snippets")
    assert "pkg/mod11/fichero11.ts" in _out


def test_without_a_named_file_there_is_no_focus():
    """An empty focus is 'none was named', not 'none is interesting'."""
    _sup = _surface(46)
    _out = M._presupuesto_single("cab", {"superficie": _sup},
                                 "architecture map", "architecture")
    assert "Firmas completas solo de los ficheros" not in _out


def test_the_focus_also_comes_from_the_prose():
    _fixed = "cab\nLa lógica vive en `pkg/mod5/fichero5.ts` y valida la entrada."
    _out = M._presupuesto_single(_fixed, {"superficie": _surface(46)},
                                 "code", "snippets")
    _i = _out.index("pkg/mod5/fichero5.ts", len(_fixed) - 10)
    assert "simbolo0(" in _out[_i:_i + 400]


# ---------------------------------------------------------- _foco_de_paths

def test_focus_by_full_path_and_by_basename():
    _available = {"a/b/uno.ts", "c/dos.ts", "e/tres.py"}
    assert M._foco_de_paths(["mira a/b/uno.ts"], _available) == {"a/b/uno.ts"}
    assert M._foco_de_paths(["surface of dos.ts"], _available) == {"c/dos.ts"}
    assert M._foco_de_paths(["nada que ver"], _available) == set()
    assert M._foco_de_paths(["x"], set()) == set()


def test_the_focus_recognises_rust():
    """`.rs` was not in _RE_PATH_IN_TEXT: 98 Rust files never focused."""
    assert M._foco_de_paths(["surface of engine.rs"],
                            {"src/engine.rs", "src/otro.ts"}) == {"src/engine.rs"}


def test_the_basename_does_not_drag_homonyms_from_another_folder():
    _available = {"a/format-event.ts", "b/format-event.ts"}
    assert M._foco_de_paths(["a/format-event.ts"], _available) == {"a/format-event.ts"}


# --------------------------------------------------- where the overflow goes

def test_in_a_contract_query_the_surface_keeps_the_overflow():
    """With the appendix cap (4.5 KB) the answer to `type_filter=contract`
    would be useless: there the surface IS the answer, not an appendix."""
    _out = M._presupuesto_single("cab", {"superficie": _surface(46),
                                         "rutas": _routes(50)},
                                 "surface of nada.ts", "snippets")
    _sup_out = _out[_out.index(M._CAB_SUPERFICIE):]
    _appendix_cap = M._TOPES_BLOQUE["superficie"][0]
    assert len(_sup_out) > _appendix_cap * 2, len(_sup_out)


def test_in_a_urls_query_the_overflow_goes_to_the_routes():
    _out = M._presupuesto_single("cab", {"superficie": _surface(46),
                                         "rutas": _routes(900)},
                                 "paths of the server", "urls")
    _i, _j = _out.index(M._CAB_RUTAS), _out.index(M._CAB_SUPERFICIE)
    _routes_out = _out[_i:_j]
    assert len(_routes_out) > M._TOPES_BLOQUE["rutas"][0] * 2, len(_routes_out)
    assert len(_out) <= M._TOPE_ANALYZE


def test_an_unknown_intent_does_not_blow_up():
    _out = M._presupuesto_single("cab", {"esquema": "\n\n" + M._CAB_ESQUEMA
                                         + " (x)\n_n_\n" + "  fila\n" * 9000},
                                 "q", "no-existe-este-intent")
    assert len(_out) <= M._TOPE_ANALYZE


# -------------------------------------------------------------- the notice

def test_the_notice_goes_on_the_first_line():
    _notice = M._aviso_al_limite(99_363)
    assert _notice.startswith("⚠️")
    assert "99 KB" in _notice


def test_surface_paths_reads_one_path_per_group():
    assert M._paths_de_superficie(_surface(3, 2)) == {
        "pkg/mod0/fichero0.ts", "pkg/mod1/fichero1.ts", "pkg/mod2/fichero2.ts"}


# ------------------------------- the file the query names (V11.9.110)
# Bug measured in monorepo-app: `surface of plugin-runtime-sandbox.ts`
# returned the surface of 48 unrelated files and declared "[CUERPO NO
# INDEXADO]" for eleven signatures that were in the index. The file was in
# `_por_fichero`; it fell off the 48 cap because half the project matches the
# `plugin` token, the tie-break was alphabetical and `server/...` goes last.

def test_a_hyphenated_basename_is_extracted_from_the_query():
    assert M._RE_PATH_IN_TEXT.findall("surface of plugin-runtime-sandbox.ts") \
        == ["plugin-runtime-sandbox.ts"]


def test_contracts_without_parentheses_also_group():
    """An `Interface X { ... }` is surface: it has no `(` after the name."""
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


def test_a_basename_with_a_quote_never_reaches_the_sql():
    """The basename goes inside a SQL string: only `[\\w.\\-]` gets through."""
    import re
    _dirty = ["a'.ts", 'b".ts', "c;drop.ts", "d .ts"]
    for _s in _dirty:
        assert not re.fullmatch(r"[\w.\-]{3,80}", _s), _s
    assert re.fullmatch(r"[\w.\-]{3,80}", "plugin-runtime-sandbox.ts")
