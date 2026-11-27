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
    novus-rag init                 crea ~/.novus/config.toml con los valores por defecto
    novus-rag restart [--cliente PID]  detiene el MCP (se relanza en la próxima consulta)
    novus-rag stats                tokens del pack actual
    novus-rag clean-cache          borra caches (nunca el índice)
    novus-rag clean-db --yes       DESTRUCTIVO: borra la base activa
    novus-rag [help]               ayuda (comandos y contrato)
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, REPO)

import novus_config as cfg  # noqa: E402
from i18n import print_i18n as print  # noqa: E402,A001 — mensajes en el idioma configurado
import novus_pack as pack  # noqa: E402


def _rama() -> str | None:
    try:
        r = subprocess.run(["git", "branch", "--show-current"], capture_output=True, text=True)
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


def _graphify() -> str | None:
    """El binario de graphify: en el PATH o en el venv propio que crea install.sh."""
    import shutil
    return shutil.which("graphify") or next(
        (p for p in (os.path.join(REPO, ".graphify-venv", "bin", "graphify"),) if os.access(p, os.X_OK)), None)


def cmd_graph_build(_a=None) -> int:
    """Extrae el grafo con graphify y lo expone en la raíz.

    Por defecto solo el AST (`--code-only`: local, sin claves ni coste). Con GRAPHIFY_NO_SEMANTIC=0
    añade la fase semántica con el backend de GRAPHIFY_LLM_BASE_URL / GRAPHIFY_LLM_API_KEY."""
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
    args = [exe, "extract", target]
    ayuda = subprocess.run([exe, "--help"], capture_output=True, text=True, env=env).stdout
    if solo_ast and "--code-only" in ayuda:
        args.append("--code-only")
    else:
        args += ["--backend", "claude", "--model", os.environ.get("GRAPHIFY_MODEL") or "claude-haiku-4-5"]
    subprocess.call(args, env=env)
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
    return pack.empaquetar(".")


def _limpiar_hashes(proyecto: str, rama: str) -> None:
    f = cfg.hashes_path()
    if os.path.exists(f):
        try:
            h = json.load(open(f))
            h.pop(f"{proyecto}::{rama}", None)
            json.dump(h, open(f, "w"))
            print(f"🗑️  Hashes limpiados para re-indexación forzada ({proyecto}::{rama}).")
        except Exception:
            pass
    sc = os.path.expanduser("~/.novus_summarizer_cache.json")
    if os.path.exists(sc):
        os.remove(sc)
        print("🗑️  Summarizer cache eliminado (respuestas LLM del índice anterior).")


def _proveedores_listos() -> str | None:
    """None si hay con qué indexar; si no, qué falta. Indexar sin LLM ni embeddings no sirve: se
    avisa antes de empaquetar nada, no tras procesar todo el proyecto."""
    llm_ok = bool(os.environ.get("NOVUS_LLM_BASE_URL"))
    if not llm_ok and os.environ.get("NOVUS_LLM_PROVIDER", "").strip().lower() == "opencode":
        llm_ok = any(k.startswith("OPENCODE_API_KEY") and v for k, v in {**cfg.secretos(), **os.environ}.items())
    elif not llm_ok:
        llm_ok = bool(os.environ.get("NOVUS_OPENROUTER_KEY") or os.environ.get("OPENROUTER_API_KEY"))
    emb_ok = bool(os.environ.get("NOVUS_EMBED_BASE_URL") or os.environ.get("NOVUS_OPENROUTER_KEY")
                  or os.environ.get("OPENROUTER_API_KEY"))
    faltan = [n for n, ok in (("LLM", llm_ok), ("embeddings", emb_ok)) if not ok]
    if not faltan:
        return None
    return (f"Falta configurar: {' y '.join(faltan)}. Ejecuta `novus-rag init` para elegir proveedor y "
            f"guardar la clave (en {cfg.ENV_FILE}).")


