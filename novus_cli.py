"""CLI de NOVUS RAG: `novus-rag <comando>`.

Todo el flujo vive en el repo: nada que copiar al shell, y la indexación es la misma función en
un portátil y en un pipeline de CI.

    novus-rag sync [proyecto]      indexación completa del proyecto actual (rama actual)
    novus-rag update               incremental: solo lo que cambió
    novus-rag relang <ext> [...]   reprocesa un lenguaje tras cambiar su extractor
    novus-rag graph                rehace solo el grafo y sus comunidades
    novus-rag watch                incremental en bucle mientras editas
    novus-rag pack [--dry-run]     genera el pack (o muestra qué entraría)
    novus-rag clean                borra los artefactos locales del sync
    novus-rag status               configuración efectiva y proyectos indexados
    novus-rag eval                 suite + eval del repo + tareas reales locales (sin regresiones)
    novus-rag mcp-config <cliente> registro del MCP para claude | codex | opencode
    novus-rag init                 crea ~/.novus-rag/config.toml con los valores por defecto
    novus-rag restart [--cliente PID]  detiene el MCP (se relanza en la próxima consulta)
    novus-rag stats                tokens del pack actual
    novus-rag clean-cache          borra caches (nunca el índice)
    novus-rag clean-db --yes       DESTRUCTIVO: borra la base activa
    novus-rag [help]               ayuda (comandos y contrato)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, REPO)

import novus_config as cfg
import novus_pack as pack
import novus_telemetry as telemetry
from i18n import (
    print_i18n as print,  # — mensajes en el idioma configurado
)


def _rama() -> str | None:
    try:
        r = subprocess.run(["git", "branch", "--show-current"], capture_output=True, text=True, check=False)
        return r.stdout.strip() or None
    except FileNotFoundError:
        return None


def _exigir_rama() -> str:
    b = _rama()
    if not b:
        print("❌ No se pudo detectar la rama. ¿Estás en un repo git?")
        sys.exit(1)
    return b


def _indexer(*args: str) -> int:
    sys.stdout.flush()
    return subprocess.call([cfg.python_exe(), cfg.indexer_path(), *args])


def cmd_clean(_a=None) -> int:
    print("🧹 [Novus-Clean] Iniciando purga de artefactos locales...")
    # graphify-out/ NO se purga: es la cache por fichero del AST del grafo.
    n = 0
    for item in ("repomix-output.xml", ".graphify_analysis.json", ".claudecode.json", ".claude/settings.json", "graph.json"):
        if os.path.exists(item):
            subprocess.call(["rm", "-rf", item])
            print(f"  🗑️  Eliminado: {item}")
            n += 1
    print("✨ Nada que limpiar. El entorno ya estaba impecable." if n == 0 else f"✅ Purga completada. {n} artefactos eliminados.")
    return 0


def _graph_json_actual() -> str | None:
    """El graph.json que indexa el proyecto, lo escriba graphify donde lo escriba."""
    return next((p for p in ("graph.json", os.path.join("graphify-out", "graph.json"))
                 if os.path.isfile(p)), None)


def _estampa_grafo(proyecto: str, rama: str) -> str:
    """Fichero que recuerda el hash del graph.json ya reindexado (por proyecto y rama)."""
    # Mismo saneado que index_project.index_state_path: la rama puede traer "/".
    safe = f"{proyecto}-{rama}".replace("/", "__").replace(os.sep, "__")
    return os.path.join(cfg.USER_DIR, "state", f"{safe}-graph.txt")


def _hash_grafo() -> str | None:
    """sha256 del graph.json actual, o None si el proyecto no tiene grafo."""
    ruta = _graph_json_actual()
    if ruta is None:
        return None
    h = hashlib.sha256()
    try:
        with open(ruta, "rb") as fh:
            for bloque in iter(lambda: fh.read(1 << 20), b""):
                h.update(bloque)
    except OSError:
        return None
    return h.hexdigest()


def _refrescar_grafo(proyecto: str, rama: str, construir: bool = True) -> int:
    """Reindexa las comunidades si graph.json cambió desde la última estampa.

    `sync` reconstruye el grafo con graphify, pero el diff incremental de `update`
    no ve graph.json (sus chunks no tienen file_hash): sin esta estampa, las
    comunidades se quedan viejas y el update dice que todo está en sync.
    `construir=False` lo usa `sync` cuando ya acaba de reconstruir el grafo."""
    if construir and cmd_graph_build() != 0:
        return 0
    nuevo = _hash_grafo()
    if nuevo is None:
        return 0
    estampa = _estampa_grafo(proyecto, rama)
    try:
        with open(estampa, encoding="utf-8") as fh:
            anterior = fh.read().strip()
    except OSError:
        anterior = ""
    if nuevo == anterior:
        return 0
    print("🕸️ [Graph] graph.json cambió: reindexando comunidades...")
    rc = _indexer(proyecto, "--graph-only")
    if rc != 0:
        return rc
    try:
        os.makedirs(os.path.dirname(estampa), exist_ok=True)
        with open(estampa, "w", encoding="utf-8") as fh:
            fh.write(nuevo)
    except OSError:
        # Sin estampa se reindexará otra vez la próxima: peor es fallar el sync.
        pass
    return 0


def _graphify() -> str | None:
    """El binario de graphify: en el PATH o en el venv propio que crea install.sh."""
    import shutil
    return shutil.which("graphify") or next(
        (p for p in (os.path.join(REPO, ".graphify-venv", "bin", "graphify"),) if os.access(p, os.X_OK)), None)


def cmd_graph_build(_a=None) -> int:
    """Extrae el grafo con graphify y lo expone en la raíz.

    Por defecto solo el AST (`graphify update`, o `--code-only`/`--no-semantic` en las versiones que
    lo anuncian: local, sin claves ni coste). Con GRAPHIFY_NO_SEMANTIC=0 añade la fase semántica con
    el backend de GRAPHIFY_LLM_BASE_URL / GRAPHIFY_LLM_API_KEY."""
    target = next((t for t in ("backend/src", "api/src", "src", "app") if os.path.isdir(t)), ".")
    print(f"🔍 [Graphify] Extrayendo mapa de: {target}")
    sys.stdout.flush()
    exe = _graphify()
    if not exe:
        print("⚠️ graphify no está instalado: se indexa sin comunidades del grafo.")
        return 0
    env = dict(os.environ)
    solo_ast = env.get("GRAPHIFY_NO_SEMANTIC", "1").lower() in ("1", "true", "yes")
    env["GRAPHIFY_NO_SEMANTIC"] = "1" if solo_ast else "0"
    if os.environ.get("GRAPHIFY_LLM_BASE_URL"):
        env["ANTHROPIC_BASE_URL"] = os.environ["GRAPHIFY_LLM_BASE_URL"]
    if os.environ.get("GRAPHIFY_LLM_API_KEY"):
        env["ANTHROPIC_API_KEY"] = os.environ["GRAPHIFY_LLM_API_KEY"]
    # `graphify --help` lista los subcomandos, no los flags de `extract`; sin la
    # segunda sonda, una versión con `--no-semantic` parecía no tener modo AST.
    ayuda = ""
    for sonda in ((exe, "--help"), (exe, "extract")):
        probe = subprocess.run(sonda, capture_output=True, text=True, env=env, check=False)
        ayuda += probe.stdout + probe.stderr
    if solo_ast:
        # `update` re-extrae el AST sin LLM y crea el grafo si no existe; es la
        # vía de las versiones actuales. Luego caen los nombres antiguos.
        if "update <path>" in ayuda:
            args = [exe, "update", target]
        elif "--code-only" in ayuda:
            args = [exe, "extract", target, "--code-only"]
        elif "--no-semantic" in ayuda:
            args = [exe, "extract", target, "--no-semantic"]
        else:
            print("⚠️ graphify no anuncia modo solo-AST (update/--code-only/--no-semantic): "
                  "no se toca el grafo.")
            return 1
    else:
        args = [exe, "extract", target, "--backend", "claude",
                "--model", os.environ.get("GRAPHIFY_MODEL") or "claude-haiku-4-5"]
    if subprocess.call(args, env=env) != 0:
        print("⚠️ [Graphify] falló: el grafo no se actualizó"
              + (" (no hay graph.json: se indexa sin comunidades)."
                 if _graph_json_actual() is None else
                 " (se reutiliza el graph.json anterior: las comunidades pueden estar viejas)."))
        return 1
    origen = os.path.join(target, "graphify-out", "graph.json")
    if target != "." and os.path.isfile(origen):
        subprocess.call(["cp", origen, "./graph.json"])
        print("✅ Mapa expuesto en la raíz: ./graph.json")
    return 0


def cmd_pack(a) -> int:
    if getattr(a, "dry_run", False):
        inc, etiqueta = pack.includes(".")
        print(etiqueta or "(sin plantilla de stack: fallback total)")
        print("INCLUDES:", ",".join(inc) or "(todo el repo menos las exclusiones)")
        print("IGNORE:", len(pack.ignore_list()), "patrones")
        return 0
    files = pack.pack_files(".")
    print(f"✅ Pack nativo listo: {len(files)} ficheros.")
    return 0


def _limpiar_hashes(proyecto: str, rama: str) -> None:
    f = cfg.hashes_path()
    if os.path.exists(f):
        try:
            with open(f, encoding="utf-8") as fh:
                h = json.load(fh)
            h.pop(f"{proyecto}::{rama}", None)
            with open(f, "w", encoding="utf-8") as fh:
                json.dump(h, fh)
            print(f"🗑️  Hashes limpiados para re-indexación forzada ({proyecto}::{rama}).")
        except OSError:
            pass
    sc = os.path.expanduser("~/.novus_summarizer_cache.json")
    if os.path.exists(sc):
        os.remove(sc)
        print("🗑️  Summarizer cache eliminado (respuestas LLM del índice anterior).")


def _proveedores_listos() -> str | None:
    """None si hay con qué indexar; si no, qué falta. Indexar sin LLM ni embeddings no sirve: se
    avisa antes de empaquetar nada, no tras procesar todo el proyecto."""
    # El demo indexa sin LLM (solo AST + embeddings locales): no exige proveedor de LLM.
    if os.environ.get("NOVUS_DEMO") == "1":
        llm_ok = True
    else:
        llm_ok = bool(os.environ.get("NOVUS_LLM_BASE_URL"))
    if not llm_ok and os.environ.get("NOVUS_LLM_PROVIDER", "").strip().lower() == "opencode":
        llm_ok = any(k.startswith("OPENCODE_API_KEY") and v for k, v in {**cfg.secrets(), **os.environ}.items())
    elif not llm_ok:
        llm_ok = bool(os.environ.get("NOVUS_OPENROUTER_KEY") or os.environ.get("OPENROUTER_API_KEY"))
    emb_ok = bool(os.environ.get("NOVUS_EMBED_BASE_URL") or os.environ.get("NOVUS_OPENROUTER_KEY")
                  or os.environ.get("OPENROUTER_API_KEY"))
    faltan = [n for n, ok in (("LLM", llm_ok), ("embeddings", emb_ok)) if not ok]
    if not faltan:
        return None
    return (f"Falta configurar: {' y '.join(faltan)}. Ejecuta `novus-rag init` para elegir proveedor y "
            f"save la clave (en {cfg.ENV_FILE}).")


def cmd_sync(a) -> int:
    falta = _proveedores_listos()
    if falta:
        print(f"❌ {falta}")
        return 1
    proyecto = a.proyecto or os.path.basename(os.getcwd())
    rama = _exigir_rama()
    print(f"🚀 [Novus-Sync] Iniciando Sincronización Total: {proyecto} | Rama: {rama}")
    cmd_clean()
    if cmd_graph_build() != 0:
        print("⚠️ [Graph] Se indexa sin refrescar el grafo; el resto del sync continúa.")
    elif _refrescar_grafo(proyecto, rama, construir=False) != 0:
        # El sync sigue: las comunidades son una mejora, no el índice consultable.
        print("⚠️ [Graph] El grafo cambió pero falló su reindexado; el resto del sync continúa.")
    rc = pack.empaquetar(".")
    if rc != 0:
        return rc
    # El contrato del agente lo entrega el MCP (novus_rules.py): aquí no se escribe CLAUDE.md.
    # P7 — los hashes SE CONSERVAN: el indexador salta lo no cambiado (la BD es
    # la fuente de verdad por fichero) y una indexación interrumpida se REANUDA
    # en vez de repetirse. Solo --force borra y reindexa todo de cero.
    if getattr(a, "force", False):
        _limpiar_hashes(proyecto, rama)
    print("🧠 [LanceDB] Indexando Grafo y Código...")
    if getattr(a, "wait", False):
        rc = _indexer(proyecto, "--progressive", "--wait")
    else:
        rc = _indexer(proyecto, "--progressive")
    if rc == 0:
        import novus_hooks
        if novus_hooks.global_instalado():
            # Indexing = activating: the hooks also go into this repo, so an agent running
            # with another HOME (no global hooksPath) is reviewed too.
            novus_hooks.instalar_repo(".")
        if getattr(a, "wait", False):
            print("🗑️ [Purge] Eliminando rastros locales (Transferred to RAG)...")
            for f in ("graph.json", "repomix-output.xml", ".graphify_analysis.json"):
                if os.path.exists(f):
                    os.remove(f)
            print("✅ Entorno RAG-Ready. Archivos locales purgados.")
        else:
            # P7 — en progresivo la purga la hace la continuación al terminar:
            # graph.json y el pack son SU insumo y deben sobrevivir al sync.
            print("✅ Structural index ready — you can start working now.")
            print("⏳ LLM phases (summaries, graph, conventions) continue in the background.")
            print(f"    Progress: novus-rag status {proyecto}")
        return 0
    print("⚠️ Error: La indexación falló. Se mantienen los archivos locales para revisión.")
    return 1


def cmd_update(_a) -> int:
    falta = _proveedores_listos()
    if falta:
        print(f"❌ {falta}")
        return 1
    rama = _exigir_rama()
    print(f"🔍 [Novus-Smart] Proyecto: {os.path.basename(os.getcwd())} | Rama: {rama}")
    import novus_hooks
    if novus_hooks.global_instalado():
        # A repo indexed before the per-repo hooks existed never got them, and an agent running
        # with another HOME (a second OpenCode account) merged without re-indexing. Idempotent.
        novus_hooks.instalar_repo(".", salida=lambda *_: None)
    proyecto = os.path.basename(os.getcwd())
    # graph.json no entra en el diff incremental: sin esto, rehacer el grafo a mano
    # dejaba las comunidades viejas y el update decía "Everything in sync".
    rc = _refrescar_grafo(proyecto, rama)
    if rc != 0:
        return rc
    return _indexer("--smart-all")


def cmd_relang(a) -> int:
    if not a.ext:
        print("uso: novus-rag relang <ext> [ext...]   (desde la carpeta del proyecto)")
        return 2
    return _indexer("--lang", *a.ext)


def cmd_graph(_a) -> int:
    rama = _exigir_rama()
    print(f"🕸️  [Novus-Graph] Rehaciendo grafo y comunidades | Rama: {rama}")
    if cmd_graph_build() != 0:
        return 1
    return _indexer("--graph-only")


def cmd_watch(a) -> int:
    _exigir_rama()
    return subprocess.call([cfg.python_exe(), os.path.join(REPO, "novus_watch.py"), *a.resto])


def _imprimir_status() -> None:
    e = cfg.cargar(os.getcwd())
    ej = e.get("executors") or {}
    def cadena(lista):
        return ", ".join(lista) if lista else "—"
    cuentas = sorted({k for k in {**cfg.read_env(cfg.ENV_FILE), **os.environ}
                      if re.fullmatch(r"OPENCODE_API_KEY(?:_\d+)?", k)})
    print("NOVUS RAG — configuración efectiva")
    print(f"  repo          {REPO}")
    print(f"  python        {cfg.python_exe()}")
    print(f"  config        {cfg.USER_CONFIG}{'' if os.path.exists(cfg.USER_CONFIG) else '  (no existe: valores por defecto)'}")
    print(f"  storage       {cfg.storage_uri()}")
    emb_url = os.environ.get("NOVUS_EMBED_BASE_URL") or ""
    local_emb = "localhost" in emb_url or "127.0.0.1" in emb_url
    print(f"  embeddings    {cfg.embed_model()}"
          + ("" if local_emb else f" vía {emb_url} ({os.environ.get('NOVUS_EMBED_DIM', '?')}d)"))
    print(f"  workspace     {cfg.workspace()}")
    print(f"  idioma        {cfg.output_language()}")
    print(f"  llm           {os.environ.get('NOVUS_LLM_PROVIDER') or 'openrouter'}: "
          f"{os.environ.get('NOVUS_LLM_MODEL') or '(sin modelo)'}"
          f" → {cadena((os.environ.get('NOVUS_LLM_FALLBACK_MODELS') or '').split(','))}")
    if os.environ.get("NOVUS_LLM_BASE_URL"):
        print(f"  llm url       {os.environ['NOVUS_LLM_BASE_URL']} (api {os.environ.get('NOVUS_LLM_API', 'anthropic')})")
    if os.environ.get("NOVUS_SUMMARIZER_MODEL"):
        print(f"  summarizer    {os.environ['NOVUS_SUMMARIZER_MODEL']}")
    print(f"  ejecutores    modo {ej.get('mode', 'solo')}, hasta {ej.get('max_parallel', 0)} a la vez")
    print(f"  cadena prim.  {cadena(ej.get('primary') or [])}")
    print(f"  cadena resp.  {cadena(ej.get('fallback') or [])}")
    import qa_review
    fuera = (e.get("review") or {}).get("disable") or []
    print(f"  review        {'todas activas' if not fuera else 'desactivadas: ' + ', '.join(fuera)} ({len(qa_review.CHECKS)} checks)")
    print(f"  mcp           {cfg.mcp_transport()}, query_timeout {os.environ.get('NOVUS_RAG_QUERY_TIMEOUT', '90')}s")
    if os.environ.get("NOVUS_MAX_CONCURRENT") or os.environ.get("NOVUS_CACHE_HIT_PAUSE_MS"):
        print(f"  servidor      max_concurrent {os.environ.get('NOVUS_MAX_CONCURRENT', 'libre')}, "
              f"cache_hit_pause_ms {os.environ.get('NOVUS_CACHE_HIT_PAUSE_MS', '0')}")
    extra = (e.get("pack") or {}).get("ignore_extra") or []
    if extra:
        print(f"  pack          +{len(extra)} exclusiones propias")
    import shutil
    faltan = [h for h in ("git",) if not shutil.which(h)] + ([] if _graphify() else ["graphify"])
    print(f"  herramientas  {'graphify y git presentes' if not faltan else 'FALTAN: ' + ', '.join(faltan)}")
    if "graphify" in faltan:
        print("                ./install.sh  (o: pipx install graphifyy)")
    print(f"  claves        {cfg.ENV_FILE}"
          f"{f'  ({len(cuentas)} cuenta(s) de OpenCode)' if cuentas else ''}{'' if os.path.exists(cfg.ENV_FILE) else '  (no existe)'}")
    # Telemetría local del cumplimiento del contrato del RAG.
    try:
        resumen = telemetry.summary(project_dir=os.getcwd(), as_text=False)
        print(f"  telemetría    {'activa' if resumen['enabled'] else 'desactivada'}  "
              f"({sum(v['count'] for v in resumen['mcp_tools'].values())} llamadas al RAG, "
              f"{resumen['edits']} señales de FS, ratio review/edit "
              f"{resumen['reviews']}/{resumen['edits']})")
        for w in resumen.get("warnings", []):
            print(f"                ⚠️ {w}")
    except (ImportError, OSError, ValueError, KeyError, TypeError) as e:
        print(f"  telemetría    no available ({e})", file=sys.stderr)
    sys.stdout.flush()


def cmd_list_projects(_a) -> int:
    """Proyectos, ramas y chunks de la base activa (novus_list.py)."""
    return subprocess.call([cfg.python_exe(), os.path.join(REPO, "novus_list.py")])


def cmd_status(a) -> int:
    from novus_banner import imprimir as _banner
    _banner()
    _imprimir_status()
    # P7 — nivel de indexación del proyecto (progresivo + continuación): qué
    # pilares están listos, cuántos resúmenes faltan y si el proceso de segundo
    # plano sigue vivo. El nombre por defecto es el de la carpeta actual, como
    # el resto de los comandos que operan sobre un proyecto. Fuera de un repo
    # git se listan TODOS los estados conocidos: consultar cómo va el índice
    # no debe obligar a estar dentro del proyecto.
    proyecto = getattr(a, "proyecto", None) or os.path.basename(os.getcwd())
    try:
        import index_project as _ip
    except (ImportError, OSError):
        return 0
    if os.path.isdir(".git"):
        rama = _exigir_rama()
        estado = _ip.read_index_state(proyecto, rama)
        if not estado:
            print(f"\n📊 [Index level] No progressive sync state for '{proyecto}' ({rama}).\n"
                  "    Run `novus-rag sync` there to get one (or it indexed before P7).")
            return 0
        _imprimir_estado_indexacion(estado, viva=_continuation_viva(proyecto, rama))
        return 0
    estados = _ip.list_index_states()
    if not estados:
        print("\n📊 [Index level] No progressive sync states recorded yet.\n"
              "    Run `novus-rag sync` in a project to get one.")
        return 0
    for estado in estados:
        _imprimir_estado_indexacion(estado, viva=_continuation_viva(
            estado.get("project", ""), estado.get("branch", "")))
    return 0


def _imprimir_estado_indexacion(estado: dict, *, viva: bool) -> None:
    """P7 — el nivel de indexación de UN estado (proyecto+rama)."""
    pillar = estado.get("pillars", {})
    proyecto = estado.get("project", "?")
    rama = estado.get("branch", "?")
    actualizado = estado.get("updated_at", "?")
    print(f"\n📊 [Index level] {proyecto} | branch {rama} | state: {estado.get('phase', '?')} "
          f"| updated {str(actualizado)[:19]}")
    struct = pillar.get("structural", {}).get("status", "unknown")
    res = pillar.get("summaries", {})
    print(f"  🧱 Structural (AST, schema, business): {struct}")
    if "done" in res or "total" in res:
        print(f"  📝 Summaries: {res.get('done', '?')}/{res.get('total', '?')} — {res.get('status', 'unknown')}")
    else:
        print(f"  📝 Summaries: {res.get('status', 'unknown')}")
    print(f"  🕸️  Graph: {pillar.get('graph', {}).get('status', 'unknown')}")
    print(f"  📐 Conventions: {pillar.get('conventions', {}).get('status', 'unknown')}")
    pid = estado.get("pid")
    vivo = viva
    if pid and not vivo:
        try:
            os.kill(int(pid), 0)
            vivo = True
        except (OSError, ValueError):
            vivo = False
    if vivo:
        print("  ⏳ Background indexing: RUNNING — the index completes on its own.")
    elif estado.get("phase") in ("background", "llm-continuation"):
        print("  ⚠️ Background indexing STOPPED before finishing. Resume it from this "
              "project with `novus-rag update` (it continues, it does not restart).")
    elif estado.get("phase") == "done":
        print("  ✅ Index complete — everything queryable.")


def _continuation_viva(proyecto: str, rama: str) -> bool:
    """P7 — ¿hay una continuación (fase LLM) corriendo para este proyecto?
    Mirar procesos, no solo el pid del estado: el spawn puede haber cambiado."""
    try:
        out = subprocess.run(["pgrep", "-f", "index_project.py --llm-continuation"],
                             capture_output=True, text=True, timeout=5, check=False)
        return out.returncode == 0 and (out.stdout or "").strip() != ""
    except (OSError, subprocess.SubprocessError):
        return False


def cmd_telemetry(a) -> int:
    accion = getattr(a, "accion", None)
    if accion == "reset":
        telemetry.reset()
        print("🧹 Telemetría borrada.")
        return 0
    if accion == "record":
        evento = getattr(a, "evento", None) or "filesystem_exploration"
        proj = getattr(a, "project", None) or os.path.basename(os.getcwd())
        kind = getattr(a, "kind", None) or "fs"
        telemetry.record(evento, project=proj, kind=kind)
        return 0
    print(telemetry.summary(project=getattr(a, "project", None)))
    return 0


def cmd_eval(_a) -> int:
    rc = 0
    for args in (["-m", "pytest", "-q", os.path.join(REPO, "test")],
                 [os.path.join(REPO, "test", "eval_implementation_guide.py")],
                 [os.path.join(REPO, "test", "eval_local_cases.py")]):
        print("\n▶", " ".join(os.path.basename(x) for x in args))
        rc |= subprocess.call([cfg.python_exe(), *args], cwd=REPO)
    print("\n✅ Sin regresiones." if rc == 0 else "\n❌ Hay fallos: no des el cambio por bueno.")
    return rc


# Where each client keeps its MCP servers (JSON clients share the `mcpServers` shape).
_JSON_MCP = {
    "cursor": "~/.cursor/mcp.json",
    "cline": "cline_mcp_settings.json (Cline → MCP Servers → Configure)",
    "antigravity": "~/.gemini/antigravity/mcp_config.json (Antigravity → MCP → Manage → View raw config)",
    "gemini": "~/.gemini/settings.json",
    "claude-desktop": "~/Library/Application Support/Claude/claude_desktop_config.json",
    "pi": "~/.pi/agent/mcp.json",
}
CLIENTES_MCP = ("claude", "codex", "opencode", *_JSON_MCP)


def cmd_mcp_config(a) -> int:
    """How to register the MCP in each client. With --home (a second account run with another HOME),
    the server is told your real HOME so it finds ~/.novus, your index and Engram."""
    py, srv = cfg.python_exe(), os.path.join(REPO, "novus_mcp.py")
    env = {"HOME": os.path.expanduser("~")} if getattr(a, "home", None) else {}
    cli = a.cliente
    if cli == "claude":
        extra = "".join(f" -e {k}={v}" for k, v in env.items())
        print(f"claude mcp add novus-rag --scope user{extra} -- {py} -u {srv}")
    elif cli == "codex":
        print(f'[mcp_servers.novus-rag]\ncommand = "{py}"\nargs = ["-u", "{srv}"]'
              + (f'\nenv = {{ HOME = "{env["HOME"]}" }}' if env else ""))
    elif cli == "opencode":
        extra = "".join(f" --env {k}={v}" for k, v in env.items())
        print(f"opencode mcp add --global{extra} novus-rag -- {py} -u {srv}\n")
        srv_cfg = {"type": "local", "command": [py, "-u", srv], **({"environment": env} if env else {})}
        print(json.dumps({"mcp": {"servers": {"novus-rag": srv_cfg}}}, indent=2))
    elif cli in _JSON_MCP:
        print(f"# {_JSON_MCP[cli]}", file=sys.stderr)
        srv_cfg = {"command": py, "args": ["-u", srv], **({"env": env} if env else {})}
        print(json.dumps({"mcpServers": {"novus-rag": srv_cfg}}, indent=2))
    else:
        print("clients: " + " | ".join(CLIENTES_MCP))
        return 2
    if a.home:
        print(f"\n# Run this with that account's HOME ({a.home}) so it lands in its own config.", file=sys.stderr)
    return 0


_PLANTILLA = '''# NOVUS RAG — user configuration. Everything is optional: without this file the defaults apply.
# Precedence: environment variables > project .novus-rag.toml > this file > defaults.

[storage]
uri = "file://~/.novus_rag_db"      # local vector database

[embeddings]
model = "nomic-embed-text"                # local and free (ollama pull nomic-embed-text)
base_url = "http://localhost:11434/v1"
dim = 768
# model = "openai/text-embedding-3-small" # cloud via OpenRouter (remove base_url and dim)

[llm]
provider = "opencode"                     # OpenCode Go (keys OPENCODE_API_KEY_N in ~/.novus-rag/.env)
model = "opencode_go/hy4-flash"
fallback_models = ["opencode_go/deepseek-v4.1-flash", "opencode_go/glm-5.3-flash", "opencode_go/gpt-6-luna"]
# provider = ""  base_url = "http://127.0.0.1:4000"   # or one URL: FCC, LiteLLM, Ollama, OpenAI...
# api = "anthropic"                                   # what that URL speaks: "anthropic" | "openai"
# Without provider: defaults to "opencode". "openrouter" or "endpoint" (base_url) for paid.
# beam-free was deprecated by OpenCode (HTTP 410); hy4-flash is the default now.
# KEYS never go in this file: environment or ~/.novus-rag/.env.

[executors]                         # sub-agents a planner may run (generic provider/model names)
max_parallel = 3
primary  = ["opencode-go/hy4-flash"]
fallback = ["opencode-go/deepseek-v4.1-flash", "opencode-go/glm-5.3-flash", "opencode-go/gpt-6-luna"]

[mcp]
transport = "stdio"

[workspace]
name = "default"

[output]
language = "en"                     # "en" | "es"

[pack]
ignore_extra = []                   # your own exclusions, on top of the repo defaults
'''


def cmd_restart(a) -> int:
    """Detiene el MCP; el cliente lo relanza en la siguiente consulta. Con --cliente PID solo el
    hijo de ese cliente (sesiones simultáneas: no matar el MCP de la sesión de al lado)."""
    patron = "novus_mcp.py"
    cmd = ["pgrep", "-P", str(a.cliente), "-f", patron] if a.cliente else ["pgrep", "-f", patron]
    try:
        pids = subprocess.run(cmd, capture_output=True, text=True, check=False).stdout.split()
    except OSError:
        pids = []  # no pgrep on this machine (minimal containers): nothing to stop
    if not pids:
        print("ℹ️ No había MCP corriendo" + (f" para el cliente {a.cliente}." if a.cliente else "."))
        return 0
    subprocess.call(["kill", *pids])
    print(f"🔄 MCP detenido ({', '.join(pids)}). Se relanza solo en la próxima consulta.")
    return 0


def cmd_stats(_a) -> int:
    import novus_pack as _pack
    files = _pack.pack_files(".")
    total = sum(len(c) for _, c in files)
    print(f"📦 pack nativo: {len(files)} ficheros, ~{total // 4} tokens (estimado)")
    return 0


def _caches() -> list[str]:
    """Caches de la ruta de embeddings ACTIVA (no el índice)."""
    import glob
    sufijo = "" if cfg.embed_slug() == "text-embedding-3-small" else f"_{cfg.embed_slug()}"
    nombres = [f"~/.novus_indexer_embed_cache{sufijo}.sqlite3*", f"~/.novus_indexer_embed_cache{sufijo}.json",
               f"~/.novus_embed_cache{sufijo}.json",
               "~/.novus_summarizer_cache.json", "~/.novus_mcp.log", cfg.hashes_path(),
               "~/.novus-rag/cache/guides/*.json"]
    out = []
    for n in nombres:
        out += glob.glob(os.path.expanduser(n))
    return sorted(set(out))


def cmd_clean_cache(_a) -> int:
    cmd_restart(argparse.Namespace(cliente=None))
    borrados = 0
    for f in _caches():
        tam = os.path.getsize(f) if os.path.isfile(f) else 0
        os.remove(f)
        print(f"  🗑️  {f} ({tam // 1024} KB)")
        borrados += 1
    if not borrados:
        print("✨ No había caches que limpiar.")
    else:
        print(f"✅ {borrados} caches eliminados. El índice ({cfg.db_path()}) quedó intacto: no hace falta reindexar.")
    return 0


def cmd_clean_db(a) -> int:
    """DESTRUCTIVO: borra la base vectorial ACTIVA y sus caches. Hay que reindexar todo después."""
    db = cfg.db_path()
    if "://" in db:
        print(f"❌ La base activa es remota ({db}): no se borra desde la CLI.")
        return 2
    if not a.yes:
        print(f"⚠️  Esto BORRA la base activa {db} y sus caches; después hay que reindexar todos los proyectos.")
        print("   Repite con --yes para confirmarlo.")
        return 2
    cmd_restart(argparse.Namespace(cliente=None))
    subprocess.call(["rm", "-rf", db])
    for f in _caches():
        os.remove(f)
    print(f"🗑️ Base {db} y caches eliminados. Indexa de nuevo con `novus-rag sync` en cada proyecto.")
    return 0


def cmd_help(_a=None) -> int:
    sys.stdout.flush()
    return subprocess.call([cfg.python_exe(), os.path.join(REPO, "novus_help.py")])


def cmd_init(a) -> int:
    """Asistente interactivo (idioma, proveedor, claves, embeddings, workspace). Sin terminal
    interactiva o con --defaults: escribe la plantilla comentada si no existe."""
    import novus_setup
    if not getattr(a, "defaults", False) and sys.stdin.isatty():
        novus_setup.assistant(interactivo=True)
        return 0
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    if os.path.exists(cfg.USER_CONFIG):
        print(f"Ya existe {cfg.USER_CONFIG}: no se toca.")
        return 0
    with open(cfg.USER_CONFIG, "w") as f:
        f.write(_PLANTILLA)
    print(f"✅ Creado {cfg.USER_CONFIG}")
    return 0


def cmd_config(a) -> int:
    """novus-rag config [show] | get seccion.clave | set seccion.clave valor"""
    import novus_setup
    if a.accion in (None, "show"):
        if os.path.exists(cfg.USER_CONFIG):
            with open(cfg.USER_CONFIG, encoding="utf-8") as _fh:
                print(_fh.read())
        else:
            print(f"(no existe {cfg.USER_CONFIG}: `novus-rag init`)")
        return 0
    if a.accion == "get" and a.clave:
        v = novus_setup.config_get(a.clave)
        print(v if v is not None else "")
        return 0
    if a.accion == "set" and a.clave and a.valor is not None:
        novus_setup.config_set(a.clave, a.valor)
        print(f"✅ {a.clave} = {novus_setup.config_get(a.clave)}")
        return 0
    print("uso: novus-rag config [show] | get seccion.clave | set seccion.clave valor")
    return 2


def _warn_no_model(exc) -> int:
    print(f"🚫 No model available right now: {exc}\n"
          "   Retry when the quota renews, or add another OPENCODE_API_KEY_N to ~/.novus-rag/.env.",
          file=sys.stderr)
    return 1


def _imprimir_markdown(salida: str) -> int:
    """En una terminal: Markdown con color y paginador; en un pipe: texto plano."""
    if sys.stdout.isatty():
        try:                                    # en una terminal: Markdown con color y paginador
            from rich.console import Console
            from rich.markdown import Markdown
            con = Console()
            with con.pager(styles=True):
                con.print(Markdown(salida, code_theme="monokai"))
            return 0
        except (ImportError, RuntimeError, OSError, ValueError) as exc:
            # rich ausente o el usuario salio del pager: salida plana, pero registrada
            print(f"ℹ️ salida plana (sin pager: {exc})", file=sys.stderr)
    sys.stdout.write(salida if salida.endswith("\n") else salida + "\n")
    return 0


def cmd_task(a) -> int:
    """La guia de implementacion que hace un agente por MCP (`analyze_implementation_task`), desde la terminal."""
    import asyncio
    import contextlib
    import io
    proyectos = [x.strip() for x in (a.projects or "").split(",") if x.strip()] or None
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        import novus_mcp  # carga el índice y los clientes sin ensuciar la salida
        # Una guia ya cacheada no necesita modelo: se responde igual con la cadena caida.
        _primary = (proyectos or [os.path.basename(os.getcwd())])[0]
        _cacheada = novus_mcp._read_guide_cache(
            novus_mcp._guide_cache_key(a.task, [_primary] + (proyectos[1:] if proyectos else [])))
    if not _cacheada:
        import llm
        try:
            asyncio.run(llm.preflight())
        except llm.LLMUnavailableError as exc:
            return _warn_no_model(exc)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        salida = asyncio.run(novus_mcp.analyze_implementation_task(a.task, projects=proyectos))
    return _imprimir_markdown(salida)


def _git_diff_inflight(limit: int = 6000) -> str:
    """Los cambios SIN commitear del proyecto actual (working tree + staged), acotados.
    '' fuera de un repo git o sin cambios."""
    def _diff(*args: str) -> str:
        try:
            return subprocess.run(["git", *args, "--no-color"], capture_output=True,
                                  text=True, check=False, timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return ""
    texto = _diff("diff") + _diff("diff", "--cached")
    if not texto.strip():
        return ""
    return texto[:limit] + ("\n...[diff truncado]" if len(texto) > limit else "")


async def _rephrase(pregunta: str) -> str | None:
    """Variante tecnica de la pregunta para una SEGUNDA busqueda semantica: una
    pregunta vaga pierde el detalle que una fina encuentra (medido 30-nov: la
    logica de cuotas de core/ai.py solo salio con la pregunta concreta). None si
    el modelo barato no responde — el caller cae a la busqueda unica."""
    import asyncio

    import llm
    import novus_mcp
    try:
        r = await asyncio.wait_for(llm.complete(
            "Reformula esta pregunta sobre un proyecto de software en UNA sola frase, "
            "mezclando vocabulario tecnico y de negocio (sin inventar nombres de codigo):\n"
            + pregunta,
            max_tokens=80, timeout=15, openrouter=novus_mcp._triage_client,
            openrouter_model=novus_mcp.TRIAGE_MODEL, openrouter_temperature=0.0), timeout=20)
        variante = (r.text or "").strip().strip('"')
        return variante if variante and variante.lower() != pregunta.lower() else None
    except (llm.LLMUnavailableError, TimeoutError, OSError, ValueError):
        return None


async def _answer_question(task: str, proyectos: list[str]) -> str:
    """Pregunta libre sobre el proyecto: contexto semantico del indice + memoria
    del proyecto + cambios sin commitear, y una respuesta del LLM. A diferencia
    de la guia de `task`, la pregunta no tiene que ser una tarea de implementacion
    ("de que trata el proyecto" vale)."""
    import llm
    import novus_mcp
    tabla = novus_mcp._get_table()
    donde = " OR ".join(f"project = '{p}'" for p in proyectos)
    consultas = [task]
    variante = await _rephrase(task)
    if variante:
        consultas.append(variante)
    filas: list[dict] = []
    for consulta in consultas:
        emb, _ = await novus_mcp.get_embedding_async(consulta)
        filas.extend(tabla.search(emb).where(f"({donde})").limit(40).to_list())
    mejor: dict[tuple, dict] = {}          # dedupe entre la busqueda original y la variante
    for r in filas:
        clave = (r.get("path") or "?", (r.get("text") or "")[:80])
        dist = r.get("_distance", 1.0)
        previo = mejor.get(clave)
        dist_previo = previo.get("_distance", 1.0) if previo else 2.0
        if previo is None or dist < dist_previo:
            mejor[clave] = r
    vistos: dict[str, int] = {}
    contexto: list[str] = []
    total = 0
    for r in sorted(mejor.values(), key=lambda x: x.get("_distance", 1.0)):
        path = r.get("path") or "?"
        texto = (r.get("text") or "").strip()
        # 4 chunks por fichero y 20K totales: un LLM moderno los digiere sin
        # pena y las preguntas de "como funciona X" necesitan el fichero ENTERO
        # del sujeto (con 2/fichero las llamadas fetch de app.js se quedaban fuera).
        if not texto or vistos.get(path, 0) >= 4:
            continue
        if total + len(texto) > 20000:
            break
        vistos[path] = vistos.get(path, 0) + 1
        total += len(texto)
        contexto.append(f"### `{path}`\n\n```\n{texto[:3000]}\n```\n")
    memoria = await novus_mcp._memoria_de_tarea(proyectos, task)
    diff = _git_diff_inflight()
    # El idioma lo manda la PREGUNTA, no el config: el LLM espeja mejor que
    # cualquier heuristica. Pregunta en espanol -> respuesta en espanol.
    sistema = (f"You answer questions about the project '{proyectos[0]}'. "
               "Use ONLY the indexed context, the project MEMORY block (for questions about "
               "WHY a decision was made) and the UNCOMMITTED CHANGES block (for questions about "
               "work in progress); never invent files, symbols or decisions. Cite the file paths "
               "you use, and say clearly when the context is not enough. "
               "Answer in the SAME LANGUAGE the question is written in: a question in "
               "Spanish gets a Spanish answer, one in English an English one.")
    prompt = (f"PREGUNTA: {task}\n\n"
              f"MEMORIA DEL PROYECTO (decisiones, tareas y conventions):\n{memoria or '(sin entradas)'}\n\n"
              f"CAMBIOS SIN COMMITEAR AHORA MISMO (estos SON los cambios en curso; si la pregunta es sobre ellos, describelos):\n{diff or '(sin cambios)'}\n\n"
              f"CONTEXTO DEL INDICE:\n\n" + "\n".join(contexto))
    r = await llm.complete(prompt, system=sistema, max_tokens=1500, timeout=240,
                           openrouter=novus_mcp.async_client,
                           openrouter_model=novus_mcp.SUMMARIZER_MODEL)
    if not (r.text or "").strip():
        raise llm.LLMUnavailableError("the model answered empty")
    return r.text


def cmd_ask(a) -> int:
    """Preguntas libres sobre el proyecto ("de que trata", "donde se X") respondidas
    con el indice + el LLM. Para la guia de implementacion de una tarea: `novus-rag task`."""
    import asyncio
    import contextlib
    import io
    proyectos = [x.strip() for x in (a.projects or "").split(",") if x.strip()] or [os.path.basename(os.getcwd())]
    proyectos = [p for p in proyectos if re.fullmatch(r"[\w.\-]{1,120}", p)]
    if not proyectos:
        print("❌ Nombre de proyecto invalido (-p).", file=sys.stderr)
        return 1
    import llm
    try:
        asyncio.run(llm.preflight())
    except llm.LLMUnavailableError as exc:
        return _warn_no_model(exc)
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            salida = asyncio.run(_answer_question(a.task, proyectos))
    except llm.LLMUnavailableError as exc:
        return _warn_no_model(exc)
    return _imprimir_markdown(salida)


# ── The hands, controlled by git (any agent or person): indexed / review / memory / hooks ──
_CODIGO = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".vue", ".php", ".py", ".go", ".java", ".kt", ".cs",
           ".rb", ".rs", ".swift", ".dart", ".sql")


def _repo() -> tuple[str, str, str] | None:
    """(root, project, branch) of the git repo in the current folder."""
    def g(*a):
        r = subprocess.run(["git", *a], capture_output=True, text=True, check=False)
        return r.stdout.strip() if r.returncode == 0 else ""
    raiz, rama = g("rev-parse", "--show-toplevel"), g("rev-parse", "--abbrev-ref", "HEAD")
    if not raiz or not rama or rama == "HEAD":
        return None
    return raiz, os.path.basename(raiz), rama


def _tabla():
    import lancedb
    return lancedb.connect(cfg.db_path()).open_table("code_index")


def cmd_indexed(_a) -> int:
    """Exit 0 if this project::branch is in the index (what the git hooks ask), else 1.
    --any-branch: the project is indexed in some branch (the pre-commit: the pattern belongs to
    the project, and work happens on feature branches that are never indexed)."""
    r = _repo()
    if not r or not re.fullmatch(r"[\w.\-]{1,120}", r[1]) or not re.fullmatch(r"[\w./\-]{1,200}", r[2]):
        return 1
    try:
        donde = f"project = '{r[1]}'" + ("" if getattr(_a, "any_branch", False) else f" AND branch = '{r[2]}'")
        filas = _tabla().search().where(donde).limit(1).to_list()
    except (OSError, ValueError, RuntimeError):
        return 1  # no index yet: nothing is indexed
    print(f"{r[1]}::{r[2]}" if filas else "")
    return 0 if filas else 1


def _lineas_anadidas(raiz: str, staged: bool) -> dict[str, set[int]]:
    """Added/changed line numbers per file, from the diff: old lines are not judged again."""
    args = ["git", "diff", "-U0", "--no-color"] + (["--cached"] if staged else ["HEAD"])
    out = subprocess.run(args, cwd=raiz, capture_output=True, text=True, check=False).stdout
    res: dict[str, set[int]] = {}
    actual = None
    for linea in out.splitlines():
        if linea.startswith("+++ "):
            actual = linea[6:] if linea.startswith("+++ b/") else None
            if actual:
                res.setdefault(actual, set())
        elif linea.startswith("@@") and actual:
            m = re.search(r"\+(\d+)(?:,(\d+))?", linea)
            if m:
                ini, n = int(m.group(1)), int(m.group(2) or 1)
                res[actual].update(range(ini, ini + n))
    return res


def _lineas_de_error(salida: str) -> set[int]:
    """Line numbers a compiler/linter reports (ruff/tsc/eslint/phpstan/mypy formats)."""
    lineas = set()
    for rx in (r"-->\s*\S+?:(\d+):\d+", r"\.\w+\((\d+),\d+\)", r"^\s+(\d+):\d+\s+(?:error|warning)",
               r"\.\w+:(\d+):(?:\d+:)?\s", r"^\s*(\d+)\s{2,}\S"):
        lineas.update(int(x) for x in re.findall(rx, salida, re.MULTILINE))
    return lineas


def cmd_review_checks(_a) -> int:
    """Every review check, on or off for this project, and the user's own rules."""
    import qa_review
    r = _repo()
    raiz = r[0] if r else None
    fuera = qa_review.get_disabled_checks(raiz)
    es = cfg.output_language() == "es"
    print("Comprobaciones de review_change y del pre-commit:" if es else "review_change and pre-commit checks:")
    for cid, (des_es, des_en, _rx) in qa_review.CHECKS.items():
        print(f"  {'⬜' if cid in fuera else '✅'} {cid:26} {des_es if es else des_en}")
    propias = qa_review.get_custom_rules(raiz)
    if propias:
        print("Reglas propias:" if es else "Your own rules:")
        for regla in propias:
            print(f"  ➕ {regla.get('id', regla['pattern']):26} {regla.get('message', '')}")
    print("\nQuitar: [review] disable = [\"id\", …] · Añadir: [[review.rules]] id, pattern, message, level, files"
          if es else '\nTurn off: [review] disable = ["id", …] · Add: [[review.rules]] id, pattern, message, level, files')
    return 0


