import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo raiz: los tests viven en test/
#!/usr/bin/env python3
"""V11.9.101 — el cache de filas no puede sobrevivir a un reindexado.

El bug: `_lancedb_cache` guarda resultados 5 minutos y en esas filas viaja el
`commit_sha`. Tras `novus-rag update` la tabla ya estaba refrescada, pero un HIT
devolvia filas del indice anterior y `_rama_se_movio()` comparaba el sha viejo
contra el HEAD nuevo: "la rama se movio" sobre un indice fresco.

Aqui se comprueba que `_get_table()` tira el cache cuando la version del
dataset cambia, y que NO lo tira cuando no cambia (el cache debe servir).
"""
import sys

import novus_mcp as M


class FakeTable:
    def __init__(self, version):
        self.v = version
        self.checkouts = 0

    def checkout_latest(self):
        self.checkouts += 1

    @property
    def version(self):
        return self.v


def _estado(tabla, version_vista):
    M._table = tabla
    M._table_version = version_vista
    M._lancedb_cache.clear()
    M._lancedb_cache["k"] = (["fila vieja"], 1e18)  # TTL lejano: no expira


def caso(nombre, tabla, version_vista, debe_vaciarse):
    _estado(tabla, version_vista)
    M._get_table()
    vacio = not M._lancedb_cache
    ok = vacio == debe_vaciarse
    print(f"  {'✅' if ok else '❌'} {nombre}")
    print(f"      cache {'vaciado' if vacio else 'intacto'}"
          f" (esperado: {'vaciado' if debe_vaciarse else 'intacto'})")
    return ok


def caso_sello():
    """`resellar_rama` sella TODA la rama, no solo lo reindexado.

    Es el otro lado del mismo bug: el cache servia shas viejos, y el indice
    los producia. Si esto deja de sellar, el MCP vuelve a rechazar por "rama
    movida" tras cada commit.
    """
    import index_project as I
    print("\n[6] Re-sellado de la rama tras un incremental")
    vistos = {}

    class TablaSello:
        def update(self, where, values):
            vistos["where"] = where
            vistos["values"] = values
            return type("R", (), {"rows_updated": 758})()

    n = I.resellar_rama(TablaSello(), "NOVUS-STACK", "main", "28e8fb6cabc")
    ok = (n == 758
          and vistos["values"] == {"commit_sha": "28e8fb6cabc"}
          and "project = 'NOVUS-STACK'" in vistos["where"]
          and "branch = 'main'" in vistos["where"]
          and "path" not in vistos["where"])  # toda la rama, no un fichero
    print(f"  {'✅' if ok else '❌'} sella la rama entera, sin filtrar por path")
    print(f"      where={vistos.get('where')!r} filas={n}")

    class TablaRota:
        def update(self, where, values):
            raise RuntimeError("columna ausente")

    n2 = I.resellar_rama(TablaRota(), "P", "main", "abc")
    ok2 = n2 == 0
    print(f"  {'✅' if ok2 else '❌'} un fallo devuelve 0 y avisa, no finge exito")

    n3 = I.resellar_rama(TablaSello(), "P", "main", "")
    ok3 = n3 == 0
    print(f"  {'✅' if ok3 else '❌'} sin sha (repo sin git) no inventa uno")
    return ok and ok2 and ok3


def main():
    print("=" * 60)
    print("CACHE DE FILAS vs VERSION DEL DATASET")
    print("=" * 60)
    res = []

    print("\n[1] El dataset se reindexo (version 3 -> 4)")
    res.append(caso("se descarta: esas filas describen otro indice",
                    FakeTable(4), 3, True))

    print("\n[2] El dataset no se movio (version 4 == 4)")
    res.append(caso("se conserva: el cache es valido y ahorra una busqueda",
                    FakeTable(4), 4, False))

    print("\n[3] lancedb sin `version` legible")
    class SinVersion(FakeTable):
        @property
        def version(self):
            raise AttributeError("sin version")
    res.append(caso("se descarta: no saber si cambio no autoriza a servirlo",
                    SinVersion(None), 7, True))

    print("\n[4] Primera llamada del proceso (nada visto todavia)")
    res.append(caso("se conserva: aun no hay reindexado que invalidarlo",
                    FakeTable(9), None, False))

    print("\n[5] La tabla se reabre porque el refresco falla")
    class Rota(FakeTable):
        def checkout_latest(self):
            raise RuntimeError("dataset reescrito")
    _estado(Rota(2), 2)
    abierta = {"n": 0}
    orig = M.lancedb.connect

    class FakeDB:
        def open_table(self, _):
            abierta["n"] += 1
            return FakeTable(5)

    M.lancedb.connect = lambda *_a, **_k: FakeDB()
    try:
        M._get_table()
    finally:
        M.lancedb.connect = orig
    ok = abierta["n"] == 1 and not M._lancedb_cache
    print(f"  {'✅' if ok else '❌'} reabre y descarta el cache de la vista muerta")
    print(f"      open_table={abierta['n']} cache_vacio={not M._lancedb_cache}")
    res.append(ok)

    res.append(caso_sello())

    print("\n" + "=" * 60)
    if all(res):
        print(f"✅ LOS {len(res)} CASOS DE CACHE PASAN")
        return 0
    print(f"❌ {res.count(False)} de {len(res)} CASOS FALLAN")
    return 1


if __name__ == "__main__":
    sys.exit(main())
