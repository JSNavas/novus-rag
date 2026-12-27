"""NOVUS RAG CLI: `novus-rag <command>`.

The whole flow lives in the repo: nothing to copy into the shell, and indexing is the same function
on a laptop and in a CI pipeline.

    novus-rag sync [project]       full index of the current project (current branch)
    novus-rag update               incremental: only what changed
    novus-rag relang <ext> [...]   reprocess a language after changing its extractor
    novus-rag graph                rebuild only the graph and its communities
    novus-rag watch                incremental loop while you edit
    novus-rag pack [--dry-run]     build the pack (or show what would go in)
    novus-rag clean                remove the local sync artifacts
    novus-rag status               effective configuration and indexed projects
    novus-rag eval                 suite + repo eval + real local tasks (no regressions)
    novus-rag mcp-config <client>  MCP registration for claude | codex | opencode
    novus-rag init                 create ~/.novus-rag/config.toml with the defaults
    novus-rag config --exclude PATH   add PATH to [index] exclude in ./.novus-rag.toml
    novus-rag restart [--client PID]  stop the MCP (it restarts on the next query)
    novus-rag stats                tokens of the current pack
    novus-rag clean-cache          remove caches (never the index)
    novus-rag clean-db --yes       DESTRUCTIVE: remove the active database
    novus-rag [help]               help (commands and contract)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, REPO)

# Python minors with wheels for every pinned dependency and a green full suite
# (3.13, 3.14 and 3.15). Kept here so doctor and the install docs cannot drift.
SUPPORTED_PYTHON_MINORS = ("3.12", "3.13", "3.14", "3.15")

import novus_config as cfg
import novus_embeddings
import novus_excludes as excludes
import novus_pack as pack
import novus_telemetry as telemetry
from i18n import (
    cli_value,  # — exact literals chosen by the code, never user data
)
from i18n import (
    print_i18n as print,  # — messages in the configured language
)


def _current_branch() -> str | None:
    try:
        r = subprocess.run(["git", "branch", "--show-current"], capture_output=True, text=True, check=False)
        return r.stdout.strip() or None
    except FileNotFoundError:
        return None


def _require_branch() -> str:
    b = _current_branch()
    if not b:
        print("❌ No se pudo detectar la rama. ¿Estás en un repo git?")
        sys.exit(1)
    return b


def _indexer(*args: str) -> int:
    sys.stdout.flush()
    command = [cfg.python_exe(), cfg.indexer_path(), *args]
    if os.environ.get("NOVUS_USAGE_LOG"):
        phase = "graph" if "--graph-only" in args else "index"
        parent = os.environ.get("NOVUS_USAGE_PHASE", "cli")
        return subprocess.call(command, env={**os.environ, "NOVUS_USAGE_PHASE": f"{parent}/{phase}"})
    return subprocess.call(command)


def cmd_clean(_a=None) -> int:
    print("🧹 [Novus-Clean] Iniciando purga de artefactos locales...")
    # graphify-out/ is NOT purged: it is the per-file AST cache of the graph.
    n = 0
    for item in ("repomix-output.xml", ".graphify_analysis.json", ".claudecode.json", ".claude/settings.json", "graph.json"):
        if os.path.exists(item):
            subprocess.call(["rm", "-rf", item])
            print(f"  🗑️  Eliminado: {item}")
            n += 1
    plural = "s" if n != 1 else ""
    print("✨ Nada que limpiar. El entorno ya estaba impecable." if n == 0
          else f"✅ Purga completada. {n} artefacto{plural} eliminado{plural}.")
    return 0


def _current_graph_json() -> str | None:
    """The graph.json the project indexes, wherever graphify writes it."""
    candidates = ("graph.json", "graphify-out/graph.json", "src/graphify-out/graph.json",
                  "backend/src/graphify-out/graph.json", "api/src/graphify-out/graph.json",
                  "app/graphify-out/graph.json")
    return next((path for path in candidates if os.path.isfile(path)), None)


def _graph_stamp(proyecto: str, rama: str) -> str:
    """File that remembers the hash of the already reindexed graph.json (per project and branch)."""
    # Same sanitizing as index_project.index_state_path: the branch may contain "/".
    safe = f"{proyecto}-{rama}".replace("/", "__").replace(os.sep, "__")
    return os.path.join(cfg.USER_DIR, "state", f"{safe}-graph.txt")


def _graph_hash() -> str | None:
    """sha256 of the current graph.json, or None if the project has no graph."""
    ruta = _current_graph_json()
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


def _graph_source_hash() -> str:
    """Include test sources, which graphify reads even though the pack omits them."""
    from index_project import CODE_EXTS, collect_test_files

    extensions = tuple(CODE_EXTS | set(pack._CODE_SOURCE_EXTS))
    sources = dict(pack.pack_files("."))
    sources.update(collect_test_files("."))
    digest = hashlib.sha256()
    for path, content in sorted(sources.items()):
        if path.endswith(extensions):
            digest.update(json.dumps([path, content], ensure_ascii=True).encode("utf-8"))
    return digest.hexdigest()


def _refresh_graph(proyecto: str, rama: str, construir: bool = True) -> int:
    """Reindexes the communities if graph.json changed since the last stamp.

    `sync` rebuilds the graph with graphify, but `update`'s incremental diff
    does not see graph.json (its chunks have no file_hash): without this stamp, the
    communities stay stale and update says everything is in sync.
    `construir=False` is used by `sync` when it has just rebuilt the graph."""
    source_stamp = _graph_stamp(proyecto, rama) + ".sources"
    source_hash = ""
    if construir:
        source_hash = _graph_source_hash()
        try:
            with open(source_stamp, encoding="utf-8") as fh:
                previous = json.load(fh)
            if not isinstance(previous, dict):
                previous = {}
        except (OSError, ValueError):
            previous = {}
        graph_hash = _graph_hash()
        if (source_hash != previous.get("source")
                or graph_hash != previous.get("graph") or graph_hash is None):
            build_status = cmd_graph_build()
            if build_status == 2:
                return 0  # optional tool absent: keep the source stamp pending
            if build_status != 0:
                return 1
        else:
            print("🕸️ [Graph] Source unchanged: reusing the existing graph.")
    nuevo = _graph_hash()
    if nuevo is None:
        return 0
    estampa = _graph_stamp(proyecto, rama)
    try:
        with open(estampa, encoding="utf-8") as fh:
            anterior = fh.read().strip()
    except OSError:
        anterior = ""
    if nuevo != anterior:
        print("🕸️ [Graph] graph.json cambió: reindexando comunidades...")
        rc = _indexer("--graph-only")
        if rc != 0:
            return rc
    try:
        os.makedirs(os.path.dirname(estampa), exist_ok=True)
        with open(estampa, "w", encoding="utf-8") as fh:
            fh.write(nuevo)
        if construir:
            with open(source_stamp, "w", encoding="utf-8") as fh:
                json.dump({"source": source_hash, "graph": nuevo}, fh)
    except OSError:
        # Without a stamp it will be reindexed next time: failing the sync is worse.
        pass
    return 0


def _graphify() -> str | None:
    """The graphify binary: on PATH or in the dedicated venv created by install.sh."""
    import shutil
    return shutil.which("graphify") or next(
        (p for p in (os.path.join(REPO, ".graphify-venv", "bin", "graphify"),) if os.access(p, os.X_OK)), None)


def cmd_graph_build(_a=None) -> int:
    """Extracts the graph with graphify and exposes it at the root.

    By default only the AST (`graphify update`, or `--code-only`/`--no-semantic` in the versions
    that advertise it: local, no keys or cost). With GRAPHIFY_NO_SEMANTIC=0 it adds the semantic phase
    using the GRAPHIFY_LLM_BASE_URL / GRAPHIFY_LLM_API_KEY backend."""
    target = next((t for t in ("backend/src", "api/src", "src", "app") if os.path.isdir(t)), ".")
    print(f"🔍 [Graphify] Extrayendo mapa de: {target}")
    sys.stdout.flush()
    exe = _graphify()
    if not exe:
        print("⚠️ graphify no está instalado: se indexa sin comunidades del grafo.")
        return 2
    env = dict(os.environ)
    solo_ast = env.get("GRAPHIFY_NO_SEMANTIC", "1").lower() in ("1", "true", "yes")
    env["GRAPHIFY_NO_SEMANTIC"] = "1" if solo_ast else "0"
    if os.environ.get("GRAPHIFY_LLM_BASE_URL"):
        env["ANTHROPIC_BASE_URL"] = os.environ["GRAPHIFY_LLM_BASE_URL"]
    if os.environ.get("GRAPHIFY_LLM_API_KEY"):
        env["ANTHROPIC_API_KEY"] = os.environ["GRAPHIFY_LLM_API_KEY"]
    # `graphify --help` lists the subcommands, not `extract` flags; without the
    # second probe, a version with `--no-semantic` looked like it had no AST mode.
    ayuda = ""
    for sonda in ((exe, "--help"), (exe, "extract")):
        probe = subprocess.run(sonda, capture_output=True, text=True, env=env, check=False)
        ayuda += probe.stdout + probe.stderr
    if solo_ast:
        # `update` re-extracts the AST without an LLM and creates the graph if it does not
        # exist; it is the path for current versions. The old names come after.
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
    source_before = _graph_source_hash()
    if subprocess.call(args, env=env) != 0:
        print("⚠️ [Graphify] falló: el grafo no se actualizó"
              + (" (no hay graph.json: se indexa sin comunidades)."
                 if _current_graph_json() is None else
                 " (se reutiliza el graph.json anterior: las comunidades pueden estar viejas)."))
        return 1
    origen = os.path.join(target, "graphify-out", "graph.json")
    if target != "." and os.path.isfile(origen):
        subprocess.call(["cp", origen, "./graph.json"])
        print("✅ Mapa expuesto en la raíz: ./graph.json")
    graph_hash = _graph_hash()
    if graph_hash is not None and source_before == _graph_source_hash():
        # Keep extraction provenance separate from the published-index stamp.
        # The indexer promotes it only after publishing this exact graph.
        pending = _graph_stamp(os.path.basename(os.getcwd()), _current_branch() or "_unversioned") + ".built"
        try:
            os.makedirs(os.path.dirname(pending), exist_ok=True)
            with open(pending, "w", encoding="utf-8") as target_file:
                json.dump({"source": source_before, "graph": graph_hash}, target_file)
        except OSError:
            pass  # Missing provenance causes a conservative rebuild later.
    return 0


def cmd_pack(a) -> int:
    if getattr(a, "dry_run", False):
        inc, etiqueta = pack.includes(".")
        print(etiqueta or "(sin plantilla de stack: fallback total)")
        print("INCLUDES:", ",".join(inc) or "(todo el repo menos las exclusiones)")
        print("IGNORE:", len(pack.ignore_list()), cli_value("patrones"))
        return 0
    files = pack.pack_files(".")
    print(f"✅ Pack nativo listo: {len(files)} ficheros.")
    return 0


def _clear_hashes(proyecto: str, rama: str) -> None:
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
    sc = cfg.expand_data_path("~/.novus_summarizer_cache.json")
    if os.path.exists(sc):
        os.remove(sc)
        print("🗑️  Summarizer cache eliminado (respuestas LLM del índice anterior).")


def _proveedores_listos() -> str | None:
    """None if there is something to index with; otherwise, what is missing. Indexing without an LLM
    or embeddings is useless: warn before packing anything, not after processing the whole project."""
    # The demo indexes without an LLM (AST + local embeddings only): it does not require an LLM provider.
    if os.environ.get("NOVUS_DEMO") == "1":
        llm_ok = True
    else:
        llm_ok = bool(os.environ.get("NOVUS_LLM_BASE_URL"))
    if not llm_ok and os.environ.get("NOVUS_LLM_PROVIDER", "").strip().lower() == "opencode":
        llm_ok = any(k.startswith("OPENCODE_API_KEY") and v for k, v in {**cfg.secrets(), **os.environ}.items())
    elif not llm_ok:
        llm_ok = bool(os.environ.get("NOVUS_OPENROUTER_KEY") or os.environ.get("OPENROUTER_API_KEY"))
    # Provider presets own the base URL/model/dim, so looking only at
    # NOVUS_EMBED_BASE_URL reported "missing embeddings" for a valid
    # provider = "opencode" config. Resolve the effective provider instead.
    try:
        _emb = novus_embeddings.resolve()
        emb_ok = bool(_emb.base_url) and (
            _emb.provider in ("nomic-local", "custom") or bool(_emb.api_key))
    except (ImportError, AttributeError, ValueError, OSError):
        emb_ok = False
    faltan = [n for n, ok in (("LLM", llm_ok), ("embeddings", emb_ok)) if not ok]
    if not faltan:
        return None
    return (f"Falta configurar: {' y '.join(faltan)}. Ejecuta `novus-rag init` para elegir proveedor y "
            f"save la clave (en {cfg.ENV_FILE}).")


def cmd_sync(a) -> int:
    from novus_banner import display as _banner
    _banner()
    os.environ["NOVUS_NO_BANNER"] = "1"
    falta = _proveedores_listos()
    if falta:
        print(f"❌ {falta}")
        return 1
    proyecto = a.proyecto or os.path.basename(os.getcwd())
    rama = _require_branch()
    print(f"🚀 [Novus-Sync] Iniciando Sincronización Total: {proyecto} | Rama: {rama}")
    # Preflight before the expensive pack/index: a cheap walk points at noise
    # directories (backtest, research, ...) that would inflate a first sync.
    # Informational only: nothing is written unless the user runs the command.
    if not (os.environ.get("NOVUS_NO_EXCLUDE_HINTS") == "1" or getattr(a, "no_hints", False)):
        candidatos = excludes.scan_noise(".")
        if candidatos:
            print(excludes.format_recommendation(candidatos))
    cmd_clean()
    if cmd_graph_build() != 0:
        print("⚠️ [Graph] Se indexa sin refrescar el grafo; el resto del sync continúa.")
    # The graph's communities are indexed by the background continuation (the
    # same place as summaries/conventions). They used to be reindexed HERE,
    # before the pack: one LLM call per community, so a 739-community monorepo
    # spent its whole sync there BEFORE the structural index existed.
    # Native Python pack (novus_pack.pack_files) is done by index_project;
    # no Node/repomix binary is required here.
    # The agent contract is delivered by the MCP (novus_rules.py): no CLAUDE.md is written here.
    # P7 — hashes are KEPT: the indexer skips what did not change (the DB is
    # the source of truth per file) and an interrupted index RESUMES instead of
    # repeating. Only --force wipes and reindexes everything from scratch.
    if getattr(a, "force", False):
        _clear_hashes(proyecto, rama)
        # The DB is the source of truth for incremental indexing; the indexer
        # needs an explicit flag to re-chunk every file.
        os.environ["NOVUS_FORCE_REINDEX"] = "1"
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
            # P7 — in progressive mode the continuation purges on completion:
            # graph.json and the pack are ITS input and must survive the sync.
            print("✅ READY — structural index ready — you can start working now.")
            print("⏳ Embeddings and LLM phases (summaries, graph, conventions) continue in the background.")
            print(f"    Progress: novus-rag status {proyecto}")
        return 0
    print("⚠️ Error: La indexación falló. Se mantienen los archivos locales para revisión.")
    return 1


def cmd_update(_a) -> int:
    """Keep manual and hook-driven updates from writing concurrently."""
    import novus_hooks
    if os.environ.get("NOVUS_REINDEX_MANAGED") == "1":
        return _run_update(_a)
    gitdir = novus_hooks._git(["rev-parse", "--absolute-git-dir"], cwd=os.getcwd())
    if not gitdir:
        return _run_update(_a)
    lock = os.path.join(gitdir, "novus-reindex.lock")
    try:
        os.mkdir(lock)
    except FileExistsError:
        print("⏳ Another update is already running for this project.")
        return 1
    try:
        return _run_update(_a)
    finally:
        os.rmdir(lock)


def _run_update(_a) -> int:
    from novus_banner import display as _banner
    _banner()
    os.environ["NOVUS_NO_BANNER"] = "1"
    falta = _proveedores_listos()
    if falta:
        print(f"❌ {falta}")
        return 1
    rama = _require_branch()
    print(f"🔍 [Novus-Smart] Proyecto: {os.path.basename(os.getcwd())} | Rama: {rama}")
    import novus_hooks
    if novus_hooks.global_instalado():
        # A repo indexed before the per-repo hooks existed never got them, and an agent running
        # with another HOME (a second OpenCode account) merged without re-indexing. Idempotent.
        novus_hooks.instalar_repo(".", salida=lambda *_: None)
    proyecto = os.path.basename(os.getcwd())
    # graph.json does not enter the incremental diff: without this, rebuilding the graph by hand
    # left the communities stale and update said "Everything in sync".
    graph_status = _refresh_graph(proyecto, rama)
    if graph_status != 0:
        print("⚠️ Graph refresh failed; continuing with the incremental code update.")
    index_status = _indexer("--smart-all")
    return index_status or graph_status


def cmd_relang(a) -> int:
    if not a.ext:
        print("uso: novus-rag relang <ext> [ext...]   (desde la carpeta del proyecto)")
        return 2
    return _indexer("--lang", *a.ext)


def cmd_graph(_a) -> int:
    rama = _require_branch()
    print(f"🕸️  [Novus-Graph] Rehaciendo grafo y comunidades | Rama: {rama}")
    if cmd_graph_build() != 0:
        return 1
    return _indexer("--graph-only")


def cmd_watch(a) -> int:
    _require_branch()
    return subprocess.call([cfg.python_exe(), os.path.join(REPO, "novus_watch.py"), *a.resto])


def _print_index_runtime() -> None:
    from importlib.metadata import PackageNotFoundError, version
    from pathlib import Path

    db_path = cfg.db_path()
    if "://" not in db_path:
        db_path = str(Path(db_path).expanduser().resolve())
    print(f"  HOME proceso  {Path.home()}")
    print(f"  Home NOVUS    {'~' if os.environ.get('NOVUS_HOME') else cfg.account_home()}")
    print(f"  config dir    {cfg.USER_DIR}")
    print(f"  DB efectiva   {db_path}")

    for package in ("lancedb", "pylance"):
        try:
            installed = version(package)
        except PackageNotFoundError:
            installed = cli_value("no instalado")
        print(f"  {package:13} {installed}")
    try:
        dimension = novus_embeddings.resolve().dim
    except (ImportError, AttributeError, ValueError, OSError):
        dimension = int(os.environ.get("NOVUS_EMBED_DIM", "768"))
    print(f"  modelo/dim.   {cfg.embed_model()} ({dimension}d)")


def _live_coverage(project: str, branch: str) -> dict | None:
    """Read the DB once so status and its ETA quote the same live numbers."""
    import index_project as indexer

    try:
        table = indexer.lancedb.connect(cfg.db_path()).open_table("code_index")
        coverage = indexer.index_coverage(table, project, branch)
        dimension = table.schema.field("vector").type.list_size
    except (AttributeError, FileNotFoundError, OSError, RuntimeError, ValueError):
        return None
    return {"table": table, "coverage": coverage, "dimension": dimension}


def _print_live_coverage(project: str, branch: str, *, live: dict | None = None) -> None:
    import index_project as indexer

    if live is None:
        live = _live_coverage(project, branch)
    if live is None:
        print("  Cobertura del índice no disponible")
        return
    table, coverage, dimension = live["table"], live["coverage"], live["dimension"]
    print(f"  Snapshot LanceDB: {table.version}")
    print(f"  Evidencia estructural: {coverage['structural_files']} archivos publicados")
    for label, key in (("Código (archivos)", "code_files"), ("Código (chunks)", "code_chunks"),
                       ("INTENT (archivos)", "intent_files")):
        done, total = coverage[key]
        if key == "intent_files":
            # Only the selected core receives an LLM summary; the denominator
            # is all code files, so a raw 222/1149 looked like a failure.
            print(f"  {label}: {done}/{total} — solo núcleo seleccionado; "
                  "el resto se consulta por código")
        else:
            print(f"  {label}: {done}/{total}")
    if dimension != indexer.EMBED_DIM:
        print(f"  Dimensión incompatible: índice {dimension}d, configuración {indexer.EMBED_DIM}d")
    if "embedding_model" not in table.schema.names or table.count_rows(
        indexer.project_branch_filter(project, branch) + " AND embedding_model = ''"
    ):
        print("  Modelo del índice: hay registros heredados sin identificador de modelo.")


def _print_status() -> None:
    import shutil
    e = cfg.load_state(os.getcwd())
    def chain(items):
        return ", ".join(items) if items else "—"
    cuentas = sorted({k for k in {**cfg.read_env(cfg.ENV_FILE), **os.environ}
                      if re.fullmatch(r"OPENCODE_API_KEY(?:_\d+)?", k)})
    print("NOVUS RAG — configuración efectiva")
    print(f"  repo          {REPO}")
    print(f"  python        {cfg.python_exe()}")
    print(f"  config        {cfg.USER_CONFIG}{'' if os.path.exists(cfg.USER_CONFIG) else '  (no existe: valores por defecto)'}")
    print(f"  storage       {cfg.storage_uri()}")
    try:
        _emb = novus_embeddings.resolve()
        emb_url, emb_dim = _emb.base_url, _emb.dim
    except (ImportError, AttributeError, ValueError, OSError):
        emb_url = os.environ.get("NOVUS_EMBED_BASE_URL") or ""
        emb_dim = os.environ.get("NOVUS_EMBED_DIM", "?")
    local_emb = "localhost" in emb_url or "127.0.0.1" in emb_url
    print(f"  embeddings    {cfg.embed_model()}"
          + ("" if local_emb else f" vía {emb_url} ({emb_dim}d)"))
    print(f"  workspace     {cfg.workspace()}")
    print(f"  idioma        {cfg.output_language()}")
    _lang_status = _output_language_safe()
    _mem_on = _memory_enabled_safe()
    _engram_missing = _mem_on and shutil.which("engram") is None
    if _lang_status == "es":
        _mem_state = "activada" if _mem_on else "desactivada"
        _mem_warn = "; ⚠️ binario engram no encontrado" if _engram_missing else ""
        print(f"  memoria       {_mem_state} (Engram; [memory] enabled = true{_mem_warn})")
    else:
        _mem_state = "enabled" if _mem_on else "disabled"
        _mem_warn = "; ⚠️ engram binary not found" if _engram_missing else ""
        print(f"  memory        {_mem_state} (Engram; [memory] enabled = true{_mem_warn})")
    _legacy_msg = _legacy_sections_notice(os.getcwd(), _lang_status)
    if _legacy_msg:
        print(f"  {_legacy_msg}")
    print(f"  llm           {os.environ.get('NOVUS_LLM_PROVIDER') or 'openrouter'}: "
          f"{os.environ.get('NOVUS_LLM_MODEL') or '(sin modelo)'}"
          f" → {chain((os.environ.get('NOVUS_LLM_FALLBACK_MODELS') or '').split(','))}")
    if os.environ.get("NOVUS_LLM_BASE_URL"):
        print(f"  llm url       {os.environ['NOVUS_LLM_BASE_URL']} (api {os.environ.get('NOVUS_LLM_API', 'anthropic')})")
    if os.environ.get("NOVUS_SUMMARIZER_MODEL"):
        print(f"  summarizer    {os.environ['NOVUS_SUMMARIZER_MODEL']}")
    import qa_review
    fuera = (e.get("review") or {}).get("disable") or []
    print(f"  review        {'todas activas' if not fuera else 'desactivadas: ' + ', '.join(fuera)} ({len(qa_review.CHECKS)} checks)")
    _qt = cfg.query_timeout()
    print(f"  mcp           {cfg.mcp_transport()}, query_timeout "
          f"{'no deadline' if _qt is None else f'{_qt:g}s'}")
    if os.environ.get("NOVUS_MAX_CONCURRENT") or os.environ.get("NOVUS_CACHE_HIT_PAUSE_MS"):
        print(f"  servidor      max_concurrent {os.environ.get('NOVUS_MAX_CONCURRENT', 'libre')}, "
              f"cache_hit_pause_ms {os.environ.get('NOVUS_CACHE_HIT_PAUSE_MS', '0')}")
    extra = (e.get("pack") or {}).get("ignore_extra") or []
    if extra:
        print(f"  pack          +{len(extra)} exclusiones propias")
    faltan = [h for h in ("git",) if not shutil.which(h)] + ([] if _graphify() else ["graphify"])
    print(f"  herramientas  {'graphify y git presentes' if not faltan else 'FALTAN: ' + ', '.join(faltan)}")
    if "graphify" in faltan:
        print("                uv tool install graphifyy  (o: pipx install graphifyy; ./install.sh lo hace solo)")
    print(f"  claves        {cfg.ENV_FILE}"
          f"{f'  ({len(cuentas)} cuenta(s) de OpenCode)' if cuentas else ''}{'' if os.path.exists(cfg.ENV_FILE) else '  (no existe)'}")
    # Local telemetry of compliance with the RAG contract.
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
    """Projects, branches and chunks of the active database (novus_list.py)."""
    return subprocess.call([cfg.python_exe(), os.path.join(REPO, "novus_list.py")])


def cmd_status(a) -> int:
    from novus_banner import display as _banner
    _banner()
    _print_status()
    _print_index_runtime()
    # P7 — the project's indexing level (progressive + continuation): which
    # pillars are ready, how many summaries are missing and whether the background
    # process is still alive. The default name is the current folder's, like the
    # rest of the commands that operate on a project. Outside a git repo ALL known
    # states are listed: asking how the index is doing must not require being
    # inside the project.
    proyecto = getattr(a, "proyecto", None) or os.path.basename(os.getcwd())
    try:
        import index_project as _ip
    except (ImportError, OSError):
        return 0
    if os.path.isdir(".git"):
        rama = _require_branch()
        estado = _ip.read_index_state(proyecto, rama)
        if not estado:
            print(f"\n📊 [Index level] No progressive sync state for '{proyecto}' ({rama}).\n"
                  "    Run `novus-rag sync` there to get one (or it indexed before P7).")
            _print_live_coverage(proyecto, rama, live=_live_coverage(proyecto, rama))
            return 0
        vivo = _continuation_viva(proyecto, rama)
        live = _live_coverage(proyecto, rama)
        _print_index_state(estado, alive=vivo, live=live)
        _print_live_coverage(proyecto, rama, live=live)
        return 0
    estados = _ip.list_index_states()
    if not estados:
        print("\n📊 [Index level] No progressive sync states recorded yet.\n"
              "    Run `novus-rag sync` in a project to get one.")
        return 0
    for estado in estados:
        proyecto_estado, rama_estado = estado.get("project", ""), estado.get("branch", "")
        vivo = _continuation_viva(proyecto_estado, rama_estado)
        live = _live_coverage(proyecto_estado, rama_estado)
        _print_index_state(estado, alive=vivo, live=live)
        _print_live_coverage(proyecto_estado, rama_estado, live=live)
    return 0


def _phase_epoch(estado: dict) -> float:
    """When this phase began: persisted stamp, then the live process, then the state write.

    `updated_at` changes on every progress write, so it is never used as a
    start. Old states (no `phase_started_at`) with a running pid use the process
    start; states with neither cannot give an ETA.
    """
    started = estado.get("phase_started_at")
    if started:
        try:
            return datetime.fromisoformat(str(started)).timestamp()
        except (TypeError, ValueError) as exc:
            logging.getLogger(__name__).debug("Invalid phase start in index state: %s", exc)
    pid = estado.get("pid")
    if pid:
        try:
            out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)],
                                 capture_output=True, text=True, timeout=3, check=False,
                                 env={**os.environ, "LC_ALL": "C", "LANG": "C", "TZ": "UTC"})
            line = (out.stdout or "").strip()
            if line:
                # Same C/UTC pin as the state's identity token: locale, TZ and
                # DST must not change the ETA between the CLI and the MCP server.
                return datetime.strptime(line, "%a %b %d %H:%M:%S %Y").replace(
                    tzinfo=UTC).timestamp()
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            logging.getLogger(__name__).debug("Could not read the indexing process start: %s", exc)
    return 0.0


def _index_eta(estado: dict, live: dict | None = None) -> str:
    """Estimated time left for a running index, from observed progress.

    Uses the same estimator as the indexing bar. The state written by the
    continuation is preferred; states created before progress was persisted fall
    back to the live INTENT coverage already shown by `status`. With no start
    timestamp or no samples, it returns '' — never a fabricated ETA.
    """
    epoch = _phase_epoch(estado)
    if not epoch:
        return ""
    res = (estado.get("pillars") or {}).get("summaries") or {}
    state_done = state_total = 0
    if isinstance(res, dict) and res.get("status") in ("running", "partial"):
        try:
            state_done, state_total = int(res.get("done") or 0), int(res.get("total") or 0)
        except (TypeError, ValueError) as exc:
            logging.getLogger(__name__).debug("Invalid summary progress in index state: %s", exc)
    candidates = []
    if state_done > 0 and state_total > 0:
        candidates.append((state_done, state_total))
    elif live and state_total > 0:
        # States written before the continuation persisted progress have a
        # total but no done. Count the live summaries against that total; using
        # all code files as the denominator would promise 1149 INTENT rows
        # when only the selected core (~250) is ever summarized.
        candidates.append((live["coverage"]["intent_files"][0], state_total))
    try:
        import index_project as _ip
        for done, total in candidates:
            estimate = _ip.estimate_eta(int(done or 0), int(total or 0), epoch)
            if estimate:
                return estimate
    except (ImportError, OSError, TypeError, ValueError):
        return ""
    return ""


def _print_index_state(estado: dict, *, alive: bool, live: dict | None = None) -> None:
    """P7 — the indexing level of ONE state (project+branch)."""
    pillar = estado.get("pillars", {})
    proyecto = estado.get("project", "?")
    rama = estado.get("branch", "?")
    actualizado = estado.get("updated_at", "?")
    fase = estado.get("phase", "?")
    print(f"\n📊 [Index level] {proyecto} | branch {rama} | state: {fase} "
          f"| updated {str(actualizado)[:19]}")
    # READY vs COMPLETE: "ready" means the structural index is queryable and
    # embeddings/summaries continue in the background.
    if fase == "done":
        print("  🚦 Milestone: completo — todo queryable.")
    elif fase in ("ready", "background", "llm-continuation"):
        print("  🚦 Milestone: listo para programar — el resto continúa en segundo plano.")
    else:
        print(f"  🚦 Milestone: {fase}")
    sem = pillar.get("semantic") if isinstance(pillar.get("semantic"), dict) else {}
    if sem:
        total = int(sem.get("total") or 0)
        done = int(sem.get("done") or 0)
        pct = int(sem.get("pct") or (round(done * 100 / total) if total else 100))
        print(f"  🧠 Cobertura del último checkpoint: {pct}% ({done}/{total} chunks vectorizados)")
    struct = pillar.get("structural", {}).get("status", "unknown")
    res = pillar.get("summaries", {})
    print(f"  🧱 Structural (AST, schema, business): {struct}")
    if "done" in res or "total" in res:
        print(f"  📝 Summaries: {res.get('done', '?')}/{res.get('total', '?')} — {res.get('status', 'unknown')}")
    else:
        print(f"  📝 Summaries: {res.get('status', 'unknown')}")
    print(f"  🕸️  Graph: {pillar.get('graph', {}).get('status', 'unknown')}")
    print(f"  📐 Conventions: {pillar.get('conventions', {}).get('status', 'unknown')}")
    if estado.get("pid") is not None:
        # The recorded pid+token is authoritative: a global `pgrep` match (the
        # `alive` argument) may belong to a continuation of another project and
        # must never turn this state's STOPPED process into a "RUNNING" claim.
        try:
            import index_project as _ip
            vivo = _ip.state_process_alive(estado)
        except (ImportError, OSError):
            vivo = False
    else:
        vivo = alive                      # legacy state: process list is the only signal
    if vivo:
        print("  ⏳ Background indexing: RUNNING — the index completes on its own.")
        eta = _index_eta(estado, live)
        print(f"  ⏳ ETA estimado: ~{eta}" if eta else
              "  ⏳ ETA estimado: calculando… (aún sin muestras suficientes)")
    elif estado.get("phase") in ("background", "llm-continuation"):
        print("  ⚠️ Background indexing STOPPED before finishing. Resume it from this "
              "project with `novus-rag update` (it continues, it does not restart).")
    elif fase == "degraded":
        print("  ⚠️ Enrichment paused or partial. Published evidence is still available. "
              "Run `novus-rag update` from this project to resume.")
    elif estado.get("phase") == "done":
        print("  ✅ Index complete — everything queryable.")


def _continuation_viva(proyecto: str, rama: str, estado: dict | None = None) -> bool:
    """P7 — is THIS project's continuation (LLM phase) still running?

    A global `pgrep` can match another project's continuation, so when the state
    recorded a pid its identity (pid + token) decides. The process list stays as
    the fallback for legacy states that never persisted a pid.
    """
    if estado is None:
        try:
            import index_project as _ip
            estado = _ip.read_index_state(proyecto, rama)
        except (ImportError, OSError):
            estado = {}
    if estado and estado.get("pid") is not None:
        try:
            import index_project as _ip
            return _ip.state_process_alive(estado)
        except (ImportError, OSError):
            return False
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
    """Regression suite: needs a source checkout, pytest is not a release dependency."""
    install_hint = ("Ejecútalo desde un checkout con las fuentes: uv sync --extra dev && uv run novus-rag eval "
                    "(o: pip install -e '.[dev]' && novus-rag eval)")
    test_dir = os.path.join(REPO, "test")
    local_cases = os.path.join(test_dir, "eval_local_cases.py")
    if not os.path.isdir(test_dir) or not os.path.isfile(local_cases):
        print("❌ novus-rag eval necesita un checkout con las fuentes: el wheel no incluye test/.")
        print(f"   {install_hint}")
        return 2
    if subprocess.run([cfg.python_exe(), "-m", "pytest", "--version"],
                      capture_output=True, text=True, check=False).returncode != 0:
        print("❌ novus-rag eval necesita pytest (extra dev), que no es dependencia de release.")
        print(f"   {install_hint}")
        return 2
    rc = 0
    for args in (["-m", "pytest", "-q", test_dir],
                 [local_cases]):
        print("\n▶", " ".join(os.path.basename(x) for x in args))
        rc |= subprocess.call([cfg.python_exe(), *args], cwd=REPO)
    print("\n✅ Sin regresiones." if rc == 0 else "\n❌ Hay fallos: no des el cambio por bueno.")
    return rc


# Where each client keeps its MCP servers (JSON clients share the `mcpServers` shape).
_JSON_MCP = {
    "cursor": "~/.cursor/mcp.json",
    "antigravity": "~/.gemini/antigravity/mcp_config.json (Antigravity → MCP → Manage → View raw config)",
    "gemini": "~/.gemini/settings.json",
    "claude-desktop": "~/Library/Application Support/Claude/claude_desktop_config.json",
    "pi": "~/.pi/agent/mcp.json",
}
CLIENTES_MCP = ("claude", "codex", "opencode", *_JSON_MCP)


def _output_language_safe() -> str:
    """Configured output language, tolerating minimal cfg stubs in tests."""
    try:
        fn = getattr(cfg, "output_language", None)
        lang = fn() if callable(fn) else "en"
        return "es" if str(lang).lower() == "es" else "en"
    except Exception:  # noqa: BLE001 - display must never abort a command
        return "en"


def _memory_enabled_safe() -> bool:
    """Engram state: absent attribute/method means disabled by default."""
    try:
        value = getattr(cfg, "memory_enabled", None)
        if callable(value):
            value = value()
        return bool(value) if value is not None else False
    except Exception:  # noqa: BLE001 - informational only
        return False


def _ignored_legacy_sections_safe(project_dir: str | None = None) -> list[str]:
    """Retired config sections present in the loaded layers (read-only); [] on stubs."""
    try:
        fn = getattr(cfg, "ignored_legacy_sections", None)
        value = fn(project_dir) if callable(fn) else []
        return [str(x) for x in (value or [])]
    except Exception:  # noqa: BLE001 - informational only
        return []


def _legacy_sections_notice(project_dir: str | None = None, lang: str | None = None) -> str:
    """Visible ES/EN notice for ignored legacy sections, or '' when none exist."""
    sections = _ignored_legacy_sections_safe(project_dir)
    if not sections:
        return ""
    names = ", ".join(f"[{s}]" for s in sections)
    lang = lang or _output_language_safe()
    if lang == "es":
        return (f"⚠️ Secciones obsoletas ignoradas: {names} "
                "(ya no se usan; puedes eliminarlas de la configuración).")
    return (f"⚠️ Obsolete sections ignored: {names} "
            "(no longer used; you can remove them from the config).")


def _memory_disabled_cli_message(lang: str | None = None) -> str:
    """Explicit ES/EN notice for `novus-rag memory` when memory is opt-in disabled."""
    lang = lang or _output_language_safe()
    if lang == "es":
        return ("⚠️ Memoria desactivada: Engram está desactivado "
                "([memory] enabled = true para activarlo).")
    return ("⚠️ Memory disabled: Engram is disabled "
            "([memory] enabled = true to enable it).")


def _skill_home(a=None) -> Path | None:
    """Base home for client skill paths: --home, isolated NOVUS_HOME, account home, then Path.home()."""
    explicit = getattr(a, "home", None) if a is not None else None
    if explicit:
        return Path(explicit)
    novus_home = os.environ.get("NOVUS_HOME")
    if novus_home:
        candidate = Path(novus_home)
        if candidate.name == ".novus-rag":
            return candidate.parent
    value = None
    try:
        account = getattr(cfg, "account_home", None)
        if callable(account):
            value = account()
    except Exception:  # noqa: BLE001 - fall back to Path.home()
        value = None
    if value:
        return Path(value)
    try:
        return Path.home()
    except Exception:  # noqa: BLE001 - no home available: degrade to fallback notice
        return None


def _skill_fallback_notice(client, lang: str | None = None, detail: str | None = None) -> None:
    """Brief ES/EN notice: the MCP keeps working through novus_rag_contract()."""
    lang = lang or _output_language_safe()
    if lang == "es":
        msg = (f"ℹ️ Skill no instalada para {client}: el MCP sigue funcionando con el "
               "respaldo novus_rag_contract().")
    else:
        msg = (f"ℹ️ Skill not installed for {client}: the MCP still works with the "
               "novus_rag_contract() fallback.")
    if detail:
        msg += f" ({detail})"
    print(msg)


def _save_skill_pref_safe(enabled: bool, client=None) -> bool:
    """Persist the skill preference; never raises on minimal cfg stubs."""
    save_fn = getattr(cfg, "save_skill_preference", None)
    if not callable(save_fn):
        return False
    try:
        save_fn(enabled, client) if client is not None else save_fn(enabled)
        return True
    except Exception:  # noqa: BLE001 - preference problem must not abort the command
        return False


def _print_skill_summary(*, heading: bool = False) -> None:
    """Read-only ES/EN skill state for every compatible client (init and doctor)."""
    lang = _output_language_safe()
    try:
        import novus_setup
        import novus_skill
        import novus_skill_clients as clients
    except Exception as exc:  # noqa: BLE001 - degrade to a brief notice
        _skill_fallback_notice("clients", lang, str(exc))
        return
    try:
        source = novus_skill.skill_root()
    except Exception as exc:  # noqa: BLE001 - degrade without raising
        _skill_fallback_notice("clients", lang, str(exc))
        return
    home = _skill_home(None)
    if home is None:
        _skill_fallback_notice("clients", lang)
        return
    if heading:
        print("Skill novus-rag por cliente:" if lang == "es" else "novus-rag skill per client:")
    memory = _memory_enabled_safe()
    pref_fn = getattr(cfg, "skill_preference", None)
    for client in getattr(clients, "KNOWN_CLIENTS", ("codex", "claude", "opencode")):
        try:
            enabled = bool(pref_fn(client)) if callable(pref_fn) else False
            res = clients.skill_status(
                client, home, source, enabled=enabled, install=False,
                inspect_fn=novus_setup.inspect_skill,
                install_fn=novus_setup.install_skill, env=os.environ)
            print(clients.format_skill_status(res, lang=lang, memory_enabled=memory))
        except Exception as exc:  # noqa: BLE001 - one client failing never aborts the rest
            _skill_fallback_notice(client, lang, str(exc))


def _mcp_skill_delivery(a, client: str) -> None:
    """Skill delivery for mcp-config: install by default, honor --no-skill, never raise."""
    lang = _output_language_safe()
    try:
        import novus_setup
        import novus_skill
        import novus_skill_clients as clients
    except Exception as exc:  # noqa: BLE001 - degrade to a brief notice
        _skill_fallback_notice(client, lang, str(exc))
        return
    known = getattr(clients, "KNOWN_CLIENTS", ())
    if client not in known:
        _skill_fallback_notice(client, lang)
        return
    no_skill = bool(getattr(a, "no_skill", False))
    if no_skill:
        _save_skill_pref_safe(False, client)
    pref_fn = getattr(cfg, "skill_preference", None)
    if not callable(pref_fn):
        _skill_fallback_notice(client, lang)
        return
    try:
        enabled = bool(pref_fn(client)) and not no_skill
    except Exception:  # noqa: BLE001 - unreadable preference means disabled
        enabled = False
    try:
        source = novus_skill.skill_root()
    except Exception as exc:  # noqa: BLE001 - degrade without raising
        _skill_fallback_notice(client, lang, str(exc))
        return
    home = _skill_home(a)
    if home is None:
        _skill_fallback_notice(client, lang)
        return
    try:
        res = clients.skill_status(
            client, home, source, enabled=enabled, install=enabled,
            inspect_fn=novus_setup.inspect_skill,
            install_fn=novus_setup.install_skill, env=os.environ)
        print(clients.format_skill_status(res, lang=lang, memory_enabled=_memory_enabled_safe()))
    except Exception as exc:  # noqa: BLE001 - never changes the command's exit code
        _skill_fallback_notice(client, lang, str(exc))


def cmd_mcp_config(a) -> int:
    """How to register the MCP in each client. With --home (a second account run with another HOME),
    the server is told your real HOME so it finds ~/.novus, your index and Engram."""
    py, srv = cfg.python_exe(), os.path.join(REPO, "novus_mcp.py")
    env = {"HOME": cfg.account_home()} if getattr(a, "home", None) else {}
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
        srv_cfg = {"type": "local", "protocol": "legacy", "command": [py, "-u", srv], **({"environment": env} if env else {})}
        print(json.dumps({"mcp": {"servers": {"novus-rag": srv_cfg}}}, indent=2))
    elif cli in _JSON_MCP:
        print(f"# {_JSON_MCP[cli]}", file=sys.stderr)
        srv_cfg = {"command": py, "args": ["-u", srv], **({"env": env} if env else {})}
        print(json.dumps({"mcpServers": {"novus-rag": srv_cfg}}, indent=2))
    else:
        print("clients: " + " | ".join(CLIENTES_MCP))
        return 2
    if getattr(a, "home", None):
        print(f"\n# Run this with that account's HOME ({a.home}) so it lands in its own config.", file=sys.stderr)
    if cli in _JSON_MCP:
        import contextlib
        with contextlib.redirect_stdout(sys.stderr):
            _mcp_skill_delivery(a, cli)
    else:
        _mcp_skill_delivery(a, cli)
    return 0


def cmd_skill_install(a) -> dict:
    """`novus-rag skill install --to <destino>`: install the bundled skill into the exact
    destination directory (no subdirectory added, no preferences or any other route written).
    Returns the result dict: `installed` / `unchanged` on success, `custom` / `outdated` /
    `unavailable` / `missing` on error (nothing overwritten), plus `path`, `version` and
    `reason`. `outdated` means the installed copy is too old to be updated in place without
    overwriting it: the old copy and its backup stay as they are and installing elsewhere is
    the way forward (exit code 2, it did not install)."""
    es = cfg.output_language() == "es"
    destino = str(getattr(a, "to", "") or "")
    if not destino.strip():
        print("Falta el destino: usa --to <destino>." if es else "Missing destination: use --to <destino>.",
              file=sys.stderr)
        return {"status": "missing", "path": None, "version": None, "reason": "--to <destino>"}
    try:
        from novus_setup import install_skill
        from novus_skill import skill_root
    except Exception as e:  # noqa: BLE001 - a clear message, never a traceback
        print(f"⛔ Skill no disponible: {e}" if es else f"⛔ Skill unavailable: {e}", file=sys.stderr)
        return {"status": "unavailable", "path": None, "version": None, "reason": str(e)}
    try:
        source = skill_root()
    except Exception as e:  # noqa: BLE001 - access problem: message, never a traceback
        print(f"⛔ Sin acceso a la raíz del skill: {e}" if es else f"⛔ No access to the skill root: {e}",
              file=sys.stderr)
        return {"status": "unavailable", "path": None, "version": None, "reason": str(e)}
    if not source:
        print("⛔ No se encontró el skill de origen." if es else "⛔ Source skill not found.", file=sys.stderr)
        return {"status": "missing", "path": None, "version": None, "reason": "skill_root()"}
    try:
        res = install_skill(destination=Path(destino), source=source)   # the exact destination
    except Exception as e:  # noqa: BLE001 - access problem: message, never a traceback
        print(f"⛔ No se pudo instalar en {destino}: {e}" if es else f"⛔ Could not install into {destino}: {e}",
              file=sys.stderr)
        return {"status": "unavailable", "path": destino, "version": None, "reason": str(e)}
    if not isinstance(res, dict):
        print("⛔ install_skill no devolvió el resultado esperado." if es
              else "⛔ install_skill returned an unexpected result.", file=sys.stderr)
        return {"status": "unavailable", "path": destino, "version": None,
                "reason": f"install_skill -> {type(res).__name__}"}
    salida = {"status": res.get("status"), "path": res.get("path") or destino,
              "version": res.get("version"), "reason": res.get("reason")}
    if salida["status"] not in ("installed", "unchanged", "custom", "outdated", "unavailable", "missing"):
        salida = {**salida, "status": "unavailable",
                  "reason": salida["reason"] or f"status={salida['status']!r}"}
    estado, p, ver = salida["status"], salida["path"], salida["version"]
    motivo = str(salida["reason"] or estado)
    extra = f" · v{ver}" if ver else ""
    if estado == "installed":
        print(f"✅ Skill instalado en {p}{extra}" if es else f"✅ Skill installed at {p}{extra}")
    elif estado == "unchanged":
        print(f"ℹ️ El skill ya estaba instalado en {p}{extra}" if es
              else f"ℹ️ Skill already installed at {p}{extra}")
    elif estado == "custom":
        print(f"⛔ {p} ya tiene contenido propio: no se sobrescribe. ({motivo})" if es
              else f"⛔ {p} already has its own content: nothing overwritten. ({motivo})", file=sys.stderr)
    elif estado == "outdated":
        # Not an install: the old copy stays intact with its backup, nothing is overwritten.
        # `motivo` is installer text and Spanish-only, so the English branch never interpolates it.
        destino_nuevo = "novus-rag skill install --to <carpeta-nueva>"
        if es:
            print(f"⚠️ El skill de {p}{extra} está desactualizado ({motivo}). No se sobrescribe: "
                  f"la copia antigua quedó intacta y su respaldo, conservado. Exporta la versión nueva "
                  f"a otra carpeta con `{destino_nuevo}`. Mientras tanto, novus_rag_contract() sigue disponible.",
                  file=sys.stderr)
        else:
            print(f"⚠️ Skill at {p}{extra} is outdated. Nothing was overwritten: your old copy is intact "
                  f"and its backup kept. Export the new version to a separate folder with "
                  f"`novus-rag skill install --to <new-folder>`. Meanwhile novus_rag_contract() stays available.",
                  file=sys.stderr)
    elif estado == "missing":
        print(f"⛔ No se encontró el skill: {motivo}" if es else f"⛔ Skill not found: {motivo}",
              file=sys.stderr)
    else:   # unavailable
        print(f"⛔ No se pudo instalar el skill: {motivo}" if es else f"⛔ Skill could not be installed: {motivo}",
              file=sys.stderr)
    return salida


_TEMPLATE = '''# NOVUS RAG — user configuration. Everything is optional: without this file the defaults apply.
# Precedence: environment variables > project .novus-rag.toml > this file > defaults.

[storage]
uri = "file://~/.novus_rag_db"      # local vector database

[embeddings]
provider = "opencode"                     # provider: opencode | nomic-local | openrouter
# opencode = Gemini 3072d (recommended) · nomic-local = free/offline Ollama 768d
# openrouter = text-embedding-3-small 1536d
# A named provider owns base_url, model and dim. Advanced overrides:
# NOVUS_EMBED_MODEL_OVERRIDE, NOVUS_EMBED_BASE_URL_OVERRIDE, NOVUS_EMBED_DIM_OVERRIDE.

[llm]
provider = "opencode"                     # OpenCode (keys OPENCODE_API_KEY_N in ~/.novus-rag/.env)
model = "opencode-go/hy4-flash"           # paid-only default: primary
fallback_models = ["opencode-go/deepseek-v4.1-flash"]   # paid-only fallback
# primary_timeout = 240                  # OPT-IN per-attempt deadline; absent = no deadline
# provider = ""  base_url = "http://127.0.0.1:4000"   # or one URL: FCC, LiteLLM, Ollama, OpenAI...
# api = "anthropic"                                   # what that URL speaks: "anthropic" | "openai"
# Without provider: defaults to "opencode". "openrouter" or "endpoint" (base_url) for paid.
# Paid-only chain: hy4-flash -> deepseek-v4.1-flash. No free model in defaults.
# KEYS never go in this file: environment or ~/.novus-rag/.env.

[mcp]
transport = "stdio"
# query_timeout = 600                   # OPT-IN whole-query deadline; absent = no deadline

[workspace]
name = "default"

[output]
language = "en"                     # "en" | "es"

[memory]
enabled = false                     # opt-in Engram project memory (remember/forget/project_memory)

[pack]
ignore_extra = []                   # your own exclusions, on top of the repo defaults
'''


def cmd_restart(a) -> int:
    """Stops the MCP; the client restarts it on the next query. With --cliente PID, only that
    client's child (concurrent sessions: do not kill the MCP of the session next door)."""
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


