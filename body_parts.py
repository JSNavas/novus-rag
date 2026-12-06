"""Assembly of `code` chunks split into `[parte k/N]`.

The indexer splits a chunk exceeding CODE_CHUNK_MAX_CHARS into consecutive
sub-chunks with a `[parte k/N]` header (see `_split_by_lines` in
index_project.py). Each row also stores its real line in the
`FILE: <path> (Line N)` header, so parts of the same symbol are recognized
by path, consecutive numbering and line order: there is no need to look at
the file again.

Without this, `body of <symbol>` returned only part 1/2 and the agent had
to launch a second query for the half that is usually the core of the
feature.
"""
from __future__ import annotations

import re

_FILE_RE = re.compile(r"^FILE:\s*(\S+)\s*\(Line\s+(\d+)\)\s*\n?")
_PARTE_RE = re.compile(r"^\[parte\s+(\d+)\s*/\s*(\d+)\][ \t]*\n?")

# Impossible line: rows without a `FILE:` header sort to the end.
_SIN_LINEA = 10 ** 12


def part_of(texto: str) -> dict:
    """Break down a raw index chunk.

    Returns `{path, line, k, n, body}`. `k`/`n` are None when the chunk is
    not split; `body` never includes the `FILE:` or `[parte k/N]` header.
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


def _same_row(a: dict, b: dict) -> bool:
    return (a["path"] == b["path"] and a["line"] == b["line"]
            and a["k"] == b["k"] and a["body"] == b["body"])


def _identity(p: dict) -> tuple:
    return (p["path"], p["line"], p["k"], p["body"])


def _candidate_rows(chunk: str, otras: list[str]) -> tuple[dict, list[dict]]:
    """Parse `chunk` and the other rows, deduplicating and sorting by line.

    Only rows from the SAME path as `chunk` (if it declares one) get in. The
    result keeps the split rows and the selected one, in the order they are
    in the file.
    """
    sel = part_of(chunk)
    vistas: set[tuple] = set()
    filas: list[dict] = []
    for txt in [chunk] + list(otras or []):
        p = part_of(txt)
        if p["k"] is None:
            continue
        if sel["path"] and p["path"] and p["path"] != sel["path"]:
            continue
        ident = _identity(p)
        if ident in vistas:
            continue
        vistas.add(ident)
        p["_texto"] = txt
        filas.append(p)
    filas.sort(key=lambda p: (p["line"] if p["line"] is not None else _SIN_LINEA,
                              p["k"]))
    return sel, filas


def _group_of(sel: dict, filas: list[dict]) -> list[dict]:
    """Consecutive rows (in file order) of the same symbol.

    A group starts at a part 1 and keeps going while the next part is k+1
    and of the same total. That separates two large functions in the same
    file without needing the symbol name: their groups are not contiguous.
    """
    if not filas:
        return []
    idx = next((i for i, p in enumerate(filas) if _same_row(p, sel)), None)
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


def parts_of_same_symbol(chunk: str, otras: list[str]) -> list[str]:
    """Raw texts of every part of the symbol in `chunk`, in order.

    If `chunk` is not split it returns `[chunk]` (nothing to join).
    """
    sel = part_of(chunk)
    if sel["k"] is None:
        return [chunk]
    _, filas = _candidate_rows(chunk, otras)
    return [p["_texto"] for p in _group_of(sel, filas)]


def join_parts(chunk: str, otras: list[str]) -> dict:
    """Return the COMPLETE body of the symbol in `chunk`, inventing nothing.

    Result:
      `text`     assembled text (keeps a single `FILE:` header if part 1
                 had one)
      `line`     line of part 1 (or of `chunk` if it is not split)
      `partido`  True if `chunk` was a `[parte k/N]` part
      `complete` True if all parts 1..N are present
      `total`    N
      `found`    part numbers present, in order
      `missing`  part numbers missing from the index
    """
    sel = part_of(chunk)
    if sel["k"] is None:
        return {"text": chunk or "", "line": sel["line"], "partido": False,
                "complete": True, "total": 1, "found": [], "missing": []}
    _, filas = _candidate_rows(chunk, otras)
    grupo = _group_of(sel, filas)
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


def missing_parts_notice(symbol: str, missing: list[int], total: int,
                           project: str | None = None) -> str:
    """A single line stating the missing parts and the exact query.

    Never fills in code: the gap is declared and requested. Returns "" if
    no part is missing (the normal case carries no notice).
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
