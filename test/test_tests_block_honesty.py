"""A project with a suite is not a symbol without tests (P9-A)."""
import novus_mcp as M

PATH = "src/modules/withdrawals/withdrawals.controller.ts"


def test_module_test_not_reported_as_absent():
    rows = [{"path": "test/withdrawals.e2e-spec.ts", "text": ""}]
    out = M._tests_block_from_rows([PATH], rows)
    assert "tests del módulo por nombre" in out
    assert "withdrawals.e2e-spec.ts" in out
    assert "sin tests indexados" not in out


def test_empty_suite_still_says_no_tests():
    out = M._tests_block_from_rows([PATH], [])
    assert "sin tests indexados" in out


def test_existing_suite_without_a_match_is_not_a_denial():
    rows = [{"path": "test/customer.e2e-spec.ts", "text": ""}]
    out = M._tests_block_from_rows([PATH], rows)
    assert "el proyecto sí tiene" in out
    assert "sin tests indexados" not in out
