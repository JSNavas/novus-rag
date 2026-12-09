"""Dynamic jargon aliases must work on accented UI text.

The task says "transacción" and the code writes "transacción". `terminos()`
strips accents, so the index-side alias learner must do the same: otherwise
the fallback is a hand-written glossary that never scales to a new project.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import task_resolver as tr

DATA = {
    "project": "app",
    "codigo": [
        {"path": "frontend/src/components/Transactions.tsx",
         "body": "  // Sincronizando 1 transacción pendiente\n"},
        {"path": "backend/src/transactions/transactions.service.ts",
         "body": "  // La transacción se guarda offline\n"},
    ],
}


def test_index_alias_finds_accented_term():
    alias = tr._index_alias(DATA, "transaccion")
    assert "transaction" in alias


def test_ui_string_in_one_file_becomes_an_alias():
    one = {"project": "app", "codigo": [
        {"path": "frontend/src/components/Layout/StatusBanners.tsx",
         "body": "  <span>Sincronizando {pendingCount} transacción...</span>\n"},
    ]}
    alias = tr._index_alias(one, "sincronizando")
    assert any(a.startswith(("statu", "banner")) for a in alias)


def test_unaccented_term_still_works():
    plain = {"project": "app", "codigo": [
        {"path": "frontend/src/items/use-item.ts", "body": "Power Ups"},
        {"path": "frontend/src/items/items.page.ts", "body": "more Power Ups"},
    ]}
    assert any(a.startswith("item") for a in tr._index_alias(plain, "powerups"))
