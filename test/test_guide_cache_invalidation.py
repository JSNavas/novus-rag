"""Invalidación del stamp del índice y del caché de guías.

Sin modelo y sin reindexar la BD real. Dos niveles:
- tabla falsa (rápida, sin BD) para la semántica de la caché de 60 s;
- LanceDB REAL en un directorio temporal + un proceso escritor aparte, para
  probar que el lector ve la versión nueva y que ninguna combinación de
  versión/indexed_at reutiliza una guía vieja.
"""
import json
import os
import subprocess
import sys
import threading

import pytest

import novus_mcp as n


class _Query:
    def __init__(self, stamp: str, counter: list[int]):
        self._stamp = stamp
        self._counter = counter

    def select(self, columns):
        return self

    def limit(self, n):
        return self

    def where(self, expression):
        return self

    def to_arrow(self):
        self._counter[0] += 1

        class _Arrow:
            @staticmethod
            def to_pylist():
                return [{"indexed_at": self._stamp}]

        return _Arrow()


class _Table:
    """Tabla falsa: cambiar `generation` simula un reindex de otro proceso."""

    def __init__(self, generation: int, stamp: str, counter: list[int]):
        self.generation = generation
        self.stamp = stamp
        self.counter = counter

    def version(self):
        return self.generation

    def checkout_latest(self):
        pass

    def search(self):
        return _Query(self.stamp, self.counter)


def _use_fake_index(monkeypatch):
    counter = [0]
    table = _Table(1, "2026-01-01T00:00:00", counter)
    monkeypatch.setattr(n, "_INDEX_STAMP_CACHE", {})
    monkeypatch.setattr(n, "_get_table", lambda: table)

    def _advance(generation, stamp):
        table.generation = generation
        table.stamp = stamp

    return table, counter, _advance


def test_index_change_invalidates_hot_stamp_and_guide_key(monkeypatch):
    """Con caché caliente (<60 s), un cambio de índice debe cambiar el stamp
    y, con él, la clave de la guía. Sin cambio, la caché debe seguir sirviendo
    (control de costo: una sola proyección a la BD)."""
    _, counter, advance = _use_fake_index(monkeypatch)

    first = n._index_stamp(["demo"])
    key_first = n._guide_cache_key("hacer X", ["demo"])
    assert first and counter[0] == 1

    # Otra llamada inmediata, índice idéntico: sirve la caché, sin query.
    assert n._index_stamp(["demo"]) == first
    assert n._guide_cache_key("hacer X", ["demo"]) == key_first
    assert counter[0] == 1

    # Reindex detectado por otro proceso: cambian versión y indexed_at.
    advance(2, "2026-02-02T00:00:00")
    second = n._index_stamp(["demo"])
    assert second != first, "el stamp sigue siendo el de antes del reindex"
    assert n._guide_cache_key("hacer X", ["demo"]) != key_first
    assert counter[0] == 2

    # Tras recalcular, la caché vuelve a absorber llamadas repetidas.
    assert n._index_stamp(["demo"]) == second
    assert counter[0] == 2


def test_read_guide_cache_rejects_incomplete_corrupt_and_wrong_types(monkeypatch, tmp_path):
    monkeypatch.setattr(n, "_GUIDE_CACHE_DIR", str(tmp_path))
    good = {"cuerpo": "# Guía", "estado": "listo", "rutas": ["a.py"]}

    (tmp_path / "no-estado.json").write_text(
        json.dumps({"cuerpo": "# Guía", "rutas": []}), encoding="utf-8")
    (tmp_path / "no-cuerpo.json").write_text(
        json.dumps({"estado": "listo", "rutas": []}), encoding="utf-8")
    (tmp_path / "corrupto.json").write_text('{"cuerpo":', encoding="utf-8")
    (tmp_path / "lista.json").write_text('["cuerpo", "estado"]', encoding="utf-8")
    (tmp_path / "tipos.json").write_text(
        json.dumps({"cuerpo": 7, "estado": "listo", "rutas": "x"}), encoding="utf-8")

    for clave in ("no-estado", "no-cuerpo", "corrupto", "lista", "tipos"):
        assert n._read_guide_cache(clave) is None, f"{clave} debería ser cache miss"

    (tmp_path / "buena.json").write_text(json.dumps(good), encoding="utf-8")
    assert n._read_guide_cache("buena") == good


