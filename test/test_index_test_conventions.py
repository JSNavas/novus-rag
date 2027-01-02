"""P10-C — recoverable conventions must state Jest and integration.

Specs are excluded from the pack (`should_ignore`), so the catalogue said
"sin tests" even when the project had Jest and e2e. Evidence is taken from the
sibling tests of the indexed files, with a cap and without relying on the model.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))  # repo root: the tests live in test/

import index_project as ip


class _Answer:
    text = ""
    finish_reason = "stop"

    def __init__(self, text):
        self.text = text


def _spec_with_jest(tmp_path, path="src/orders.service.spec.ts"):
    target = tmp_path / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "import { describe, it, expect, jest } from '@jest/globals';\n"
        "describe('OrdersService', () => { it('crea', () => { jest.fn(); }); });\n")
    return target


def test_jest_and_integration_with_evidence(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _spec_with_jest(tmp_path)
    (tmp_path / "test").mkdir()
    (tmp_path / "test/orders.service.e2e-spec.ts").write_text(
        "import * as request from 'supertest';\n"
        "describe('orders e2e', () => { it('POST /orders', () => {}); });\n")

    line, samples = ip._test_conventions(
        [("src/orders.service.ts", "export class OrdersService {}")])

    assert "Jest" in line
    assert "pruebas de integración" in line
    assert "ficheros indexados" in line
    assert "src/orders.service.spec.ts" in line
    assert "test/orders.service.e2e-spec.ts" in line
    assert {p for p, _ in samples} == {
        "src/orders.service.spec.ts", "test/orders.service.e2e-spec.ts"}


def test_evidence_cap_is_respected(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("orders", "items", "users", "coupons"):
        _spec_with_jest(tmp_path, f"src/{name}.service.spec.ts")

    line, samples = ip._test_conventions(
        [(f"src/{n}.service.ts", "class X {}")
         for n in ("orders", "items", "users", "coupons")])

    assert len(samples) == ip._TEST_EVIDENCE_LIMIT
    assert len({p for p, _ in samples}) == ip._TEST_EVIDENCE_LIMIT
    assert line.count(".spec.ts") == ip._TEST_EVIDENCE_LIMIT


def test_other_stacks(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "core").mkdir()
    (tmp_path / "core/audio.py").write_text("def analyze(): pass\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_audio.py").write_text(
        "import pytest\n\ndef test_bpm():\n    assert pytest.approx(1, 1)\n")
    (tmp_path / "app").mkdir()
    (tmp_path / "app/OrderService.php").write_text("<?php class OrderService {}\n")
    (tmp_path / "tests/Feature").mkdir()
    (tmp_path / "tests/Feature/OrderServiceTest.php").write_text(
        "<?php use PHPUnit\\Framework\\TestCase;\n"
        "class OrderServiceTest extends TestCase {}\n")

    py, _ = ip._test_conventions([("core/audio.py", "def analyze(): pass")])
    php, _ = ip._test_conventions([("app/OrderService.php", "class X {}")])

    assert "pytest" in py and "tests/test_audio.py" in py
    assert "PHPUnit" in php and "tests/Feature/OrderServiceTest.php" in php


def test_replaces_the_model_no_tests_line(tmp_path):
    original = ("TESTS: sin tests — no hay ficheros de test en la muestra\n"
                "NAMING_CLASES: OrdersService")
    new = "TESTS: Jest — evidencia: src/orders.service.spec.ts"
    output = ip._set_test_line(original, new)
    assert output.splitlines()[0] == new
    assert output.count("TESTS:") == 1
    assert "NAMING_CLASES: OrdersService" in output


def test_nextjs_app_samples_special_files_and_client_entry(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    files = [(f"src/app/item{i}/page.tsx", "export default function Item() {}") for i in range(12)]
    entries = {
        "src/app/layout.tsx": "export default function Layout() {}",
        "src/app/feed/route.ts": "export function GET() {}",
        "src/app/loading.tsx": "export default function Loading() {}",
        "src/app/error.tsx": "'use client'; export default function Error() {}",
        "src/app/not-found.tsx": "export default function NotFound() {}",
        "components/Button.tsx": '"use client"; export default function Button() {}',
    }
    samples = []

    async def complete(sample_text, **kwargs):
        samples.append(sample_text)
        return _Answer("IDIOMA_VARIABLES: inglés\nIDIOMA_FUNCIONES: inglés\n"
                       "ESTRUCTURA_RUTAS: src/app\nROUTE_HANDLERS: GET en feed/route.ts\n"
                       "BOUNDARY_SERVER: Button.tsx\nMANEJO_ERRORES: error.tsx")

    async def embedding(_text):
        return [0.0] * ip.EMBED_DIM

    monkeypatch.setattr(ip.llm, "complete", complete)
    monkeypatch.setattr(ip, "get_embedding_async", embedding)
    asyncio.run(ip.index_conventions("demo", "main", None, files + list(entries.items()),
                                    stack="nextjs-app", records_sink=[]))
    assert samples and all(path in samples[0] for path in entries)
    assert "page.tsx" in samples[0]
    assert samples[0].count("// ") == 10


def test_final_chunk_carries_the_evidence(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _spec_with_jest(tmp_path)
    (tmp_path / "test").mkdir()
    (tmp_path / "test/orders.service.e2e-spec.ts").write_text(
        "import * as request from 'supertest';\n"
        "describe('orders e2e', () => { it('POST /orders', () => {}); });\n")

    captured = {}

    async def complete(sample_text, **kwargs):
        captured["sample"] = sample_text
        captured["system"] = kwargs.get("system", "")
        return _Answer(
            "IDIOMA_VARIABLES: inglés — `userId`\n"
            "IDIOMA_FUNCIONES: inglés — `getOrders`\n"
            "ESTRUCTURA: src/<feature>.service.ts\n"
            "MANEJO_ERRORES: throw NotFoundException\n"
            "NAMING_CLASES: OrdersService\n"
            "NAMING_ARCHIVOS: kebab-case\n"
            "TESTS: sin tests — no hay ficheros de test en la muestra")
    monkeypatch.setattr(ip.llm, "complete", complete)

    async def embedding(_text):
        return [0.0] * ip.EMBED_DIM
    monkeypatch.setattr(ip, "get_embedding_async", embedding)

    sink = []
    asyncio.run(ip.index_conventions(
        "demo", "main", None,
        [("src/orders.service.ts", "export class OrdersService {}")],
        stack="nestjs", records_sink=sink))

    assert len(sink) == 1
    text = sink[0].text
    assert "Jest" in text
    assert "pruebas de integración" in text
    assert "src/orders.service.spec.ts" in text
    assert "sin tests" not in text
    assert "src/orders.service.spec.ts" in captured["sample"]
    assert len(captured["sample"].split("---")) <= 10


def test_convention_samples_prefer_product_over_benchmarks(monkeypatch):
    monkeypatch.setattr(ip, "should_ignore", lambda _: False)
    candidates = ip.convention_candidates([
        ("bench/measure.py", "def measure(): pass"),
        ("examples/demo.py", "def demo(): pass"),
        ("novus_cli.py", "def main(): pass"),
    ], [".py"])
    assert [path for path, _ in candidates] == ["novus_cli.py"]
    assert ip.convention_candidates([("bench/measure.py", "code")], [".py"]) == [
        ("bench/measure.py", "code")]



def test_product_scripts_are_kept_for_conventions(monkeypatch):
    monkeypatch.setattr(ip, "should_ignore", lambda _: False)
    candidates = ip.convention_candidates([
        ("setup.py", "from setuptools import setup"),
        ("scripts/main.py", "def run(): pass"),
        ("bench/measure.py", "def measure(): pass"),
    ], [".py"])
    assert [path for path, _ in candidates] == ["setup.py", "scripts/main.py"]
