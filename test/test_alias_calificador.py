"""Contextual qualifiers ("por defecto" / "by default") are not domain concepts.

Hermetic reproduction of the real C2 mechanism:
    terminos() -> _index_alias() -> resolve_symbol() -> sections() / plantilla()

All index-like input is MOCKED (``tr.load_state``); the bodies below are
minimal, self-contained fixtures carrying just enough semantic context (the UI
label with the modifier, the literal identifiers and a few declarations) for
the resolver to learn the alias and score candidates. They live in this test:
nothing is read from ``bench/``, no local path is required, no index query, no
DB, no Engram and no provider/LLM call. The strict Appendix A guard is installed
before Python by the runner; any external or unregistered loopback connection
raises.

FAIL captured on the candidate 6a71d51: its ``\\bdefault\\b`` alternative also
erases a standalone ``default`` (identifiers, ``default.ts``, ``default-export``
and the English domain word), so the new ``*_kept*`` tests fail; the original
ES/EN qualifier decision tests already pass on the candidate. The narrowed
phrase-scoped fix keeps those qualifiers removed AND preserves ``default``.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import implementation_plan as ip
import task_resolver as tr

TASK_ES = ("Añade prioridad a la API de notas (alta, media, baja; media por defecto), "
           "valida y persiste el valor y permite ordenar notas por prioridad con el "
           "utilitario cliente existente.")
TASK_EN = ("Add priority to the notes API (high, medium, low; medium by default), "
           "validate and persist it, and sort notes by priority with the existing "
           "client utility.")

# Minimal, self-contained index-like bodies. Only the semantic context the
# resolver needs is kept: the UI label carrying the modifier, the literal
# identifiers and enough declarations for `rx_sym`/`update_candidates` to see
# the template symbols. No full application is copied and no report fixture is
# required, so the test is valid in the public export (bench/ is private).
BODIES = {
    "src/client/components/TemplateManager.tsx": (
        "import type { Template } from '../../shared/template';\n"
        "export function TemplateManager({ templates }: { templates: Template[] }) {\n"
        "  return templates.map((template) => ` • Cuaderno por defecto: ${template.name}`);\n"
        "}\n"
        "// Notebook by default is used when no notebook is selected.\n"
    ),
    "src/client/components/NoteEditor.tsx": (
        "import type { Template } from '../../shared/template';\n"
        "function handleTemplateSelect(template: Template) {\n"
        "  setTemplateId(template.id);\n"
        "  if (!title) setTitle(template.title);\n"
        "}\n"
    ),
    "src/client/api/templates.ts": (
        "export async function fetchTemplates(): Promise<Template[]> {\n"
        "  return apiFetch('/templates');\n"
        "}\n"
        "export async function createTemplateFromNote(input: TemplateFromNoteInput): Promise<Template> {\n"
        "  return apiFetch('/from-note', { method: 'POST' });\n"
        "}\n"
    ),
    "src/client/utils/sortNotes.ts": (
        "export function sortNotes(notes: Note[], order: SortOrder): Note[] {\n"
        "  switch (order) { default: return notes; }\n"
        "}\n"
    ),
    "src/client/components/SortSelector.tsx": (
        "export function SortSelector({ value, onChange }: SortSelectorProps) {\n"
        "  return <select onChange={(e) => onChange(e.target.value)} />;\n"
        "}\n"
    ),
}


def _state():
    """Sufficient mocked index state: real-shaped candidate rows + minimal bodies."""
    return {
        "project": "demo-notes",
        "codigo": [
            {"path": p, "body": b, "line": 1} for p, b in BODIES.items()
        ],
        "metodos": [
            {"name": "handleTemplateSelect", "cls": "", "params": "template: Template", "ret": "", "path": "src/client/components/NoteEditor.tsx"},
            {"name": "createTemplateFromNote", "cls": "", "params": "input: TemplateFromNoteInput", "ret": "", "path": "src/client/api/templates.ts"},
            {"name": "fetchTemplates", "cls": "", "params": "", "ret": "", "path": "src/client/api/templates.ts"},
            {"name": "sortNotes", "cls": "", "params": "notes: Note[], order: SortOrder", "ret": "", "path": "src/client/utils/sortNotes.ts"},
            {"name": "SortSelector", "cls": "", "params": "{ value, onChange }: SortSelectorProps", "ret": "", "path": "src/client/components/SortSelector.tsx"},
        ],
        "bd": [], "rutas": [], "cruces": [], "conv": "", "vacio": False,
        "tests": {}, "ctor": {}, "eventos": [],
    }


@pytest.fixture
def mocked(monkeypatch):
    state = _state()
    monkeypatch.setattr(tr, "load_state", lambda table, project: state)
    tr._ALIAS_CACHE.clear()
    yield state
    tr._ALIAS_CACHE.clear()


def _template_hits(res, concept="defecto"):
    return {c["name"] for c in res["por_project"]["demo-notes"]["cands"]
            if "Template" in c["name"] and concept in (c.get("hits") or [])}


# --- FAIL-decision tests: a modifier must not invent a domain relation --------

def test_es_por_defecto_is_not_a_domain_term(mocked):
    terms = tr.terminos(TASK_ES)
    assert "defecto" not in terms, terms  # qualifier must not seed a term


def test_es_no_template_alias_from_qualifier(mocked):
    res = tr.resolve_symbol(None, ["demo-notes"], TASK_ES)
    assert "defecto" not in res["terms"], res["terms"]
    assert _template_hits(res) == set(), _template_hits(res)


def test_en_default_is_not_a_domain_term(mocked):
    terms = tr.terminos(TASK_EN)
    assert "default" not in terms, terms  # "by default" is the modifier, removed


def test_en_no_template_alias_from_qualifier(mocked):
    res = tr.resolve_symbol(None, ["demo-notes"], TASK_EN)
    assert "default" not in res["terms"], res["terms"]
    assert _template_hits(res, "default") == set(), _template_hits(res, "default")


def test_es_sections_has_no_defecto_glossary_line(mocked):
    res = tr.resolve_symbol(None, ["demo-notes"], TASK_ES)
    txt = tr.sections(None, res, "demo-notes", ["demo-notes"], TASK_ES)
    assert "**defecto**" not in txt, txt[:400]


# --- FAIL on candidate / PASS on fix: standalone `default` is NOT a modifier ---

def test_standalone_default_is_kept_es(mocked):
    terms = tr.terminos("Ajusta el valor default del formulario")
    assert "default" in terms, terms


def test_standalone_default_is_kept_en(mocked):
    terms = tr.terminos("Set the default value of the field")
    assert "default" in terms, terms


def test_standalone_default_path_and_export_kept(mocked):
    terms = tr.terminos("Corrige el export default en config/default.ts")
    assert "default" in terms, terms


def test_default_camelcase_identifier_token_kept(mocked):
    # Guard: `default` inside a declared identifier is a variant of that term,
    # never a standalone modifier to erase (true on candidate and fix alike).
    terms = tr.terminos("Corrige defaultSort en el cliente")
    assert "defaultsort" in terms, terms
    assert "default" in terms["defaultsort"], terms


def test_standalone_default_reaches_resolution(mocked):
    res = tr.resolve_symbol(None, ["demo-notes"], "Set the default sort order")
    assert "default" in res["terms"], res["terms"]


# --- Positive / regression guards: useful terms and symbols survive ----------

def test_explicit_template_task_keeps_alias(mocked):
    terms = tr.terminos("Añade una plantilla nueva y guárdala en la API")
    assert "plantilla" in terms
    assert "template" in terms["plantilla"]


def test_domain_defect_noun_is_preserved(mocked):
    terms = tr.terminos("Gestionar los defectos del sistema")
    assert any(b.startswith("defect") for b in terms), terms


def test_explicit_identifiers_are_preserved(mocked):
    task = "Corrige handleTemplateSelect y SortSelector en el cliente"
    terms = tr.terminos(task)
    assert "handletemplateselect" in terms, terms
    assert "sortselector" in terms, terms
    res = tr.resolve_symbol(None, ["demo-notes"], task)
    names = {c["name"] for c in res["por_project"]["demo-notes"]["cands"]}
    assert {"handleTemplateSelect", "SortSelector"} <= names, names


def test_plantilla_main_symbol_still_from_literal_bodies(mocked):
    """The guide's main symbol is chosen by update_candidates on the real bodies."""
    fc = (
        "`src/client/components/NoteEditor.tsx:37` — `handleTemplateSelect`\n```tsx\n"
        "    function handleTemplateSelect(template: Template) {\n"
        "      setTemplateId(template.id);\n      if (!title) setTitle(template.title);\n"
        "      if (!content) setContent(template.content);\n"
        "      if (!notebookId && template.notebookId) setNotebookId(template.notebookId);\n    }\n```\n"
        "`src/client/api/templates.ts:44` — `createTemplateFromNote`\n```ts\n"
        "async function createTemplateFromNote(input: TemplateFromNoteInput): Promise<Template> {\n"
        "  const response = await apiFetch(`${API_BASE}/from-note`, { method: 'POST' });\n"
        "  return handleResponse<Template>(response);\n}\n```\n"
    )
    top = ip.update_candidates(fc, TASK_ES)
    assert top and top[0][2] in ("createTemplateFromNote", "handleTemplateSelect"), top
