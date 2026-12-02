"""Documentation is not evidence of code.

Regression: a code feature query cited docs/RAG-INCIDENTE-2026-12-02.md as the
proof that a symbol existed, produced "DESMENTIDO POR EL ÍNDICE" against a code
section, while the real code bodies never entered the context.
"""

import asyncio

import novus_mcp as M

DOC_ROW = {
    "type": "documentation",
    "path": "docs/RAG-INCIDENTE-2026-12-02.md",
    "text": "propagarNuevasEnCuenta and elegirListasParaPista are mentioned here",
}
CODE_ROW = {
    "type": "code",
    "path": "src/playlists/propagate.service.ts",
    "text": (
        "FILE: src/playlists/propagate.service.ts (Line 10)\n"
        "export function propagarNuevasEnCuenta() {}"
    ),
}
NEGATED_LINE = (
    "GAPS: `propagarNuevasEnCuenta` no está en el índice."
)


class _FakeQuery:
    def __init__(self, rows):
        self.rows = rows
        self.last_where = ""

    def where(self, clause):
        self.last_where = clause
        return self

    def select(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def to_arrow(self):
        return self

    def to_pylist(self):
        return list(self.rows)


class _FakeTable:
    def __init__(self, rows):
        self.query = _FakeQuery(rows)

    def search(self):
        return self.query


def _proofs_for(rows, **kwargs):
    """Run _probar_en_indice against synthetic rows instead of LanceDB."""
    original = M._get_table
    fake = _FakeTable(rows)
    M._get_table = lambda: fake
    try:
        proofs = asyncio.run(
            M._probar_en_indice("demo", "main", ["propagarNuevasEnCuenta"],
                                **kwargs)
        )
    finally:
        M._get_table = original
    return proofs, fake.query.last_where


def test_docs_only_do_not_prove_code():
    """A docs/*.md mention is not proof that the code exists."""
    proofs, where = _proofs_for([DOC_ROW])
    assert proofs == {}
    assert "type != 'documentation'" in where


def test_code_chunk_still_proves_the_symbol():
    proofs, _where = _proofs_for([CODE_ROW])
    assert "src/playlists/propagate.service.ts" in proofs["propagarNuevasEnCuenta"]


def test_no_contradiction_of_a_code_section_from_docs():
    """The docs-only proof must not mark a code negation as refuted."""
    proofs, _where = _proofs_for([DOC_ROW])
    rendered = M._desmentir_ausencias(NEGATED_LINE, proofs)
    assert "DESMENTIDO POR EL ÍNDICE" not in rendered
    # The guard itself works when the proof comes from code.
    code_proofs, _where = _proofs_for([CODE_ROW])
    rendered_code = M._desmentir_ausencias(NEGATED_LINE, code_proofs)
    assert "DESMENTIDO POR EL ÍNDICE" in rendered_code


def test_code_query_drops_docs_from_evidence():
    code_query = M.is_code_query("snippets", "auto", "code")
    assert code_query is True
    kept = M.filter_code_evidence([DOC_ROW, CODE_ROW], code_query)
    assert [row["path"] for row in kept] == [CODE_ROW["path"]]


def test_explicit_documentation_query_keeps_docs():
    for intent, type_filter, resolved in (
        ("documentation", "documentation", "documentation"),
        ("documentation", "auto", None),
        ("business", "auto", "business_rule"),
    ):
        code_query = M.is_code_query(intent, type_filter, resolved)
        assert code_query is False
        kept = M.filter_code_evidence([DOC_ROW, CODE_ROW], code_query)
        assert DOC_ROW in kept


def test_documentation_detection_by_path_and_type():
    assert M.is_documentation_path("docs/ARCHITECTURE.md") is True
    assert M.is_documentation_path("./docs-es/GUIA.md") is True
    assert M.is_documentation_path("README.md") is True
    assert M.is_documentation_path("src/server/notes.repo.ts") is False
    assert M.is_documentation_chunk({"type": "documentation", "path": ""}) is True
    assert M.is_documentation_chunk(CODE_ROW) is False
