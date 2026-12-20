"""Guide operation evidence: structural selection of a resource's write points.

Rule A (design `diseno-seleccion-contexto-evidencia-operacion.md`, §4–8) is a
ranking separate from the lexical one. Its evidence is derived from the index
(DB_IMPACT tables + SQL verbs, and methods that are handlers of an existing
route), never from ticket CRUD words. This file uses synthetic, self-contained
index-like states: no LanceDB, model, network, config or real index is touched.

The positive n4 state mirrors the real `notes.repo.ts`: `create`, `archive`,
`restore` and `moveToTrash` are routed writes, while `update:107` is a real
DB_IMPACT row that is NOT a route handler — the declared limit, never forced by
a union, a weight or a new cap.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import task_resolver as tr

TAREA_N4 = (
    "Registro de actividad: cada vez que un usuario crea, edita, archiva, restaura o "
    "envía a la papelera una nota, se guarda un evento (qué pasó, qué nota y cuándo), "
    "visible solo para su dueño. Añade un endpoint para consultarlo paginado "
    "(lo más reciente primero) y una vista «Actividad» en el cliente, accesible desde "
    "la navegación como las demás vistas, que muestre los últimos eventos con el título "
    "de la nota y permita abrirla.\n\nImplementa en el repo, comprueba que compila y "
    "reporta los ficheros cambiados."
)
TAREA_CUPONES = "Create, update and delete coupons in the API; each coupon belongs to a customer."
TAREA_SOLO_LECTURA = "Consulta paginada de notas recientes, orden por título. Solo lectura."
TAREA_UI = "Revisa TrashNoteCard en src/client/components/TrashView.tsx para mostrar la papelera."
TAREA_OTRO = "Crea y fija plantillas (templates) en la API."
TAREA_SIN_DB = "Ajusta el arranque bootstrap y la configuración general sin tocar tablas."
TAREA_EXPLICITA = "Modifica src/server/notes.repo.ts para archivar y restaurar notas."

NOTES_PATH = "src/server/notes.repo.ts"
COUPONS_PATH = "src/server/coupons.repository.ts"
TEMPLATES_PATH = "src/server/templates.repo.ts"
BOOT_PATH = "src/server/bootstrap.ts"


def _module_state(project: str, path: str, table: str, writes: dict,
                  handlers: tuple, unrouted: tuple = ()) -> dict:
    """writes: method -> (ops, sql_verb); handlers: routed subset; unrouted: DB_IMPACT only."""
    metodos, bd, rutas, cuerpo = [], [], [], []
    cls = path.replace("\\", "/").rsplit("/", 1)[-1]  # real index uses the filename with extension
    for method, (ops, sql) in writes.items():
        metodos.append({"name": method, "cls": cls, "params": "", "ret": "", "path": path})
        bd.append({"kind": "DB_IMPACT", "method": method, "ops": ops, "tables": [table],
                   "path": path, "raw": f"DB_IMPACT: {method} ops=[{ops}] tables=[{table}] {sql} INTO {table}"})
        cuerpo.append(f"export function {method}(x) {{ return x; }}")
        if method in handlers:
            rutas.append({"verb": "POST", "route": "/api/" + method,
                          "path": "src/server/routes.ts", "line": 1, "handlers": [method]})
    for method in unrouted:
        ops, sql = writes.get(method, ("update", "UPDATE"))
        metodos.append({"name": method, "cls": cls, "params": "", "ret": "", "path": path})
        bd.append({"kind": "DB_IMPACT", "method": method, "ops": ops, "tables": [table],
                   "path": path, "raw": f"DB_IMPACT: {method} ops=[{ops}] tables=[{table}] {sql} {table}"})
        cuerpo.append(f"export function {method}(x) {{ return x; }}")
    return {"project": project, "codigo": [{"path": path, "line": 1, "body": "\n".join(cuerpo)}],
            "metodos": metodos, "bd": bd, "rutas": rutas, "cruces": [], "conv": "",
            "vacio": False, "tests": {}, "ctor": {}, "eventos": [], "identidad": []}


def _notes_state():
    return _module_state(
        "demo-notes", NOTES_PATH, "notes",
        {"create": ("insert", "INSERT"), "archive": ("update", "UPDATE"),
         "restore": ("update", "UPDATE"), "moveToTrash": ("update", "UPDATE"),
         "update": ("update", "UPDATE")},
        handlers=("create", "archive", "restore", "moveToTrash"),
        unrouted=("update",),
    )


def _states(**by_project):
    return by_project


def _evidence(state: dict, task: str, project: str) -> str:
    """The guide's operation section, with the lexical candidates left empty."""
    res = {"orden": [project],
           "por_project": {project: {"cands": [], "rutas": []}},
           "terms": tr.terminos(task)}
    return "\n".join(tr._operation_evidence(res, _states(**{project: state}), task))


