import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo raiz: los tests viven en test/
"""Un LLM caido no puede sustituir un indice bueno por uno sin resumenes (V11.9.117).

Medido en monorepo-app: proxy devolviendo 401 y el sync siguiendo,
7.471 intents omitidos de 7.467 ficheros en una hora de corrida. De haber
terminado, el indice se habria quedado sin un solo `summary`.
"""
import asyncio

import novus_mcp  # noqa: F401  (carga las claves del .zshrc antes que el indexador)
import index_project as ip
import llm
import pytest


def test_el_cortacircuitos_salta_cuando_casi_todo_falla(monkeypatch):
    async def _caido(*a, **k):
        raise llm.LLMUnavailableError("LLM endpoint no responde: HTTP 401")

    async def _vector(_t):
        return [0.0] * 1536

    monkeypatch.setattr(ip.llm, "complete", _caido)
    monkeypatch.setattr(ip, "get_embedding_async", _vector)
    monkeypatch.setattr(ip, "_INTENTS_PEDIDOS", 0)
    monkeypatch.setattr(ip, "_INTENTS_SIN_LLM", 0)

    async def _correr():
        sink, hechos = [], 0
        for i in range(40):
            await ip.process_file(f"src/f{i}.ts", f"export function f{i}(a: number) {{ return a }}\n",
                                  "proyecto-prueba", "main", None, {}, "generic",
                                  file_hash=f"h{i}", records_sink=sink, symbols_sink={})
            hechos += 1
        return hechos

    with pytest.raises(ip.LLMCaidoError):
        asyncio.run(_correr())
    # Se para pronto: no quema la corrida entera contra un proveedor caido.
    assert ip._INTENTS_PEDIDOS <= ip._CORTE_TEMPRANO_MIN + 1


def test_un_fallo_suelto_no_para_nada():
    """Unos pocos fallos son ruido de red: el cortacircuitos no salta."""
    ip._INTENTS_PEDIDOS, ip._INTENTS_SIN_LLM = 100, 3
    try:
        assert not ip._llm_caido_ahora()
    finally:
        ip._INTENTS_PEDIDOS, ip._INTENTS_SIN_LLM = 0, 0


def test_intent_colgado_agota_plazo_y_no_guarda_hash(monkeypatch):
    async def _colgado(*args, **kwargs):
        await asyncio.sleep(10)

    async def _vector(_text):
        return [0.0] * ip.EMBED_DIM

    monkeypatch.setattr(ip.llm, "complete", _colgado)
    monkeypatch.setattr(ip, "get_embedding_async", _vector)
    monkeypatch.setattr(ip, "API_TIMEOUT", 0.01)
    monkeypatch.setattr(ip, "_INTENTS_PEDIDOS", 0)
    monkeypatch.setattr(ip, "_INTENTS_SIN_LLM", 0)
    hashes, records = {}, []
    asyncio.run(ip.process_file("ejemplo.py", "def ejemplo():\n    pass\n",
                                "prueba", "main", None, hashes,
                                file_hash="hash", records_sink=records))
    assert records
    assert hashes["ejemplo.py"] == ""
    assert ip._INTENTS_SIN_LLM == 1