def _cache_files() -> list[str]:
    """Caches of the ACTIVE embeddings path (not the index)."""
    import glob
    sufijo = "" if cfg.embed_slug() == "text-embedding-3-small" else f"_{cfg.embed_slug()}"
    nombres = [f"~/.novus_indexer_embed_cache{sufijo}.sqlite3*", f"~/.novus_indexer_embed_cache{sufijo}.json",
               f"~/.novus_embed_cache{sufijo}.json",
               "~/.novus_summarizer_cache.json", "~/.novus_mcp.log", cfg.hashes_path(),
               "~/.novus-rag/cache/guides/*.json"]
    out = []
    for n in nombres:
        out += glob.glob(cfg.expand_data_path(n))
    return sorted(set(out))


def cmd_clean_cache(_a) -> int:
    cmd_restart(argparse.Namespace(cliente=None))
    borrados = 0
    for f in _cache_files():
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
    """DESTRUCTIVE: removes the ACTIVE vector database and its caches. Everything must be reindexed afterwards."""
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
    for f in _cache_files():
        os.remove(f)
    print(f"🗑️ Base {db} y caches eliminados. Indexa de nuevo con `novus-rag sync` en cada proyecto.")
    return 0


def cmd_help(_a=None) -> int:
    sys.stdout.flush()
    return subprocess.call([cfg.python_exe(), os.path.join(REPO, "novus_help.py")])