def _structural(state: dict, task: str, project: str) -> list[str]:
    return tr._structural_operation_evidence(project, state, task)


# --- POSITIVES --------------------------------------------------------------

def test_n4_promotes_the_routed_write_points():
    state = _notes_state()
    section = _evidence(state, TAREA_N4, "demo-notes")
    for op in ("create", "archive", "restore", "moveToTrash"):
        assert f"notes.repo.ts.{op}" in section, (op, section[:600])
    # `update:107` is a real DB_IMPACT row but no route handler: declared limit.
    assert "notes.repo.ts.update" not in section
    promoted = _structural(state, TAREA_N4, "demo-notes")
    assert len(promoted) == 4
    assert all(any(f"`notes.repo.ts.{op}`" in e for op in
                   ("create", "archive", "restore", "moveToTrash")) for e in promoted)
    # `Cuerpo completo:` is the existing pointer format; no new literal-body cap.
    assert "Cuerpo completo:" in section


def test_n4_resource_and_table_come_from_the_index_not_the_ticket():
    state = _notes_state()
    assert tr._op_choose_resource(TAREA_N4, state)[:2] == ("note", "notes.repo")
    assert "insert" in tr._op_write_ops(state) and "update" in tr._op_write_ops(state)


def test_coupons_promotes_only_the_resource_repository_writes():
    state = _module_state(
        "bench-api", COUPONS_PATH, "coupons",
        {"create": ("insert", "INSERT"), "update": ("update", "UPDATE"),
         "delete": ("delete", "DELETE")},
        handlers=("create", "update", "delete"),
    )
    section = _evidence(state, TAREA_CUPONES, "bench-api")
    for op in ("create", "update", "delete"):
        assert f"coupons.repository.ts.{op}" in section, (op, section[:600])
    assert tr._op_choose_resource(TAREA_CUPONES, state)[0] == "coupon"


def test_guide_section_names_the_write_points(sections_cache):
    """End-to-end through `sections()`: the emitted guide names all four ops."""
    table = object()
    res = tr.resolve_symbol(table, ["demo-notes"], TAREA_N4)
    guide = tr.sections(table, res, "demo-notes", ["demo-notes"], TAREA_N4)
    start = guide.find("## Puntos de entrada alternativos y operaciones por proyecto")
    assert start >= 0
    end = guide.find("\n## ", start + 10)
    section = guide[start:] if end < 0 else guide[start:end]
    for op in ("create", "archive", "restore", "moveToTrash"):
        assert f"notes.repo.ts.{op}" in section, (op, section[:600])


def test_literal_bodies_are_the_write_points_not_a_ui_component(sections_cache):
    """The two literal-body slots go to routed writes, not to a render-only view."""
    state = sections_cache
    state["codigo"].append({
        "path": "src/client/components/TrashView.tsx", "line": 310,
        "body": "function TrashNoteCard() { return null; }",
    })
    state["metodos"].append({
        "name": "TrashNoteCard", "cls": "TrashView.tsx", "params": "", "ret": "",
        "path": "src/client/components/TrashView.tsx",
    })
    table = object()
    res = tr.resolve_symbol(table, ["demo-notes"], TAREA_N4)
    guide = tr.sections(table, res, "demo-notes", ["demo-notes"], TAREA_N4)
    start = guide.find("## 📄 Cuerpos literales")
    assert start >= 0
    end = guide.find("\n## ", start + 10)
    literal = guide[start:] if end < 0 else guide[start:end]
    assert "notes.repo.ts" in literal, literal[:600]
    assert "TrashNoteCard" not in literal, literal[:600]
    assert literal.count("notes.repo.ts:") == 2, literal[:600]


