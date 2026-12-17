"""A UI literal must not teach a tier folder as a domain alias.

`_index_alias()` learns a project's name for a business concept from the path of
the files whose bodies contain the literal. Its `genericas` filter already
excludes `src`, `api`, `components`, `utils`... but not `client`/`server`: a UI
label under `src/client/` therefore gave `notas`, `media` and `valida` the SAME
alias `client` and multiplied their coverage with foreign client code.

Hermetic and self-contained: only tiny index-like bodies live here, no `bench/`
fixture, no DB/index/Engram query, no provider/MCP/model. The strict Appendix A
guard is pre-imported by the runner; provider entry points are stubbed closed.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import task_resolver as tr

# Same concept, one UI literal per file, under the two application tiers.
# `importnotes`/`sortnotes`/`sortselector` are the distinctive file identifiers.
NOTAS_EN_AMBAS_CAPAS = [
    ("src/client/utils/importNotes.ts", "// Notas importadas\nexport function importNotes() {}\n"),
    ("src/client/utils/sortNotes.ts", "// Notas ordenadas\nexport function sortNotes() {}\n"),
    ("src/client/components/SortSelector.tsx", "// Notas del selector\nexport function SortSelector() {}\n"),
    ("src/client/api/notes.ts", "// Notas de la API\nexport function fetchNotes() {}\n"),
    ("src/client/components/NoteCard.tsx", "// Notas de la tarjeta\nexport function NoteCard() {}\n"),
    ("src/server/notes.repo.ts", "// Notas persistidas\nexport function create() {}\n"),
    ("src/server/routes/notes.routes.ts", "// Notas de la ruta\nexport function listNotes() {}\n"),
]

TIER = {"client", "server", "frontend", "backend"}


def _state(pares, project):
    return {"project": project,
            "codigo": [{"path": p, "body": b, "line": 1} for p, b in pares]}


@pytest.fixture(autouse=True)
def _alias_cache_aislado():
    guardado = dict(tr._ALIAS_CACHE)
    tr._ALIAS_CACHE.clear()
    yield
    tr._ALIAS_CACHE.clear()
    tr._ALIAS_CACHE.update(guardado)


def _alias(pares, base, project):
    tr._ALIAS_CACHE.clear()
    return tr._index_alias(_state(pares, project), base)


# --- FASE 1: el FAIL semántico demostrado -----------------------------------

def test_ui_literal_no_aprende_la_carpeta_de_capa():
    alias = _alias(NOTAS_EN_AMBAS_CAPAS, "notas", "capas-compartidas")
    assert alias, "el literal de UI debe seguir aprendiendo ALGÚn alias de dominio"
    assert not (set(alias) & TIER), (
        f"la carpeta de capa es arquitectura común, no el nombre de 'notas': {alias}")


def test_ui_literal_no_corre_a_la_carpeta_de_capa_en_el_top():
    alias = _alias(NOTAS_EN_AMBAS_CAPAS, "notas", "capas-top")
    assert alias[0] not in TIER, (
        f"el alias principal no puede ser una carpeta de capa: {alias}")


# --- La corrección NO borra alias distintivos ni el dominio Client/Customer ---

def test_alias_distintivo_por_nombre_de_fichero_importnotes():
    alias = _alias([("src/client/utils/importNotes.ts",
                     "// Notas importadas\nexport function importNotes() {}\n")],
                   "notas", "importnotes")
    assert "importnotes" in alias, alias


def test_alias_distintivo_por_nombre_de_fichero_sortselector():
    alias = _alias([("src/client/components/SortSelector.tsx",
                     "// Ordenar notas por fecha\nexport function SortSelector() {}\n")],
                   "ordenar", "sortselector")
    assert "sortselector" in alias, alias


def test_carpeta_de_dominio_anidada_conserva_client():
    # `src/domain/client/` no es la capa de la aplicación: es un nombre de
    # dominio. La regla sólo toca la carpeta de capa bajo src/app.
    alias = _alias([("src/domain/client/notes.ts",
                     "// Notas del cliente\nexport function create() {}\n")],
                   "notas", "dominio-cliente")
    assert "client" in alias, alias


def test_identificador_client_en_nombre_de_fichero_se_conserva():
    alias = _alias([("src/client/client.repo.ts",
                     "// Notas del cliente\nexport function create() {}\n")],
                   "notas", "client-repo")
    assert "client" in alias, alias


def test_client_customer_sigue_siendo_dominio_sin_stop_global():
    assert "client" not in tr._STOP
    terminos = tr.terminos("clientes")
    assert {"client", "customer"} <= set(terminos["cliente"]), terminos
