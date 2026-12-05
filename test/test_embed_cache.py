#!/usr/bin/env python3
"""
The embedding cache was the indexing bottleneck: a 5.8 GB JSON that was read
and rewritten WHOLE on every run. `json.load` of those 5.8 GB happened inside
the first `process_file` —hence the "16 files start and it does not move for 5
minutes"— and `flush()` rewrote them even if only 700 vectors had come in.
Indexing notes-app cost 682s; now 14.6s.

This test pins the two properties that make it fast and keep it small:
nothing is loaded whole, and each project's old data is purged when it is
reindexed.

Run: ./venv_v9/bin/python test_embed_cache.py
"""
import os
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo root
import index_project as IP

failures = []


def ok(cond, name, detail=""):
    print(f"  {'✅' if cond else '❌'} {name}")
    if detail:
        print(f"      {detail}")
    if not cond:
        failures.append(name)


def cache():
    return IP.EmbeddingCache(os.path.join(tempfile.mkdtemp(), "c.json"))


# V11.9.123 — dimension by the ACTIVE PATH (1536 cloud / 768 nomic).
V = ([0.5, -0.25, 1.0] * (IP.EMBED_DIM // 3)
     + [0.5] * (IP.EMBED_DIM % 3))   # EMBED_DIM floats, like the real model

print("\n[1] Round trip, and without loading anything whole")
c = cache()
c.empezar_corrida("P")
c.set("hola", V)
c.flush()
got = c.get("hola")
ok(got is not None and len(got) == IP.EMBED_DIM, f"a vector comes back with its {IP.EMBED_DIM} dims")
ok(got is not None and abs(got[0] - 0.5) < 1e-6 and abs(got[1] + 0.25) < 1e-6,
   "and with its values (float32 loses precision, not the data)")
ok(c.get("no existe") is None, "a cache miss returns None")
# A NEW instance over the same file hits without reading it whole: that is what
# sets SQLite apart from the monolithic JSON.
c2 = IP.EmbeddingCache(c.path.replace(".sqlite3", ".json"))
t = time.perf_counter()
ok(c2.get("hola") is not None, "another instance hits without loading the file",
   f"{(time.perf_counter() - t) * 1000:.1f} ms")

print("\n[2] Size per entry")
c = cache()
c.empezar_corrida("P")
for i in range(500):
    c.set(f"t{i}", V)
c.flush()
_bytes = os.path.getsize(c.path) / 500
ok(_bytes < IP.EMBED_DIM * 4 + 1024,
   f"less than {IP.EMBED_DIM * 4 // 1024 + 1} KB per vector (4 bytes/float + overhead)",
   f"{_bytes / 1024:.1f} KB per entry")
ok(len(c) == 500, "and all of them are counted without loading them")

print("\n[3] A project's old data is purged when it is reindexed")
# What the user asked: "what was left there from that project is old now".
# But the cache CANNOT return a wrong vector —the key is the md5 of the text—,
# so there is nothing to invalidate: only garbage to accumulate. A full sync
# embeds ALL live texts, so what is not touched is code that no longer exists.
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
c.empezar_corrida("A")                       # A reindexed
live = [c.get("A-0"), c.get("A-1")]         # two are still live
c.set("A-nuevo", V)
c.flush()
n = c.purgar_project()
ok(n == 3, "the 3 A entries no longer used are deleted", f"purged={n}")
ok(all(x is not None for x in live) and c.get("A-0") is not None,
   "the live ones survive: a hit counts as a use")
ok(c.get("A-4") is None, "and the ones not touched, out")
ok(all(c.get(f"B-{i}") is not None for i in range(3)),
   "OTHER projects' cache is not touched")
ok(c.get("A-nuevo") is not None, "what was written in this run stays")

print("\n[4] `empezar_corrida` has to clear what was touched")
# Without this, in the same process the previous run's entries stay marked as
# used and the purge deletes nothing. This test caught it.
c = cache()
c.empezar_corrida("X")
c.set("x1", V)
c.flush()
time.sleep(0.05)
c.empezar_corrida("X")                        # new run, x1 is not touched
c.set("x2", V)
c.flush()
ok(c.purgar_project() == 1, "the new run does not inherit what the old one touched")
ok(c.get("x1") is None and c.get("x2") is not None, "and it purges the right thing")

print("\n[5] Disabled mode and no project")
c = cache()
c.disabled = True
c.set("a", V)
ok(c.get("a") is None and len(c) == 0, "disabled it neither reads nor writes")
ok(c.purgar_project() == 0, "nor purges")
c = cache()
c.set("a", V)
c.flush()
ok(c.purgar_project() == 0,
   "with no project set nothing is purged: deleting blindly would be worse")

print("\n[6] A first-version table is widened in place")
d = tempfile.mkdtemp()
path = os.path.join(d, "viejo.sqlite3")
con = sqlite3.connect(path)
con.execute("CREATE TABLE emb (k TEXT PRIMARY KEY, v BLOB)")
con.execute("INSERT INTO emb VALUES ('abc', X'00')")
con.commit()
con.close()
c = IP.EmbeddingCache(os.path.join(d, "viejo.json"))
c.empezar_corrida("P")
c.set("nuevo", V)
c.flush()
ok(c.get("nuevo") is not None, "it keeps working over the old schema")
cols = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(emb)")}
ok({"proj", "usado"} <= cols, "and adds the missing columns", str(sorted(cols)))

print("\n" + "=" * 60)
if failures:
    print(f"❌ {len(failures)} FAILURES")
    for f in failures:
        print("  •", f)
    sys.exit(1)
print("✅ FAST CACHE WITH NO ACCUMULATED GARBAGE")
