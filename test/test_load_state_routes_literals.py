"""Consumer-only ROUTES parsing: a literal is not an annotation.

EN: the real extractor's ``ROUTES`` contract goes to the real ``load_state``.
Only the trailing ``-> name, name`` suffix names handlers; the ``::`` literal
and the ``//`` comment are kept in ``raw`` but never scanned for calls.
ES: el literal ``::`` y el comentario ``//`` se conservan, pero no se escanean
en busca de handlers; solo el sufijo ``->`` los nombra.

Hermetic: no index, no model, no network, no provider keys. The ``load_state``
cache is restored by monkeypatch after every case.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import index_project as ip
import task_resolver as tr

FIXTURE = "src/routes.fixture.ts"

# A literal with '; ', a (req, res) argument list, a '-> repo.fake' string,
# a comma inside a string, and a neighbouring route with its own handler.
SRC = """
router.get('/x', (req, res) => res.json('x; y'))
router.post('/save', (req, res) => { repo.actual('a, b'); res.send('-> repo.fake'); })
router.get('/near', (req, res) => repo.other())
"""


class _Query:
    """The slice of the table API that ``load_state`` uses."""

    def __init__(self, rows):
        self._rows = rows

    def __getattr__(self, name):
        if name in ("where", "limit", "select"):
            return lambda *_args, **_kwargs: self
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
    """Snapshot and restore the 300s cache so cases cannot leak into each other."""
    monkeypatch.setattr(tr, "_CACHE", {})


def _consume(project, contract):
    rows = [{"path": FIXTURE, "type": "contract", "text": contract,
             "branch": "develop", "indexed_at": "2026-12-16T00:00:00+00:00"}]
    return tr.load_state(_Table(rows), project)


def _by_name(project, contract):
    return {f"{r['verb']} {r['route']}": r
            for r in _consume(project, contract)["rutas"]}


def _real_contract(src, lang="javascript"):
    contracts = [c for c in ip.extract_all_chunks(FIXTURE, src, lang)["contracts"]
                 if c.startswith("ROUTES:")]
    assert len(contracts) == 1, contracts
    return contracts[0]


def test_semicolon_literal_keeps_every_route_and_its_real_handler(_cache):
    """REAL extractor -> REAL load_state: no phantom item, no phantom handler."""
    routes = _by_name("literal-semicolon-fixture", _real_contract(SRC))
    assert list(routes) == ["GET /x", "POST /save", "GET /near"], routes

    assert routes["GET /x"]["handlers"] == [], routes["GET /x"]
    assert "x; y" in routes["GET /x"]["raw"], routes["GET /x"]
    assert routes["POST /save"]["handlers"] == ["actual"], routes["POST /save"]
    assert routes["POST /save"]["clases"] == ["repo"], routes["POST /save"]
    assert routes["GET /near"]["handlers"] == ["other"], routes["GET /near"]

    for phantom in ("res", "req", "fake", "b", "y"):
        assert all(phantom not in r["handlers"] for r in routes.values()), (phantom, routes)


def test_arrow_and_comma_in_literal_and_comment_are_not_handlers(_cache):
    """The suffix after the last real '->' is the only annotation (EN/ES)."""
    contract = (
        "ROUTES: 2 endpoints | "
        "GET /a en src/routes.fixture.ts:1  ::  "
        "res.send('a -> repo.fake, x') -> repo.real  // note -> repo.ghost; "
        "GET /b en src/routes.fixture.ts:2  ::  "
        "router.get('/b', (req, res) => res.json('ok')) [src/routes.fixture.ts]"
    )
    routes = _by_name("annotation-boundary-fixture", contract)
    assert routes["GET /a"]["handlers"] == ["real"], routes["GET /a"]
    assert routes["GET /b"]["handlers"] == [], routes["GET /b"]
    assert "-> repo.fake" in routes["GET /a"]["raw"], routes["GET /a"]
    assert "repo.ghost" in routes["GET /a"]["raw"], routes["GET /a"]


def test_legacy_route_formats_keep_order_path_line_and_qualified_class(_cache):
    """Symfony/Laravel/Nest/gateway contracts still parse as before."""
    cases = [
        ("legacy-laravel",
         ("ROUTES: 2 endpoints | "
          "GET /api/payments en routes/api.php:174  ::  Route -> GetPayableInvoicesController.__invoke; "
          "POST /api/records en routes/api.php:134 :: Route -> AttachHealthInsuranceController.__invoke "
          "[routes/api.php]"),
         [("GET", "/api/payments", 174, ["__invoke"], ["GetPayableInvoicesController"]),
          ("POST", "/api/records", 134, ["__invoke"], ["AttachHealthInsuranceController"])]),
        ("legacy-symfony",
         "ROUTES: 1 endpoints (Symfony) | GET /x en src/C.php:3  ::  @Route -> listAction [src/C.php]",
         [("GET", "/x", 3, ["listAction"], [])]),
        ("legacy-nest",
         ("ROUTES: 1 endpoints | PATCH /payment/admin/packages en src/a.controller.ts:27  ::  "
          "@Patch('packages') -> bulkUpdatePackages, creditPackagesService.bulkUpdatePackages "
          "[src/a.controller.ts]"),
         [("PATCH", "/payment/admin/packages", 27,
           ["bulkUpdatePackages", "bulkUpdatePackages"], ["creditPackagesService"])]),
        ("legacy-gateway",
         ("ROUTES: 1 endpoints DEL GATEWAY | GET /customer/ping en config/gw.json:3  ::  "
          "-> customer-service GET /ping [config/gw.json]"),
         [("GET", "/customer/ping", 3, [], [])]),
    ]
    for project, contract, expected in cases:
        got = [(r["verb"], r["route"], r["line"], r["handlers"], r["clases"])
               for r in _consume(project, contract)["rutas"]]
        assert got == expected, (project, got)


def test_distinct_projects_do_not_share_the_route_cache(_cache):
    """Cache is keyed by project, so two projects keep their own handlers."""
    first = _by_name("cache-fixture-a", _real_contract(SRC))
    assert first["GET /near"]["handlers"] == ["other"]
    second = _by_name("cache-fixture-b", _real_contract(
        "router.get('/near', (req, res) => repo.changed())\n"))
    assert second["GET /near"]["handlers"] == ["changed"], second
    assert first["GET /near"]["handlers"] == ["other"], first


# ── CTO review: two unacceptable cases, reproduced before the fix ───────────
# The legacy ROUTES format is ambiguous without escaping. The consumer must
# refuse to guess: a head-shaped string inside a literal is not an item, and a
# `->` that only lives in a `//` comment is not a handler.


def test_head_shaped_literal_is_rejected_not_a_phantom_item(_cache, capfd):
    """ES/EN: un head dentro del literal no nombra una ruta; se rechaza el contrato.

    EN: an enumerator/head mismatch is detectable ambiguity. The consumer
    returns no route at all instead of a phantom `GET /fake en src/f.ts:7`.
    """
    contract = _real_contract(
        "router.get('/x', (req, res) => res.send('x; GET /fake en src/f.ts:7 real'))\n")
    assert "GET /fake en src/f.ts:7" in contract, contract
    routes = _by_name("phantom-head-fixture", contract)
    assert routes == {}, routes
    err = capfd.readouterr().err
    assert "no se recuperaron rutas" in err and "routes not recovered" in err, err


def test_comment_only_arrow_is_not_a_handler(_cache, capfd):
    """ES/EN: un '->' solo dentro de '//' no produce handler ni clase fantasma."""
    routes = _by_name("comment-only-fixture", _real_contract(
        "router.get('/x', (req, res) => res.json('ok')) // note -> repo.ghost\n"))
    assert list(routes) == ["GET /x"], routes
    assert routes["GET /x"]["handlers"] == [], routes["GET /x"]
    assert routes["GET /x"]["clases"] == [], routes["GET /x"]
    assert "repo.ghost" in routes["GET /x"]["raw"], routes["GET /x"]
    err = capfd.readouterr().err
    assert "incierta" in err and "uncertain" in err, err

    legacy = ("ROUTES: 1 endpoints | GET /a en src/routes.fixture.ts:1  ::  "
              "res.send('ok') // note -> repo.ghost")
    got = _by_name("comment-only-legacy", legacy)
    assert got["GET /a"]["handlers"] == [], got
    assert got["GET /a"]["clases"] == [], got


def test_real_suffix_before_renderer_comment_is_kept(_cache):
    """The delimiter `  // comment` is not a literal: a real `->` before it survives."""
    contract = ("ROUTES: 1 endpoints | GET /a en src/routes.fixture.ts:1  ::  "
                "res.send('a -> repo.fake, x') -> repo.real  // note -> repo.ghost")
    routes = _by_name("suffix-before-comment", contract)
    assert routes["GET /a"]["handlers"] == ["real"], routes["GET /a"]
    assert "repo.ghost" in routes["GET /a"]["raw"], routes["GET /a"]


def test_truncated_contract_is_not_rejected(_cache):
    """The renderer's documented cap + `+N endpoints mas` is not ambiguity."""
    items = [f"GET /r{i} en src/routes.fixture.ts:{i + 1}  ::  repo.list{i}() -> repo.list{i}"
             for i in range(60)]
    contract = ("ROUTES: 70 endpoints EN ORDEN DE DECLARACION | " + "; ".join(items)
                + "; … +10 endpoints mas en src/routes.fixture.ts")
    routes = _consume("truncated-fixture", contract)["rutas"]
    assert len(routes) == 60, len(routes)


def test_mounted_prefix_survives_cold_and_warm_load(_cache):
    """Known route keeps its mounted prefix on a cold read and on the warm cache."""
    rows = [
        {"path": FIXTURE, "type": "contract",
         "text": "ROUTES: 1 endpoints | GET /:id en src/notes.routes.ts:4  ::  "
                 "router.get('/:id', ...) -> repo.other",
         "branch": "develop", "indexed_at": "2026-12-16T00:00:00+00:00"},
        {"path": "src/app.ts", "type": "code",
         "text": "FILE: src/app.ts (Line 1)\napp.use('/api/notes', notesRouter)\n",
         "branch": "develop", "indexed_at": "2026-12-16T00:00:00+00:00"},
    ]
    first = tr.load_state(_Table(rows), "mounted-fixture")["rutas"]
    assert [r["route"] for r in first] == ["/api/notes/:id"], first
    assert first[0]["handlers"] == ["other"], first
    warm = tr.load_state(_Table(rows), "mounted-fixture")["rutas"]
    assert warm == first, (warm, first)
