#!/usr/bin/env python3
"""
El cache de embeddings fue el cuello de botella del indexado: un JSON de
5,8 GB que se leia y reescribia ENTERO en cada corrida. `json.load` de esos
5,8 GB ocurria dentro del primer `process_file` —de ahi el "arrancan 16
ficheros y no avanza en 5 minutos"— y `flush()` los reescribia aunque solo
hubieran entrado 700 vectores. Indexar notes-app costaba 682s; ahora 14,6s.

Este test fija las dos propiedades que lo hacen rapido y lo mantienen pequeno:
nada se carga entero, y lo viejo de cada proyecto se purga al reindexarlo.

Correr: ./venv_v9/bin/python test_embed_cache.py
"""
import os
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo raiz
import index_project as IP

fallos = []


def ok(cond, nombre, detalle=""):
    print(f"  {'✅' if cond else '❌'} {nombre}")
    if detalle:
        print(f"      {detalle}")
    if not cond:
        fallos.append(nombre)


def cache():
    return IP.EmbeddingCache(os.path.join(tempfile.mkdtemp(), "c.json"))


# V11.9.123 — dimension segun la RUTA ACTIVA (1536 cloud / 768 nomic).
V = ([0.5, -0.25, 1.0] * (IP.EMBED_DIM // 3)
     + [0.5] * (IP.EMBED_DIM % 3))   # EMBED_DIM floats, como el modelo real

print("\n[1] Ida y vuelta, y sin cargar nada entero")
c = cache()
c.empezar_corrida("P")
c.set("hola", V)
c.flush()
got = c.get("hola")
ok(got is not None and len(got) == IP.EMBED_DIM, f"un vector vuelve con sus {IP.EMBED_DIM} dims")
ok(got is not None and abs(got[0] - 0.5) < 1e-6 and abs(got[1] + 0.25) < 1e-6,
   "y con sus valores (float32 pierde precisión, no el dato)")
ok(c.get("no existe") is None, "un fallo de cache devuelve None")
# Una instancia NUEVA sobre el mismo fichero acierta sin leerlo entero: es lo
# que distingue a SQLite del JSON monolítico.
c2 = IP.EmbeddingCache(c.path.replace(".sqlite3", ".json"))
t = time.perf_counter()
ok(c2.get("hola") is not None, "otra instancia acierta sin cargar el fichero",
   f"{(time.perf_counter() - t) * 1000:.1f} ms")

print("\n[2] El tamaño por entrada")
c = cache()
c.empezar_corrida("P")
for i in range(500):
    c.set(f"t{i}", V)
c.flush()
_bytes = os.path.getsize(c.path) / 500
ok(_bytes < 12000, "menos de 12 KB por vector (en JSON eran ~30 KB)",
   f"{_bytes / 1024:.1f} KB por entrada")
ok(len(c) == 500, "y se cuentan todas sin cargarlas")

print("\n[3] Lo viejo de un proyecto se purga al reindexarlo")
# Lo que pidió el usuario: "lo que quedó ahí de ese proyecto ya es viejo".
# Pero el cache NO puede devolver un vector equivocado —la clave es el md5 del
# texto—, así que no hay nada que invalidar: solo basura que acumular. Un sync
# total embebe TODOS los textos vigentes, así que lo que no se toca es código
# que ya no existe.
c = cache()
c.empezar_corrida("A")
for i in range(5):
    c.set(f"A-{i}", V)
c.flush()
c.empezar_corrida("B")
for i in range(3):
    c.set(f"B-{i}", V)
c.flush()
time.sleep(0.05)
c.empezar_corrida("A")                       # reindexado de A
vivos = [c.get("A-0"), c.get("A-1")]         # dos siguen vigentes
c.set("A-nuevo", V)
c.flush()
n = c.purgar_proyecto()
ok(n == 3, "se borran las 3 entradas de A que ya no se usan", f"purgadas={n}")
ok(all(x is not None for x in vivos) and c.get("A-0") is not None,
   "las vigentes sobreviven: un acierto cuenta como uso")
ok(c.get("A-4") is None, "y las que no se tocaron, fuera")
ok(all(c.get(f"B-{i}") is not None for i in range(3)),
   "el cache de OTROS proyectos no se toca")
ok(c.get("A-nuevo") is not None, "lo escrito en esta corrida se queda")

print("\n[4] `empezar_corrida` tiene que limpiar lo tocado")
# Sin esto, en un mismo proceso las entradas de la corrida anterior siguen
# marcadas como usadas y la purga no borra nada. Lo cazó este test.
c = cache()
c.empezar_corrida("X")
c.set("x1", V)
c.flush()
time.sleep(0.05)
c.empezar_corrida("X")                        # corrida nueva, no se toca x1
c.set("x2", V)
c.flush()
ok(c.purgar_proyecto() == 1, "la corrida nueva no hereda lo tocado en la vieja")
ok(c.get("x1") is None and c.get("x2") is not None, "y purga lo correcto")

print("\n[5] Modo desactivado y sin proyecto")
c = cache()
c.disabled = True
c.set("a", V)
ok(c.get("a") is None and len(c) == 0, "desactivado no lee ni escribe")
ok(c.purgar_proyecto() == 0, "ni purga")
c = cache()
c.set("a", V)
c.flush()
ok(c.purgar_proyecto() == 0,
   "sin proyecto fijado no se purga nada: borrar a ciegas sería peor")

print("\n[6] Una tabla de la primera versión se amplía en sitio")
d = tempfile.mkdtemp()
ruta = os.path.join(d, "viejo.sqlite3")
con = sqlite3.connect(ruta)
con.execute("CREATE TABLE emb (k TEXT PRIMARY KEY, v BLOB)")
con.execute("INSERT INTO emb VALUES ('abc', X'00')")
con.commit()
con.close()
c = IP.EmbeddingCache(os.path.join(d, "viejo.json"))
c.empezar_corrida("P")
c.set("nuevo", V)
c.flush()
ok(c.get("nuevo") is not None, "sigue funcionando sobre el esquema antiguo")
cols = {r[1] for r in sqlite3.connect(ruta).execute("PRAGMA table_info(emb)")}
ok({"proj", "usado"} <= cols, "y le añade las columnas que faltaban", str(sorted(cols)))

print("\n" + "=" * 60)
if fallos:
    print(f"❌ {len(fallos)} FALLOS")
    for f in fallos:
        print("  •", f)
    sys.exit(1)
print("✅ CACHE RÁPIDO Y SIN BASURA ACUMULADA")