def test_save_guide_cache_uses_unique_temp_files_under_concurrency(monkeypatch, tmp_path):
    """Varios hilos guardan la MISMA clave: cada uno debe escribir su propio
    temporal y publicarlo con replace atómico. Con un `.tmp` compartido el
    resultado puede quedar corrupto o perderse."""
    monkeypatch.setattr(n, "_GUIDE_CACHE_DIR", str(tmp_path))
    payloads = [
        {"cuerpo": f"cuerpo-{i}", "estado": "listo", "rutas": []}
        for i in range(6)
    ]
    barrier = threading.Barrier(len(payloads))
    used_temps: list[str] = []
    real_replace = os.replace

    def _replace(src, dst):
        used_temps.append(src)
        barrier.wait(timeout=5)
        return real_replace(src, dst)

    monkeypatch.setattr(n.os, "replace", _replace)

    threads = [
        threading.Thread(target=n._save_guide_cache, args=("clave", payload))
        for payload in payloads
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
        assert not thread.is_alive(), "un escritor quedó colgado"

    assert len(used_temps) == len(payloads)
    assert len(set(used_temps)) == len(payloads), "los temporales se compartieron"
    assert n._read_guide_cache("clave") in payloads
    assert list(tmp_path.glob("*.tmp")) == [], "quedó un temporal sin publicar"


# --- LanceDB real en directorio temporal, con un PROCESO escritor aparte -------
# Nunca toca la BD real: se monkeypatcha n.DB_PATH a tmp_path y el singleton del
# lector se reinicia en cada test. El escritor es un `python -c` independiente.

_WRITER = r'''
import sys, lancedb
dbpath, op, stamp, text = sys.argv[1:5]
db = lancedb.connect(dbpath)
row = {"project":"demo", "branch":"main", "indexed_at":stamp, "text":text,
       "type":"code", "commit_sha":"w"}
if op == "append":
    db.open_table("code_index").add([row])
else:  # replace: se recrea la tabla con el MISMO número de versión (1)
    db.drop_table("code_index")
    db.create_table("code_index", data=[row])
'''


def _real_index(monkeypatch, tmp_path, first_stamp="2026-01-01T00:00:00"):
    lancedb = pytest.importorskip("lancedb")
    dbdir = tmp_path / "db"
    dbdir.mkdir()
    lancedb.connect(str(dbdir)).create_table("code_index", data=[{
        "project": "demo", "branch": "main", "indexed_at": first_stamp,
        "text": "seed", "type": "code", "commit_sha": "s"}])
    for name, value in (("DB_PATH", str(dbdir)), ("_db", None), ("_table", None),
                        ("_table_version", None), ("_INDEX_STAMP_CACHE", {}),
                        ("_lancedb_cache", {})):
        monkeypatch.setattr(n, name, value)

    def _write(op, stamp, text="new-content"):
        r = subprocess.run([sys.executable, "-c", _WRITER, str(dbdir), op, stamp, text],
                           capture_output=True, text=True, timeout=30, check=False)
        assert r.returncode == 0, r.stderr

    return _write


def test_real_two_process_append_with_new_timestamp_invalidates(monkeypatch, tmp_path):
    """Evidencia de visibilidad entre procesos: otro proceso escribe una versión
    nueva y el singleton del lector la ve (checkout_latest), cambiando el key."""
    write = _real_index(monkeypatch, tmp_path)
    assert n._dataset_version(n._get_table()) == 1
    stamp1 = n._index_stamp(["demo"])
    key1 = n._guide_cache_key("hacer X", ["demo"])

    write("append", "2026-02-02T00:00:00")

    assert n._dataset_version(n._get_table()) == 2, "el lector no vio la versión del otro proceso"
    assert n._index_stamp(["demo"]) != stamp1
    assert n._guide_cache_key("hacer X", ["demo"]) != key1


def test_real_same_version_replacement_invalidates(monkeypatch, tmp_path):
    """La tabla se sustituye por otra con el MISMO número de versión (1): un token
    que solo mirase `version` no detectaría el cambio y serviría una guía vieja."""
    write = _real_index(monkeypatch, tmp_path)
    stamp1 = n._index_stamp(["demo"])
    key1 = n._guide_cache_key("hacer X", ["demo"])
    assert n._index_generation()[1] == 1

    write("replace", "2026-09-09T00:00:00", "TOTALLY-DIFFERENT-INDEX")

    assert n._index_generation()[1] == 1, "el escenario exige la misma versión"
    assert n._index_stamp(["demo"]) != stamp1
    assert n._guide_cache_key("hacer X", ["demo"]) != key1


def test_real_no_version_disk_fallback_invalidates(monkeypatch, tmp_path):
    """Sin versión legible, el mtime de la BD no basta (no cambia al append): el
    fallback debe apoyarse en la huella del dataset."""
    write = _real_index(monkeypatch, tmp_path)
    monkeypatch.setattr(n, "_dataset_version", lambda t: None)
    stamp1 = n._index_stamp(["demo"])
    key1 = n._guide_cache_key("hacer X", ["demo"])
    root_mtime = os.stat(n.DB_PATH).st_mtime_ns

    write("append", "2026-02-02T00:00:00")

    assert os.stat(n.DB_PATH).st_mtime_ns == root_mtime, "el mtime de la BD no cambia"
    assert n._index_generation()[0] == "disk"
    assert n._index_stamp(["demo"]) != stamp1
    assert n._guide_cache_key("hacer X", ["demo"]) != key1


def test_real_same_max_indexed_at_new_content_invalidates(monkeypatch, tmp_path):
    """El key usaba max(indexed_at), con resolución de 1 s: contenido nuevo con
    el MISMO timestamp no debe reutilizar la guía anterior."""
    write = _real_index(monkeypatch, tmp_path, first_stamp="2026-03-03T00:00:00")
    stamp1 = n._index_stamp(["demo"])
    key1 = n._guide_cache_key("hacer X", ["demo"])

    write("append", "2026-03-03T00:00:00", "NEW-CONTENT-SAME-SECOND")

    rows = n._get_table().search().select(["indexed_at"]).to_arrow().to_pylist()
    assert max(r["indexed_at"] for r in rows) == "2026-03-03T00:00:00"
    assert n._index_stamp(["demo"]) != stamp1, "max(indexed_at) sin cambio reutilizó el stamp"
    assert n._guide_cache_key("hacer X", ["demo"]) != key1