def cmd_init(a) -> int:
    """Interactive assistant (language, provider, keys, embeddings, workspace). Without an
    interactive terminal or with --defaults: writes the commented template if it does not exist."""
    import novus_setup
    if getattr(a, "no_skill", False):
        _save_skill_pref_safe(False)
    if not getattr(a, "defaults", False) and sys.stdin.isatty():
        novus_setup.assistant(interactivo=True)
        _print_skill_summary(heading=True)
        return 0
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    if os.path.exists(cfg.USER_CONFIG):
        print(f"Ya existe {cfg.USER_CONFIG}: no se toca.")
        _print_skill_summary(heading=True)
        return 0
    # No TTY/--defaults: keep the commented template, but do not hard-code a
    # provider the machine cannot use. With an OpenCode key it keeps the
    # recommended Gemini default; without one it writes the free nomic profile.
    provider = novus_embeddings.resolve().provider
    if provider not in ("opencode", "nomic-local", "openrouter"):
        provider = "nomic-local"
    template = _TEMPLATE.replace('provider = "opencode"',
                                 f'provider = "{provider}"', 1)
    with open(cfg.USER_CONFIG, "w") as f:
        f.write(template)
    print(f"✅ Creado {cfg.USER_CONFIG}")
    _print_skill_summary(heading=True)
    return 0


