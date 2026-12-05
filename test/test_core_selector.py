"""Deterministic core selector: seeds and dependency degree."""
import pytest

pytest.importorskip("bench.core_selector")
from bench.core_selector import select_core


def test_selects_controller_and_its_dependency():
    rows = [
        {"path": "app/Http/Controllers/AController.php", "type": "code", "text": ""},
        {"path": "app/Services/BService.php", "type": "code", "text": ""},
        {"path": "app/Models/C.php", "type": "code", "text": ""},
        {"path": "app/Http/Controllers/AController.php", "type": "dependencies",
         "text": "DEPS: A depends on [BService]"},
    ]
    selected = select_core(rows, 2)
    assert selected[0] == "app/Http/Controllers/AController.php"
    assert "app/Services/BService.php" in selected
