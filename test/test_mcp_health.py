import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo raiz: los tests viven en test/
"""
Test de salud del MCP novus-rag.

Cubre las regresiones que ya rompieron el MCP en el pasado:
  1. HANDSHAKE: el server responde `initialize` con JSON-RPC válido.
  2. STDOUT LIMPIO: ninguna línea no-JSON sale por stdout (el canal
     stdio del MCP está reservado para JSON-RPC; un print suelto lo
     corrompe y el cliente se cuelga silenciosamente). Esto rompió el
     MCP cuando se hizo `sys.stdout = sys.stderr`.
  3. QUERY REAL: una búsqueda end-to-end devuelve header correcto y
     contenido coherente (no error crítico, no timeout).
  4. LOGGER: cada query escribe RECV y DONE en ~/.novus_mcp.log.
  5. NO BLOQUEO: 2 queries concurrentes NO se serializan — valida
     que las llamadas síncronas pesadas (count_rows, git, .to_list())
     corren en run_in_executor y no congelan el event loop.

Uso:
  python test/test_mcp_health.py
  python test/test_mcp_health.py /ruta/al/proyecto
"""
import asyncio
import json
import os
import subprocess
import sys
import time

_MCP_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "novus_mcp.py")
_PY = sys.executable
_LOG_PATH = os.path.expanduser("~/.novus_mcp.log")
_DEFAULT_PROJECT = os.environ.get("NOVUS_TEST_PROJECT", "")


def test_handshake_and_stdout(project_root: str) -> list[str]:
    """Arranca el MCP como subproceso, manda initialize, verifica:
    - primera línea de stdout es JSON-RPC válido con serverInfo
    - NINGUNA línea de stdout es no-JSON (canal limpio)"""
    errors: list[str] = []
    init_msg = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "healthtest", "version": "1"},
        },
    }) + "\n"

    proc = subprocess.run(
        [_PY, _MCP_PATH],
        input=init_msg,
        capture_output=True,
        text=True,
        cwd=project_root,
        timeout=30,
    )
    stdout = proc.stdout.strip()
    if not stdout:
        errors.append("handshake: stdout vacío (server no respondió)")
        return errors

    lines = [ln for ln in stdout.split("\n") if ln.strip()]
    # Cada línea de stdout DEBE ser JSON parseable (canal JSON-RPC puro)
    parsed_init = None
    for i, ln in enumerate(lines):
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError:
            errors.append(
                f"stdout línea {i} NO es JSON (contamina el canal MCP): "
                f"{ln[:80]!r}"
            )
            continue
        if obj.get("id") == 1 and "result" in obj:
            parsed_init = obj

    if parsed_init is None:
        errors.append("handshake: no se recibió respuesta válida a initialize")
    else:
        srv = parsed_init.get("result", {}).get("serverInfo", {})
        if srv.get("name") != "Novus-RAG-Engine":
            errors.append(
                f"handshake: serverInfo.name inesperado: {srv.get('name')!r}"
            )
    return errors


async def test_query_logger_and_concurrency(project_root: str) -> list[str]:
    """Importa el módulo y prueba query real + logger + concurrencia.
    Se ejecuta dentro del proyecto (cwd) para que detecte branch/proyecto."""
    errors: list[str] = []
    os.chdir(project_root)
    _sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo raiz

    # Reimportar limpio
    for m in list(sys.modules):
        if m == "novus_mcp":
            del sys.modules[m]
    import novus_mcp  # noqa: E402

    # --- marca de inicio en el log para acotar lo que verificamos ---
    log_size_before = (
        os.path.getsize(_LOG_PATH) if os.path.exists(_LOG_PATH) else 0
    )

    # --- QUERY REAL ---
    q = "FantasyTeamService createTeam implementation"
    t0 = time.perf_counter()
    try:
        r = await asyncio.wait_for(
            novus_mcp._search_novus_knowledge_inner(q, "code"),
            timeout=90,
        )
    except asyncio.TimeoutError:
        errors.append("query real: TIMEOUT 90s")
        return errors
    dt_single = time.perf_counter() - t0

    if not r or len(r) < 100:
        errors.append(f"query real: respuesta sospechosamente corta ({len(r)})")
    if r.startswith("⚠️ Error Crítico") or "Error Crítico en modo Turbo" in r[:200]:
        errors.append(f"query real: error crítico → {r[:120]}")
    if "RAG TIMEOUT" in r[:120]:
        errors.append("query real: devolvió RAG TIMEOUT")
    # El header "NOVUS RAG" puede ir en la línea 1 o 2 (el badge de
    # cache hit "⚡ [Embed Cache HIT...]" se antepone cuando aplica).
    head = "\n".join(r.split("\n")[:3])
    if "NOVUS RAG" not in head:
        errors.append(f"query real: sin header NOVUS RAG en primeras 3 líneas → {head[:90]!r}")

    # --- LOGGER: la herramienta pública escribe RECV/DONE ---
    # _search_novus_knowledge_inner no loguea (lo hace el wrapper @mcp.tool).
    # Llamamos al wrapper para verificar el logging.
    #
    # V11.9.62 — la query era "AppModule bootstrap config", SIN keyword de
    # intent, asi que el propio contrato la rechazaba (REJECT reason=no-intent)
    # y el test culpaba al logger de un silencio que causaba el test. Ahora
    # lleva "architecture of", que es una intencion valida del catalogo, y
    # ejercita el camino real RECV -> DONE.
    await novus_mcp.search_novus_knowledge(
        "architecture of AppModule bootstrap config", "auto")
    if os.path.exists(_LOG_PATH):
        with open(_LOG_PATH) as f:
            f.seek(log_size_before)
            new_log = f.read()
        if "RECV " not in new_log:
            errors.append("logger: no se escribió línea RECV")
        if "DONE " not in new_log and "TIMEOUT" not in new_log \
           and "ERROR " not in new_log:
            errors.append("logger: no se escribió RECV→DONE/TIMEOUT/ERROR")
    else:
        errors.append(f"logger: {_LOG_PATH} no existe")

    # --- NO BLOQUEO: 2 queries concurrentes deben SOLAPARSE ---
    # No comparamos tiempos absolutos (el cache del summarizer los hace
    # poco fiables). Medimos si las ejecuciones se SOLAPAN: envolvemos
    # cada query registrando su [inicio, fin]. Si el event loop NO se
    # bloquea, la 2ª empieza ANTES de que la 1ª termine (intervalos se
    # cruzan). Si se serializan (loop bloqueado), no hay solapamiento.
    spans: list[tuple[float, float]] = []

    async def _tracked(qq: str):
        s = time.perf_counter()
        try:
            out = await novus_mcp._search_novus_knowledge_inner(qq, "code")
            return out
        finally:
            spans.append((s, time.perf_counter()))

    q1 = "OracleTicketsService getTickets implementation"
    q2 = "MarketService buyPlayer implementation"
    res = await asyncio.gather(
        _tracked(q1), _tracked(q2), return_exceptions=True,
    )

    for i, x in enumerate(res):
        if isinstance(x, Exception):
            errors.append(f"concurrencia: query {i} lanzó {type(x).__name__}: {x}")

    if len(spans) == 2:
        (s1, e1), (s2, e2) = sorted(spans)
        # Solapan si la 2ª empezó antes de que la 1ª terminara.
        overlap = e1 - s2 if s2 < e1 else 0.0
        total = max(e1, e2) - min(s1, s2)
        if overlap <= 0:
            errors.append(
                "concurrencia: las 2 queries NO se solaparon (event loop "
                f"serializado) — spans={[(round(a,1),round(b,1)) for a,b in spans]}"
            )
        print(f"  · solapamiento concurrente: {overlap:.1f}s de {total:.1f}s total")
    else:
        errors.append(f"concurrencia: se esperaban 2 spans, hubo {len(spans)}")

    print(f"  · query sola (pudo ser cacheada): {dt_single:.1f}s")
    return errors