def cmd_config(a) -> int:
    """novus-rag config [show] | get section.key | set section.key value | --exclude PATH | --remove PATH"""
    anadir = getattr(a, "exclude", None)
    quitar = getattr(a, "remove", None)
    if anadir and quitar:
        print("uso: novus-rag config --exclude RUTA | novus-rag config --remove RUTA (uno a la vez)")
        return 2
    if anadir or quitar:
        try:
            res = (excludes.apply_exclude if anadir else excludes.remove_exclude)(
                anadir or quitar, ".")
        except (OSError, ValueError) as exc:
            print(f"❌ No se pudo actualizar ./{cfg.PROJECT_CONFIG_NAME}: {exc}")
            return 1
        verbo = "Añadido" if anadir else "Eliminado"
        destino = f"./{cfg.PROJECT_CONFIG_NAME}"
        print(f"✅ {verbo} \"{res['pattern']}\" {'a' if anadir else 'de'} [index] exclude en {destino}")
        if not res["changed"]:
            print("   (no había nada que cambiar: ya estaba en el estado pedido)")
        return 0
    import novus_setup
    if a.accion in (None, "show"):
        if os.path.exists(cfg.USER_CONFIG):
            with open(cfg.USER_CONFIG, encoding="utf-8") as _fh:
                print(_fh.read())
        else:
            print(f"(no existe {cfg.USER_CONFIG}: `novus-rag init`)")
        _legacy_notice = _legacy_sections_notice(os.getcwd())
        if _legacy_notice:
            print(_legacy_notice)
        return 0
    if a.accion == "get" and a.clave:
        v = novus_setup.config_get(a.clave)
        print(v if v is not None else "")
        return 0
    if a.accion == "set" and a.clave and a.valor is not None:
        novus_setup.config_set(a.clave, a.valor)
        print(f"✅ {a.clave} = {novus_setup.config_get(a.clave)}")
        return 0
    print("uso: novus-rag config [show] | get seccion.clave | set seccion.clave valor"
          " | --exclude RUTA | --remove RUTA")
    return 2


