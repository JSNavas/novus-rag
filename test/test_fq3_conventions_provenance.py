"""FQ.3 — conventions and test claims must state their provenance.

Q1-2 and Q1-4 (bench/reproductions/q1-2026-12-07) showed two failures:
NestJS/Swagger rules asserted for a Python project because the tokens appeared
in prompts/comments, and a categorical "no tests indexed" while the same guide
listed indexed pytest files. These tests are written before the product change.
"""
import implementation_plan as ip
import task_resolver as tr


def _d(codigo):
    return {"codigo": codigo, "metodos": [], "rutas": [], "conv": []}


_PY_TOKENS = [
    {"path": "novus_mcp.py",
     "body": "prompt = 'usa @ApiProperty y @nestjs/swagger para documentar endpoints'"},
    {"path": "extractors/nestjs.py",
     "body": "CONVENTIONS_PROMPT = '@ApiOperation, @IsString, throw new Exception'"},
    {"path": "index_project.py",
     "body": "# Normalize params Swagger-style. console.log and any are used in examples."},
]


def test_python_project_gets_no_nestjs_swagger_rules_from_prose():
    out = "\n".join(tr.conventions_por_mayoria(_d(_PY_TOKENS)))
    assert "**Swagger" not in out
    assert "@ApiProperty" not in out
    assert "@nestjs/swagger" not in out
    assert "**DTOs" not in out
    assert "**Errores" not in out
    assert "**Tipado" not in out
    assert "**Capas" not in out
    assert "**Controllers" not in out
    assert "**Logging" not in out


def test_swagger_mention_in_a_ts_comment_is_not_declaration_evidence():
    d = _d([{"path": "src/a.dto.ts",
             "body": "// documenta con @ApiProperty y @nestjs/swagger\nexport class ADto { name: string; }"}])
    out = "\n".join(tr.conventions_por_mayoria(d))
    assert "**Swagger:** sí" not in out


def test_real_ts_decorator_still_reports_swagger_with_the_ts_path():
    d = _d([
        {"path": "novus_mcp.py", "body": "prompt = '@ApiProperty y @nestjs/swagger'"},
        {"path": "src/a.dto.ts", "body": "export class ADto {\n  @ApiProperty() name: string;\n}"},
    ])
    out = "\n".join(tr.conventions_por_mayoria(d))
    assert "**Swagger:** sí" in out
    assert "src/a.dto.ts" in out
    assert "novus_mcp.py" not in out


_CTX_WITH_TESTS = ("## 📏 Reglas del proyecto\n"
                   "- **TESTS:** pytest — evidencia en ficheros indexados: "
                   "test/test_a.py, test/test_b.py\n")


def test_no_localized_tests_do_not_claim_tests_are_absent_from_the_index():
    out = ip.plantilla("t", "p", _CTX_WITH_TESTS, "", [], "", "", "")
    assert "no hay tests indexados" not in out
    assert "no se localizaron tests para este símbolo" in out
    assert "test/test_a.py" in out


def test_without_any_test_evidence_the_claim_is_no_evidence_not_no_tests():
    out = ip.plantilla("t", "p", "## 📏 Reglas\n- **Tipado:** sin evidencia\n", "", [], "", "", "")
    assert "no hay tests indexados" not in out
    assert "no se localizó evidencia de tests" in out


def test_status_suffix_keeps_the_same_provenance_distinction():
    assert "no se localizaron tests para este símbolo" in ip.tests_status_suffix(_CTX_WITH_TESTS, None)
    assert "no se localizó evidencia de tests" in ip.tests_status_suffix("", None)
    assert ip.tests_status_suffix("", None).startswith("no se localizó")


# --- real guide path: the literal sections carry the TESTS evidence ----------

_LITERAL_FEATURE = ("## 🧭 Dónde vive cada concepto de la tarea (literal del índice)\n"
                    "- `src/a.py:10`\n")
_INDEXED_SECTIONS = ("## 📏 Reglas del proyecto\n"
                     "- **TESTS:** pytest — evidencia en ficheros indexados: test/test_a.py\n")


def test_real_guide_path_does_not_lose_indexed_tests_evidence():
    """analyze_feature's prose is filtered, but `_secciones` still has TESTS."""
    out = ip.plantilla("t", "p", _LITERAL_FEATURE, "", [], "", "", "",
                       test_evidence_context=_INDEXED_SECTIONS)
    assert "no se localizaron tests para este símbolo" in out
    assert "pytest" in out
    assert "test/test_a.py" in out
    assert "no se localizó evidencia de tests" not in out
    assert "no se localizaron tests para este símbolo" in ip.tests_status_suffix(
        _LITERAL_FEATURE, None, _INDEXED_SECTIONS)


def test_bold_tests_label_keeps_the_framework():
    section = "- **TESTS:** pytest — ficheros: test/test_a.py\n"
    out = ip.tests_provenance_note([], "", None, section)
    assert "framework `pytest`" in out


def test_test_title_or_path_is_not_a_framework():
    out = ip.tests_provenance_note([], "", None,
                                   "TESTS: should create a user | test/test_a.py\n")
    assert "framework `should`" not in out
    out2 = ip.tests_provenance_note([], "", None,
                                    "TESTS: app/test_core_selector.py cubierto por test_a.py\n")
    assert "framework" not in out2


def test_swagger_declaration_inside_block_comment_or_template_is_not_evidence():
    for body in ("/*\n@ApiProperty() name: string;\n*/",
                 "const s = `\n@ApiProperty() name: string;\n`;"):
        d = _d([{"path": "src/a.dto.ts", "body": body}])
        out = "\n".join(tr.conventions_por_mayoria(d))
        assert "**Swagger:** sí" not in out, body
