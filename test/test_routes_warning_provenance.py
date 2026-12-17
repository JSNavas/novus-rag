"""Route-rejection provenance reaches the final guide, cold and cached.

CTO review of `4da8342`: stderr is only a log, not the source of truth. When ONE
ROUTES contract is rejected for detectable ambiguity and ANOTHER contract of the
same project yields a valid route, `_ensure_feature_routes_note` (which only
helps when there are zero routes) stays silent — the rejected scope disappears
from the answer. Here the real extractor feeds the real `load_state`, whose
ephemeral `rutas_avisos` makes `sections()` emit the note even beside valid
routes; `in_language` renders it in the configured language (ES/EN).

EN: un contrato rechazado no es ausencia de rutas: el aviso aparece aunque otro
contrato válido sí aporte una ruta, en frío y en caché caliente.
ES: el aviso de procedencia no se convierte en "sin rutas" ni se pierde al
servir la guía desde caché.

Hermetic: no index, no model, no network, no provider keys. Same fixture rows
for both languages; the `load_state` cache is reset for every case.
"""
import asyncio
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# The canonical warning is authored in Spanish and translated by i18n. CI has
# no user config, so pin the default before importing i18n; the test itself
# still switches languages through novus_config.output_language below.
os.environ.setdefault("NOVUS_OUTPUT_LANGUAGE", "es")

import i18n
import index_project as ip
import novus_mcp as m
import task_resolver as tr

FIXTURE = "src/routes.fixture.ts"
PROJECT = "routes-provenance-fixture"
BRANCH = "develop"
INDEXED_AT = "2026-12-16T00:00:00+00:00"
TASK = "Añade el endpoint de guardado"

# One ambiguous contract (a head-shaped string inside a literal: enumerator=1,
# heads=2) and one valid route. Both come from the REAL extractor, not a hand-
# written legacy string. `GET /fake` must never become a route.
AMBIGUOUS_SRC = (
    "router.get('/x', (req, res) => res.send('x; GET /fake en src/f.ts:7 real'))\n")
VALID_SRC = (
    "router.post('/save', (req, res) => { repo.actual('a, b'); res.send('ok'); })\n")


class _Query:
    def __init__(self, rows):
        self._rows = rows

    def __getattr__(self, name):
        if name in ("where", "limit", "select"):
            return lambda *_a, **_k: self
        if name == "to_list":
            return lambda: list(self._rows)
        raise AttributeError(name)


class _Table:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return _Query(self._rows)


@pytest.fixture
def _cache(monkeypatch):
    monkeypatch.setattr(tr, "_CACHE", {})


def _real_contracts():
    contracts = []
    for src in (AMBIGUOUS_SRC, VALID_SRC):
        found = [c for c in ip.extract_all_chunks(FIXTURE, src, "javascript")["contracts"]
                 if c.startswith("ROUTES:")]
        assert len(found) == 1, found
        contracts.append(found[0])
    assert "GET /fake en src/f.ts:7" in contracts[0], contracts[0]
    return contracts


def _rows(contracts):
    return [{"path": FIXTURE, "type": "contract", "text": c,
             "branch": BRANCH, "indexed_at": INDEXED_AT} for c in contracts]


def _res(state):
    return {
        "por_project": {PROJECT: {"evidencia": 1.0, "cands": [], "tablas": {},
                                  "rutas": state["rutas"], "ident_hits": [],
                                  "ident_inferidas": []}},
        "orden": [PROJECT],
        "terms": {},
    }


# ── semantic FAIL: the rejected scope shows up beside a valid route ────────

def test_rejection_is_provenance_not_absence_in_sections(_cache):
    table = _Table(_rows(_real_contracts()))
    state = tr.load_state(table, PROJECT)

    # The valid contract survives; the ambiguous one adds NO phantom route and
    # is declared by its detectable counts only (never by naming a fake route).
    assert [r["route"] for r in state["rutas"]] == ["/save"], state["rutas"]
    assert "enumerador=1, heads=2" in state["rutas_avisos"][0], state["rutas_avisos"]
    assert "GET /fake" not in state["rutas_avisos"][0], state["rutas_avisos"]

    text = tr.sections(table, _res(state), PROJECT, [PROJECT], TASK)

    assert "POST /save" in text, text
    assert "Rutas no recuperadas del índice" in text, text
    assert "no se recuperaron rutas" in text, text
    assert "GET /fake" not in text, text
    # Never rewritten as `sin rutas indexadas`: that would call not-recovered absence.
    assert "sin rutas indexadas" not in text, text


