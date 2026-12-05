"""Swagger is detected on every indexed file, not assumed from a DTO sample (P9-B)."""
import task_resolver as tr


def _d(codigo):
    return {"codigo": codigo, "metodos": [], "rutas": [], "conv": []}


def test_swagger_reports_yes_and_files():
    d = _d([
        {"path": "src/a.controller.ts",
         "body": "import { ApiOperation } from '@nestjs/swagger';\n@ApiOperation({ summary: 'x' })"},
        {"path": "src/a.dto.ts",
         "body": "export class ADto { @ApiProperty() name: string; @IsString() name: string; }"},
    ])
    out = "\n".join(tr.conventions_por_mayoria(d))
    assert "**Swagger:** sí" in out and "src/a.controller.ts" in out
    assert "**DTOs:**" in out
    assert "documenta con `@ApiProperty`." not in out


def test_swagger_absent_is_reported():
    d = _d([{"path": "src/a.dto.ts",
             "body": "export class ADto { @IsString() name: string; }"}])
    out = "\n".join(tr.conventions_por_mayoria(d))
    assert "**Swagger:** no se detectó" in out