def cmd_sync(a) -> int:
    falta = _proveedores_listos()
    if falta:
        print(f"❌ {falta}")
        return 1
    proyecto = a.proyecto or os.path.basename(os.getcwd())
    rama = _exigir_rama()
    print(f"🚀 [Novus-Sync] Iniciando Sincronización Total: {proyecto} | Rama: {rama}")
    cmd_clean()
    cmd_graph_build()
    rc = pack.empaquetar(".")
    if rc != 0:
        return rc
    # El contrato del agente lo entrega el MCP (novus_rules.py): aquí no se escribe CLAUDE.md.
    _limpiar_hashes(proyecto, rama)
    print("🧠 [LanceDB] Indexando Grafo y Código...")
    rc = _indexer(proyecto)
    if rc == 0:
        print("🗑️ [Purge] Eliminando rastros locales (Transferred to RAG)...")
        for f in ("graph.json", "repomix-output.xml", ".graphify_analysis.json"):
            if os.path.exists(f):
                os.remove(f)
        print("✅ Entorno RAG-Ready. Archivos locales purgados.")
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


def cmd_status(_a) -> int:
    print("NOVUS RAG — configuración efectiva")
    print(f"  repo          {REPO}")
    print(f"  python        {cfg.python_exe()}")
    print(f"  config        {cfg.USER_CONFIG}{'' if os.path.exists(cfg.USER_CONFIG) else '  (no existe: valores por defecto)'}")
    print(f"  storage       {cfg.storage_uri()}")
    print(f"  embeddings    {cfg.embed_model()}")
    print(f"  workspace     {cfg.workspace()}")
    print(f"  mcp           {cfg.mcp_transport()}")
    print(f"  idioma        {cfg.output_language()}")
    print(f"  llm           {os.environ.get('NOVUS_LLM_PROVIDER') or ('proxy ' + os.environ['NOVUS_LLM_BASE_URL'] if os.environ.get('NOVUS_LLM_BASE_URL') else 'openrouter')}")
    import shutil
    faltan = [h for h in ("repomix", "git") if not shutil.which(h)] + ([] if _graphify() else ["graphify"])
    print(f"  herramientas  {'repomix, graphify y git presentes' if not faltan else 'FALTAN: ' + ', '.join(faltan)}")
    if "repomix" in faltan:
        print("                npm install -g repomix@1.18.1")
    if "graphify" in faltan:
        print("                ./install.sh  (o: pipx install graphifyy)")
    print(f"  claves        {cfg.ENV_FILE}{'' if os.path.exists(cfg.ENV_FILE) else '  (no existe)'}")
    sys.stdout.flush()
    return subprocess.call([cfg.python_exe(), os.path.join(REPO, "novus_list.py")])


def cmd_eval(_a) -> int:
    rc = 0
    for args in (["-m", "pytest", "-q", os.path.join(REPO, "test")],
                 [os.path.join(REPO, "test", "eval_implementation_guide.py")],
                 [os.path.join(REPO, "test", "eval_casos_locales.py")]):
        print("\n▶", " ".join(os.path.basename(x) for x in args))
        rc |= subprocess.call([cfg.python_exe(), *args], cwd=REPO)
    print("\n✅ Sin regresiones." if rc == 0 else "\n❌ Hay fallos: no des el cambio por bueno.")
    return rc


def cmd_mcp_config(a) -> int:
    py, srv = cfg.python_exe(), os.path.join(REPO, "novus_mcp.py")
    if a.cliente == "claude":
        print(f"claude mcp add novus-rag --scope user -- {py} {srv}")
    elif a.cliente == "codex":
        print(f'[mcp_servers.novus-rag]\ncommand = "{py}"\nargs = ["{srv}"]')
    elif a.cliente == "opencode":
        print(json.dumps({"mcp": {"novus-rag": {"type": "local", "command": [py, srv], "enabled": True}}}, indent=2))
    else:
        print("clientes: claude | codex | opencode")
        return 2
    print("\n# Si el cliente no hereda tu shell, añade las variables NOVUS_* de tu entorno a su registro.",
          file=sys.stderr)
    return 0