def cmd_review_msg(a) -> int:
    """The commit-msg hook: the message against the style the repo already follows."""
    import qa_review
    r = _repo()
    if not r:
        return 0
    raiz, proyecto, _rama = r
    try:
        with open(a.fichero, encoding="utf-8", errors="ignore") as fh:
            mensaje = fh.read()
    except OSError:
        return 0
    hallazgos = qa_review.review_message(raiz, mensaje)
    if not hallazgos:
        return 0
    import i18n
    lang = cfg.output_language()
    print(i18n.traducir(f"🧠 NOVUS RAG — mensaje de commit en {proyecto}\n" + "\n".join(hallazgos), lang))
    bloquea = any(h.startswith("- ❌") for h in hallazgos)
    if bloquea and str(cfg.valor("review", "mode", proyecto_dir=raiz) or "block").lower() != "warn":
        print(i18n.traducir("⛔ Commit bloqueado por NOVUS RAG: corrige el mensaje. Emergencia: git commit --no-verify",
                            lang))
        return 1
    return 0


def cmd_review(a) -> int:
    """Compiler + the project's naming pattern + majority rules on changed files. Exit 1 blocks
    (❌ or VERIFY_FAILED on changed lines) unless `[review] mode = "warn"` in the project.
    Changed = staged (--staged) or against HEAD; lines that did not change never block."""
    import asyncio
    import contextlib
    import io
    r = _repo()
    if not r:
        print("not a git repository")
        return 2
    raiz, proyecto, _rama = r
    os.chdir(raiz)
    nuevas = _lineas_anadidas(raiz, a.staged)
    ficheros = list(a.paths) or [f for f in nuevas if f.endswith(_CODIGO) and os.path.exists(f)]
    if a.staged:
        try:
            telemetry.record("staged_review", project=proyecto, kind="fs")
        except (ImportError, OSError, ValueError, TypeError) as e:
            print(f"⚠️ telemetría: no se pudo registrar staged_review: {e}", file=sys.stderr)
    if not ficheros:
        return 0
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        import novus_mcp
        import task_resolver as tr
        contenidos = {}
        for f in ficheros:
            with open(f, encoding="utf-8", errors="ignore") as fh:
                contenidos[f] = fh.read()
        hallazgos = tr.revisar(_tabla(), proyecto, contenidos)
        verif = [asyncio.run(novus_mcp.verify_file(os.path.abspath(f))) for f in ficheros]
        import qa_review
        entorno = {f: "" for f in nuevas if re.match(r"\.env($|\.)", os.path.basename(f))
                   and not re.search(r"example|template|sample|dist", f)}
        hallazgos = ([h for h in hallazgos if not h.startswith("- ✅")]
                     + qa_review.revisar(raiz, {**contenidos, **entorno}, rama=True)) or hallazgos
    import i18n
    lang = cfg.output_language()

    def en_cambio(h: str) -> bool:
        m = re.search(r"`([^`]+?):(\d+)`", h)
        if m:
            tramo = re.search(r"\(líneas (\d+)-(\d+)\)", h)
            if tramo:
                return any(int(tramo.group(1)) <= c <= int(tramo.group(2)) for c in nuevas.get(m.group(1), set()))
            return int(m.group(2)) in nuevas.get(m.group(1), set())
        return True
    bloquean = [h for h in hallazgos if h.startswith("- ❌") and en_cambio(h)]
    info = [h for h in hallazgos if not h.startswith("- ❌") and en_cambio(h) and not h.startswith("- ✅")]
    fallos, previos = [], []
    for f, v in zip(ficheros, verif, strict=False):
        if "VERIFY_FAILED" not in v:
            continue
        lineas = _lineas_de_error(v)
        # Errors only in lines this change did not touch are the file's old debt: shown, not blocking.
        if lineas and not (lineas & nuevas.get(f, set())):
            previos.append(f"- ℹ️ `{f}`: {len(lineas)} error(es) previos del compilador/linter fuera de tus líneas "
                           f"(no bloquean): líneas {', '.join(map(str, sorted(lineas)[:8]))}")
        else:
            fallos.append(v)
    verif = [v for v in verif if "VERIFY_FAILED" not in v] + fallos
    info += previos
    modo = str(cfg.valor("review", "mode", proyecto_dir=raiz) or "block").lower()
    out = [f"🧠 NOVUS RAG — revisión de {proyecto} ({len(ficheros)} fichero(s))"]
    out += [v.strip() for v in verif if "VERIFY_OK" not in v]
    out += bloquean + info
    if not bloquean and not fallos:
        out.append("✅ OK: compilador y patrones del proyecto.")
    print(i18n.traducir("\n".join(out), lang))
    if (bloquean or fallos) and modo != "warn":
        print(i18n.traducir("\n⛔ Commit bloqueado por NOVUS RAG. Corrige lo de arriba (cada ❌ trae el nombre "
                            "a usar). Emergencia: git commit --no-verify", lang))
        return 1
    return 0