def test_same_fixture_translates_to_configured_language(_cache):
    """EN/ES use the SAME index fixture input; only the i18n layer changes."""
    table = _Table(_rows(_real_contracts()))
    text = tr.sections(table, _res(tr.load_state(table, PROJECT)),
                       PROJECT, [PROJECT], TASK)

    en = i18n.traducir(text, "en")
    assert "Routes not recovered from the index" in en, en
    assert "ambiguous contract: routes not recovered" in en, en
    assert "(enumerator=1, heads=2)" in en, en
    assert "no se recuperaron rutas" not in en, en
    assert "POST /save" in en and "GET /fake" not in en, en

    # ES is the canonical source and is left untouched.
    assert i18n.traducir(text, "es") == text


# ── cold and hot guide hit carry the identical warning ─────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["es", "en"])
async def test_guide_cold_and_hot_keep_identical_warning(
        language, monkeypatch, tmp_path, _cache):
    # The `_cache` fixture resets `tr._CACHE` (and restores it after the test):
    # `load_state` below writes this global through the real `sections()`, so
    # without the fixture the entry would leak into other tests in the run.
    table = _Table(_rows(_real_contracts()))
    real_sections = tr.sections(table, _res(tr.load_state(table, PROJECT)),
                                PROJECT, [PROJECT], TASK)

    cache: dict[str, dict] = {}
    # The guide builder reads the table before calling the resolver. CI has no
    # index on disk, so wire the same fake table there too: the only missing
    # provenance must come from the rejected ROUTES contract.
    monkeypatch.setattr(m, "_get_table", lambda: table)
    monkeypatch.setattr(m, "_read_guide_cache", lambda k: cache.get(k))
    monkeypatch.setattr(m, "_save_guide_cache", lambda k, v: cache.__setitem__(k, v))
    monkeypatch.setattr(m, "_GUIDE_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(m, "_GUIA_EN_CURSO", {})
    monkeypatch.setattr(m, "_index_stamp", lambda projects: "fixed-stamp")
    monkeypatch.setattr(m.novus_config, "output_language", lambda: language)
    monkeypatch.setattr(m.novus_deadlines, "signature", lambda: "fixed-deadline")
    monkeypatch.setattr(m, "_task_memory", lambda _p, _t: asyncio.sleep(0, result=""))
    monkeypatch.setattr(m, "_implementation_cross_project_context",
                        lambda *_a, **_k: asyncio.sleep(0, result=""))
    monkeypatch.setattr(m, "_definiciones_literales", lambda *_a, **_k: [])
    # A real-shaped resolver result: the guard that reads `res["orden"]` must
    # pass, otherwise `sections()` is skipped and the test proves nothing.
    monkeypatch.setattr(tr, "resolve_symbol", lambda *_a, **_k: {
        "orden": [PROJECT],
        "por_project": {PROJECT: {"evidencia": 1.0, "cands": [], "tablas": {},
                                  "rutas": [], "ident_hits": [], "ident_inferidas": []}},
        "terms": {},
    })
    monkeypatch.setattr(tr, "sections", lambda *_a, **_k: real_sections)

    builds = []

    async def _fake_feature(*_a, **_k):
        builds.append(1)
        return ""

    monkeypatch.setattr(m, "analyze_feature", _fake_feature)

    first = await m.analyze_implementation_task(TASK, [PROJECT], "executor")
    second = await m.analyze_implementation_task(TASK, [PROJECT], "executor")

    assert len(builds) == 1, builds  # second call was a real cache hit
    assert len(cache) == 1
    # The warning is snapshotted in the cached body, not re-parsed on the hit.
    assert "no se recuperaron rutas" in next(iter(cache.values()))["cuerpo"]

    needle = ("ambiguous contract: routes not recovered" if language == "en"
              else "no se recuperaron rutas")
    assert needle in first, first
    assert needle in second, second


def test_note_guard_does_not_claim_absence_over_rejection():
    text = "## 🛣️ Rutas\n\n⚠️ contrato ambiguo: no se recuperaron rutas (enumerador=1, heads=2)"
    assert m._ensure_feature_routes_note(text) == text