_PLANTILLA = '''# NOVUS RAG — user configuration. Everything is optional: without this file the defaults apply.
# Precedence: environment variables > project .novus.toml > this file > defaults.

[storage]
uri = "file://~/.novus_rag_db"      # local vector database

[embeddings]
model = "openai/text-embedding-3-small"   # or "nomic-embed-text" (local, Ollama)
# base_url = "http://localhost:11434/v1"  # local embeddings (Ollama)
# dim = 768

[llm]
# provider = "opencode"                   # OpenCode directly (keys OPENCODE_API_KEY_N in ~/.novus/.env)
# model = "opencode_go/beam-free"
# fallback_models = ["opencode_go/deepseek-v4.1-flash"]
# base_url = "http://127.0.0.1:4000"      # or an Anthropic-compatible proxy
# Without provider or base_url: OpenRouter (NOVUS_OPENROUTER_KEY).
# KEYS never go in this file: environment or ~/.novus/.env.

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
    pids = subprocess.run(cmd, capture_output=True, text=True).stdout.split()
    if not pids:
        print("ℹ️ No había MCP corriendo" + (f" para el cliente {a.cliente}." if a.cliente else "."))
        return 0
    subprocess.call(["kill", *pids])
    print(f"🔄 MCP detenido ({', '.join(pids)}). Se relanza solo en la próxima consulta.")
    return 0


def cmd_stats(_a) -> int:
    if not os.path.exists("repomix-output.xml"):
        print("❌ No hay repomix-output.xml aquí (genéralo con `novus-rag pack`).")
        return 1
    import re as _re
    txt = open("repomix-output.xml", encoding="utf-8", errors="ignore").read()
    m = _re.search(r"Total Tokens:\s*([\d,\.]+)", txt)
    print(f"📦 repomix-output.xml: {len(txt.splitlines())} líneas"
          + (f", {m.group(1)} tokens" if m else f", ~{len(txt) // 4} tokens (estimado)"))
    return 0


def _caches() -> list[str]:
    """Caches de la ruta de embeddings ACTIVA (no el índice)."""
    import glob
    sufijo = "" if cfg.embed_slug() == "text-embedding-3-small" else f"_{cfg.embed_slug()}"
    nombres = [f"~/.novus_indexer_embed_cache{sufijo}.sqlite3*", f"~/.novus_indexer_embed_cache{sufijo}.json",
               f"~/.novus_embed_cache{sufijo}.json",
               "~/.novus_summarizer_cache.json", "~/.novus_mcp.log", cfg.hashes_path()]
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
        novus_setup.asistente(interactivo=True)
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
        print(open(cfg.USER_CONFIG).read() if os.path.exists(cfg.USER_CONFIG)
              else f"(no existe {cfg.USER_CONFIG}: `novus-rag init`)")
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="novus-rag", description="NOVUS RAG — el cerebro de tus proyectos")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("help").set_defaults(f=cmd_help)
    s = sub.add_parser("sync"); s.add_argument("proyecto", nargs="?"); s.set_defaults(f=cmd_sync)
    sub.add_parser("update").set_defaults(f=cmd_update)
    r = sub.add_parser("relang"); r.add_argument("ext", nargs="*"); r.set_defaults(f=cmd_relang)
    sub.add_parser("graph").set_defaults(f=cmd_graph)
    sub.add_parser("graph-build").set_defaults(f=cmd_graph_build)
    w = sub.add_parser("watch"); w.add_argument("resto", nargs=argparse.REMAINDER); w.set_defaults(f=cmd_watch)
    p = sub.add_parser("pack"); p.add_argument("--dry-run", action="store_true"); p.set_defaults(f=cmd_pack)
    sub.add_parser("clean").set_defaults(f=cmd_clean)
    sub.add_parser("status").set_defaults(f=cmd_status)
    sub.add_parser("eval").set_defaults(f=cmd_eval)
    m = sub.add_parser("mcp-config"); m.add_argument("cliente"); m.set_defaults(f=cmd_mcp_config)
    it = sub.add_parser("init"); it.add_argument("--defaults", action="store_true"); it.set_defaults(f=cmd_init)
    cf = sub.add_parser("config"); cf.add_argument("accion", nargs="?", choices=["show", "get", "set"])
    cf.add_argument("clave", nargs="?"); cf.add_argument("valor", nargs="?"); cf.set_defaults(f=cmd_config)
    rs = sub.add_parser("restart"); rs.add_argument("--cliente", type=int); rs.set_defaults(f=cmd_restart)
    sub.add_parser("stats").set_defaults(f=cmd_stats)
    sub.add_parser("clean-cache").set_defaults(f=cmd_clean_cache)
    cd = sub.add_parser("clean-db"); cd.add_argument("--yes", action="store_true"); cd.set_defaults(f=cmd_clean_db)
    a = ap.parse_args(argv)
    if not getattr(a, "f", None):          # `novus-rag` a secas: la ayuda de siempre
        return cmd_help(a)
    return a.f(a) or 0


if __name__ == "__main__":
    sys.exit(main())
