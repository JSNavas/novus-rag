"""Ensamblado de chunks `code` partidos en `[parte k/N]`.

El indexer parte un chunk que supera CODE_CHUNK_MAX_CHARS en sub-chunks
consecutivos y les pone cabecera `[parte k/N]` (ver `_split_by_lines` en
index_project.py). Cada fila guarda ademas su linea real en la cabecera
`FILE: <path> (Line N)`, asi que las partes de un mismo simbolo se
reconocen por path, numeracion consecutiva y orden de linea: no hace falta
volver a mirar el fichero.

Sin esto, `body of <simbolo>` devolvia solo la parte 1/2 y el agente tenia
que lanzar una segunda query para la mitad que suele ser el nucleo de la
feature.
"""
from __future__ import annotations

import re

_FILE_RE = re.compile(r"^FILE:\s*(\S+)\s*\(Line\s+(\d+)\)\s*\n?")
_PARTE_RE = re.compile(r"^\[parte\s+(\d+)\s*/\s*(\d+)\][ \t]*\n?")

# Linea imposible: las filas sin cabecera `FILE:` van al final al ordenar.
_SIN_LINEA = 10 ** 12


def parte_de(texto: str) -> dict:
    """Descompone un chunk crudo del indice.

    Devuelve `{path, line, k, n, body}`. `k`/`n` son None cuando el chunk no
    esta partido; `body` nunca incluye la cabecera `FILE:` ni `[parte k/N]`.
    """
    texto = texto or ""
    path = line = None
    m = _FILE_RE.match(texto)
    if m:
        path, line = m.group(1), int(m.group(2))
        texto = texto[m.end():]
    k = n = None
    pm = _PARTE_RE.match(texto)
    if pm:
        k, n = int(pm.group(1)), int(pm.group(2))
        texto = texto[pm.end():]
    return {"path": path, "line": line, "k": k, "n": n,
            "body": texto.rstrip("\n")}


def _misma_fila(a: dict, b: dict) -> bool:
    return (a["path"] == b["path"] and a["line"] == b["line"]
            and a["k"] == b["k"] and a["body"] == b["body"])


def _identidad(p: dict) -> tuple:
    return (p["path"], p["line"], p["k"], p["body"])


def _filas_candidatas(chunk: str, otras: list[str]) -> tuple[dict, list[dict]]:
    """Parsea `chunk` y las demas filas, deduplicando y ordenando por linea.

    Solo entran las filas del MISMO path que `chunk` (si lo declara). El
    resultado conserva las filas partidas y la seleccionada, en el orden en
    que estan en el fichero.
    """
    sel = parte_de(chunk)
    vistas: set[tuple] = set()
    filas: list[dict] = []
    for txt in [chunk] + list(otras or []):
        p = parte_de(txt)
        if p["k"] is None:
            continue
        if sel["path"] and p["path"] and p["path"] != sel["path"]:
            continue
        ident = _identidad(p)
        if ident in vistas:
            continue
        vistas.add(ident)
        p["_texto"] = txt
        filas.append(p)
    filas.sort(key=lambda p: (p["line"] if p["line"] is not None else _SIN_LINEA,
                              p["k"]))
    return sel, filas


def _grupo_de(sel: dict, filas: list[dict]) -> list[dict]:
    """Las filas consecutivas (en orden de fichero) del mismo simbolo.

    Un grupo empieza en una parte 1 y avanza mientras la parte siguiente sea
    k+1 y del mismo total. Eso separa dos funciones grandes del mismo fichero
    sin necesitar el nombre del simbolo: sus grupos no son contiguos.
    """
    if not filas:
        return []
    idx = next((i for i, p in enumerate(filas) if _misma_fila(p, sel)), None)
    if idx is None:
        return [sel]
    total = sel["n"]
    lo = hi = idx
    while (lo > 0 and filas[lo - 1]["n"] == total
           and filas[lo - 1]["k"] == filas[lo]["k"] - 1):
        lo -= 1
    while (hi + 1 < len(filas) and filas[hi + 1]["n"] == total
           and filas[hi + 1]["k"] == filas[hi]["k"] + 1):
        hi += 1
    return filas[lo:hi + 1]


def partes_del_mismo_simbolo(chunk: str, otras: list[str]) -> list[str]:
    """Textos crudos de todas las partes del simbolo de `chunk`, en orden.

    Si `chunk` no esta partido devuelve `[chunk]` (nada que unir).
    """
    sel = parte_de(chunk)
    if sel["k"] is None:
        return [chunk]
    _, filas = _filas_candidatas(chunk, otras)
    return [p["_texto"] for p in _grupo_de(sel, filas)]


def unir_partes(chunk: str, otras: list[str]) -> dict:
    """Devuelve el cuerpo COMPLETO del simbolo de `chunk`, sin inventar nada.

    Resultado:
      `text`     texto ensamblado (conserva una sola cabecera `FILE:` si la
                 tenia la parte 1)
      `line`     linea de la parte 1 (o la de `chunk` si no esta partido)
      `partido`  True si `chunk` era una parte `[parte k/N]`
      `complete` True si estan todas las partes 1..N
      `total`    N
      `found`    numeros de parte presentes, en orden
      `missing`  numeros de parte que faltan en el indice
    """
    sel = parte_de(chunk)
    if sel["k"] is None:
        return {"text": chunk or "", "line": sel["line"], "partido": False,
                "complete": True, "total": 1, "found": [], "missing": []}
    _, filas = _filas_candidatas(chunk, otras)
    grupo = _grupo_de(sel, filas)
    encontradas = {p["k"] for p in grupo}
    total = sel["n"]
    missing = [k for k in range(1, total + 1) if k not in encontradas]
    por_parte = {p["k"]: p for p in grupo}
    cuerpos = [por_parte[k]["body"] for k in sorted(por_parte)]
    cuerpo = "\n".join(cuerpos)
    primera = por_parte.get(1) or por_parte[min(por_parte)]
    line = primera["line"] if primera["line"] is not None else sel["line"]
    texto = cuerpo
    if sel["line"] is not None and primera["path"]:
        texto = f"FILE: {primera['path']} (Line {line})\n{cuerpo}"
    return {"text": texto, "line": line, "partido": True,
            "complete": not missing, "total": total,
            "found": sorted(encontradas), "missing": missing}


def aviso_partes_faltantes(symbol: str, missing: list[int], total: int,
                           project: str | None = None) -> str:
    """Una sola linea declarando las partes que faltan y la query exacta.

    Nunca completa con codigo: el hueco se declara y se pide. Devuelve "" si
    no falta ninguna parte (el caso normal no lleva ningun aviso).
    """
    if not missing:
        return ""
    _faltan = ", ".join(f"{k}/{total}" for k in missing)
    _q = (f'search_novus_knowledge("body of {symbol} implementation", '
          f'type_filter="code"')
    if project:
        _q += f', projects=["{project}"]'
    _q += ")"
    return (f"⚠️ [PARTE(S) {_faltan} FALTANTE(S) EN EL ÍNDICE — no se "
            f"reconstruye código. Lanzar: {_q}]")
