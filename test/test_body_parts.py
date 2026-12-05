import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo raiz: los tests viven en test/
"""Cuerpos partidos en `[parte k/N]`: se devuelven COMPLETOS (D8).

El incidente real: `body of propagarNuevasEnCuenta` devolvia solo la parte
1/2 y el resto quedaba [CUERPO NO INDEXADO], obligando a una segunda query
para la mitad que es el nucleo de la feature.

Las filas son sinteticas: lo que se prueba es el ensamblado puro, sin
LanceDB. Cada fila imita lo que guarda el indice:
    FILE: <path> (Line N)
    [parte k/N]
    <cuerpo>
"""
from body_parts import (
    aviso_partes_faltantes,
    parte_de,
    partes_del_mismo_simbolo,
    unir_partes,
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


def test_parte_de_reconoce_cabeceras():
    p = parte_de(_1_DE_2)
    assert p["path"] == "src/novedades/novedades.service.ts"
    assert p["line"] == 120
    assert (p["k"], p["n"]) == (1, 2)
    assert p["body"].startswith("export function propagarNuevasEnCuenta")
    q = parte_de(_SIN_PARTIR)
    assert q["k"] is None and q["n"] is None
    assert q["body"].startswith("export function pequeña")


def test_funcion_1_de_2_mas_2_de_2_se_devuelve_entera():
    """(a) Las dos mitades se unen en orden, sin duplicar cabecera."""
    u = unir_partes(_1_DE_2, [_2_DE_2, _1_DE_2])
    assert u["partido"] is True
    assert u["complete"] is True
    assert u["missing"] == []
    assert u["found"] == [1, 2]
    assert "[parte " not in u["text"]
    assert u["text"].count("FILE: src/novedades/novedades.service.ts") == 1
    assert "actualizarListasDelTurno(lista, cuentaId);" in u["text"]
    assert u["text"].endswith("return { cuentaId, listas };")
    # El orden importa: la parte 2 va DESPUES de la 1, no antes.
    assert u["text"].index("const turno = turnoActual();") < u["text"].index(
        "for (const lista of listas)")


def test_si_falta_la_2_de_2_se_declara_una_vez_y_no_se_inventa_nada():
    """(b) Falta una parte: se dice UNA vez, sin rellenar con codigo."""
    u = unir_partes(_1_DE_2, [_1_DE_2])
    assert u["partido"] is True
    assert u["complete"] is False
    assert u["missing"] == [2]
    assert "for (const lista of listas)" not in u["text"]
    aviso = aviso_partes_faltantes("propagarNuevasEnCuenta", u["missing"],
                                   u["total"])
    assert aviso.count("2/2") == 1
    assert 'search_novus_knowledge("body of propagarNuevasEnCuenta' in aviso
    assert 'type_filter="code"' in aviso
    # El aviso es UNA linea: no se repite por cada parte ni por cada llamada.
    assert len([l for l in aviso.splitlines() if l.strip()]) == 1


def test_no_mezcla_dos_simbolos_partidos_del_mismo_fichero():
    u = unir_partes(_1_DE_2, [_2_DE_2, _OTRO_1_DE_2, _OTRO_2_DE_2])
    assert u["complete"] is True
    assert "otraFuncionGrande" not in u["text"]
    u2 = unir_partes(_OTRO_1_DE_2, [_1_DE_2, _2_DE_2, _OTRO_2_DE_2])
    assert u2["complete"] is True
    assert "propagarNuevasEnCuenta" not in u2["text"]
    assert u2["text"].endswith("return x;\n}")


def test_simbolo_sin_partir_no_cambia():
    u = unir_partes(_SIN_PARTIR, [_1_DE_2, _2_DE_2])
    assert u["partido"] is False
    assert u["complete"] is True
    assert u["text"] == _SIN_PARTIR
    assert aviso_partes_faltantes("pequeña", [], 1) == ""


def test_partes_del_mismo_simbolo_filtra_por_path_y_grupo():
    filas = [_1_DE_2, _2_DE_2, _OTRO_1_DE_2, _OTRO_2_DE_2, _SIN_PARTIR]
    grupo = partes_del_mismo_simbolo(_1_DE_2, filas)
    assert [parte_de(t)["k"] for t in grupo] == [1, 2]
    assert all("otraFuncionGrande" not in t for t in grupo)