def test_no_duplicate_top_level_defs() -> list[str]:
    """Ningun nombre de funcion top-level puede definirse dos veces.

    V11.9.62 — `_index_stamp` se definio dos veces en novus_mcp.py: una
    sincrona (sello de indice para invalidar el cache de engram) y, desde
    V11.9.59, una `async` para la cabecera de analyze_feature. Python no
    avisa: gana la ultima. `search_novus_knowledge` con proyecto explicito
    quedo reventando en produccion con "can only concatenate str (not
    coroutine) to str", y el cache multi dejo de acertar en silencio porque
    el tag incluia la direccion de memoria de una corutina.

    Ruff NO lo detecta: F811 solo marca redefiniciones de nombres sin usar, y
    este se usaba entre ambas definiciones. De ahi este check, que es barato
    (un parseo AST, sin red ni modelo) y cubre la clase entera de bug.
    """
    import ast
    errors: list[str] = []
    for fichero in ("novus_mcp.py", "index_project.py", "novus_rules.py"):
        ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), fichero)
        if not os.path.exists(ruta):
            continue
        with open(ruta) as f:
            arbol = ast.parse(f.read())
        vistos: dict[str, int] = {}
        for nodo in arbol.body:  # solo top-level: los metodos pueden repetirse
            if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if nodo.name in vistos:
                    errors.append(
                        f"{fichero}: '{nodo.name}' definida dos veces "
                        f"(lineas {vistos[nodo.name]} y {nodo.lineno}) — "
                        f"la segunda sobrescribe a la primera")
                vistos[nodo.name] = nodo.lineno
    return errors


def main():
    project_root = sys.argv[1] if len(sys.argv) > 1 else _DEFAULT_PROJECT
    if not os.path.isdir(project_root):
        print(f"❌ Proyecto no existe: {project_root}")
        sys.exit(1)

    print(f"Proyecto de prueba: {project_root}")
    print("=" * 60)
    total_errors = 0

    print("\n[1] Handshake JSON-RPC + stdout limpio")
    e1 = test_handshake_and_stdout(project_root)
    if e1:
        total_errors += len(e1)
        for e in e1:
            print(f"  ❌ {e}")
    else:
        print("  ✅ Handshake válido, stdout solo JSON-RPC")

    print("\n[2] Query real + logger + no-bloqueo concurrente")
    e2 = asyncio.run(test_query_logger_and_concurrency(project_root))
    if e2:
        total_errors += len(e2)
        for e in e2:
            print(f"  ❌ {e}")
    else:
        print("  ✅ Query OK, logger escribe RECV/DONE, sin bloqueo")

    print("\n[3] Sin funciones top-level duplicadas")
    e3 = test_no_duplicate_top_level_defs()
    if e3:
        total_errors += len(e3)
        for e in e3:
            print(f"  ❌ {e}")
    else:
        print("  ✅ Ningún nombre top-level se define dos veces")

    print("\n" + "=" * 60)
    if total_errors == 0:
        print("✅ MCP SANO — todos los checks pasaron")
        sys.exit(0)
    else:
        print(f"❌ {total_errors} FALLOS en el MCP")
        sys.exit(1)


if __name__ == "__main__":
    main()