def _warn_no_model(exc) -> int:
    print(f"🚫 No model available right now: {type(exc).__name__}\n"
          "   Check the provider status and configuration, then retry.",
          file=sys.stderr)
    return 1


def _print_markdown(salida: str) -> int:
    """In a terminal: Markdown with color and a pager; in a pipe: plain text."""
    if sys.stdout.isatty():
        try:                                    # in a terminal: Markdown with color and a pager
            from rich.console import Console
            from rich.markdown import Markdown
            con = Console()
            with con.pager(styles=True):
                con.print(Markdown(salida, code_theme="monokai"))
            return 0
        except (ImportError, RuntimeError, OSError, ValueError) as exc:
            # rich missing or the user left the pager: plain output, but still logged
            print(f"ℹ️ salida plana (sin pager: {exc})", file=sys.stderr)
    sys.stdout.write(salida if salida.endswith("\n") else salida + "\n")
    return 0


def cmd_task(a) -> int:
    """The implementation guide an agent gets over MCP (`analyze_implementation_task`), from the terminal."""
    import asyncio
    import contextlib
    import io
    proyectos = [x.strip() for x in (a.projects or "").split(",") if x.strip()] or None
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        import novus_mcp  # loads the index and the clients without dirtying the output
        # An already cached guide needs no model: it answers even with the chain down.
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
    return _print_markdown(salida)


def _git_diff_inflight(limit: int = 6000) -> str:
    """The UNCOMMITTED changes of the current project (working tree + staged), bounded.
    '' outside a git repo or with no changes."""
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
    """Technical variant of the question for a SECOND semantic search: a vague
    question loses the detail that a sharp one finds (measured Nov 30: the quota
    logic of core/ai.py only showed up with the concrete question). None if the
    cheap model does not answer — the caller falls back to the single search.

    NO internal Novus deadline: the helper awaits the configured model until it
    answers, fails on its own or is cancelled. Only an explicit user deadline
    (``query_timeout``) bounds it, as in the MCP query path.
    """
    import llm
    import novus_deadlines
    import novus_mcp
    try:
        r = await llm.complete(
            "Reformula esta pregunta sobre un proyecto de software en UNA sola frase, "
            "mezclando vocabulario tecnico y de negocio (sin inventar nombres de codigo):\n"
            + pregunta,
            max_tokens=80, timeout=novus_deadlines.query_timeout(),
            openrouter=novus_mcp._triage_client,
            openrouter_model=novus_mcp.TRIAGE_MODEL, openrouter_temperature=0.0)
        variante = (r.text or "").strip().strip('"')
        return variante if variante and variante.lower() != pregunta.lower() else None
    except (llm.LLMUnavailableError, TimeoutError, OSError, ValueError):
        return None


_PATH_STOP = {
    "controller", "controllers", "service", "services", "action", "actions",
    "request", "requests", "command", "commands", "handler", "handlers",
    "model", "models", "repository", "repositories", "resource", "resources",
    "api", "http", "app", "src", "core", "context", "domain", "application",
    "infrastructure", "get", "all", "index", "show", "edit", "new", "main",
    "php", "test", "tests", "vue", "js", "ts",
}

# "Cite file:line" asks for evidence; it is not a file identifier. Strip only
# that literal instruction before tokenizing, so genuine file/line domain,
# alias and path terms still take part in the boost.
_CITATION_INSTRUCTION = re.compile(r"\bfile\s*:\s*line\b", re.IGNORECASE)

_PATH_ACTION_SYNONYMS = {
    "store": {"store"}, "stored": {"store"}, "stores": {"store"},
    "save": {"store", "save"}, "saved": {"store", "save"},
    "download": {"download"}, "downloads": {"download"}, "downloaded": {"download"},
    "list": {"list"}, "listed": {"list"}, "listing": {"list"},
    "update": {"update"}, "updated": {"update"}, "updates": {"update"},
    "attach": {"attach"}, "attached": {"attach"},
    "detach": {"detach"}, "detached": {"detach"},
    "create": {"create", "store"}, "created": {"create", "store"},
    "delete": {"delete", "destroy"}, "deleted": {"delete", "destroy"},
    "export": {"export"}, "exported": {"export"},
    "print": {"print"}, "printed": {"print"},
    "calculate": {"calculate"}, "calculated": {"calculate"},
    "validate": {"validate"}, "validated": {"validate"}, "validation": {"validate"},
}