# --- NEGATIVES --------------------------------------------------------------

def test_read_only_task_promotes_nothing():
    state = _notes_state()
    assert tr._op_read_only(TAREA_SOLO_LECTURA)
    assert _structural(state, TAREA_SOLO_LECTURA, "demo-notes") == []


def test_ui_only_explicit_file_promotes_nothing():
    state = _notes_state()
    state["codigo"].append({"path": "src/client/components/TrashView.tsx", "line": 1,
                            "body": "export function TrashNoteCard() { return null; }"})
    state["metodos"].append({"name": "TrashNoteCard", "cls": "TrashView.tsx",
                             "params": "", "ret": "", "path": "src/client/components/TrashView.tsx"})
    assert tr._op_choose_resource(TAREA_UI, state)[0] is None
    assert _structural(state, TAREA_UI, "demo-notes") == []


def test_other_resource_does_not_promote_notes():
    notes = _notes_state()
    templates = _module_state(
        "demo-notes", TEMPLATES_PATH, "templates",
        {"create": ("insert", "INSERT"), "remove": ("delete", "DELETE")},
        handlers=("create", "remove"),
    )
    state = {"project": "demo-notes", "codigo": notes["codigo"] + templates["codigo"],
             "metodos": notes["metodos"] + templates["metodos"],
             "bd": notes["bd"] + templates["bd"],
             "rutas": notes["rutas"] + templates["rutas"],
             "cruces": [], "conv": "", "vacio": False, "tests": {},
             "ctor": {}, "eventos": [], "identidad": []}
    promoted = _structural(state, TAREA_OTRO, "demo-notes")
    assert all("notes.repo.ts" not in e for e in promoted), promoted
    assert tr._op_choose_resource(TAREA_OTRO, state)[0] != "note"


def test_no_db_impact_promotes_nothing():
    state = _module_state(
        "bench-api", BOOT_PATH, "notes",
        {},
        handlers=(),
    )
    state["bd"] = []
    assert _structural(state, TAREA_SIN_DB, "bench-api") == []


def test_explicit_file_anchors_the_module():
    notes = _notes_state()
    templates = _module_state(
        "demo-notes", TEMPLATES_PATH, "templates",
        {"create": ("insert", "INSERT")},
        handlers=("create",),
    )
    state = {"project": "demo-notes", "codigo": notes["codigo"] + templates["codigo"],
             "metodos": notes["metodos"] + templates["metodos"],
             "bd": notes["bd"] + templates["bd"],
             "rutas": notes["rutas"] + templates["rutas"],
             "cruces": [], "conv": "", "vacio": False, "tests": {},
             "ctor": {}, "eventos": [], "identidad": []}
    table, module, mode = tr._op_choose_resource(TAREA_EXPLICITA, state)
    assert (table, module, mode) == ("note", "notes.repo", "explicit")
    promoted = _structural(state, TAREA_EXPLICITA, "demo-notes")
    assert promoted and all("notes.repo.ts" in e for e in promoted), promoted
    assert all("templates.repo.ts" not in e for e in promoted), promoted


@pytest.fixture
def sections_cache(monkeypatch):
    """`sections()` uses `load_state`; keep the synthetic state hermetic."""
    state = _notes_state()
    monkeypatch.setattr(tr, "load_state", lambda table, project: state)
    guard = dict(tr._ALIAS_CACHE)
    tr._ALIAS_CACHE.clear()
    yield state
    tr._ALIAS_CACHE.clear()
    tr._ALIAS_CACHE.update(guard)
