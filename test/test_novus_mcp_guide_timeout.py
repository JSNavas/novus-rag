"""Verifica que un timeout en _GUIA_EN_CURSO se registre via _mcp_log."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import implementation_plan as _ip
import novus_mcp as M
import task_resolver as _tr


def test_guide_timeout_logs(monkeypatch):
    logs: list[str] = []
    monkeypatch.setattr(M, "_mcp_log", logs.append)

    # Evita dependencias de índice / disco / LLM.
    monkeypatch.setattr(M, "_index_stamp", lambda projects: "")
    monkeypatch.setattr(M, "_read_guide_cache", lambda key: None)
    monkeypatch.setattr(M, "_save_guide_cache", lambda key, value: None)

    async def empty_coro(*args, **kwargs):
        return ""

    monkeypatch.setattr(M, "_memoria_de_tarea", empty_coro)
    monkeypatch.setattr(M, "analyze_feature", empty_coro)
    monkeypatch.setattr(M, "_implementation_cross_project_context", empty_coro)

    monkeypatch.setattr(M, "_implementation_test_plan", lambda ctx: "")
    monkeypatch.setattr(M, "_implementation_reuse_notes", lambda ctx: "")
    monkeypatch.setattr(M, "_implementation_project_role", lambda project, impact: "")
    monkeypatch.setattr(M, "_definiciones_literales", lambda project, task: [])

    def fake_resolver(table, projects, task):
        primary = projects[0] if projects else "NOVUS-STACK"
        return {"orden": [], "por_proyecto": {primary: {"evidencia": 0, "cands": []}}}

    monkeypatch.setattr(_tr, "resolver", fake_resolver)
    monkeypatch.setattr(_tr, "secciones", lambda table, res, primary, projects, task: "")
    monkeypatch.setattr(_tr, "cargar", lambda table, project: {})
    monkeypatch.setattr(_tr, "ficheros_de_configuracion", lambda table, projects, task: [])
    monkeypatch.setattr(_tr, "convenciones_por_mayoria", lambda d: [])

    monkeypatch.setattr(_ip, "candidatos_edicion", lambda feature_context, task: [])
    monkeypatch.setattr(_ip, "plantilla", lambda *args, **kwargs: "")

    real_wait_for = asyncio.wait_for

    async def fake_wait_for(fut, timeout):
        # El único wait_for de 180 s es el que espera _GUIA_EN_CURSO.
        if timeout == 180:
            raise asyncio.TimeoutError
        return await real_wait_for(fut, timeout)

    monkeypatch.setattr(asyncio, "wait_for", fake_wait_for)

    async def _run():
        clave = M._guide_cache_key("test timeout", ["NOVUS-STACK"])
        future = asyncio.get_running_loop().create_future()
        M._GUIA_EN_CURSO[clave] = future
        try:
            await M.analyze_implementation_task("test timeout", projects=["NOVUS-STACK"])
        finally:
            M._GUIA_EN_CURSO.pop(clave, None)
            if not future.done():
                future.cancel()

    asyncio.run(_run())

    assert any(
        "guide build in progress did not finish in time" in msg for msg in logs
    ), f"no se registró el timeout; logs={logs}"