def cmd_memory(a) -> int:
    """The project memory from the terminal: show / add / done / forget / close-merged."""
    import novus_memory as memory
    r = _repo()
    proyecto = a.project or (r[1] if r else os.path.basename(os.getcwd()))
    import i18n
    lang = cfg.output_language()
    accion = a.accion or "show"
    if accion == "show":
        print(i18n.traducir(memory.estado(proyecto, " ".join(a.resto) or None), lang))
        return 0
    if accion in ("add", "done", "forget") and len(a.resto) >= 2:
        kind, titulo = a.resto[0], " ".join(a.resto[1:])
        if accion == "forget":
            n = memory.forget(proyecto, kind, titulo)
            print("🧠 forgotten" if n else "nothing similar to forget")
            return 0 if n else 1
        estado = "done" if accion == "done" else (a.status or ("pending" if kind == "task" else ""))
        try:
            print("🧠 saved", memory.save(proyecto, kind, titulo, a.detail or "", replace=a.replace,
                                              status=estado, until=a.until or "", why=a.why or "",
                                              rule=a.rule or "", files=a.files or ""))
        except memory.Contradiccion as e:
            print(f"⚠️ not saved, it contradicts the memory: {e}. Use --replace if the new one holds.")
            return 1
        return 0
    if accion == "close-merged":
        cerradas = memory.close_on_merge(proyecto)
        for t in cerradas:
            print(f"🧠 ✅ {t}")
        return 0
    if accion == "push-state":
        refs = sys.stdin.read()                # las refs que git pasa al hook pre-push: SIEMPRE se consumen
        memory.state_on_push(refs, r[0] if r else os.getcwd(), proyecto)
        return 0                               # la memoria NUNCA bloquea un push
    print("usage: novus-rag memory [show [query]] | add <task|decision|convention|relation> <title> "
          "[--status S --until D --why W --rule R --detail T] | done task <title> | forget <kind> <title>")
    return 2


