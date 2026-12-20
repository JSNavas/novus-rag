"""General software operation vocabulary: the ES/EN verb forms name ONE act.

Hermetic reproduction of the real resolver path ``terminos() -> resolve_symbol()``:
each domain below is a minimal, self-contained, exportable index-like state
(candidates + bodies), not a query to a real index. The glossary and its form
normalization are the ONLY mechanism exercised; no ranking, provider, model,
DB, MCP, Engram or new flag is involved. The strict Appendix A guard is
pre-imported by the runner.

Two things are asserted here, both over resolver behaviour:

* POSITIVES: the ES verb forms ``guarda``/``guardar``, ``valida``/``validar``
  and ``persiste``/``persistir``/``persist`` recover the relevant ``save`` /
  ``validate*`` candidate in two different domains, in ES and EN. A hit is
  recovered, not imposed at a given top rank.
* NEGATIVES: a read task and a client/sort task do not acquire a write claim.
  ``guardado``/``guardada`` stay queryable concepts (field/state) and code;
  the lexical ``save`` variant does not by itself prove write intent, so the
  negative is defined on what the resolver actually returns (no write
  operation is claimed), not on an invented ``write_signal_terms`` label.

FAIL captured with the original resolver: the operation keys have no EN
variants, so the save/validate recovery assertions fail. The candidate PASSES.
The semantic cases were decided before, and independently of, the C2 number.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import task_resolver as tr

TAREA_PRIORIDAD_ES = (
    "Añade prioridad a la API de notas (alta, media, baja; media por defecto), "
    "valida y persiste el valor y permite ordenar notas por prioridad con el "
    "utilitario cliente existente."
)
TAREA_PRIORIDAD_EN = (
    "Add priority to the notes API (high, medium, low; medium by default), "
    "validate and persist the value and allow sorting notes by priority with "
    "the existing client utility."
)

# Minimal domains: generic software candidates + bodies only. The client
# literal under `SaveAsTemplateModal.tsx` is the UI jargon that used to be
# learned as the save operation; `importNotes.ts` is the client import that
# used to be learned as the validation operation. Both are distractors here.
NOTAS = {
    "src/server/notes.repo.ts": (
        "// nota guardada\nexport function save(n) { return n; }\n"
        "export function update(n) { return n; }\n"
    ),
    "src/server/notes.routes.ts": (
        "// valida nota\nexport function validateNote(n) { return true; }\n"
    ),
    "src/server/note-versions.repo.ts": (
        "// guarda la version\nexport function restoreVersion(v) { return v; }\n"
    ),
    "src/client/api/notes.ts": (
        "export function getNotes() { return []; }\n"
        "export function sortNotes(ns) { return ns; }\n"
    ),
    "src/client/components/SaveAsTemplateModal.tsx": (
        "// guardar como plantilla\nexport function SaveAsTemplateModal() { return null; }\n"
    ),
    "src/client/utils/importNotes.ts": (
        "// valida notas importadas\nexport function importNotes() { return []; }\n"
    ),
}
PLANTILLAS = {
    "src/server/templates.repo.ts": (
        "// plantilla guardada\nexport function save(t) { return t; }\n"
    ),
    "src/server/templates.routes.ts": (
        "// valida plantilla\nexport function validateTemplateInput(t) { return true; }\n"
    ),
    "src/client/components/SaveAsTemplateModal.tsx": (
        "// guardar plantilla\nexport function SaveAsTemplateModal() { return null; }\n"
    ),
}
_METHODS = {
    "src/server/notes.repo.ts": ["save", "update"],
    "src/server/notes.routes.ts": ["validateNote"],
    "src/server/note-versions.repo.ts": ["restoreVersion"],
    "src/client/api/notes.ts": ["getNotes", "sortNotes"],
    "src/client/components/SaveAsTemplateModal.tsx": ["SaveAsTemplateModal"],
    "src/client/utils/importNotes.ts": ["importNotes"],
    "src/server/templates.repo.ts": ["save"],
    "src/server/templates.routes.ts": ["validateTemplateInput"],
}


def _state(bodies, project):
    return {
        "project": project,
        "codigo": [{"path": p, "body": b, "line": 1} for p, b in bodies.items()],
        "metodos": [
            {"name": n, "cls": "", "params": "", "ret": "", "path": p}
            for p, names in _METHODS.items() if p in bodies for n in names
        ],
        "bd": [], "rutas": [], "cruces": [], "conv": "", "vacio": False,
        "tests": {}, "ctor": {}, "eventos": [], "identidad": [],
    }


@pytest.fixture
def dominios(monkeypatch):
    """Two real domains resolved through the product path, no index query."""
    states = {"demo-notes": _state(NOTAS, "demo-notes"),
              "plantillas": _state(PLANTILLAS, "plantillas")}
    monkeypatch.setattr(tr, "load_state", lambda table, project: states[project])
    guardado = dict(tr._ALIAS_CACHE)
    tr._ALIAS_CACHE.clear()
    yield states
    tr._ALIAS_CACHE.clear()
    tr._ALIAS_CACHE.update(guardado)


def _res(project, task):
    return tr.resolve_symbol(None, [project], task)


def _cands(res, project):
    return ((res.get("por_project") or {}).get(project) or {}).get("cands") or []


def _con_operacion(res, project, *nombres):
    return [c for c in _cands(res, project) if c["name"] in nombres]


# --- POSITIVES: the operation word recovers the relevant real symbol --------

@pytest.mark.parametrize("forma,proyecto,simbolo", [
    ("guarda", "demo-notes", "save"),
    ("guardar", "demo-notes", "save"),
    ("guarda", "plantillas", "save"),
])
def test_guardar_recupera_save_en_dos_dominios(dominios, forma, proyecto, simbolo):
    res = _res(proyecto, f"{forma} notas" if proyecto == "demo-notes" else f"{forma} plantilla")
    clave = tr._glossary_key(forma) or forma
    variantes = set(res["terms"].get(clave, []))
    assert {"save", "store"} <= variantes, (forma, res["terms"])
    recovered = _con_operacion(res, proyecto, simbolo)
    assert recovered, [c["name"] for c in _cands(res, proyecto)[:8]]
    assert any(clave in (c.get("hits") or []) for c in recovered), [c.get("hits") for c in recovered]


@pytest.mark.parametrize("forma,proyecto,simbolo", [
    ("valida", "demo-notes", "validateNote"),
    ("validar", "demo-notes", "validateNote"),
    ("valida", "plantillas", "validateTemplateInput"),
])
def test_validar_recupera_validate_en_dos_dominios(dominios, forma, proyecto, simbolo):
    res = _res(proyecto, f"{forma} notas" if proyecto == "demo-notes" else f"{forma} plantilla")
    clave = tr._glossary_key(forma) or forma
    variantes = set(res["terms"].get(clave, []))
    assert {"validation", "validate"} <= variantes, (forma, res["terms"])
    recovered = _con_operacion(res, proyecto, simbolo)
    assert recovered, [c["name"] for c in _cands(res, proyecto)[:8]]
    assert any(clave in (c.get("hits") or []) for c in recovered), [c.get("hits") for c in recovered]


@pytest.mark.parametrize("forma,proyecto", [
    ("persiste", "demo-notes"), ("persistir", "demo-notes"), ("persist", "demo-notes"),
    ("persiste", "plantillas"), ("persist", "plantillas"),
])
def test_persistir_recupera_save_con_hit_de_operacion(dominios, forma, proyecto):
    res = _res(proyecto, f"{forma} notas" if proyecto == "demo-notes" else f"{forma} plantilla")
    clave = tr._glossary_key(forma) or forma
    variantes = set(res["terms"].get(clave, []))
    assert {"persist", "save", "store"} <= variantes, (forma, res["terms"])
    recovered = _con_operacion(res, proyecto, "save")
    assert recovered, [c["name"] for c in _cands(res, proyecto)[:8]]
    assert any(clave in (c.get("hits") or []) for c in recovered), [c.get("hits") for c in recovered]


def test_en_llega_a_los_mismos_identificadores_que_es(dominios):
    es = _res("demo-notes", "guarda y valida notas")
    en = _res("demo-notes", "save and validate notes")
    es_nombres = {c["name"] for c in _cands(es, "demo-notes")}
    en_nombres = {c["name"] for c in _cands(en, "demo-notes")}
    assert "save" in es_nombres and "save" in en_nombres
    assert any(n.startswith("validate") for n in es_nombres)
    assert any(n.startswith("validate") for n in en_nombres)
    assert "persist" in set(_res("demo-notes", "persist notes")["terms"].get("persist", []))


def test_literales_existentes_no_se_pierden(dominios):
    # `save`/`store` and `validation`/`validate` were already real glossary
    # identifiers; the ES forms must join them, not overwrite them.
    res = _res("demo-notes", TAREA_PRIORIDAD_ES)
    assert "save" in set(tr.GLOSSARY_ES_EN["save"])
    assert "store" in set(tr.GLOSSARY_ES_EN["save"])
    assert {"validation", "validate"} <= set(tr.GLOSSARY_ES_EN["validacion"])
    assert "validar" in set(res["terms"])  # ES short form canonicalizes to the verb
    assert "persiste" in set(res["terms"])


def test_tarea_prioridad_en_recupera_operaciones(dominios):
    # The EN translation of the same C2 task reaches the same identifiers
    # without any ES hint; neither language needs a new flag to do it.
    res = _res("demo-notes", TAREA_PRIORIDAD_EN)
    assert {"validation", "validate"} <= set(res["terms"].get("validacion", []))
    assert {"persist", "save", "store"} <= set(res["terms"].get("persist", []))
    nombres = {c["name"] for c in _cands(res, "demo-notes")}
    assert "save" in nombres
    assert any(n.startswith("validate") for n in nombres)


# --- The jargon learned from a UI literal is NOT the operation --------------

@pytest.mark.parametrize("forma", ["guarda", "guardar"])
def test_save_declarado_no_aprende_ruido_de_ui(dominios, forma):
    res = _res("demo-notes", f"{forma} notas")
    clave = tr._glossary_key(forma) or forma
    variantes = set(res["terms"].get(clave, []))
    assert not (variantes & {"template", "manager"}), (clave, variantes)
    assert {"save", "store"} <= variantes


def test_valida_no_aprende_importnotes_como_operacion(dominios):
    res = _res("demo-notes", "valida notas")
    clave = tr._glossary_key("valida")
    import_hits = [c for c in _con_operacion(res, "demo-notes", "importNotes")
                   if clave in (c.get("hits") or [])]
    assert import_hits == [], [c.get("hits") for c in import_hits]


# --- NEGATIVES: defined on resolver behaviour, not an invented label --------

def test_guardado_es_estado_queryable_y_no_se_borra(dominios):
    # The word is NOT deleted from the language: an explicit field/state query
    # keeps the concept and still reaches the code that names it.
    assert "guardado" not in tr._STOP
    assert "guardadas" not in tr._STOP
    res = _res("demo-notes", "Muestra el campo guardado de las notas")
    assert "guardar" in res["terms"], res["terms"]  # concept survives resolution
    nombres = {c["name"] for c in _cands(res, "demo-notes")}
    assert "save" in nombres, [c["name"] for c in _cands(res, "demo-notes")[:8]]


def _sin_afirmacion_write(res, states, task):
    """The guide's operation section claims a write only from declared evidence.

    `save`/`store` are lexical variants of `guardar`: they are retrieval hits,
    not a write act. The product has no `write_signal_terms` label; its real
    write claim is a POST/PUT/PATCH/DELETE route or a DB_IMPACT INSERT/UPDATE.
    """
    texto = "\n".join(tr._operation_evidence(res, states, task))
    for senal in ("POST ", "PUT ", "PATCH ", "DELETE ", "INSERT", "UPDATE"):
        assert senal not in texto, (senal, texto[:300])


def test_lectura_no_afirma_operacion_write_sin_evidencia(dominios):
    task = "Muestra las notas guardadas y su fecha de creacion"
    res = _res("demo-notes", task)
    cands = _cands(res, "demo-notes")
    assert cands, "resolver devolvió sin candidatos"
    # `guardadas` survives as the `guardar` concept and `save` may be a top
    # candidate by lexical hit. That is NOT a write claim: with no declared
    # write route/DB_IMPACT in this domain, the operation section says so.
    assert "guardar" in res["terms"], res["terms"]
    assert any(c["name"] == "save" and "guardar" in (c.get("hits") or []) for c in cands), \
        [c.get("hits") for c in cands]
    _sin_afirmacion_write(res, dominios, task)


def test_cliente_ordenar_no_afirma_escritura(dominios):
    task = "Ordena las notas por fecha con el utilitario cliente existente"
    res = _res("demo-notes", task)
    cands = _cands(res, "demo-notes")
    assert cands[0]["name"] == "sortNotes", [c["name"] for c in cands[:4]]
    assert not any("guardar" in (c.get("hits") or []) for c in cands), [c.get("hits") for c in cands]
    assert not any("persist" in (c.get("hits") or []) for c in cands)
    assert not any("validar" in (c.get("hits") or []) for c in cands)
    _sin_afirmacion_write(res, dominios, task)
