"""A crossed literal pointer must be discarded even when its line has no backticks.

Measured on an indexed app: the answer said `processPendingItems` had no indexed
body and, on the next line inside a fence, pointed at `categories.ts:16`, which
is `createCategory`. The pair existed in the delivered bodies, so the old
validation let it through: the agent would open another symbol's code believing
it is the one it asked for.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import novus_mcp as M

USADOS = {"createCategory": {"path": "frontend/src/services/categories.ts",
                             "line": 16, "text": "const createCategory = async () => {}"}}

TEXTO = ("const processPendingItems = async () => {\n"
         "[CUERPO LITERAL → frontend/src/services/categories.ts:16, "
         "código en 📎 CUERPOS LITERALES]\n")


def test_declaration_without_backticks_invalidates_crossed_pointer():
    salida = M._validate_pointers(TEXTO, USADOS)
    assert "PUNTERO DESCARTADO" in salida
    assert "categories.ts:16" in salida
    assert "processPendingItems" in salida


def test_a_real_owner_pointer_is_kept():
    bueno = ("const createCategory = async () => {\n"
             "[CUERPO LITERAL → frontend/src/services/categories.ts:16, "
             "código en 📎 CUERPOS LITERALES]\n")
    salida = M._validate_pointers(bueno, USADOS)
    assert "DESCARTADO" not in salida
    assert "categories.ts:16" in salida
