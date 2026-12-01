"""P10-C — las convenciones recuperables deben decir Jest e integración.

Los specs se excluyen del pack (`should_ignore`), así que el catálogo decía
"sin tests" aunque el proyecto tuviera Jest y e2e. La evidencia se toma de los
tests hermanos de los ficheros indexados, con tope y sin depender del modelo.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))  # repo raiz: los tests viven en test/

import index_project as ip


class _Respuesta:
    text = ""
    finish_reason = "stop"

    def __init__(self, texto):
        self.text = texto


def _spec_con_jest(tmp_path, ruta="src/orders.service.spec.ts"):
    destino = tmp_path / ruta
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(
        "import { describe, it, expect, jest } from '@jest/globals';\n"
        "describe('OrdersService', () => { it('crea', () => { jest.fn(); }); });\n")
    return destino


def test_jest_e_integracion_con_evidencia(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _spec_con_jest(tmp_path)
    (tmp_path / "test").mkdir()
    (tmp_path / "test/orders.service.e2e-spec.ts").write_text(
        "import * as request from 'supertest';\n"
        "describe('orders e2e', () => { it('POST /orders', () => {}); });\n")

    linea, muestras = ip._convenciones_de_tests(
        [("src/orders.service.ts", "export class OrdersService {}")])

    assert "Jest" in linea
    assert "pruebas de integración" in linea
    assert "ficheros indexados" in linea
    assert "src/orders.service.spec.ts" in linea
    assert "test/orders.service.e2e-spec.ts" in linea
    assert {p for p, _ in muestras} == {
        "src/orders.service.spec.ts", "test/orders.service.e2e-spec.ts"}


def test_evidencia_tope_respetado(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for nombre in ("orders", "items", "users", "coupons"):
        _spec_con_jest(tmp_path, f"src/{nombre}.service.spec.ts")

    linea, muestras = ip._convenciones_de_tests(
        [(f"src/{n}.service.ts", "class X {}")
         for n in ("orders", "items", "users", "coupons")])

    assert len(muestras) == ip._TEST_EVIDENCE_LIMIT
    assert len({p for p, _ in muestras}) == ip._TEST_EVIDENCE_LIMIT
    assert linea.count(".spec.ts") == ip._TEST_EVIDENCE_LIMIT


def test_otros_stacks(tmp_path, monkeypatch):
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

    py, _ = ip._convenciones_de_tests([("core/audio.py", "def analyze(): pass")])
    php, _ = ip._convenciones_de_tests([("app/OrderService.php", "class X {}")])

    assert "pytest" in py and "tests/test_audio.py" in py
    assert "PHPUnit" in php and "tests/Feature/OrderServiceTest.php" in php


def test_reemplaza_el_sin_tests_del_modelo(tmp_path):
    original = ("TESTS: sin tests — no hay ficheros de test en la muestra\n"
                "NAMING_CLASES: OrdersService")
    nueva = "TESTS: Jest — evidencia: src/orders.service.spec.ts"
    salida = ip._poner_linea_tests(original, nueva)
    assert salida.splitlines()[0] == nueva
    assert salida.count("TESTS:") == 1
    assert "NAMING_CLASES: OrdersService" in salida


def test_chunk_final_lleva_la_evidencia(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _spec_con_jest(tmp_path)
    (tmp_path / "test").mkdir()
    (tmp_path / "test/orders.service.e2e-spec.ts").write_text(
        "import * as request from 'supertest';\n"
        "describe('orders e2e', () => { it('POST /orders', () => {}); });\n")

    capturado = {}

    async def complete(sample_text, **kwargs):
        capturado["muestra"] = sample_text
        capturado["system"] = kwargs.get("system", "")
        return _Respuesta(
            "IDIOMA_VARIABLES: inglés — `userId`\n"
            "IDIOMA_FUNCIONES: inglés — `getOrders`\n"
            "ESTRUCTURA: src/<feature>.service.ts\n"
            "MANEJO_ERRORES: throw NotFoundException\n"
            "NAMING_CLASES: OrdersService\n"
            "NAMING_ARCHIVOS: kebab-case\n"
            "TESTS: sin tests — no hay ficheros de test en la muestra")
    monkeypatch.setattr(ip.llm, "complete", complete)

    async def embedding(_texto):
        return [0.0] * ip.EMBED_DIM
    monkeypatch.setattr(ip, "get_embedding_async", embedding)

    sink = []
    asyncio.run(ip.index_conventions(
        "demo", "main", None,
        [("src/orders.service.ts", "export class OrdersService {}")],
        stack="nestjs", records_sink=sink))

    assert len(sink) == 1
    texto = sink[0].text
    assert "Jest" in texto
    assert "pruebas de integración" in texto
    assert "src/orders.service.spec.ts" in texto
    assert "sin tests" not in texto
    assert "src/orders.service.spec.ts" in capturado["muestra"]
    assert len(capturado["muestra"].split("---")) <= 10