def cmd_hooks(a) -> int:
    import novus_hooks
    if a.accion == "repo":
        return 0 if novus_hooks.instalar_repo(".") else 1
    fn = {"install": novus_hooks.instalar, "status": novus_hooks.estado,
          "uninstall": novus_hooks.desinstalar}[a.accion or "status"]
    return 0 if fn() else 1


def cmd_doctor(_a=None) -> int:
    """Checks that the NOVUS RAG environment is ready to index and analyze.

    Checks the venv Python, the main venv, the native packer, graphify, Ollama with
    nomic-embed-text, ~/.novus-rag/.env and its permissions. For each failure it
    prints the exact fix command, with ✅/⚠️/❌."""
    import json as _json
    import shutil
    import urllib.error
    import urllib.request

    failures = 0

    def ok(msg):
        print(f"✅ {msg}")

    def warn(msg, fix=None):
        print(f"⚠️ {msg}")
        if fix:
            print(f"   → {fix}")

    def fail(msg, fix):
        nonlocal failures
        failures += 1
        print(f"❌ {msg}")
        print(f"   → {fix}")

    print("🩺 NOVUS RAG — doctor")

    # 1. Venv Python (3.13-3.14: lo que las dependencias pineadas soportan de
    # verdad — numpy 2.5.5 y pandas 3.1.1 exigen >=3.12 — y lo que la suite
    # completa tiene verificado; requires-python del paquete coincide).
    py = cfg.python_exe()
    version_txt = ""
    version_ok = False
    try:
        r = subprocess.run([py, "--version"], capture_output=True, text=True, timeout=10, check=False)
        version_txt = (r.stdout or r.stderr or "").strip()
        m = re.search(r"Python\s+(\d+)\.(\d+)", version_txt)
        if m and (m.group(1), m.group(2)) in (("3", "13"), ("3", "14")):
            version_ok = True
    except (OSError, subprocess.TimeoutExpired):
        version_txt = "(no response)"
    if os.path.exists(py) and version_ok:
        ok(f"Venv Python: {py} ({version_txt})")
    else:
        fail(f"Invalid venv Python: {py} ({version_txt or 'not found'})",
             "run ./install.sh  (it installs and pins the right Python with uv)")

    # 2. Entorno del CLI. En una instalación de install.sh hay venv del repo
    # (.novus-venv / venv_v9). En una instalación empaquetada (uv tool install,
    # uvx, pip) NO existe ese layout: el intérprete que corre la CLI ES el
    # entorno (python_exe() = sys.executable), así que se informa en vez de fallar.
    env_path = None
    try:
        with open(os.path.join(REPO, ".novus-venv"), encoding="utf-8") as _fh:
            env_path = _fh.read().strip()
    except OSError:
        env_path = None
    empaquetado = (not env_path
                   and not os.path.exists(os.path.join(REPO, "venv_v9", "bin", "python"))
                   and not os.path.exists(os.path.join(REPO, "install.sh")))
    if empaquetado:
        ok(f"Packaged install: the CLI's own interpreter is the environment ({py})")
    elif env_path and os.path.exists(os.path.join(env_path, "bin", "python")):
        ok(f"Main venv: {env_path}")
    elif os.path.exists(os.path.join(REPO, "venv_v9", "bin", "python")):
        ok(f"Main venv: {os.path.join(REPO, 'venv_v9')}")
    else:
        fail("Main venv not found",
             f"run ./install.sh  (creates {os.path.join(REPO, 'venv_v9')})")

    # 3. Native packer (Python, no Node/repomix).
    ok("native packer: available (no Node dependency)")

    # 4. graphify.
    if _graphify():
        ok("graphify: present")
    else:
        fail("graphify is not installed",
             "./install.sh  (or: uv tool install graphifyy / pipx install graphifyy)")

    # 5. Ollama + nomic-embed-text.
    ollama_bin = shutil.which("ollama")
    ollama_ok = False
    model_ok = False
    tags = ""
    if ollama_bin:
        try:
            r = subprocess.run([ollama_bin, "list"], capture_output=True, text=True, timeout=10, check=False)
            tags = r.stdout or ""
            ollama_ok = r.returncode == 0
            model_ok = "nomic-embed-text" in tags
        except (OSError, subprocess.TimeoutExpired):
            ollama_ok = False
    else:
        # HTTP fallback in case ollama is not on PATH but the service is running.
        try:
            with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=3) as resp:
                data = _json.loads(resp.read().decode("utf-8", "ignore"))
                names = [m.get("name", "") for m in (data.get("models") or [])]
                tags = " ".join(names)
                ollama_ok = True
                model_ok = any("nomic-embed-text" in n for n in names)
        except (OSError, ValueError, urllib.error.URLError):
            ollama_ok = False
    if not ollama_ok:
        fail("Ollama does not respond on localhost:11434",
             "install Ollama (https://ollama.com) and run it: ollama serve")
    elif not model_ok:
        warn("Ollama is running but nomic-embed-text is missing",
             "ollama pull nomic-embed-text")
    else:
        ok("Ollama + nomic-embed-text: ready")

    # 6. ~/.novus-rag/.env and permissions.
    env_file = cfg.ENV_FILE
    user_dir = cfg.USER_DIR
    if os.path.exists(env_file):
        try:
            mode = oct(os.stat(env_file).st_mode & 0o777)
        except OSError:
            mode = ""
        if mode == "0o600":
            ok(f"~/.novus-rag/.env: present with 600 permissions ({env_file})")
        else:
            fail(f"~/.novus-rag/.env has permissions {mode} (must be 600)",
                 f"chmod 600 {env_file}")
    else:
        warn("~/.novus-rag/.env does not exist (keys are read from the environment if present)",
             f"novus-rag init   (creates {env_file})")
    if os.path.isdir(user_dir) and not os.access(user_dir, os.W_OK):
        warn(f"{user_dir} is not writable",
             f"chmod u+w {user_dir}")

    # 7. Base configuration.
    if os.path.exists(cfg.USER_CONFIG):
        ok(f"config.toml: {cfg.USER_CONFIG}")
    else:
        warn("config.toml does not exist (defaults are used)",
             "novus-rag init --defaults")

    print()
    if failures:
        print(f"❌ {failures} failure(s). Fix the items above and run `novus-rag doctor` again.")
        return 1
    print("✅ Environment ready for `novus-rag sync` and `novus-rag demo`.")
    return 0