def _identifier_tokens(value: str) -> set[str]:
    """camelCase/snake_case words, with cheap singular/plural variants."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value or "")
    spaced = re.sub(r"[^A-Za-z0-9]+", " ", spaced)
    words = {word.lower() for word in spaced.split()
             if len(word) >= 3 and word.lower() not in _PATH_STOP}
    variants = set(words)
    for word in words:
        if word.endswith("s") and len(word) > 3:
            variants.add(word[:-1])
        else:
            variants.add(word + "s")
    return variants


def _path_bonus(task: str, rows: dict, scores: dict, alpha: float) -> None:
    """Small boost when the file name repeats the action/noun of the question.

    It is deliberately additive and capped: the full reranker that reordered the
    whole candidate list did worse. This only nudges files whose own name
    already says ``StoreComment``, ``DownloadPaymentFile`` or ``RecordBalance``.
    """
    if alpha <= 0:
        return
    raw = _identifier_tokens(_CITATION_INSTRUCTION.sub(" ", task or ""))
    query = set(raw)
    for word in list(query):
        query |= _PATH_ACTION_SYNONYMS.get(word, set())
    write_actions = {"update", "updated", "create", "created", "delete",
                     "deleted", "store", "stored", "attach", "attached",
                     "detach", "detached"}
    list_actions = {"list", "listed", "listing"}
    for key in scores:
        path = rows[key].get("path") or ""
        name = os.path.splitext(os.path.basename(path))[0]
        matched = _identifier_tokens(name) & query
        bonus = alpha * min(len(matched), 3)
        lowered = name.lower()
        # The write path lives in the command handler; the event/model are its
        # consequences, not the place that performs the update.
        if raw & write_actions and "commandhandler" in lowered:
            bonus += alpha
        # "where are X listed?" belongs to GetAllX / ListX / XIndex.
        if raw & list_actions and ("getall" in lowered or lowered.endswith("index")):
            bonus += alpha
        if bonus:
            scores[key] += bonus


def query_is_route(task: str) -> bool:
    """True for questions that already carry an HTTP verb or a path.

    Those queries identify the target exactly; expanding them with Spanish
    vocabulary only dilutes the route. Observed:
    48/50 with plain routes vs 39/50 with glossary expansion.
    """
    return bool(re.search(r"\b(GET|POST|PUT|PATCH|DELETE)\b|/", task, re.IGNORECASE))


def _rrf_code_weight(task: str) -> float:
    """Boost code/contract rows in the RRF fusion for route queries.

    Set NOVUS_RRF_CODE_WEIGHT=1 to restore the old equal-weight fusion.
    """
    explicit = os.getenv("NOVUS_RRF_CODE_WEIGHT", "").strip()
    if explicit:
        try:
            return max(0.0, float(explicit))
        except ValueError:
            print(f"⚠️ NOVUS_RRF_CODE_WEIGHT={explicit!r} is not a number; using the default",
                  file=sys.stderr)
    if query_is_route(task):
        return 2.0
    return 1.0


async def _ask_candidates(table, task: str, where: str, *, rephrase: bool = True) -> list[dict]:
    import asyncio

    import novus_mcp

    paths = list(dict.fromkeys(re.findall(
        r"(?<![\w/])(?:[\w.-]+/)+[\w.-]+\.[A-Za-z0-9]+", task)))
    exact = []
    if paths:
        names = ", ".join(f"'{path}'" for path in paths)
        exact = await asyncio.to_thread(
            lambda: table.search().where(f"({where}) AND path IN ({names}) "
                                         "AND type IN ('code', 'contract')")
            .limit(40).to_list())
        if exact:
            return exact

    search_task = task
    if (os.getenv("NOVUS_QUERY_GLOSSARY", "").lower() in ("1", "true", "yes")
            and not query_is_route(task)):
        import novus_glossary
        _projects = set(re.findall(r"project\s*=\s*'([^']+)'", where))
        # A project-specific glossary is valid only for a single owner.
        _project = next(iter(_projects)) if len(_projects) == 1 else None
        search_task = novus_glossary.query_expand(task, project=_project)
    variant = await _rephrase(task) if rephrase else None
    # The glossary is a lexical bridge: appending English code terms to a
    # Spanish question changes its embedding and drifts the vector leg. FTS and
    # the path boost use the expanded text; the embedder keeps the original.
    queries = [(search_task, task)]
    if variant and variant != search_task:
        queries.append((variant, variant))
    scores: dict[tuple, float] = {}
    rows: dict[tuple, dict] = {}
    for fts_query, vector_query in queries:
        fts = await novus_mcp._fts_lancedb(table, fts_query, where, 40)
        vectors = []
        if os.getenv("NOVUS_RETRIEVAL_VECTOR_LAYER") != "none":
            try:
                embedding, _ = await novus_mcp.get_embedding_async(vector_query)
                vectors = await novus_mcp._search_lancedb(table, embedding, where, 40)
            except novus_embeddings.EmbeddingDimensionError:
                raise
            except (RuntimeError, OSError, ValueError):
                if not fts:
                    raise
        for hits in (fts, vectors):
            for rank, row in enumerate(hits, 1):
                key = (row.get("project"), row.get("branch"), row.get("path"), row.get("text"))
                rows[key] = row
                scores[key] = scores.get(key, 0.0) + 1 / (60 + rank)
    _weight = _rrf_code_weight(task)
    if _weight != 1.0:
        for _key in scores:
            if rows[_key].get("type") in ("code", "contract"):
                scores[_key] *= _weight
    # Each retrieval contribution adds 1/(60+rank). rephrase=False fuses 2
    # contributions (FTS + vector from one query), so a row can reach 2/61;
    # rephrase=True adds a rephrased query and can reach 4/61. At 2x a summary
    # found by a single contribution (1/61 * 2) cannot outrank a code/contract
    # row backed by the two contributions of one query (2/61). Measured with
    # rephrase=False on bench/real_retrieval_bench.py: 3x dropped R@1 from
    # 10/10 to 8/10 by promoting a broad INTENT chunk over the exact ROUTES
    # contract. The default stays 2.0; the knob remains available.
    _summary_weight = float(os.getenv("NOVUS_RRF_SUMMARY_WEIGHT", "2.0") or 1)
    if _summary_weight != 1.0:
        for _key in scores:
            if rows[_key].get("type") == "summary":
                scores[_key] *= _summary_weight
    _path_alpha = float(os.getenv("NOVUS_PATH_BOOST", "0.03") or 0)
    if _path_alpha:
        _path_bonus(search_task, rows, scores, _path_alpha)
    if (query_is_route(task)
            and os.getenv("NOVUS_ROUTE_RESOLVE", "1").lower() not in ("0", "false", "no")):
        import novus_routes
        _targets = set(novus_routes.target_paths(table, where, task))
        if _targets:
            for _key in scores:
                if rows[_key].get("path") in _targets:
                    scores[_key] += 1.0
    return sorted(rows.values(), key=lambda row: -scores[
        (row.get("project"), row.get("branch"), row.get("path"), row.get("text"))])


async def _answer_question(task: str, proyectos: list[str]) -> str:
    """Free question about the project: semantic context from the index + project
    memory + uncommitted changes, plus an LLM answer. Unlike the `task` guide,
    the question does not have to be an implementation task
    ("what is the project about" is fine)."""
    import llm
    import novus_mcp
    tabla = novus_mcp._get_table()
    from rag_evidence import project_branch_filter

    clauses = []
    for project in proyectos:
        branch = await novus_mcp._latest_branch(project)
        clauses.append(f"({project_branch_filter(project, branch)})" if branch
                       else f"(project = '{project}')")
    filas = await _ask_candidates(tabla, task, " OR ".join(clauses))
    vistos: dict[str, int] = {}
    contexto: list[str] = []
    total = 0
    for r in filas:
        path = r.get("path") or "?"
        texto = (r.get("text") or "").strip()
        # 4 chunks per file and 20K total: a modern LLM digests them without
        # trouble, and "how does X work" questions need the subject's WHOLE file
        # (with 2/file, app.js fetch calls were left out).
        if not texto or vistos.get(path, 0) >= 4:
            continue
        if total + len(texto) > 20000:
            break
        vistos[path] = vistos.get(path, 0) + 1
        total += len(texto)
        contexto.append(f"### `{path}`\n\n```\n{texto[:3000]}\n```\n")
    memoria = await novus_mcp._task_memory(proyectos, task)
    diff = _git_diff_inflight()
    # The QUESTION sets the language, not the config: the LLM mirrors better than
    # any heuristic. Spanish question -> Spanish answer.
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
    try:
        # No Novus-imposed answer deadline: an explicit user `query_timeout` is
        # the only finite limit, exactly as on the MCP query path.
        import novus_deadlines
        r = await llm.complete(prompt, system=sistema, max_tokens=4000,
                               timeout=novus_deadlines.query_timeout(),
                               openrouter=novus_mcp.async_client,
                               openrouter_model=novus_mcp.SUMMARIZER_MODEL)
    except llm.LLMUnavailableError as exc:
        paths = list(vistos)
        lines = ["⚠️ El LLM no está disponible ahora.",
                 "", "Esto es lo que el índice encontró:", ""]
        lines += [f"- `{path}`" for path in paths[:12]]
        if not paths:
            lines.append("(sin coincidencias en el índice)")
        lines += ["", f"Detalle: {type(exc).__name__}"]
        return "\n".join(lines)
    if not (r.text or "").strip():
        paths = list(vistos)
        return ("⚠️ El modelo respondió vacío.\n\nEvidencia del índice:\n"
                + "\n".join(f"- `{path}`" for path in paths[:12]))
    return r.text


def cmd_ask(a) -> int:
    """Free questions about the project ("what is it about", "where is X") answered
    with the index + the LLM. For a task's implementation guide: `novus-rag task`."""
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
    except llm.LLMUnavailableError:
        # The retrieval and the index still work: _answer_question returns the
        # evidence instead of failing just because the answer model is down.
        pass
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            salida = asyncio.run(_answer_question(a.task, proyectos))
    except llm.LLMUnavailableError as exc:
        return _warn_no_model(exc)
    return _print_markdown(salida)


# ── The hands, controlled by git (any agent or person): indexed / review / memory / hooks ──
_CODE_EXT = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".vue", ".php", ".py", ".go", ".java", ".kt", ".cs",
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


def _table():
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
        filas = _table().search().where(donde).limit(1).to_list()
    except (OSError, ValueError, RuntimeError):
        return 1  # no index yet: nothing is indexed
    print(f"{r[1]}::{r[2]}" if filas else "")
    return 0 if filas else 1


def _diff_header_path(raw: str) -> str | None:
    """Path of a `+++ ` diff header, including spaces/quoted Git names."""
    raw = raw.rstrip("\t")
    if raw == "/dev/null":
        return None
    if raw.startswith('"'):
        import ast
        try:
            raw = ast.literal_eval(raw)
        except (SyntaxError, ValueError):
            raw = raw.strip('"')
    return raw[2:] if raw.startswith("b/") else None


def _added_lines(raiz: str, staged: bool) -> dict[str, set[int]]:
    """Added/changed line numbers per file, from the diff: old lines are not judged again."""
    args = ["git", "-c", "core.quotePath=false", "diff", "-U0", "--no-color",
            "--src-prefix=a/", "--dst-prefix=b/"] + (["--cached"] if staged else ["HEAD"])
    out = subprocess.run(args, cwd=raiz, capture_output=True, text=True,
                         encoding="utf-8", errors="surrogateescape", check=False).stdout
    res: dict[str, set[int]] = {}
    actual = None
    for linea in out.splitlines():
        if linea.startswith("+++ "):
            actual = _diff_header_path(linea[4:])
            if actual:
                res.setdefault(actual, set())
        elif linea.startswith("@@") and actual:
            m = re.search(r"\+(\d+)(?:,(\d+))?", linea)
            if m:
                ini, n = int(m.group(1)), int(m.group(2) or 1)
                res[actual].update(range(ini, ini + n))
    return res


def _staged_paths(raiz: str) -> list[str]:
    """Paths staged for the commit (added/copied/modified/renamed, never deleted)."""
    out = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
        cwd=raiz, capture_output=True, text=True, check=False).stdout
    return [x for x in out.split("\0") if x]


def _repo_relpath(raiz: str, path: str) -> str | None:
    """Repository-relative POSIX path, or None when it escapes the repo."""
    rel = path
    if os.path.isabs(rel):
        try:
            rel = os.path.relpath(rel, raiz)
        except ValueError:
            return None
    rel = rel.replace(os.sep, "/")
    while rel.startswith("./"):
        rel = rel[2:]
    if not rel or rel == ".." or rel.startswith(("../", "/")):
        return None
    return rel


def _git_index_entry(raiz: str, path: str) -> tuple[bytes | None, str | None]:
    """(blob bytes, mode) from the Git index, read without touching the working tree."""
    rel = _repo_relpath(raiz, path)
    if rel is None:
        return None, None
    ls = subprocess.run(["git", "ls-files", "--stage", "-z", "--", rel],
                        cwd=raiz, capture_output=True, check=False)
    if ls.returncode != 0:
        return None, None
    want = rel.encode("utf-8", errors="surrogateescape")
    mode = None
    for entry in ls.stdout.split(b"\0"):
        if not entry:
            continue
        meta, sep, name = entry.partition(b"\t")
        if not sep or name != want:
            continue
        parts = meta.split()
        if len(parts) >= 3 and parts[2] == b"0":
            mode = parts[0].decode("ascii", errors="ignore")
            break
    if mode is None:
        return None, None
    blob = subprocess.run(["git", "cat-file", "-p", f":{rel}"],
                          cwd=raiz, capture_output=True, check=False)
    if blob.returncode != 0:
        return None, None
    return blob.stdout, mode


def _disk_matches_blob(raiz: str, path: str, blob: bytes) -> bool:
    """True only when the working-tree path is a regular file with exactly the index bytes."""
    import stat
    rel = _repo_relpath(raiz, path)
    if rel is None:
        return False
    cur = raiz
    for part in rel.split("/"):
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            return False
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(cur, flags)
    except OSError:
        return False
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return False
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            return fh.read() == blob
    except OSError:
        return False
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError as exc:
                logging.getLogger(__name__).debug(
                    "No se pudo cerrar el descriptor del archivo revisado: %s",
                    type(exc).__name__)


def _staged_verify_skip(path: str) -> str:
    """Do not attribute disk compiler results to an index blob that differs from disk."""
    return (f"⚠️ [VERIFY_SKIP | file={path} | reason=staged_content_differs]\n"
            "El contenido preparado en el índice difiere del archivo en disco; "
            "no se usan resultados del compilador del disco para el índice.\n"
            "El cambio NO fue verificado. Declarar este SKIP al usuario.")


def _task_probe(probes, project: str, title: str) -> dict | None:
    """The probe of a memory task: its full title, or the ticket before the colon."""
    candidates = [title]
    prefix = title.split(":", 1)[0].strip()
    if prefix and prefix != title:
        candidates.append(prefix)
    for key in candidates:
        probe = probes.load_probe(project, key)
        if probe is not None:
            return probe
    return None


def _probe_last_label(result: dict) -> str:
    """Short label of the last probe run ('nunca ejecutada' when there is none)."""
    if not result:
        return "nunca ejecutada"
    outcome = "PASS" if result.get("passed") else ("BLOCKED" if result.get("blocked") else "FAIL")
    at = str(result.get("at") or "").strip()
    return f"{outcome} {at}".strip()


def _probe_gate_findings(raiz: str, proyecto: str, paths: list[str]) -> list[str]:
    """P67 — staged files of an open task whose probe has no passing result.

    Never blocks a project without a probe store, nor a commit no task touches.
    """
    import novus_probes as probes
    if not paths:
        return []
    store = os.path.dirname(probes.probe_path(proyecto, "_"))
    if not os.path.isdir(store):
        return []
    if not _memory_enabled_safe():
        return []
    try:
        import novus_memory as memory
        linked = [e for e, _touched in memory.from_files(proyecto, paths)
                  if e.get("kind") == "task"]
    except Exception:  # noqa: BLE001 - memory or index unavailable: nothing to gate
        return []
    findings = []
    for task in linked:
        title = str(task.get("title") or "")
        probe = _task_probe(probes, proyecto, title)
        if not probe:
            # A legacy task without a probe must not block every commit that
            # touches a shared path: closing it is gated when the task is
            # finished. Warn, do not block.
            findings.append(f"- ⚠️ Tarea abierta sin sonda: '{title}' "
                            "(define una con verify_task)")
            continue
        result = probe.get("last_result") or {}
        if result.get("passed") is True:
            continue
        findings.append(f"- ❌ Falta verify de la sonda '{title}' (última: {_probe_last_label(result)})")
    return findings


