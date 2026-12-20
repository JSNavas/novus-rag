"""Guide cache: an explicit internal resolver revision invalidates stale guides.

A resolver fix that changes what a guide says must also bump the key, or a guide
cached under the old key keeps being served with the old semantics (first
`defecto` -> `template`, now tier folders learned as domain aliases). The fix
bumps the internal revision token already baked into `_guide_cache_key` (no
public version bump, no purge, no provider).

Hermetic: index stamp, output language and deadline signature are I/O mocks;
cache I/O is a real read/write on a temp dir. No actor, no provider, no DB, no
index query. The strict Appendix A guard is pre-imported by the runner.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import novus_mcp as m

TASK = "Añade prioridad a la API de notas (alta, media, baja; media por defecto)"
PROJECTS = ["demo-notes"]
# The current revision is read from the module, never hardcoded in the test:
# a resolver-semantics change bumps it and these cold/hot checks keep working.
NEW = m._GUIDE_SEMANTICS_REVISION
OLD = "operation-evidence-v3"  # immediately previous revision, kept as a stale entry


@pytest.fixture
def cache(monkeypatch, tmp_path):
    monkeypatch.setattr(m, "_GUIDE_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(m, "_index_stamp", lambda projects: "fixed-stamp")
    monkeypatch.setattr(m.novus_config, "output_language", lambda: "es")
    monkeypatch.setattr(m.novus_deadlines, "signature", lambda: "fixed-deadline")
    return tmp_path


def test_old_revision_guide_not_served_after_new_revision(cache, monkeypatch):
    monkeypatch.setattr(m, "_GUIDE_SEMANTICS_REVISION", OLD)
    old_key = m._guide_cache_key(TASK, PROJECTS)
    old = {"cuerpo": "# Guía vieja: defecto → template", "estado": "listo", "rutas": []}
    assert m._read_guide_cache(old_key) is None  # cold under old revision
    m._save_guide_cache(old_key, old)
    assert m._read_guide_cache(old_key) == old  # old revision serves under its own key

    monkeypatch.setattr(m, "_GUIDE_SEMANTICS_REVISION", NEW)
    new_key = m._guide_cache_key(TASK, PROJECTS)
    assert new_key != old_key  # the internal revision changes the key
    assert m._read_guide_cache(new_key) is None  # stale guide is not served
    assert m._read_guide_cache(old_key) == old  # old entry untouched: no global purge


def test_same_revision_keeps_hot_hit(cache):
    assert m._GUIDE_SEMANTICS_REVISION == NEW
    assert NEW != OLD  # this resolver revision changed the guide semantics
    key = m._guide_cache_key(TASK, PROJECTS)
    payload = {"cuerpo": "# Guía", "estado": "listo", "rutas": []}
    assert m._read_guide_cache(key) is None  # cold
    m._save_guide_cache(key, payload)
    assert m._read_guide_cache(key) == payload  # warm hit
    assert m._guide_cache_key(TASK, PROJECTS) == key  # same revision -> stable key