def cmd_demo(_a=None) -> int:
    """Creates the demo project in /tmp, indexes it and runs a real analysis.

    Reuses bench/make_demo.py; needs no .env or keys (uses the index defaults)."""
    import shutil

    dest = getattr(_a, "dir", None) or "/tmp/novus-rag-demo"
    if os.path.exists(dest):
        shutil.rmtree(dest)
    print(f"🎬 [Novus-Demo] Generating demo project in {dest}...")
    rc = subprocess.call([cfg.python_exe(), os.path.join(REPO, "bench", "make_demo.py"), dest])
    if rc != 0:
        print("❌ Could not generate the demo project.")
        return rc or 1

    projects = ("bench-api", "bench-web")
    for name in projects:
        project_dir = os.path.join(dest, name)
        print(f"🧠 [Novus-Demo] Indexing {name}...")
        env = dict(os.environ)
        env["NOVUS_DEMO"] = "1"
        # The environment is passed as-is to each subprocess: same NOVUS_HOME,
        # same vector store and same keys as the parent process.
        rc = subprocess.call([sys.executable, os.path.join(REPO, "novus_cli.py"), "sync"], cwd=project_dir, env=env)
        if rc != 0:
            print(f"❌ Indexing {name} failed (exit code {rc}).")
            return rc or 1

    task = ("Frequent customers (5 or more paid orders) must get a 10% discount "
            "when creating an order. Store the applied discount on the order.")
    print("🔍 [Novus-Demo] Running a real analysis...")

    # P7 — el sync progresivo dejó las fases LLM (resúmenes, grafo,
    # conventions) en segundo plano, y el análisis del demo las necesita:
    # esperar a que la continuación termine antes del análisis. Si el LLM no
    # está available la continuación muere rápido y el demo sigue con lo que
    # hay (el análisis avisa de lo que falta).
    import time as _time
    _tope = _time.monotonic() + 20 * 60
    _aviso = 0.0
    while _time.monotonic() < _tope:
        try:
            _viva = subprocess.run(["pgrep", "-f", "index_project.py --llm-continuation"],
                                   capture_output=True, text=True, timeout=5, check=False)
        except (OSError, subprocess.SubprocessError):
            break  # no pgrep on this machine (minimal containers): nothing to wait for
        if _viva.returncode != 0 or not (_viva.stdout or "").strip():
            break
        if _time.monotonic() - _aviso > 15:
            _aviso = _time.monotonic()
            print("⏳ [Novus-Demo] Finishing background indexing (summaries, graph, "
                  "conventions) before the analysis...")
        _time.sleep(3)
    env = dict(os.environ)
    env["NOVUS_DEMO"] = "1"
    rc = subprocess.call([sys.executable, os.path.join(REPO, "novus_cli.py"), "task", task,
                          "-p", "bench-api,bench-web"], cwd=dest, env=env)
    print()
    if rc != 0:
        print(f"❌ The demo analysis failed (exit code {rc}).")
        return rc or 1
    print(f"✅ Demo ready in {dest}. Open bench-api and bench-web to explore.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="novus-rag", description="NOVUS RAG — the brain and the memory for your AI agents")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("help").set_defaults(f=cmd_help)
    ix = sub.add_parser("indexed"); ix.add_argument("--any-branch", action="store_true"); ix.set_defaults(f=cmd_indexed)
    rv = sub.add_parser("review"); rv.add_argument("paths", nargs="*"); rv.add_argument("--staged", action="store_true")
    rm = sub.add_parser("review-msg"); rm.add_argument("fichero"); rm.set_defaults(f=cmd_review_msg)
    sub.add_parser("review-checks").set_defaults(f=cmd_review_checks)
    rv.set_defaults(f=cmd_review)
    me = sub.add_parser("memory"); me.add_argument("accion", nargs="?", choices=["show", "add", "done", "forget", "close-merged", "push-state"])
    me.add_argument("resto", nargs="*"); me.add_argument("-p", "--project")
    for opt in ("--status", "--until", "--why", "--rule", "--detail", "--files"):
        me.add_argument(opt)
    me.add_argument("--replace", action="store_true")
    me.set_defaults(f=cmd_memory)
    hk = sub.add_parser("hooks"); hk.add_argument("accion", nargs="?", choices=["install", "status", "uninstall", "repo"])
    hk.set_defaults(f=cmd_hooks)
    s = sub.add_parser("sync"); s.add_argument("proyecto", nargs="?")
    s.add_argument("--force", action="store_true",
                   help="clear per-file hashes and reindex everything from scratch")
    s.add_argument("--wait", action="store_true",
                   help="block until every phase (including LLM) is done")
    s.set_defaults(f=cmd_sync)
    sub.add_parser("update").set_defaults(f=cmd_update)
    ak = sub.add_parser("ask", help="preguntas libres sobre el proyecto (indice + LLM)")
    ak.add_argument("task"); ak.add_argument("-p", "--projects", default="")
    ak.set_defaults(f=cmd_ask)
    tk = sub.add_parser("task", help="la guia de implementacion de una tarea concreta")
    tk.add_argument("task"); tk.add_argument("-p", "--projects", default="")
    tk.set_defaults(f=cmd_task)
    r = sub.add_parser("relang"); r.add_argument("ext", nargs="*"); r.set_defaults(f=cmd_relang)
    sub.add_parser("graph").set_defaults(f=cmd_graph)
    sub.add_parser("graph-build").set_defaults(f=cmd_graph_build)
    w = sub.add_parser("watch"); w.add_argument("resto", nargs=argparse.REMAINDER); w.set_defaults(f=cmd_watch)
    p = sub.add_parser("pack"); p.add_argument("--dry-run", action="store_true"); p.set_defaults(f=cmd_pack)
    sub.add_parser("clean").set_defaults(f=cmd_clean)
    st = sub.add_parser("status"); st.add_argument("proyecto", nargs="?"); st.set_defaults(f=cmd_status)
    te = sub.add_parser("telemetry"); te.add_argument("accion", nargs="?", choices=["show", "reset", "record"])
    te.add_argument("evento", nargs="?"); te.add_argument("--kind", default=None)
    te.add_argument("--project", default=None); te.set_defaults(f=cmd_telemetry)
    sub.add_parser("list").set_defaults(f=cmd_list_projects)
    sub.add_parser("eval").set_defaults(f=cmd_eval)
    m = sub.add_parser("mcp-config"); m.add_argument("cliente")
    m.add_argument("--home", help="HOME of a second account of the client (e.g. a 2nd OpenCode)")
    m.set_defaults(f=cmd_mcp_config)
    it = sub.add_parser("init"); it.add_argument("--defaults", action="store_true"); it.set_defaults(f=cmd_init)
    cf = sub.add_parser("config"); cf.add_argument("accion", nargs="?", choices=["show", "get", "set"])
    cf.add_argument("clave", nargs="?"); cf.add_argument("valor", nargs="?"); cf.set_defaults(f=cmd_config)
    rs = sub.add_parser("restart"); rs.add_argument("--cliente", type=int); rs.set_defaults(f=cmd_restart)
    sub.add_parser("stats").set_defaults(f=cmd_stats)
    sub.add_parser("clean-cache").set_defaults(f=cmd_clean_cache)
    cd = sub.add_parser("clean-db"); cd.add_argument("--yes", action="store_true"); cd.set_defaults(f=cmd_clean_db)
    sub.add_parser("doctor").set_defaults(f=cmd_doctor)
    dm = sub.add_parser("demo"); dm.add_argument("--dir", default="/tmp/novus-rag-demo"); dm.set_defaults(f=cmd_demo)
    a = ap.parse_args(argv)
    if not getattr(a, "f", None):          # `novus-rag` a secas: la ayuda de siempre
        return cmd_help(a)
    return a.f(a) or 0


if __name__ == "__main__":
    sys.exit(main())