def _error_lines(salida: str) -> set[int]:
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
    if bloquea and str(cfg.field_value("review", "mode", proyecto_dir=raiz) or "block").lower() != "warn":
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
    nuevas = _added_lines(raiz, a.staged)

    def es_entorno(ruta: str) -> bool:
        return bool(re.match(r"\.env($|\.)", os.path.basename(ruta))
                    and not re.search(r"example|template|sample|dist", ruta))

    entorno = {f: "" for f in nuevas if es_entorno(f)}
    if a.paths:
        ficheros = list(a.paths)
    elif a.staged:
        ficheros = [f for f in nuevas if f.endswith(_CODE_EXT)]
    else:
        ficheros = [f for f in nuevas if f.endswith(_CODE_EXT) and os.path.exists(f)]
    # Never read or pass sensitive .env contents: qa_review flags them by name.
    entorno.update({f: "" for f in ficheros if es_entorno(f)})
    ficheros = [f for f in ficheros if not es_entorno(f)]
    sonda_pendiente = (_probe_gate_findings(raiz, proyecto, _staged_paths(raiz))
                       if a.staged else [])
    if a.staged:
        try:
            telemetry.record("staged_review", project=proyecto, kind="fs")
        except (ImportError, OSError, ValueError, TypeError) as e:
            print(f"⚠️ telemetría: no se pudo registrar staged_review: {e}", file=sys.stderr)
    if not ficheros and not sonda_pendiente and not entorno:
        return 0
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        import novus_mcp
        import task_resolver as tr
        contenidos = {}
        index_entries: dict[str, tuple[bytes | None, str | None]] = {}
        if a.staged:
            for f in ficheros:
                raw, mode = _git_index_entry(raiz, f)
                index_entries[f] = (raw, mode)
                if raw is not None:
                    contenidos[f] = raw.decode("utf-8", errors="ignore")
        else:
            for f in ficheros:
                with open(f, encoding="utf-8", errors="ignore") as fh:
                    contenidos[f] = fh.read()
        hallazgos = (tr.revisar(_table(), proyecto, contenidos)
                     if ficheros or sonda_pendiente else [])
        if a.staged:
            verif = []
            for f in ficheros:
                raw, mode = index_entries.get(f, (None, None))
                if (raw is None or mode not in ("100644", "100755")
                        or not _disk_matches_blob(raiz, f, raw)):
                    verif.append(_staged_verify_skip(f))
                else:
                    verif.append(asyncio.run(novus_mcp.verify_file(os.path.abspath(f))))
        else:
            verif = [asyncio.run(novus_mcp.verify_file(os.path.abspath(f))) for f in ficheros]
        import qa_review
        hallazgos = ([h for h in hallazgos if not h.startswith("- ✅")]
                     + qa_review.revisar(raiz, {**contenidos, **entorno}, rama=True)) or hallazgos
    import i18n
    lang = cfg.output_language()

    def update_in(h: str) -> bool:
        m = re.search(r"`([^`]+?):(\d+)`", h)
        if m:
            tramo = re.search(r"\(líneas (\d+)-(\d+)\)", h)
            if tramo:
                return any(int(tramo.group(1)) <= c <= int(tramo.group(2)) for c in nuevas.get(m.group(1), set()))
            return int(m.group(2)) in nuevas.get(m.group(1), set())
        return True
    # The probe gate returns warnings (`⚠️`) and blockers (`❌`): only the
    # latter may block a commit.
    _sonda_bloquea = [h for h in sonda_pendiente if h.startswith("- ❌")]
    _sonda_avisa = [h for h in sonda_pendiente if not h.startswith("- ❌")]
    bloquean = [h for h in hallazgos if h.startswith("- ❌") and update_in(h)] + _sonda_bloquea
    info = [h for h in hallazgos if not h.startswith("- ❌") and update_in(h) and not h.startswith("- ✅")]
    fallos, previos = [], []
    for f, v in zip(ficheros, verif, strict=False):
        if "VERIFY_FAILED" not in v:
            continue
        lineas = _error_lines(v)
        # Errors only in lines this change did not touch are the file's old debt: shown, not blocking.
        if lineas and not (lineas & nuevas.get(f, set())):
            previos.append(f"- ℹ️ `{f}`: {len(lineas)} error(es) previos del compilador/linter fuera de tus líneas "
                           f"(no bloquean): líneas {', '.join(map(str, sorted(lineas)[:8]))}")
        else:
            fallos.append(v)
    verif = [v for v in verif if "VERIFY_FAILED" not in v] + fallos
    info += previos
    modo = str(cfg.field_value("review", "mode", proyecto_dir=raiz) or "block").lower()
    out = [f"🧠 NOVUS RAG — revisión de {proyecto} ({len(ficheros)} fichero(s))"]
    out += [v.strip() for v in verif if "VERIFY_OK" not in v]
    out += bloquean + _sonda_avisa + info
    # A VERIFY_SKIP is not a green light: without ruff/mypy/tsc the file was
    # never checked. Do not print the OK verdict over a skipped verifier: the
    # pre-commit used to look clean while the change was unverified.
    hay_skip = any("VERIFY_SKIP" in v for v in verif)
    if not bloquean and not fallos:
        if hay_skip:
            out.append("⚠️ SIN VERIFICAR: hay VERIFY_SKIP; el cambio NO está verificado. "
                       "Lee reason= en el detalle antes de continuar.")
        else:
            out.append("✅ OK: compilador y patrones del proyecto.")
    print(i18n.traducir("\n".join(out), lang))
    if (bloquean or fallos) and modo != "warn":
        if sonda_pendiente:
            for finding in sonda_pendiente:
                try:
                    telemetry.record("probe_block", project=proyecto, kind="mcp_tool",
                                     detail=finding.removeprefix("- ❌ ").strip())
                except (ImportError, OSError, ValueError, TypeError):
                    pass
        print(i18n.traducir("\n⛔ Commit bloqueado por NOVUS RAG. Corrige lo de arriba (cada ❌ trae el nombre "
                            "a usar). Emergencia: git commit --no-verify", lang))
        return 1
    return 0


def cmd_memory(a) -> int:
    """The project memory from the terminal: show / add / done / forget / close-merged."""
    import i18n
    lang = cfg.output_language()
    accion = a.accion or "show"
    if not _memory_enabled_safe():
        if accion == "push-state":
            try:
                sys.stdin.read()             # the pre-push hook always hands over the refs
            except (OSError, ValueError):
                pass
        print(_memory_disabled_cli_message(lang))
        if accion in ("add", "done", "forget"):
            print("No se escribió nada: activa [memory] enabled = true para usar esta orden."
                  if lang == "es" else
                  "Nothing was written: enable [memory] enabled = true to use this command.")
            return 1
        return 0
    import novus_memory as memory
    r = _repo()
    proyecto = a.project or (r[1] if r else os.path.basename(os.getcwd()))
    if accion == "show":
        print(i18n.traducir(memory.state(proyecto, " ".join(a.resto) or None), lang))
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
        refs = sys.stdin.read()                # the refs git passes to the pre-push hook: ALWAYS consumed
        memory.state_on_push(refs, r[0] if r else os.getcwd(), proyecto)
        return 0                               # memory NEVER blocks a push
    print("usage: novus-rag memory [show [query]] | add <task|decision|convention|relation> <title> "
          "[--status S --until D --why W --rule R --detail T] | done task <title> | forget <kind> <title>")
    return 2


def cmd_hooks(a) -> int:
    import novus_hooks
    if a.accion == "repo":
        return 0 if novus_hooks.instalar_repo(".") else 1
    fn = {"install": novus_hooks.instalar, "status": novus_hooks.state,
          "uninstall": novus_hooks.desinstalar}[a.accion or "status"]
    return 0 if fn() else 1


