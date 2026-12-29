"""Pasted values in SQL are found, whatever the quotes; a sentence is not SQL."""
import pytest

import qa_review


@pytest.mark.parametrize("line", [
    "cur.execute(f\"SELECT id FROM users WHERE name = '{name}'\")",
    "cur.execute(f\"DELETE FROM users WHERE name = '{name}'\")",
    "cur.execute(f'SELECT * FROM users WHERE id = {uid}')",
    "cur.execute(\"SELECT id FROM users WHERE name = '%s'\" % name)",
    "cur.execute(\"SELECT id FROM users WHERE id = \" + uid)",
])
def test_pasted_values_are_reported(line):
    assert qa_review._SQL_WORD.search(line) and any(rx.search(line) for rx in qa_review._SQL_PASTE)


@pytest.mark.parametrize("line", [
    "const label = `Select an option from the list for ${id}`;",
    "const text = `Delete from your cart: ${name}`;",
    "cur.execute('SELECT id FROM users WHERE id = %s', (uid,))",
    "cur.execute(\"SELECT id FROM users WHERE id = ?\", [uid])",
])
def test_sentences_and_parameters_are_not(line):
    assert not (qa_review._SQL_WORD.search(line) and any(rx.search(line) for rx in qa_review._SQL_PASTE))
