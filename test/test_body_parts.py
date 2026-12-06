import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repository root: tests live in test/
"""Split bodies marked `[parte k/N]` are returned COMPLETE (D8).

The real incident: `body of propagarNuevasEnCuenta` returned only part
1/2 and the rest was left as [CUERPO NO INDEXADO], forcing a second query
for the half that is the core of the feature.

The rows are synthetic: what is tested is pure assembly, without
LanceDB. Each row mimics what the index stores:
    FILE: <path> (Line N)
    [parte k/N]
    <body>
"""
from body_parts import (
    missing_parts_notice,
    part_of,
    parts_of_same_symbol,
    join_parts,
)

_1_DE_2 = (
    "FILE: src/novedades/novedades.service.ts (Line 120)\n"
    "[parte 1/2]\n"
    "export function propagarNuevasEnCuenta(cuentaId: string) {\n"
    "  const turno = turnoActual();\n"
    "  const listas = listasDelTurno(turno);"
)
_2_DE_2 = (
    "FILE: src/novedades/novedades.service.ts (Line 134)\n"
    "[parte 2/2]\n"
    "  for (const lista of listas) {\n"
    "    actualizarListasDelTurno(lista, cuentaId);\n"
    "  }\n"
    "  return { cuentaId, listas };"
)
_OTRO_1_DE_2 = (
    "FILE: src/novedades/novedades.service.ts (Line 400)\n"
    "[parte 1/2]\n"
    "export function otraFuncionGrande() {\n"
    "  const x = 1;"
)
_OTRO_2_DE_2 = (
    "FILE: src/novedades/novedades.service.ts (Line 410)\n"
    "[parte 2/2]\n"
    "  return x;\n"
    "}"
)
_SIN_PARTIR = (
    "FILE: src/novedades/novedades.service.ts (Line 20)\n"
    "export function pequeña() {\n"
    "  return 1;\n"
    "}"
)


def test_parte_de_recognizes_part_headers():
    p = part_of(_1_DE_2)
    assert p["path"] == "src/novedades/novedades.service.ts"
    assert p["line"] == 120
    assert (p["k"], p["n"]) == (1, 2)
    assert p["body"].startswith("export function propagarNuevasEnCuenta")
    q = part_of(_SIN_PARTIR)
    assert q["k"] is None and q["n"] is None
    assert q["body"].startswith("export function pequeña")


def test_part_1_of_2_plus_2_of_2_is_returned_whole():
    """(a) The two halves are joined in order, without duplicating the header."""
    u = join_parts(_1_DE_2, [_2_DE_2, _1_DE_2])
    assert u["partido"] is True
    assert u["complete"] is True
    assert u["missing"] == []
    assert u["found"] == [1, 2]
    assert "[parte " not in u["text"]
    assert u["text"].count("FILE: src/novedades/novedades.service.ts") == 1
    assert "actualizarListasDelTurno(lista, cuentaId);" in u["text"]
    assert u["text"].endswith("return { cuentaId, listas };")
    # Order matters: part 2 comes AFTER part 1, not before.
    assert u["text"].index("const turno = turnoActual();") < u["text"].index(
        "for (const lista of listas)")


def test_missing_part_2_of_2_is_declared_once_and_nothing_is_invented():
    """(b) A part is missing: it is stated ONCE, with no filler code."""
    u = join_parts(_1_DE_2, [_1_DE_2])
    assert u["partido"] is True
    assert u["complete"] is False
    assert u["missing"] == [2]
    assert "for (const lista of listas)" not in u["text"]
    aviso = missing_parts_notice("propagarNuevasEnCuenta", u["missing"],
                                   u["total"])
    assert aviso.count("2/2") == 1
    assert 'search_novus_knowledge("body of propagarNuevasEnCuenta' in aviso
    assert 'type_filter="code"' in aviso
    # The notice is ONE line: it is not repeated per part or per call.
    assert len([l for l in aviso.splitlines() if l.strip()]) == 1


def test_does_not_mix_two_split_symbols_from_the_same_file():
    u = join_parts(_1_DE_2, [_2_DE_2, _OTRO_1_DE_2, _OTRO_2_DE_2])
    assert u["complete"] is True
    assert "otraFuncionGrande" not in u["text"]
    u2 = join_parts(_OTRO_1_DE_2, [_1_DE_2, _2_DE_2, _OTRO_2_DE_2])
    assert u2["complete"] is True
    assert "propagarNuevasEnCuenta" not in u2["text"]
    assert u2["text"].endswith("return x;\n}")


def test_unsplit_symbol_is_unchanged():
    u = join_parts(_SIN_PARTIR, [_1_DE_2, _2_DE_2])
    assert u["partido"] is False
    assert u["complete"] is True
    assert u["text"] == _SIN_PARTIR
    assert missing_parts_notice("pequeña", [], 1) == ""


def test_partes_del_mismo_simbolo_filters_by_path_and_group():
    filas = [_1_DE_2, _2_DE_2, _OTRO_1_DE_2, _OTRO_2_DE_2, _SIN_PARTIR]
    grupo = parts_of_same_symbol(_1_DE_2, filas)
    assert [part_of(t)["k"] for t in grupo] == [1, 2]
    assert all("otraFuncionGrande" not in t for t in grupo)