def cmd_doctor(_a=None) -> int:
    """Checks that the NOVUS RAG environment is ready to index and analyze.

    Checks the venv Python, the main venv, the native packer, graphify, Ollama with
    the configured Ollama embedding model, ~/.novus-rag/.env and its permissions. For each failure it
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
    _print_index_runtime()

    # CLI environment. An install.sh installation has a repo venv (.novus-venv /
    # venv_v9). A packaged install (uv tool install, uvx, pip) does NOT have that
    # layout: the interpreter running the CLI IS the environment
    # (python_exe() = sys.executable), so it is reported, not failed. Resolved
    # before the Python check so its failure can point at the right fix.
    env_path = None
    try:
        with open(os.path.join(REPO, ".novus-venv"), encoding="utf-8") as _fh:
            env_path = _fh.read().strip()
    except OSError:
        env_path = None
    empaquetado = (not env_path
                   and not os.path.exists(os.path.join(REPO, "venv_v9", "bin", "python"))
                   and not os.path.exists(os.path.join(REPO, "install.sh")))

    # 1. Python (3.13-3.15: every pinned dependency ships wheels and the full
    # suite passes; the package's requires-python matches).
    py = cfg.python_exe()
    version_txt = ""
    version_ok = False
    try:
        r = subprocess.run([py, "--version"], capture_output=True, text=True, timeout=10, check=False)
        version_txt = (r.stdout or r.stderr or "").strip()
        m = re.search(r"Python\s+(\d+)\.(\d+)", version_txt)
        if m and f"{m.group(1)}.{m.group(2)}" in SUPPORTED_PYTHON_MINORS:
            version_ok = True
    except (OSError, subprocess.TimeoutExpired):
        version_txt = "(no response)"
    supported = "/".join(SUPPORTED_PYTHON_MINORS)
    if os.path.exists(py) and version_ok:
        ok(f"Venv Python: {py} ({version_txt})")
    else:
        if empaquetado:
            fix = ("reinstall with a supported Python (no --force needed): "
                   "`uv tool uninstall novus-rag && uv tool install --python 3.15 novus-rag`")
        else:
            fix = "run ./install.sh  (it installs and pins the right Python with uv)"
        fail(f"Unsupported venv Python: {py} ({version_txt or 'not found'}; "
             f"NOVUS RAG supports Python {supported})", fix)

    # 2. CLI environment (reported, never failed: a packaged install has no repo venv).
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

    # 4. graphify: optional. Without it the index still answers; only the graph
    # communities (architecture view) are missing. It is not a PyPI dependency
    # because graphifyy pins a different tree-sitter, so it lives in its own
    # venv (install.sh) or tool environment; auto-installing it unasked would
    # change a working setup, hence a visible warning, not a failure.
    if _graphify():
        ok("graphify: present (graph communities available)")
    else:
        warn("graphify: not installed — optional; graph communities are unavailable "
             "(code, schemas, conventions and rules still index)",
             "install it for the architecture graph: uv tool install graphifyy  "
             "(or pipx install graphifyy; a repo checkout's ./install.sh does it automatically)")

    # 5. Embedding provider: OpenCode/Gemini by default, nomic as the free profile.
    try:
        _emb = novus_embeddings.resolve()
        _emb_provider, _emb_model = _emb.provider, _emb.model
        _emb_dim, _emb_key = _emb.dim, _emb.api_key
    except (ImportError, AttributeError, ValueError, OSError):
        _emb = None
        _emb_provider, _emb_model, _emb_dim, _emb_key = "nomic-local", "nomic-embed-text", 768, None
    if _emb_provider == "opencode":
        if _emb_key:
            ok(f"OpenCode embeddings: {_emb_model} ({_emb_dim}d), key configured")
        else:
            fail("OpenCode embeddings selected but no OPENCODE_API_KEY_N",
                 "add OPENCODE_API_KEY_3 to ~/.novus-rag/.env or run novus-rag init")
    elif _emb_provider == "openrouter":
        if _emb_key:
            ok(f"OpenRouter embeddings: {_emb_model} ({_emb_dim}d), key configured")
        else:
            fail("OpenRouter embeddings selected but no key",
                 "add NOVUS_OPENROUTER_KEY to ~/.novus-rag/.env")
    elif _emb_provider == "nomic-local":
        ollama_bin = shutil.which("ollama")
        ollama_ok = False
        model_ok = False
        names = []

        def _parse_ollama_names(text):
            found = []
            for line in (text or "").splitlines():
                parts = line.split()
                if not parts or parts[0].upper() == "NAME":
                    continue
                found.append(parts[0])
            return found

        def _ollama_model_matches(installed):
            configured = str(_emb_model or "").strip()
            if not configured:
                return False
            expected = {configured}
            if ":" not in configured:
                expected.add(f"{configured}:latest")
            return any(name in expected for name in installed)

        if ollama_bin:
            try:
                r = subprocess.run([ollama_bin, "list"], capture_output=True, text=True, timeout=10, check=False)
                if r.returncode == 0:
                    names = _parse_ollama_names(r.stdout or "")
                    ollama_ok = True
            except (OSError, subprocess.TimeoutExpired):
                ollama_ok = False
        if not ollama_ok:
            # HTTP fallback in case ollama is not on PATH but the service is running.
            _nomic_base = ((getattr(_emb, "base_url", None) if _emb is not None else None) or
                           novus_embeddings.PRESETS["nomic-local"].base_url).rstrip("/")
            _nomic_root = _nomic_base.removesuffix("/v1")
            try:
                with urllib.request.urlopen(f"{_nomic_root}/api/tags", timeout=3) as resp:
                    data = _json.loads(resp.read().decode("utf-8", "ignore"))
                    names = [str(m.get("name") or m.get("model") or "")
                             for m in (data.get("models") or [])]
                    ollama_ok = True
            except (OSError, ValueError, urllib.error.URLError):
                ollama_ok = False
        if ollama_ok:
            model_ok = _ollama_model_matches(names)
        if not ollama_ok:
            fail("Ollama does not respond on localhost:11434",
                 "install Ollama (https://ollama.com) and run it: ollama serve")
        elif not model_ok:
            warn(f"Ollama is running but {_emb_model} is missing",
                 f"ollama pull {_emb_model}")
        else:
            ok(f"Ollama + {_emb_model}: ready")
    else:
        ok(f"Embeddings: {_emb_model} ({_emb_dim}d)")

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
    _lang_doc = _output_language_safe()
    _mem_on = _memory_enabled_safe()
    _engram_present = shutil.which("engram") is not None
    if _mem_on and not _engram_present:
        if _lang_doc == "es":
            fail("Memoria Engram: activada pero el binario `engram` no encontrado",
                 "instalar engram (https://github.com/Gentleman-Programming/engram) "
                 "o desactivar: novus-rag config set memory.enabled false")
        else:
            fail("Engram memory: enabled but the `engram` binary was not found",
                 "install engram (https://github.com/Gentleman-Programming/engram) "
                 "or disable: novus-rag config set memory.enabled false")
    elif _mem_on:
        if _lang_doc == "es":
            ok("Memoria Engram: activada")
        else:
            ok("Engram memory: enabled")
    else:
        if _lang_doc == "es":
            print("ℹ️  Memoria Engram: desactivada ([memory] enabled = true para activarla)")
        else:
            print("ℹ️  Engram memory: disabled ([memory] enabled = true to enable it)")
    _legacy_notice = _legacy_sections_notice(os.getcwd(), _lang_doc)
    if _legacy_notice:
        print(_legacy_notice)

    # 8. Skill state per compatible client: read-only and informational (never a failure).
    try:
        _print_skill_summary(heading=True)
    except Exception as exc:  # noqa: BLE001 - doctor must continue without the skill section
        _skill_fallback_notice("clients", None, str(exc))

    print()
    if failures:
        print(f"❌ {failures} failure(s). Fix the items above and run `novus-rag doctor` again.")
        return 1
    print("✅ Environment ready for `novus-rag sync` and `novus-rag demo`.")
    return 0


_DEMO_SAFE_TOKENS = ("bench-api", "bench-web")
_DEMO_GENERIC_REPO_TOKENS = ("src",)


def _sanitize_demo_output(text: str, dest: str) -> str:
    """Strip private paths/names from demo output, keeping useful context.

    Absolute paths become neutral references (``<demo>``, ``<home>``, ``<novus>``)
    and the demo directory itself is never shown. Relative source citations such
    as ``src/foo.py:42`` and public demo project names are left untouched.
    """
    if not text:
        return text
    home = os.path.expanduser("~")
    repo = REPO
    # Longest first, so a path nested inside another is replaced completely.
    replacements = [
        (dest, "<demo>"),
        (home, "<home>"),
        (repo, "<novus>"),
        (cfg.USER_DIR, "<home>/.novus-rag"),
        (cfg.WORKSPACES_DIR, "<home>/.novus-rag/workspaces"),
    ]
    # Also cover the workspace file's private name, without leaking it.
    workspace_name = cfg.workspace()
    workspace_file = os.path.join(cfg.WORKSPACES_DIR, f"{workspace_name}.toml")
    if os.path.isfile(workspace_file):
        replacements.append((workspace_file, "<home>/.novus-rag/workspaces/<workspace>.toml"))
    replacements.sort(key=lambda pair: len(pair[0]), reverse=True)

    lines = []
    for line in text.splitlines():
        for source, target in replacements:
            line = line.replace(source, target)
        # The configured workspace name is private: redact it as a bare token.
        # "default" is generic and never a real project name.
        if workspace_name and workspace_name != "default":
            line = re.sub(rf"(?<![A-Za-z0-9_-]){re.escape(workspace_name)}(?![A-Za-z0-9_-])",
                          "<workspace>", line)
        repo_name = os.path.basename(repo)
        if (repo_name and repo_name not in _DEMO_SAFE_TOKENS
                and repo_name not in _DEMO_GENERIC_REPO_TOKENS):
            line = re.sub(rf"(?<![A-Za-z0-9_-]){re.escape(repo_name)}(?![A-Za-z0-9_-])",
                          "<novus>", line, flags=re.IGNORECASE)
        # Catch any other absolute path left over (home, tmp, arbitrary user
        # dirs) including Windows-style separators, without touching relative
        # citations such as src/foo.py:42.
        line = re.sub(r"(?<![\w/])/(?:Users|home)/[^\s'\"<>|:,;)\]]+", "<home>", line)
        line = re.sub(r"(?<![\w/])/private/var/folders/[^\s'\"<>|:,;)\]]+", "<tmp>", line)
        line = re.sub(r"(?<![\w/])/tmp/[^\s'\"<>|:,;)\]]+", "<tmp>", line)
        line = re.sub(r"(?i)(?<![\w])[a-z]:\\(?:Users|home)\\[^\s'\"<>|:,;)\]]+", "<home>", line)
        lines.append(line)
    return "\n".join(lines)


def _run_demo(cmd: list[str], dest: str, **kwargs) -> int:
    """Relay sanitized child output while preserving progress and exit codes."""
    import threading

    read_fd, write_fd = os.pipe()

    def relay():
        with os.fdopen(read_fd, encoding="utf-8", errors="replace") as stream:
            for line in stream:
                print(_sanitize_demo_output(line.rstrip("\r\n"), dest), flush=True)

    reader = threading.Thread(target=relay, daemon=True)
    reader.start()
    try:
        with os.fdopen(write_fd, "w", encoding="utf-8", errors="replace") as output:
            return subprocess.call(cmd, stdout=output, stderr=output, **kwargs)
    except OSError as exc:
        print(f"❌ Could not start demo step: {_sanitize_demo_output(str(exc), dest)}", flush=True)
        return 1
    finally:
        reader.join()


def cmd_demo(_a=None) -> int:
    """Generate and index a demo in its own data directory using configured providers."""
    import shutil
    import tempfile

    requested = getattr(_a, "dir", None)
    dest = str(requested) if requested else "<demo>"
    try:
        if requested:
            dest = os.path.abspath(os.path.expanduser(requested))
            os.makedirs(dest, exist_ok=False)
        else:
            dest = tempfile.mkdtemp(prefix="novus-rag-demo-")
    except OSError as exc:
        detail = _sanitize_demo_output(str(exc), dest)
        print(f"❌ Demo directory must be new; existing files are preserved: {detail}")
        return 1

    demo_home = os.path.join(dest, ".novus-rag")
    workspace = cfg.workspace()
    if workspace != os.path.basename(workspace) or workspace in (".", ".."):
        print("❌ Demo workspace must be a name inside the workspaces directory.")
        return 1
    try:
        os.mkdir(demo_home, mode=0o700)
        if os.path.isfile(cfg.USER_CONFIG):
            copied_config = os.path.join(demo_home, "config.toml")
            shutil.copyfile(cfg.USER_CONFIG, copied_config)
            os.chmod(copied_config, 0o600)
        workspace_file = os.path.join(cfg.WORKSPACES_DIR, f"{workspace}.toml")
        if os.path.isfile(workspace_file):
            demo_workspaces = os.path.join(demo_home, "workspaces")
            os.mkdir(demo_workspaces, mode=0o700)
            copied_workspace = os.path.join(demo_workspaces, f"{workspace}.toml")
            shutil.copyfile(workspace_file, copied_workspace)
            os.chmod(copied_workspace, 0o600)
    except OSError as exc:
        detail = _sanitize_demo_output(str(exc), dest)
        print(f"❌ Could not prepare isolated demo configuration: {detail}")
        return 1
    env = {**cfg.secrets(), **os.environ}
    env.update({
        "NOVUS_DEMO": "1",
        "NOVUS_HOME": demo_home,
        "NOVUS_WORKSPACE": workspace,
        "NOVUS_MCP_LOG": os.path.join(demo_home, "mcp.log"),
        "NOVUS_RAG_DB": os.path.join(demo_home, "db"),
        "NOVUS_RAG_HASHES": os.path.join(demo_home, "hashes.json"),
        "NOVUS_EMBED_CACHE": os.path.join(demo_home, "embeddings.json"),
        "NOVUS_SUMMARIZER_CACHE": os.path.join(demo_home, "summarizer.json"),
        "NOVUS_ENGRAM_DB": os.path.join(demo_home, "engram", "engram.db"),
        "ENGRAM_DATA_DIR": os.path.join(demo_home, "engram"),
    })
    print("🎬 [Novus-Demo] Generating demo project in <demo>...")
    print("Demo data is isolated. Indexing and analysis use your configured model providers.")
    rc = _run_demo([cfg.python_exe(), os.path.join(REPO, "novus_demo.py"), dest], dest, env=env)
    if rc != 0:
        print("❌ Could not generate the demo project.")
        return rc or 1

    for name in _DEMO_SAFE_TOKENS:
        print(f"🧠 [Novus-Demo] Indexing {name}...")
        # Wait for this project's own work, without polling unrelated processes.
        rc = _run_demo(
            [cfg.python_exe(), os.path.join(REPO, "novus_cli.py"), "sync", "--wait"],
            dest, cwd=os.path.join(dest, name), env=env)
        if rc != 0:
            print(f"❌ Indexing {name} failed (exit code {rc}).")
            return rc or 1

    task = ("Frequent customers (5 or more paid orders) must get a 10% discount "
            "when creating an order. Store the applied discount on the order.")
    print("🔍 [Novus-Demo] Running a real analysis...")
    rc = _run_demo(
        [cfg.python_exe(), os.path.join(REPO, "novus_cli.py"), "task", task,
         "-p", "bench-api,bench-web"], dest, cwd=dest, env=env)
    print()
    if rc != 0:
        print(f"❌ The demo analysis failed (exit code {rc}).")
        return rc or 1
    print("✅ Demo ready in <demo>. Open bench-api and bench-web to explore.")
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
    s.add_argument("--no-hints", action="store_true",
                   help="silence the preflight exclusion recommendation")
    s.set_defaults(f=cmd_sync)
    sub.add_parser("update").set_defaults(f=cmd_update)
    ak = sub.add_parser("ask", help="ask free-form questions about the project (index + LLM)")
    ak.add_argument("task"); ak.add_argument("-p", "--projects", default="")
    ak.set_defaults(f=cmd_ask)
    tk = sub.add_parser("task", help="build the implementation guide for a specific task")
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
    m.add_argument("--no-skill", action="store_true",
                   help="do not install the bundled skill for this client (remembered)")
    m.set_defaults(f=cmd_mcp_config)
    sk = sub.add_parser("skill", help="the bundled skill")
    ska = sk.add_subparsers(dest="accion")
    ski = ska.add_parser("install", help="install the skill into an exact destination")
    ski.add_argument("--to", required=True, metavar="DESTINO",
                     help="exact final directory for the skill (no subdirectory is added)")
    ski.set_defaults(f=cmd_skill_install)
    it = sub.add_parser("init"); it.add_argument("--defaults", action="store_true")
    it.add_argument("--no-skill", action="store_true",
                    help="do not install the bundled skill (remembered for the whole account)")
    it.set_defaults(f=cmd_init)
    cf = sub.add_parser("config"); cf.add_argument("accion", nargs="?", choices=["show", "get", "set"])
    cf.add_argument("clave", nargs="?"); cf.add_argument("valor", nargs="?")
    cf.add_argument("--exclude", metavar="PATH", help="add PATH to [index] exclude in ./.novus-rag.toml")
    cf.add_argument("--remove", metavar="PATH", help="remove PATH from [index] exclude in ./.novus-rag.toml")
    cf.set_defaults(f=cmd_config)
    rs = sub.add_parser("restart"); rs.add_argument("--cliente", type=int); rs.set_defaults(f=cmd_restart)
    sub.add_parser("stats").set_defaults(f=cmd_stats)
    sub.add_parser("clean-cache").set_defaults(f=cmd_clean_cache)
    cd = sub.add_parser("clean-db"); cd.add_argument("--yes", action="store_true"); cd.set_defaults(f=cmd_clean_db)
    sub.add_parser("doctor").set_defaults(f=cmd_doctor)
    dm = sub.add_parser("demo"); dm.add_argument("--dir", default=None); dm.set_defaults(f=cmd_demo)
    a = ap.parse_args(argv)
    if not getattr(a, "f", None):          # bare `novus-rag`: the usual help
        return cmd_help(a)
    r = a.f(a)
    if isinstance(r, dict) and a.f is cmd_skill_install:   # only `skill install`: dict -> exit code
        return 0 if r.get("status") in ("installed", "unchanged") else 2
    return r or 0


if __name__ == "__main__":
    sys.exit(main())
