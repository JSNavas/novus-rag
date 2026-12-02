import asyncio
import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import datetime
from typing import TypedDict

import lancedb
from mcp.server.fastmcp import FastMCP
from openai import AsyncOpenAI

import i18n as _i18n
import novus_config
from body_parts import aviso_partes_faltantes, parte_de, unir_partes

# Contrato operativo del agente. Vive en el repo
# para que viaje con el MCP a cualquier cliente, no solo a Claude Code.
from novus_rules import (
    AGENT_CONTRACT,
    CORE_CONTRACT,
    TOOL_DIRECTIVE,
    contract_section,
    contract_sections,
)

# Defensa stdio: garantiza que stdout/stderr no queden block-buffered cuando
# el MCP corre bajo un pipe (extensión Claude Code). Sin esto, respuestas
# JSON-RPC chicas pueden quedar atrapadas en el buffer y el cliente espera
# infinito. Funciona aunque se olviden de pasar `-u` o `PYTHONUNBUFFERED=1`.
try:
    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)
except (AttributeError, ValueError):
    pass

# TODO print de este modulo va a STDERR. En un servidor MCP stdio, stdout ES
# el canal del protocolo: cualquier linea que no sea JSON-RPC se cuela entre
# los mensajes y el cliente falla con "Failed to parse JSONRPC message".
#
# Sin el line_buffering de arriba el problema pasaba desapercibido (los print
# se quedaban en el buffer y salian al terminar). Con flush inmediato, cada
# traza de las ~24 que emiten las tools corrompia un mensaje. El cliente las
# descarta y reintenta, pero es ruido en el canal en CADA query y el camino
# mas corto al "MCP error -32000: Connection closed".
#
# Se sombrea `print` en lugar de tocar las 24 llamadas: asi una traza nueva
# escrita por distraccion tampoco puede romper el protocolo. El protocolo no
# se ve afectado: el SDK escribe en sys.stdout.buffer, no via print.
_stdout_print = print


def print(*args, **kwargs):
    kwargs.setdefault("file", sys.stderr)
    _stdout_print(*args, **kwargs)

# --- LOGGER PERSISTENTE (diagnóstico de cuelgues) ---
# Escribe cada query recibida + cuándo responde a ~/.novus_mcp.log.
# Si el RAG recibe la query pero no aparece la línea DONE, el cuelgue es del RAG.
# Si aparece DONE pero Claude Code no lo muestra, el problema es la conexión MCP/cliente.
_MCP_LOG_PATH = os.path.expanduser("~/.novus_mcp.log")

def _mcp_log(msg: str):
    try:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        with open(_MCP_LOG_PATH, "a") as f:
            f.write(f"[{ts}] {msg}\n")
    except Exception:
        pass  # el logging nunca debe romper el flujo

# --- CONFIGURACIÓN NOVUS RAG ---
import llm
from _version import NOVUS_RAG_VERSION  # fuente única — bump en _version.py


# V11.9.83 — HUELLA DEL BUILD. El numero de version se sube al cerrar, no en
# cada arreglo, asi que dos corridas con codigo distinto salian con la misma
# cabecera: el usuario no podia distinguir la respuesta que traia `update`
# corrupto de la que ya lo traia bien. Comparar pasadas es parte de como se
# prueba esto, y sin un identificador que cambie solo, no se puede. Son los
# 7 primeros del md5 del propio modulo: cambia con cualquier edicion, sin
# depender de que yo me acuerde de subir el numero.
def _huella_build() -> str:
    try:
        digest = hashlib.md5()
        for filename in (__file__, os.path.join(os.path.dirname(__file__), "rag_evidence.py")):
            with open(filename, "rb") as source:
                digest.update(source.read())
        return digest.hexdigest()[:7]
    except OSError:
        return "???????"


NOVUS_BUILD = _huella_build()
NOVUS_VER = f"{NOVUS_RAG_VERSION}+{NOVUS_BUILD}"
# V11.9.123: embeddings env-gated. Default OpenRouter (como siempre). Con
# NOVUS_EMBED_MODEL=nomic-embed-text + NOVUS_EMBED_BASE_URL (Ollama) el
# query-side queda $0.
EMBED_MODEL = os.getenv("NOVUS_EMBED_MODEL", "nomic-embed-text")
EMBED_PROVIDERS = ["Azure", "OpenAI"]
_EMBED_SLUG = EMBED_MODEL.split("/")[-1]

# V11.9.123 — RUTAS DINAMICAS: la DB y el cache de queries se namespacen SOLos
# segun el modelo de embeddings. El modelo default (ruta A: OpenRouter)
# conserva los paths historicos; nomic (ruta C) obtiene los suyos. Cambiar de
# ruta nunca pisa los datos de la otra.
def _by_embed(stem: str, ext: str = "") -> str:
    if _EMBED_SLUG == "text-embedding-3-small":
        return stem + ext
    return f"{stem}_{_EMBED_SLUG}{ext}"

# La ruta sale de novus_config (env > .novus.toml > ~/.novus-rag/config.toml),
# nunca de la máquina de nadie. Mismo resultado que antes para quien ya tiene datos.
import novus_config as _cfg

try:
    import novus_telemetry as _telemetry
except Exception:  # noqa: BLE001 — la telemetría nunca debe romper el MCP
    _telemetry = None


def _record_telemetry(tool: str, project=None) -> None:
    try:
        if _telemetry is not None:
            _telemetry.record(tool, project=project, kind="mcp_tool")
    except Exception:  # noqa: BLE001, S110
        pass


DB_PATH = _cfg.db_path()

# Ruta OpenRouter: modelo del summarizer configurable (`[llm] summarizer_model` o
# NOVUS_SUMMARIZER_MODEL) en vez de editar este fichero. La fidelidad manda aquí: un modelo más
# barato inventó tablas sin chunk DB_IMPACT (medido), por eso el valor por defecto es este.
SUMMARIZER_MODEL = os.getenv("NOVUS_SUMMARIZER_MODEL") or "anthropic/claude-haiku-5.5"
TRIAGE_MODEL = "google/gemini-2.5-flash-lite"
PROVIDERS = ["Anthropic"]          # summarizer — Claude Haiku 5.5
TRIAGE_PROVIDERS = ["Google"]      # triage — Gemini es nativo de Google, sin fallback a Alibaba
LIMIT = 25
MAX_CHARS = 30000
# D4 — deep mode widens the retrieval pool before the score cutoff. The
# default (normal, no `candidates`) is byte-identical to the old behaviour.
DEEP_POOL_MULTIPLIER = 2


def _resolve_candidate_pool(candidates: int | None = None,
                            depth: str = "normal") -> int:
    """Effective per-channel retrieval k (the candidate pool).

    `candidates` is an explicit floor; `depth="deep"` doubles the default.
    Both only widen the pool that triage sees — no score or ranking rule
    changes. Invalid values fall back to the default.
    """
    limit = LIMIT
    if str(depth or "").strip().lower() == "deep":
        limit *= DEEP_POOL_MULTIPLIER
    if candidates is not None:
        try:
            n = int(candidates)
        except (TypeError, ValueError):
            n = 0
        if n > 0:
            limit = max(limit, n)
    return max(LIMIT, limit)


def _triage_summary_line(candidates: int, limit: int, used: int,
                         reason: str = "low_confidence") -> str:
    """One-line, numeric triage summary (D4).

    `candidates` is everything triage scored, `limit` what survived the score
    cutoff, `used` what fit in the context, and `dropped` the difference
    between the first and the last. The human sentence keeps the numbers.
    """
    candidates = max(0, int(candidates))
    limit = max(0, int(limit))
    used = max(0, int(used))
    dropped = max(0, candidates - used)
    return (
        f"⚠️ triage: candidates={candidates} limit={limit} used={used} "
        f"dropped={dropped} reason={reason} — {candidates} candidatos "
        f"evaluados, {limit} pasaron el corte y {used} entraron al contexto; "
        f"{dropped} quedaron fuera. Ampliá con candidates=<N> o "
        f'depth="deep".'
    )


def _render_analyze_trace(entries: list[dict]) -> str:
    """Compact per-subquery trace for `analyze_feature` (D6).

    Never includes file contents: only counts, the finish reason and the
    summarizer token usage.
    """
    if not entries:
        return ""
    lines = [
        "",
        "",
        "---",
        "",
        "## 🔎 TRAZA",
        "_Por subquery: intent · top-k · hits · finish_reason · tokens · triage._",
    ]
    for e in entries:
        tri = e.get("triage") or {}
        tri_s = (
            "triage(candidates={c},limit={l},used={u},dropped={d},reason={r})"
            .format(
                c=tri.get("candidates", "-"),
                l=tri.get("limit", "-"),
                u=tri.get("used", "-"),
                d=tri.get("dropped", "-"),
                r=tri.get("reason", "-"),
            )
        )
        lines.append(
            f"- `{e.get('intent', '?')}` top_k={e.get('top_k', '-')} "
            f"hits={e.get('hits', 0)} "
            f"finish={e.get('finish_reason', '-')} "
            f"tokens={e.get('tokens', '-')} {tri_s}"
        )
    return "\n".join(lines)


# NOTA: multi-proyecto ya NO necesita caps especiales. El wrapper
# search_novus_knowledge divide multi en N llamadas single internas;
# cada subquery usa MAX_CHARS=30000 y max_tokens=5000 normales.
TRIAGE_TIMEOUT = 5  # Gemini Flash Lite responde en <1s — 5s es margen amplio

# Tipos válidos del RAG (12 tipos — ver _version.py para versión actual)
VALID_TYPES = {"architecture", "summary", "code", "contract", "dependencies", "health", "db_impact", "conventions", "flow", "error_path", "cross_call", "business_rule", "documentation"}

# Documentation explains intent, not implementation. It stays authoritative
# for the documentation and business pillars, but it is never evidence of what
# the code does: a doc chunk must not displace a code chunk nor "contradict" a
# code section. Measured on an incident report indexed under docs/: it was
# cited as the proof that a feature exists while its real bodies never entered
# the context.
_CODE_EVIDENCE_TYPES = frozenset({
    "code", "contract", "dependencies", "architecture", "flow",
    "error_path", "cross_call", "db_impact", "summary", "conventions",
    "health",
})
_CODE_INTENTS = frozenset({
    "snippets", "architecture", "deps", "urls", "tables", "conventions", "gaps",
})
_DOCUMENTATION_DIRS = ("docs", "doc", "docs-es", "documentation")
_DOCUMENTATION_EXTS = (".md", ".mdx", ".markdown", ".rst", ".adoc", ".asciidoc")


def is_documentation_path(path: str) -> bool:
    """True for documentation files (docs/**, *.md) regardless of chunk type."""
    normalized = (path or "").replace("\\", "/").strip()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    lowered = normalized.lower()
    if lowered.endswith(_DOCUMENTATION_EXTS):
        return True
    return any(lowered == root or lowered.startswith(root + "/")
               for root in _DOCUMENTATION_DIRS)


def is_documentation_chunk(row: dict) -> bool:
    """True when a chunk is documentation: by type or by source path."""
    return (row.get("type") == "documentation"
            or is_documentation_path(row.get("path", "")))


def is_code_query(intent: str | None, type_filter: str | None,
                  resolved_type: str | None) -> bool:
    """Whether the query asks about code, so docs cannot stand in for code.

    An explicit request for documentation (type_filter or intent) and the
    business-rule pillar keep documentation as their source.
    """
    if type_filter == "documentation" or resolved_type == "documentation":
        return False
    if intent in ("documentation", "business"):
        return False
    if intent in _CODE_INTENTS:
        return True
    if resolved_type in _CODE_EVIDENCE_TYPES:
        return True
    # No signal at all: the tool's default is code, and documentation is only
    # returned when it is explicitly requested.
    return intent is None and resolved_type is None


def documentation_sql_exclusion() -> str:
    """SQL predicate that removes documentation from code evidence."""
    return ("type != 'documentation' AND path NOT LIKE 'docs/%' AND "
            "path NOT LIKE 'doc/%' AND path NOT LIKE 'docs-es/%' AND "
            "path NOT LIKE '%.md' AND path NOT LIKE '%.mdx'")


def filter_code_evidence(rows: list, code_query: bool) -> list:
    """Drop documentation chunks from code evidence, keep everything else."""
    if not code_query:
        return list(rows)
    return [row for row in rows if not is_documentation_chunk(row)]

# Heurística: palabras clave en la query → type_filter automático
TYPE_HINTS = {
    "contract":     ["firma", "retorna", "return type", "signature", "contract", "interface", "dto"],
    "dependencies": ["inyecta", "inject", "depends on", "constructor", "dependencia", "deps"],
    "health":       ["deuda", "debt", "regla 500", "god service", "líneas", "lines", "métodos"],
    "db_impact":    ["tabla", "table", "escribe", "writes", "columna", "column", "db", "entity", "save", "update"],
    "architecture": ["comunidad", "community", "community_id", "módulo", "arch", "arquitectura", "members", "miembros"],
    "flow":         ["flujo", "flow", "secuencia", "sequence", "orden", "llamadas", "calls", "pipeline", "end-to-end", "e2e"],
    "error_path":   ["error", "excepcion", "exception", "catch", "falla", "fails", "failure", "rollback", "retry", "error path"],
    "business_rule":["business rule", "regla de negocio", "regla", "rule", "negocio", "business", "lógica", "logic", "fórmula", "formula", "requisito", "prd", "comisión", "fee"],
    # Documentacion del proyecto (doc/, docs/): specs, decisiones de arquitectura,
    # playbooks de conectores. Complementa al codigo, no lo sustituye: estos
    # chunks llevan el breadcrumb de headings y la linea real del documento.
    "documentation":["doc", "docs", "documentation", "documentacion", "documentación",
                     "spec", "especificacion", "especificación", "readme", "guia", "guía",
                     "guide", "playbook", "adr", "decision record", "design doc",
                     "como funciona", "how does", "explica", "explain"],
}

# Sin lector de ~/.zshrc: eso era un respaldo de desarrollo. El camino para
# CUALQUIER usuario —bash, zsh o fish— es ~/.novus-rag/.env (lo lee novus_config
# al importarse, tambien cuando el cliente MCP lo lanza una app GUI sin heredar
# el entorno del shell) mas el entorno y config.toml.

# Clave propia (NOVUS_OPENROUTER_KEY); si no existe, OPENROUTER_API_KEY.
OPENROUTER_API_KEY = os.getenv("NOVUS_OPENROUTER_KEY") or os.getenv("OPENROUTER_API_KEY")
# Sin ninguna clave (instalación nueva) los clientes se crean igual: el MCP arranca, `status` y los
# tests funcionan, y una llamada real falla con un 401 claro en vez de romper al importar.
_SIN_CLAVE = "sin-configurar"

_default_headers = {
    "HTTP-Referer": "https://github.com/JSNavas/novus-rag",
    "X-Title": "NOVUS RAG",
}

SUMMARIZER_SOCKET_TIMEOUT = 65.0  # Gemini 2.5 Flash es mucho más rápido que Qwen — 65s es margen amplio

# Cliente async para embedding, triage y summarizer — no bloquea el event loop
async_client = AsyncOpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=OPENROUTER_API_KEY or _SIN_CLAVE,
    default_headers=_default_headers,
    timeout=SUMMARIZER_SOCKET_TIMEOUT,
)

TRIAGE_SOCKET_TIMEOUT = 8.0  # 3s sobre TRIAGE_TIMEOUT=5s — si el socket no responde en 8s, corta

# Cliente dedicado para triage — timeout corto a nivel socket, evita que OpenRouter throttling cuelgue el proceso
_triage_client = AsyncOpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=OPENROUTER_API_KEY or _SIN_CLAVE,
    default_headers=_default_headers,
    timeout=TRIAGE_SOCKET_TIMEOUT,
)

# instructions= viaja en el initialize del protocolo MCP: el cliente lo recibe
# una vez por sesión, sin depender de ficheros en el proyecto. Va el NÚCLEO,
# no el contrato entero: Claude Code trunca instructions en ~4.100 chars, así
# que mandar los 45 KB perdía el 91% en silencio. El resto se sirve por la
# tool novus_rag_contract(), que no tiene ese límite.
mcp = FastMCP("Novus-RAG-Engine", instructions=CORE_CONTRACT)


def _with_directive(fn):
    """Añade TOOL_DIRECTIVE al final de la respuesta de una tool de consulta.

    Tercer canal del contrato: `instructions` depende de que el cliente lo
    respete, pero el cuerpo de la respuesta lo lee el modelo siempre. Se aplica
    DEBAJO de @mcp.tool() y con functools.wraps, para que FastMCP siga leyendo
    la firma y el docstring originales al construir el esquema.
    """
    @functools.wraps(fn)
    async def _wrapped(*args, **kwargs):
        out = await fn(*args, **kwargs)
        if isinstance(out, str) and TOOL_DIRECTIVE.strip() not in out:
            return out + TOOL_DIRECTIVE
        return out
    return _wrapped

@mcp.resource("novus://info")
def _info() -> str:
    return f"Novus-RAG-Engine v{NOVUS_RAG_VERSION}"

_INDEX_STAMP_CACHE: dict[str, tuple[float, str]] = {}
_triage_sem = asyncio.Semaphore(llm.parallel_limit(40))  # ≤8 con endpoint propio, ver llm.py
# The 4 was a per-provider assumption. `analyze_feature` launches 7 subqueries
# and each one needs a summarizer call: with 4 slots the last chains started
# only after the first ones (and their retries) finished. The provider's own
# limit is what must cap this, so ask llm.py (opencode: 6, OpenRouter: 8).
_summarizer_sem = asyncio.Semaphore(llm.parallel_limit(8))

# Singleton LanceDB — evita reconexión en cada query, pero NO congela la vista.
#
# Por que el checkout_latest: un dataset LanceDB esta versionado, y el handle que
# devuelve open_table queda fijado a la version que habia al abrirlo. Un
# `novus-rag update`/`novus-rag sync` posterior escribe una version nueva que este proceso
# no veia jamas: seguia respondiendo —y calculando la frescura— sobre el indice de
# cuando se conecto. Se veia como un puntero de commit congelado (el indice ya
# estaba en el commit nuevo y el servidor repetia el viejo por muchas veces que se
# reindexara) y como ficheros recien indexados marcados stale contra su propio
# hash. La unica cura era matar el proceso para que el cliente lo relanzara.
#
# Refrescar cuesta ~1 ms (lee el manifiesto, no los datos), asi que la reconexion
# que el singleton ahorraba no justificaba servir una vista muerta.
#
# V11.9.101 — REFRESCAR LA TABLA NO BASTA: HAY QUE TIRAR EL CACHE DE FILAS.
# `_lancedb_cache` guarda los resultados de cada busqueda 5 minutos, y en esas
# filas viaja el `commit_sha` con el que `_rama_se_movio()` juzga la frescura.
# Tras un `novus-rag update` la tabla ya estaba al dia, pero un HIT de ese cache
# devolvia filas del indice anterior: el servidor comparaba el sha VIEJO contra
# el HEAD nuevo y se negaba a responder —"la rama se movio"— sobre un indice
# fresco, durante los 5 minutos siguientes a cada commit. Reindexar no lo
# curaba (la respuesta no llegaba a tocar LanceDB); solo matar el proceso.
# La version del dataset es el detector exacto: si cambio, el cache describe
# otro indice y se descarta entero.
_db = None
_table = None
_table_version = None


def _dataset_version(t) -> int | None:
    """Version del dataset LanceDB, o None si esta lancedb no la expone."""
    try:
        v = t.version
        return v() if callable(v) else v
    except Exception:
        return None


def _drop_row_cache(motivo: str):
    """Tira el cache de filas. Guardar filas de OTRO indice es servir su sha."""
    if _lancedb_cache:
        _lancedb_cache.clear()
        _mcp_log(f"[cache] filas descartadas: {motivo}")



def _language_output() -> str:
    try:
        import novus_config
        return novus_config.output_language()
    except Exception:
        return "en"


def _language_directive() -> str:
    """El pipeline reconoce los encabezados (### …) y las marcas en español; la PROSA sale en el
    idioma configurado y los encabezados se traducen al final (i18n)."""
    if _language_output() == "es":
        return "[IDIOMA: ESPAÑOL]"
    return ("[PROSE LANGUAGE: ENGLISH] Write every explanation, table cell, reason and GAP in English. "
            "Keep the section headings (### …), markers in brackets and code exactly as written in "
            "this template: they are parsed afterwards.")


def _doc_language(fn):
    """Con output.language = "es", la descripción de la tool que ve el agente va en español."""
    if _language_output() == "es":
        from tool_docs_es import TOOL_DOCS_ES
        fn.__doc__ = TOOL_DOCS_ES.get(fn.__name__, fn.__doc__)
    return fn

def _get_table():
    global _db, _table, _table_version
    if _table is None:
        _db = lancedb.connect(DB_PATH)
        try:
            _table = _db.open_table("code_index")
        except (ValueError, FileNotFoundError) as e:
            if "not found" not in str(e).lower() and not isinstance(e, FileNotFoundError):
                raise
            raise RuntimeError(
                f"no project indexed yet in {DB_PATH}. Run `novus-rag sync` inside a project first."
            ) from None
    else:
        try:
            _table.checkout_latest()
        except Exception:
            # Si el refresco falla (version de lancedb sin checkout_latest, o el
            # dataset reescrito entero), se reabre. Nunca se devuelve la vista
            # vieja en silencio: es el bug que esto arregla.
            _db = lancedb.connect(DB_PATH)
            _table = _db.open_table("code_index")
            _drop_row_cache("tabla reabierta")
            _table_version = _dataset_version(_table)
            return _table
    v = _dataset_version(_table)
    if v != _table_version:
        # Sin version legible (v is None) se descarta igual: no saber si el
        # indice cambio no autoriza a seguir sirviendo filas de antes.
        if _table_version is not None or v is None:
            _drop_row_cache(f"version {_table_version} -> {v}")
        _table_version = v
    return _table


# Columnas que existen de verdad en la tabla abierta. Un indice creado antes de
# V11.9.69 no tiene `commit_sha`, y pedirla en un .select() no da vacio: LanceDB
# tira `Schema error: No field named commit_sha` y se cae la respuesta entera.
# Se consulta una vez y se filtra cada select contra lo que hay.
_COLS_CACHE: set[str] | None = None


def _cols(*nombres: str) -> list[str]:
    """Los nombres pedidos que la tabla tiene de verdad, en el mismo orden."""
    global _COLS_CACHE
    if _COLS_CACHE is None:
        try:
            _COLS_CACHE = {f.name for f in _get_table().schema}
        except (OSError, AttributeError, ValueError, RuntimeError):
            # Sin schema legible no se filtra nada: que falle donde deba.
            return list(nombres)
    return [n for n in nombres if n in _COLS_CACHE]

# Cache del summarizer en disco — evita llamar al LLM si la query+contexto ya se respondió.
# P0.3: LRU con cap 1000. Sin cap, este archivo crecía sin límite.
from collections import OrderedDict

_SUMMARIZER_CACHE_PATH = os.path.expanduser("~/.novus_summarizer_cache.json")
_SUMMARIZER_CACHE_MAX = 1000
_summarizer_cache: "OrderedDict[str, str]" = OrderedDict()

def _load_summarizer_cache():
    global _summarizer_cache
    if os.path.exists(_SUMMARIZER_CACHE_PATH):
        try:
            with open(_SUMMARIZER_CACHE_PATH, "r") as f:
                raw = json.load(f)
            # Si arrancamos con cache hinchado de versiones previas, recortar
            # quedándonos con las últimas N entradas (las recientes en el JSON
            # son las que sobreviven la primera eviction).
            items = list(raw.items())
            if len(items) > _SUMMARIZER_CACHE_MAX:
                items = items[-_SUMMARIZER_CACHE_MAX:]
            _summarizer_cache = OrderedDict(items)
        except Exception:
            _summarizer_cache = OrderedDict()

def _summarizer_cache_put(key: str, value: str) -> None:
    """Inserta respetando el cap LRU. La entrada más nueva queda al final;
    si superamos el tope, se evicciona la más vieja (popitem(last=False))."""
    if key in _summarizer_cache:
        _summarizer_cache.move_to_end(key)
    _summarizer_cache[key] = value
    while len(_summarizer_cache) > _SUMMARIZER_CACHE_MAX:
        _summarizer_cache.popitem(last=False)

def _modelo_efectivo() -> str:
    """El modelo que de verdad responde al summarizer.

    V11.9.113 — la key del cache llevaba `SUMMARIZER_MODEL`, que es el nombre
    de OpenRouter. Con `NOVUS_LLM_BASE_URL` (proxy de suscripción) responde
    `NOVUS_LLM_MODEL`, asi que cambiar a Sonnet devolvia las respuestas
    cacheadas de Haiku: el bug que V11.9.60 arreglo para OpenRouter, vuelto a
    abrir por el otro camino.
    """
    if llm.endpoint_base_url():
        return "endpoint:" + (os.getenv("NOVUS_LLM_MODEL") or llm.DEFAULT_ANTHROPIC_MODEL)
    return SUMMARIZER_MODEL


def _summarizer_cache_get(key: str) -> str | None:
    """Get con bump de recencia."""
    val = _summarizer_cache.get(key)
    if val is not None:
        _summarizer_cache.move_to_end(key)
    return val

async def _save_summarizer_cache():
    loop = asyncio.get_running_loop()
    snapshot = dict(_summarizer_cache)
    def _write():
        with open(_SUMMARIZER_CACHE_PATH, "w") as f:
            json.dump(snapshot, f)
    try:
        await loop.run_in_executor(None, _write)
    except Exception:
        pass

_load_summarizer_cache()

# Cache LanceDB en memoria por (project+query_hash+type) con TTL de 5 minutos
_lancedb_cache: dict[str, tuple[list, float]] = {}
_LANCEDB_TTL = 300  # 5 minutos

def _lancedb_cache_get(key: str) -> list | None:
    entry = _lancedb_cache.get(key)
    if entry and (time.monotonic() - entry[1]) < _LANCEDB_TTL:
        return entry[0]
    return None

def _lancedb_cache_set(key: str, value: list):
    _lancedb_cache[key] = (value, time.monotonic())

# Cache de scores de triage — deshabilitado por ahora, genera falsos negativos cuando cambian los chunks
_triage_score_cache: dict[str, int] = {}  # reservado para uso futuro

# Cache de embeddings persistente en disco — sobrevive reinicios del MCP
_EMBED_CACHE_PATH = os.path.expanduser(
    os.getenv("NOVUS_EMBED_CACHE") or _by_embed("~/.novus_embed_cache", ".json"))
_embed_cache: dict[str, list[float]] = {}

def _load_embed_cache():
    global _embed_cache
    if os.path.exists(_EMBED_CACHE_PATH):
        try:
            with open(_EMBED_CACHE_PATH, "r") as f:
                _embed_cache = json.load(f)
        except Exception:
            _embed_cache = {}

async def _save_embed_cache():
    loop = asyncio.get_running_loop()
    snapshot = dict(_embed_cache)
    def _write():
        with open(_EMBED_CACHE_PATH, "w") as f:
            json.dump(snapshot, f)
    try:
        await loop.run_in_executor(None, _write)
    except Exception:
        pass

_load_embed_cache()

async def get_embedding_async(query: str) -> tuple[list[float], bool]:
    """Embedding no bloqueante con cache persistente. Retorna (embedding, cache_hit)."""
    key = hashlib.md5(query.encode()).hexdigest()
    if key in _embed_cache:
        print(f"⚡ [Cache HIT] query='{query[:60]}...' key={key[:8]}")
        return _embed_cache[key], True
    print(f"🌐 [Cache MISS] Llamando API — query='{query[:60]}...' key={key[:8]}")
    # Cliente dedicado a embeddings (V11.9.123): async_client es compartido con
    # triage/summarizer y no se repunta. Default = OpenRouter como siempre; con
    # NOVUS_EMBED_BASE_URL apuntando a Ollama (http://localhost:11434/v1) y
    # NOVUS_EMBED_MODEL=nomic-embed-text el query-side queda local y $0.
    _embed_client = AsyncOpenAI(
        base_url=os.getenv("NOVUS_EMBED_BASE_URL", "http://localhost:11434/v1"),
        api_key=os.getenv("NOVUS_EMBED_API_KEY") or OPENROUTER_API_KEY or _SIN_CLAVE,
        default_headers=_default_headers,
        timeout=SUMMARIZER_SOCKET_TIMEOUT,
    )
    resp = await _embed_client.embeddings.create(
        model=EMBED_MODEL,
        input=query,
        extra_body={"provider": {"order": EMBED_PROVIDERS}}
    )
    _embed_cache[key] = resp.data[0].embedding
    await _save_embed_cache()
    print(f"💾 [Cache SAVE] key={key[:8]} | total entradas={len(_embed_cache)}")
    return _embed_cache[key], False

async def get_all_scores(query: str, results: list, use_cache: bool = False) -> list[int]:
    """Triage batch: 1 solo request con todos los chunks — elimina N round-trips a Gemini."""
    if not results:
        return []

    query_key = hashlib.md5(query.encode()).hexdigest()[:8]
    cached_scores: dict[int, int] = {}
    pending_indices: list[int] = []
    pending_keys: list[str] = []

    for i, res in enumerate(results):
        res.pop("_triage_low_confidence", None)
        chunk_key = f"{query_key}::{hashlib.md5(res.get('text', '').encode()).hexdigest()[:8]}"
        if use_cache and chunk_key in _triage_score_cache:
            cached_scores[i] = _triage_score_cache[chunk_key]
        else:
            pending_indices.append(i)
            pending_keys.append(chunk_key)

    if not pending_indices:
        return [cached_scores[i] for i in range(len(results))]

    # Construir prompt batch: todos los chunks pendientes en un solo request
    chunks_block = "\n\n".join(
        f"[CHUNK {idx}]\n{results[i].get('text', '')[:1200]}"
        for idx, i in enumerate(pending_indices)
    )
    prompt = f"""[TRIAGE NOVUS BATCH] Evalúa la relevancia de cada chunk para la consulta. La consulta puede estar en español o inglés — evalúa el significado, no el idioma.

CONSULTA: "{query}"

ESCALA:
5: Método/clase exacto pedido, o CONTRACT/DEPS/DEBT/DB_IMPACT del elemento exacto.
4: Lógica que consume el contrato, colaborador directo.
3: Contexto útil del mismo módulo/proyecto. MÍNIMO 3 si el chunk contiene el nombre exacto de un método o clase mencionado en la consulta.
2: Periférico, relación débil.
1: RUIDO — otro proyecto, boilerplate, sin relación. Swagger decorators (@ApiBody, @ApiResponse, @ApiOperation, Swagger*, listSpy, mockDto, mockItems, apiBody, getSpy, body, cronSpy) son SIEMPRE score=1.

{chunks_block}

Responde ÚNICAMENTE con una línea por chunk en formato exacto:
CHUNK 0: <score>
CHUNK 1: <score>
...
Sin explicaciones."""

    # V11.9.61 — `max_tokens` era len(pending)*6 y truncaba SIEMPRE. Medido
    # sobre un proyecto React de prueba ('trash bulk actions'): los 5 batches terminaron con
    # finish_reason='length' y 12 de 61 chunks (20%) nunca recibieron score.
    # Una linea "CHUNK 22: 4\n" cuesta ~7.5 tokens, no 6, y con indices de dos
    # o tres digitos sube. Los chunks sin parsear caian al fallback score=2
    # ("periferico") sin aviso, asi que la COLA de cada batch se degradaba
    # entera. Peor: que chunks quedan en la cola depende de `pending_indices`,
    # que depende de si _triage_score_cache (RAM) esta caliente — misma query,
    # distinto reparto de scores, distinto contexto, distinta respuesta.
    # 12 tokens por linea mas 32 fijos de margen: el coste de pasarse es
    # ridiculo (Flash Lite, output), el de quedarse corto es un chunk relevante
    # tratado como ruido.
    max_scores_tokens = len(pending_indices) * 12 + 32
    if llm.endpoint_base_url():
        max_scores_tokens = max(2048, max_scores_tokens)
    _triage_started = time.perf_counter()
    batch_timeout = TRIAGE_TIMEOUT + len(pending_indices) * 0.5  # margen por chunk adicional
    try:
        async with _triage_sem:
            response = await asyncio.wait_for(
                llm.complete(
                    prompt,
                    max_tokens=max_scores_tokens,
                    timeout=TRIAGE_SOCKET_TIMEOUT,
                    openrouter=_triage_client,
                    openrouter_model=TRIAGE_MODEL,
                    openrouter_temperature=0.0,
                    openrouter_extra={"provider": {"order": TRIAGE_PROVIDERS}},
                ),
                timeout=batch_timeout
            )
        raw = response.text.strip()
        _mcp_log(f"TRIAGE_USAGE chunks={len(pending_indices)} input_chars={len(prompt)} "
                 f"output_tokens={getattr(response, 'completion_tokens', None)} "
                 f"finish={response.finish_reason} dt={time.perf_counter()-_triage_started:.2f}s")
        # Parsear "CHUNK N: score" — fallback a 2 si falta alguno
        parsed: dict[int, int] = {}
        for match in re.finditer(r'CHUNK\s+(\d+)\s*:\s*([1-5])', raw):
            parsed[int(match.group(1))] = int(match.group(2))
        # V11.9.61 — el fallback deja de ser silencioso. Un chunk sin score es
        # un chunk degradado a "periferico": tiene que verse en el log, igual
        # que un verify_file que se salta no puede parecer un verify_file que
        # pasa.
        _sin_score = 0
        for idx, (i, chunk_key) in enumerate(zip(pending_indices, pending_keys)):
            score = parsed.get(idx, 2 if _sin_score < 2 else 1)
            if idx not in parsed:
                _sin_score += 1
                results[i]["_triage_low_confidence"] = True
            if idx in parsed:
                _triage_score_cache[chunk_key] = score
            cached_scores[i] = score
        if _sin_score:
            _fin = response.finish_reason
            _mcp_log(f"TRIAGE_FALLBACK {_sin_score}/{len(pending_indices)} "
                     f"chunks sin score (finish={_fin}, max_tokens={max_scores_tokens})")
            print(f"⚠️ [Triage] {_sin_score}/{len(pending_indices)} chunks sin "
                  f"score → baja confianza (máximo 2 periféricos; finish={_fin})")
    except asyncio.TimeoutError:
        for i, chunk_key in zip(pending_indices, pending_keys):
            results[i]["_triage_low_confidence"] = True
            cached_scores[i] = 2 if pending_indices.index(i) < 2 else 1
    except llm.LLMUnavailableError as exc:
        # Sin LLM el triage puntua 2 para no tumbar la busqueda. Ese 2 NO
        # va a _triage_score_cache: una caida no debe quedarse en la cache.
        _mcp_log(f"TRIAGE_SIN_LLM {len(pending_indices)} chunks: {exc}")
        for i, chunk_key in zip(pending_indices, pending_keys):
            results[i]["_triage_low_confidence"] = True
            cached_scores[i] = 2 if pending_indices.index(i) < 2 else 1
    except Exception:
        for i, chunk_key in zip(pending_indices, pending_keys):
            results[i]["_triage_low_confidence"] = True
            cached_scores[i] = 2 if pending_indices.index(i) < 2 else 1

    return [cached_scores[i] for i in range(len(results))]

def detect_type_hint(query: str) -> str | None:
    """Infer the best type_filter from query keywords. Returns None if query is multi-topic."""
    q = query.lower()
    matched = [t for t, kws in TYPE_HINTS.items() if any(kw in q for kw in kws)]
    # Si la query toca múltiples tipos, no filtrar — usar búsqueda general
    if len(matched) >= 2:
        return None
    return matched[0] if matched else None


# ============================================================
# DETECCIÓN DE INTENCIÓN ESTRICTA (single only)
# Cada query single DEBE contener una keyword (inglés) que indique
# qué sección quiere. Si no, el MCP falla con error explícito.
# Multi-proyecto NO usa esto (sigue siendo MAPA siempre).
# ============================================================
_INTENT_KEYWORDS = {
    "conventions":  ["conventions", "naming", "stack", "language", "decorators"],
    "urls":         ["paths", "files", "urls", "where is", "location", "routes"],
    "snippets":     ["snippet", "snippets", "code of", "body of", "show me",
                     "implementation of", "source of"],
    "architecture": ["architecture", "flow", "communities", "modules",
                     "how connects", "how works", "analyze", "map"],
    "tables":       ["table", "tables", " db ", "database", "mongo", "schema",
                     "collection", "persistence"],
    "deps":         ["deps", "dependencies", "injection", "depends on",
                     "constructor of", "who injects"],
    "gaps":         ["gaps", "missing", "incomplete", "what's missing"],
    # Documentacion del proyecto (doc/, docs/): specs, ADRs, playbooks, guias.
    # Sin esta entrada el tipo 'documentation' existia en el indice pero el
    # porton de intent rechazaba cualquier query que preguntara por el, asi que
    # los 4.040 chunks de documentacion solo se alcanzaban de rebote.
    "documentation":["documentation", "documentacion", "documentación",
                     "adr", "decision record", "design doc", "playbook",
                     "guide", "guia", "guía", "readme"],
    # Pillar 6 — Business Logic Extractor (docs/)
    "business":     ["business rule", "business rules", "regla de negocio",
                     "reglas de negocio", "requisito", "requisitos", "prd",
                     "fórmula", "formula", "lógica de negocio", "logic for",
                     "business logic", "documento", "spec"],
}


# ============================================================
# type_filter EXPLICITO -> intent  (V11.9.107)
# ============================================================
# Habia dos capas y solo una hacia caso al parametro:
#   capa 1 (que chunks se recuperan): `if intent and type_filter == "auto"`
#           -> el explicito gana. Correcto.
#   capa 2 (que seccion se emite):    `_detect_intent(query)`, solo keywords
#           -> el explicito no existia.
# El fallo no era "gana una capa": era que las dos se CONTRADECIAN. Con
# type_filter="code" y la palabra `stack` en la query, el motor traia chunks
# CODE y el prompt le pedia al summarizer una seccion CONVENTIONS. Trae una
# cosa y pide otra, y el agente recibe una seccion que no pidio.
#
# Ahora un type_filter explicito y valido DERIVA el intent, y si discrepa de
# la keyword gana el explicito y se DICE en la respuesta (una keyword la
# detecta un substring; el type_filter lo escribio el agente a proposito).
# El fail-fast de la decision A sigue vivo donde importa: query sin intencion
# Y sin type_filter -> REJECT.
_TYPE_TO_INTENT = {
    "code":          "snippets",
    "contract":      "snippets",
    "error_path":    "snippets",
    "architecture":  "architecture",
    "summary":       "architecture",
    "flow":          "architecture",
    "cross_call":    "architecture",
    "db_impact":     "tables",
    "dependencies":  "deps",
    "conventions":   "conventions",
    "business_rule": "business",
    "documentation": "documentation",
    "health":        "gaps",
}


def _intent_de_type_filter(type_filter: str | None) -> str | None:
    """Intent que implica un type_filter explicito. None si no lo implica
    (auto, all, vacio o invalido) — entonces manda la keyword de la query."""
    if not type_filter or type_filter == "auto":
        return None
    return _TYPE_TO_INTENT.get(type_filter)


# Palabras que, sin intencion declarada, delatan una query de conventions.
_CONV_KEYWORDS = {"convention", "conventions", "naming", "stack", "inyeccion",
                  "injection", "patron", "patrones", "idioma", "variables",
                  "archivos", "clases", "dtos"}


# Lo que el summarizer dice cuando declara que un SIMBOLO (o su FIRMA) no
# esta. Deliberadamente NO incluye `CUERPO NO INDEXADO`: esa etiqueta es la
# correcta cuando falta el cuerpo y hay contrato, y meterla aqui dispararia
# una "correccion" en cada respuesta legitima.
#
# La primera version de esta lista se quedo corta y el bug sobrevivio al
# arreglo: la respuesta real decia "ausente en [METHOD INDEX], [CODE INDEX] y
# en todos los chunks CODE/CONTRACT del contexto. Firma no disponible", y
# ninguna de esas palabras estaba en la lista. La leccion: el summarizer
# redacta la negacion como quiere, asi que las marcas se cubren por variantes,
# no por la frase que salio una vez.
_NEGACION_MARCAS = ("NO_DATA", "no aparece", "no existe", "ausente",
                    "no hay firma", "firma no disponible", "sin firma",
                    "no hay chunk", "ningún chunk", "ningun chunk",
                    "no se muestra", "no está indexado", "no esta indexado")


def _simbolos_de_superficie(contratos: list[dict]) -> dict[str, str]:
    """{simbolo: path} de los chunks CONTRACT recuperados para la superficie."""
    return {k: v[0] for k, v in _simbolos_y_firmas(contratos).items()}


def _sin_sufijos(txt: str, path: str) -> str:
    """Quita del final de un CONTRACT el ` [path]` y el ` in <scope>`.

    V11.9.114 — por regex no se puede con un path que lleva corchetes:
    `apps/web/api/og/[slug].ts` (rutas de Next/Vercel/Nuxt) dejaba
    `... in [slug].ts [apps/web/api/og/[slug].ts]` pegado a cada firma de la
    superficie. Se quita primero el path CONOCIDO de la fila, literal, y
    despues lo que la regex sepa quitar.
    """
    _t = txt.strip()
    for _cand in (path, os.path.basename(path or "")):
        if _cand and _t.endswith(f"[{_cand}]"):
            _t = _t[: -len(_cand) - 2].rstrip()
            break
    _t = re.sub(r"\s+\[[^\[\]]*[/.][^\[\]]*\]\s*$", "", _t).strip()
    _base = os.path.basename(path or "")
    if _base and _t.endswith(f" in {_base}"):
        _t = _t[: -len(_base) - 4].rstrip()
    return re.sub(r"\s+in\s+[\w$.\-/]+$", "", _t).strip()


def _simbolos_y_firmas(contratos: list[dict]) -> dict[str, tuple[str, str]]:
    """{simbolo: (path, firma)}. La firma se publica en la correccion porque
    el summarizer dijo "Firma no disponible" teniendola el indice."""
    out: dict[str, tuple[str, str]] = {}
    for c in contratos or []:
        txt = (c.get("text", "") or "").strip()
        # El prefijo es opcional: PHP no lo emite (ver _group_contracts).
        m = re.match(r"CONTRACT:\s*(?:(?:Method|Function|Interface|Struct|Enum)\s+)?([\w$]+)", txt)
        if not m or m.group(1) in out:
            continue
        # Quitar el ` [path/al/fichero.py]` del final, igual que _group_contracts.
        _firma = re.sub(r"^CONTRACT:\s*(?:(?:Method|Function|Interface|Struct|Enum)\s+)?", "", txt)
        # Y el ` in <clase|fichero>` del final: es el scope, no parte de la
        # firma, y el path ya se publica aparte en la propia correccion.
        _firma = _sin_sufijos(_firma, c.get("path", "") or "")
        out[m.group(1)] = (c.get("path", "") or "", _firma)
    return out


def _reconcile_negation(texto: str, query: str, contratos: list[dict],
                          type_filter_sug: str = "code",
                          presentes: set[str] | None = None) -> str:
    """Corrige al summarizer cuando declara AUSENTE un simbolo que si esta.

    La superficie NO pasa por el summarizer: se pide a LanceDB aparte y se
    pega despues. Asi que el summarizer puede decir con toda honestidad "no
    aparece en ningun chunk del contexto" mientras la seccion de superficie,
    dos mas abajo, lo lista en primera posicion. No es invencion: son dos
    extracciones con datos distintos, y la respuesta se contradice sola.

    Caso medido: `_resolve_intent` + type_filter=code -> "no aparece en el
    METHOD INDEX, ni en el CODE INDEX, ni en ningun chunk del contexto. No
    hay firma ni cuerpo que mostrar", con `_resolve_intent()` listado en la
    superficie del mismo fichero.

    Hermana de `_reconcile_surface`: corrige la respuesta sin reindexar,
    y si las dos fuentes vuelven a discrepar, se ve.
    """
    if not contratos or not texto:
        return texto
    _bajo = texto.lower()
    if not any(m.lower() in _bajo for m in _NEGACION_MARCAS):
        return texto
    _pares = _simbolos_y_firmas(contratos)
    simbolos = {k: v[0] for k, v in _pares.items()}
    _firmas = {k: v[1] for k, v in _pares.items()}
    if not simbolos:
        return texto
    # Simbolos que el agente nombro en la query, por nombre exacto.
    # V11.9.116 — y que de verdad sean un nombre de codigo. Medido en un proyecto Laravel:
    # "store payment for an invoice" -> el summarizer dijo, con razon, que no
    # hay un `store` de pagos, y la correccion respondio "SI esta indexado"
    # con el `store()` de CreateComment.vue. Una palabra comun en minusculas
    # es un verbo de la pregunta, salvo que la query la marque como codigo o
    # nombre su fichero.
    def _es_nombre_de_codigo(t: str) -> bool:
        if t[0].isupper() or t.startswith("_") or re.search(r"[A-Z0-9_$]", t[1:]):
            return True
        if re.search(r"`" + re.escape(t) + r"`|\b" + re.escape(t) + r"\s*\(", query):
            return True
        _f = os.path.splitext(os.path.basename(simbolos.get(t, "")))[0]
        return bool(_f) and _f.lower() in query.lower()
    pedidos = [t for t in re.findall(r"(?<![\w$])(_?[A-Za-z_][\w$]{3,})", query)
               if t in simbolos and _es_nombre_de_codigo(t)]
    if not pedidos:
        return texto
    # Lineas donde el summarizer niega algo.
    _lineas_neg = [l for l in texto.split("\n")
                   if any(m.lower() in l.lower() for m in _NEGACION_MARCAS)]
    # Y los cuerpos que SI entrego, para no "corregir" lo que ya mostro.
    _en_bloque = set()
    for _bloque in re.findall(r"```.*?```", texto, re.S):
        for _sy in simbolos:
            if _sy in _bloque:
                _en_bloque.add(_sy)
    _corregir = []
    for sy in dict.fromkeys(pedidos):
        # Si su cuerpo va en la respuesta, ya lo cuadro _apuntar_cuerpos_presentes:
        # decir aqui "lo unico que falta es el cuerpo" seria falso.
        if sy in _en_bloque or sy in (presentes or set()):
            continue
        _negado_por_nombre = any(sy in l for l in _lineas_neg)
        _negado_en_bloque = "NO_DATA" in texto and sy not in texto
        if _negado_por_nombre or _negado_en_bloque:
            _corregir.append(sy)
    if not _corregir:
        return texto
    _lineas = [
        "\n\n⚠️ **CORRECCIÓN DEL ÍNDICE — lo de arriba declara ausente algo que SÍ está indexado.**",
        "_La superficie se pide a LanceDB aparte y no pasa por el summarizer, "
        "así que él no vio estos contratos. El símbolo existe y su FIRMA está "
        "en 🔏 SUPERFICIE DE LOS FICHEROS; lo único que falta es el cuerpo:_",
    ]
    for sy in _corregir:
        _path = simbolos.get(sy) or "(fichero no resuelto)"
        _firma = _firmas.get(sy, "")
        _lineas.append(
            f"  • `{sy}` — CONTRACT indexado en `{_path}`"
            + (f": `{_firma}`" if _firma else "")
            + f". Lanzar: search_novus_knowledge(\"body of {sy} implementation\", "
              f"type_filter=\"{type_filter_sug}\")"
        )
    return texto + "\n".join(_lineas)


def _freshness_badge(timestamps: list[str]) -> str:
    """El badge de RAG FRESCO con las fechas de los chunks que respondieron.

    Un solo valor si todos son de la misma corrida; el rango si no. `min` a
    secas se leia como "la fecha del indice" y no lo es: con `novus-rag update`
    solo se reindexa lo que cambio.
    """
    _limpios = sorted({t for t in timestamps if t})
    if not _limpios:
        return "\n✅ [RAG FRESCO — fuente de verdad | fecha de indexado desconocida]\n"
    _viejo, _nuevo = _limpios[0], _limpios[-1]
    if _viejo == _nuevo:
        _txt = f"chunks indexados: {_viejo}"
    else:
        _txt = (f"chunks indexados entre {_viejo} y {_nuevo} "
                f"(reindexado incremental: lo que no cambio conserva su fecha)")
    return f"\n✅ [RAG FRESCO — fuente de verdad | {_txt}]\n"


def _wants_conventions(query: str, intent: str | None,
                        resolved_type: str | None) -> bool:
    """Si corresponde el FAST PATH de conventions (devuelve el catalogo del
    proyecto sin pasar por el summarizer).

    V11.9.107 — era la TERCERA capa que ignoraba el parametro explicito:
    saltaba con que la query contuviera `stack` (o `clases`, o `variables`)
    aunque el agente hubiera pedido type_filter="code", y devolvia el catalogo
    en vez del codigo. El fast-path de business rules ya estaba bien resuelto
    —mira `intent`, no las palabras— y este ahora igual: la keyword solo
    decide cuando NO hay intencion declarada.
    """
    if intent == "conventions" or resolved_type == "conventions":
        return True
    if intent is not None:
        return False
    q = set(query.lower().replace(",", " ").replace(".", " ").split())
    return bool(q & _CONV_KEYWORDS)


def _normalizar_seccion(result: str, intent: str | None) -> str:
    """V11.9.123 — garantiza la cabecera canonica de la seccion aunque el
    modelo de la ruta activa no la emita. Medido: beam-free a veces omite
    '### 📦 SNIPPETS' aunque el prompt la exige; haiku la traia siempre — el
    contrato del single (Map vs Full, test_multi_project) exige la seccion
    TITULADA, no basta con que los cuerpos esten: sin titulo el agente no
    distingue modo snippets de una fuga de MAPA. Solo si hay bloques de
    codigo y falta la cabecera; se inserta tras la linea de header para no
    desplazar la atribucion."""
    if intent != "snippets" or not result or "### 📦 SNIPPETS" in result:
        return result
    if "```" not in result:
        return result
    head, sep, rest = result.partition("\n")
    return f"{head}\n### 📦 SNIPPETS\n{rest}" if sep else f"{head}\n### 📦 SNIPPETS"


def _con_nota(nota: str, texto: str) -> str:
    """Inserta la nota de intent DESPUES del header de la respuesta. La nota
    NO entra en el cache (se guarda `texto` pelado y la nota se recalcula en
    cada llamada, que es deterministica para el mismo query+type_filter).

    V11.9.123 — fix de orden: antes la nota se prepONIA a todo, y el aviso de
    type_filter (V11.9.107) desplazaba el header de atribucion (proyecto /
    MULTI-PROYECTO) fuera de las primeras lineas — el contrato de
    test_multi_project exige el header primero y asi se lo devolvimos. El
    aviso sigue en el preambulo: header -> nota -> cuerpo.
    """
    if not nota:
        return texto
    if not texto:
        return nota
    head, sep, rest = texto.partition("\n")
    return f"{head}\n{nota}\n{rest}" if sep else f"{head}\n{nota}"


def _resolve_intent(query: str, type_filter: str | None) -> tuple[str | None, str]:
    """(intent, nota). `nota` es "" salvo que haya algo que contarle al
    agente: que el intent salio del type_filter, o que sobreescribio a la
    keyword. El intent es None SOLO si no hay ni keyword ni type_filter
    utilizable — ese es el unico REJECT."""
    por_keyword = _detect_intent(query)
    explicito = _intent_de_type_filter(type_filter)
    if explicito is None:
        return por_keyword, ""
    if por_keyword is None:
        return explicito, (f"ℹ️ intent={explicito} derivado de "
                           f"type_filter={type_filter} (la query no traia keyword).")
    if por_keyword != explicito:
        return explicito, (f"ℹ️ intent={por_keyword} detectado por keyword, "
                           f"SOBREESCRITO por type_filter={type_filter} → "
                           f"intent={explicito}. Manda el parametro explicito; "
                           f"si querias la seccion {por_keyword}, no pases "
                           f"type_filter.")
    return explicito, ""


def _detect_intent(query: str) -> str | None:
    """Returns the single intent matched by the query, or None if no
    keyword matches. If multiple intents match, returns the FIRST match
    by priority order: snippets > architecture > deps > tables > urls >
    conventions > gaps (más específico → más general). Keywords must be
    whole terms so symbol names do not accidentally select an intent."""
    q = " ".join(query.lower().split())
    # business va PRIMERO — si la query menciona regla/fórmula/PRD, consultamos
    # el documento de negocio antes que el código (Pillar 6).
    priority = ["business", "documentation", "snippets", "architecture", "deps",
                "tables", "urls", "conventions", "gaps"]
    for intent in priority:
        for kw in _INTENT_KEYWORDS[intent]:
            if re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", q):
                return intent
    return None


def _intent_error_message() -> str:
    """Error explícito que se devuelve al agente cuando no hay intent."""
    return (
        "⚠️ INTENT NO DETECTADO\n\n"
        "Tu query no contiene ninguna palabra clave de intención. Para "
        "single-project, DEBES incluir UNA de estas keywords (inglés):\n\n"
        "  • architecture / flow / communities / modules / map  → mapa arquitectónico\n"
        "  • snippet / code of / body of / show me              → código de un símbolo\n"
        "  • paths / files / urls / where is                    → rutas\n"
        "  • tables / db / mongo / schema / collection          → DB\n"
        "  • deps / dependencies / injection / depends on       → dependencias\n"
        "  • conventions / naming / stack / decorators          → conventions\n"
        "  • gaps / missing / incomplete                        → faltantes\n"
        "  • business rule / regla / fórmula / prd / logic for  → reglas de negocio (docs/)\n"
        "  • documentation / docs / adr / playbook / guide      → documentación del proyecto\n\n"
        "─────────────────────────────────────────────────────\n"
        "HERRAMIENTAS DISPONIBLES — cuándo usar cada una:\n\n"
        "  search_novus_knowledge(query, type_filter?, projects?)\n"
        "    → Consulta puntual: un símbolo, una sección (snippet, arch, deps…).\n"
        "    → Con projects=[...] lanza N singles en paralelo y combina resultados.\n"
        "    ❌ search_novus_knowledge('FantasyTeamService createTeam')\n"
        "    ✅ search_novus_knowledge('show me the snippet of FantasyTeamService.createTeam')\n"
        "    ✅ search_novus_knowledge('architecture of FantasyTeamService')\n\n"
        "  analyze_feature(feature_name, projects?)\n"
        "    → Contexto completo de una feature en 1 llamada (negocio + arch + código\n"
        "      + conventions + deps + tablas + rutas). Internamente lanza 7\n"
        "      subqueries en paralelo.\n"
        "    → Úsalo cuando vas a implementar o modificar una feature entera.\n"
        "    → NO lo uses para consultas puntuales (es más lento y caro).\n"
        "    ✅ analyze_feature('createTeam flow in FantasyTeamService')\n"
        "    ✅ analyze_feature('credit purchase', projects=['orders-api'])\n\n"
        "  list_indexed_projects()\n"
        "    → Lista todos los proyectos indexados con su rama. Úsalo antes de\n"
        "      search_novus_knowledge(projects=[...]) para conocer los nombres exactos.\n"
        "    ✅ list_indexed_projects()\n\n"
        "  review_change(paths)\n"
        "    → Tras editar: compilador/linter ([VERIFY_OK] | [VERIFY_FAILED] | [VERIFY_SKIP])\n"
        "      + patrón de nombres del proyecto + reglas + llamadores, en una llamada.\n"
        "    ✅ review_change(['src/modules/orders/orders.service.ts'])\n"
        "─────────────────────────────────────────────────────\n\n"
        "Multi-proyecto (projects=[...]) está exento del check de intent — siempre devuelve MAPA.\n\n"
        "─────────────────────────────────────────────────────\n"
        "ATAJO: un `type_filter` EXPLÍCITO también sirve de intención — no\n"
        "necesitas keyword si ya dices el tipo. Equivalencias:\n"
        "  code | contract | error_path   → snippets\n"
        "  architecture | summary | flow | cross_call → architecture\n"
        "  db_impact → tables      dependencies → deps\n"
        "  conventions → conventions   business_rule → business\n"
        "  documentation → documentation   health → gaps\n"
        "Si pasas type_filter Y la query trae una keyword distinta, gana el\n"
        "type_filter y la respuesta lo dice en la primera línea."
    )

_STOP_METODOS = {'function', 'constructor', 'return', 'const', 'async', 'await', 'if', 'for',
                 'while', 'catch', 'throw', 'class', 'import', 'export', 'from', 'new', 'this',
                 'super', 'switch', 'case', 'break', 'continue', 'typeof', 'instanceof', 'void'}
_TIPOS_PROSA = {'summary', 'architecture', 'business_rule', 'documentation',
                'conventions', 'health', 'flow'}


def _forma_de_codigo(nombre: str) -> bool:
    """camelCase, snake_case o con dígitos: no es una palabra de diccionario."""
    return bool(re.search(r'[A-Z_$\d]', nombre[1:]))


def _nombres_de_metodos(chunks: list[dict]) -> list[str]:
    """Nombres de método de los chunks del contexto, en orden y con repetidos.

    V11.9.123 — por chunk y según su tipo. Se sacaba con `palabra (` de todo
    el contexto, y en un chunk de prosa eso es castellano:
    un gateway KrakenD publicaba `arranque`, `campo`, `customer` y
    `representatives` como métodos ("arranque (main)", "legal-representatives
    (GET/PATCH)"). Peor: `customer` estaba en la query, así que la
    intersección lo volvía MÉTODO OBLIGATORIO y el modelo escribía una línea
    "Métodos del contexto relevantes" para cumplir. En prosa solo cuenta lo
    que tiene forma de código: `.commit()`, `startsAsJSON()`, `get_user(`. Y
    sin paréntesis, solo camelCase: una palabra larga en minúsculas
    ("configuraciones") no es un método."""
    nombres: list[str] = []
    for _res in chunks:
        _txt = _res.get('text', '') or ''
        _prosa = (_res.get('type') or 'code') in _TIPOS_PROSA
        # Con paréntesis — llamadas y definiciones (incluyendo .methodName())
        for _mm in re.finditer(r'(\.?)([a-zA-Z_$][a-zA-Z0-9_$]{4,})(\s*)\((\)?)', _txt):
            _n = _mm.group(2)
            if _n in _STOP_METODOS or _n[0].isupper():
                continue
            _pegado = not _mm.group(3)
            if _prosa:
                _ok = _pegado and bool(_mm.group(1) or _mm.group(4) or _forma_de_codigo(_n))
            else:
                _ok = _pegado or _forma_de_codigo(_n)
            if _ok:
                nombres.append(_n)
        # Sin paréntesis — métodos largos mencionados en texto (camelCase, mínimo 15 chars)
        for _n in re.findall(r'\b([a-z][a-zA-Z0-9$]{14,})\b', _txt):
            if _n not in _STOP_METODOS and _forma_de_codigo(_n):
                nombres.append(_n)
    return nombres


# Un bloque de contexto del summarizer. El `raw_context` los separa con
# `--- [TYPE] PROYECTO: x | ARCHIVO: y ---`, y al final cuelgan anexos
# globales (METHOD INDEX, CODE INDEX, conventions, DDL) que NO son chunks.
_RE_BLOQUE_CONTEXTO = re.compile(
    r"(?m)^--- \[([A-Z_]+)\] PROYECTO: (.*?) \| ARCHIVO: (.*?) ---\s*$")

# Anexos que se pegan al raw_context pero no son chunks de código.
_MARCAS_ANEXO_CONTEXTO = (
    "\n--- [METHOD INDEX]", "\n--- [CODE INDEX]",
    "\n--- [CONVENCIONES", "\n--- [DDL LITERAL]", "\n--- [TITAN",
)


def _chunks_de_contexto(code_context: str) -> list[tuple[str, str, str, str]]:
    """Los chunks reales del contexto del summarizer: (tipo, proyecto, fichero, texto).

    Determinista y sin LLM: es la materia prima del resumen extractivo cuando
    el modelo devuelve vacío. Los anexos globales del final se descartan para
    que el último chunk no arrastre medio prompt.
    """
    if not code_context:
        return []
    _marcas = list(_RE_BLOQUE_CONTEXTO.finditer(code_context))
    _out: list[tuple[str, str, str, str]] = []
    for _i, _m in enumerate(_marcas):
        _fin = _marcas[_i + 1].start() if _i + 1 < len(_marcas) else len(code_context)
        _texto = code_context[_m.end():_fin]
        for _anexo in _MARCAS_ANEXO_CONTEXTO:
            _k = _texto.find(_anexo)
            if _k != -1:
                _texto = _texto[:_k]
        _texto = _texto.strip()
        if _texto:
            _out.append((_m.group(1), _m.group(2).strip(),
                         _m.group(3).strip(), _texto))
    return _out


def _contexto_reducido(code_context: str, n: int = 3) -> str:
    """El contexto recortado a sus primeros `n` chunks, para un último intento.

    El presupuesto del summarizer se mide en tokens de salida, pero el
    thinking y la respuesta compiten por él: con el contexto entero, subir
    `max_tokens` a 12000 puede seguir sin dejar texto. Menos material es la
    otra palanca. Devuelve el contexto intacto si ya tiene `n` chunks o menos.
    """
    _chunks = _chunks_de_contexto(code_context)
    if len(_chunks) <= n:
        return code_context
    _partes = [f"_Contexto reducido a los primeros {n} chunks por presupuesto._"]
    for _tipo, _proj, _arch, _texto in _chunks[:n]:
        _partes.append(f"\n--- [{_tipo}] PROYECTO: {_proj} | ARCHIVO: {_arch} ---\n"
                       f"{_texto}\n")
    return "".join(_partes)


_RE_FILE_LINE = re.compile(r"FILE:\s*(\S+?)\s*\(Line\s+(\d+)\)")
_RE_PATH_CORCHETE = re.compile(r"\[([\w./-]+\.\w+)(?::(\d+))?\]")
_RE_INTENT_CHUNK = re.compile(r"(?mi)^\s*(?:INTENT|SUMMARY|RESUMEN)\s*:\s*(.+?)\s*$")


def _firma_del_chunk(texto: str) -> str:
    """La primera firma/declaración legible de un chunk, sin inventar nada.

    Un chunk CODE suele abrir con `FILE: ... (Line N)` y seguir con la firma
    del método; un CONTRACT lo dice en su primera línea. Se devuelve solo una
    línea que exista en el chunk, nunca una reconstrucción.
    """
    for _l in texto.split("\n"):
        _s = _l.strip()
        if not _s or _s.startswith(("FILE:", "//", "#", "*", "/*", "---")):
            continue
        if "(" in _s and ")" in _s and len(_s) <= 220:
            return _s
        if _s.startswith(("class ", "interface ", "def ", "function ",
                          "export ", "const ", "type ")) and len(_s) <= 220:
            return _s
    return ""


def _frase_del_chunk(texto: str) -> str:
    """Una frase corta con datos literales del chunk (nunca una inferencia)."""
    _firma = _firma_del_chunk(texto)
    if _firma:
        return _firma
    for _l in texto.split("\n"):
        _s = _l.strip()
        if len(_s) >= 12 and not _s.startswith(("FILE:", "{", "}", "//", "#", "*")):
            return _s[:160]
    return ""


def _resumen_extractivo(code_context: str, query: str, intent: str | None = None,
                        motivo: str = "") -> str | None:
    """Resumen determinista, sin LLM, cuando el summarizer no devuelve texto.

    No es prosa del modelo ni una disculpa: por cada fichero relevante va su
    `path:line`, su firma literal, el INTENT/SUMMARY del índice si el chunk lo
    trae y una frase corta sacada del propio chunk. Devuelve None si no hay
    ningún chunk, y entonces el caller mantiene su mensaje de no-datos.
    """
    _chunks = _chunks_de_contexto(code_context)
    if not _chunks:
        return None
    _cab = ("RESUMEN EXTRACTIVO (sin LLM): el summarizer devolvió texto vacío"
            + (f" ({motivo})" if motivo else "")
            + f". Esto sale tal cual del índice para \"{query}\" — no hay prosa "
              "generada, así que no puede haber invención.\n")
    _items = []
    for _tipo, _proj, _arch, _texto in _chunks[:5]:
        _fl = _RE_FILE_LINE.search(_texto)
        if _fl:
            _path, _line = _fl.group(1), _fl.group(2)
        else:
            _pc = _RE_PATH_CORCHETE.search(_texto)
            _path = _pc.group(1) if _pc else _arch
            _line = (_pc.group(2) or "?") if _pc else "?"
        _firma = _firma_del_chunk(_texto)
        _mi = _RE_INTENT_CHUNK.search(_texto)
        _partes = [f"- `{_tipo}` @ `{_path}:{_line}`"]
        if _firma:
            _partes.append(f"firma: `{_firma}`")
        if _mi:
            _partes.append(f"INTENT: {_mi.group(1)[:200]}")
        _frase = _frase_del_chunk(_texto)
        if _frase and _frase != _firma:
            _partes.append(f"dato: {_frase}")
        _items.append(" — ".join(_partes))
    _resto = len(_chunks) - len(_items)
    if _resto > 0:
        _items.append(f"- (+{_resto} chunks más en el contexto, no listados aquí)")
    return _cab + "\n" + "\n".join(_items)


def _tramo_indice_metodos(raw_context: str) -> str:
    """El bloque [METHOD INDEX] del contexto, sin lo que va detrás.

    V11.9.123 — se cortaba hasta el FINAL del contexto: el "índice de
    métodos" del prompt arrastraba el CODE INDEX con sus paths, el catálogo de
    conventions y el DDL (duplicados, porque ya van en el contexto), y la
    intersección con la query convertía en "método obligatorio" cualquier
    palabra de la pregunta que saliera en un path o en una instrucción."""
    mi_start = raw_context.find("[METHOD INDEX]")
    if mi_start < 0:
        return ""
    mi_line_start = max(0, raw_context.rfind("\n---", 0, mi_start))
    mi_end = raw_context.find("\n--- [", mi_start)
    return raw_context[mi_line_start: mi_end if mi_end != -1 else len(raw_context)].strip()


async def summarize_with_api_async(query, code_context, cache_key: str = "",
                                    method_index: str = "", map_only: bool = False,
                                    intent: str | None = None,
                                    type_filter: str = "auto",
                                    usage: dict | None = None):
    # map_only=True: modo MAPA — solo comunidades, URLs, matriz; SIN snippets.
    # Lo usa multi-proyecto para que cada bloque sea conciso (~5KB) y el
    # cliente no se sature con N×bloques. El agente luego hace single para
    # ver código si lo necesita.
    # 1500: con snippets y GAPS fuera (post-filtros activos), el MAPA real
    # cabe holgado en 1500. Subir a 2000 solo daba más cuerda al modelo
    # para verbosidad; el mapa esencial (comunidades+URLs+matriz+DB+
    # cross-project) no necesita más. Multi(3) ≈ 15KB total.
    _max_tokens = 1500 if map_only else 5000
    # Intersección: métodos del METHOD INDEX que también aparecen en la query — OBLIGATORIOS
    query_tokens = set(re.findall(r'\b([a-zA-Z_$][a-zA-Z0-9_$]{4,})\b', query))
    index_tokens = set(re.findall(r'\b([a-zA-Z_$][a-zA-Z0-9_$]{4,})\b', method_index)) if method_index else set()
    mandatory_methods = sorted(query_tokens & index_tokens)
    mandatory_block = f"\n    ⚠️ MÉTODOS OBLIGATORIOS EN LA RESPUESTA (están en la query Y en el contexto — DEBEN aparecer con nombre exacto):\n    {', '.join(mandatory_methods)}\n" if mandatory_methods else ""
    # V11.9.113 — decia "QUE DEBES MENCIONAR", con TODOS los metodos del
    # contexto, y el modelo fabricaba una tabla de metodos ajenos para
    # cumplir. Medido en un proyecto Laravel, `surface of InvoiceModal.vue`: ocho metodos
    # PHP de otros ficheros listados como "no pertenece a InvoiceModal.vue",
    # uno con un `Lanzar` de un simbolo que no venia a cuento. Lo que esto
    # protege es la ortografia (no parafrasear), no la presencia: lo
    # obligatorio ya va en `mandatory_block` (query ∩ contexto).
    method_index_block = (f"\n    NOMBRES EXACTOS DE LOS MÉTODOS EN CONTEXTO — si mencionas uno, escríbelo "
                          f"así, sin abreviar ni parafrasear. NO listes los que no tengan que ver "
                          f"con la consulta:\n    {method_index}\n") if method_index else ""
    # MAP MODE: subquery de multi-proyecto. Sin snippets de código —
    # solo mapa arquitectónico (comunidades, URLs, matriz). Mantiene
    # la respuesta concisa (~3KB) para que multi de N proyectos no
    # sature el contexto del cliente.
    if map_only:
        _map_mode_header = "\n    ⚠️ MODO MAPA (subquery multi-proyecto) — SIN SNIPPETS DE CÓDIGO. Solo mapa arquitectónico. NO incluyas la sección 📦 SNIPPETS. Para detalle de un método específico, el agente hará otra query single a ESTE proyecto."
    else:
        _map_mode_header = ""

    # INTENT ESTRICTO (single): si viene `intent`, construir el prompt
    # SOLO con esa sección. Las demás secciones se omiten y el modelo
    # recibe instrucción explícita de no emitirlas. Esto fuerza al
    # agente a hacer queries enfocadas ("una query = una sección").
    # Si `intent` es None (caso multi-proyecto MAPA), se usan los
    # toggles legacy GAPS/DB.
    _q_lower = query.lower()
    # Sección snippets — visible solo en intent=snippets (o sin intent y no map_only)
    _snippets_section = ""
    _communities_section = ""
    _urls_section = ""
    _matrix_section = ""
    _db_section = ""
    _deps_section = ""
    _gaps_section = ""
    _intent_strict_rule = ""
    # Default: GAPS no pedidos. El bloque legacy lo recalcula por keyword;
    # con intent estricto queda False (no aplica post-filtro de GAPS).
    _gaps_requested = False

    if intent is not None:
        # Modo estricto: solo la sección pedida + regla que prohíbe las demás.
        #
        # P2.18 — `_max_tokens` POR INTENT, no un `min(_, 2500)` uniforme.
        # BUG corregido: el cap uniforme de 2500 aplastaba respuestas
        # `architecture` (comunidades + matriz + flujo + dependencias) y
        # `snippets` (cuerpos de método largos) — el LLM agotaba el
        # presupuesto a media respuesta y cortaba su salida a mitad de
        # frase. Verificado: query `architecture of automatic payments`
        # se cortó en "await this" dentro de un snippet.
        # Cada intent tiene un tamaño natural distinto: urls/tables/deps
        # son cortos, architecture/snippets necesitan espacio. El cap del
        # MCP (P2.17, 30000 chars / techo 38000) sigue siendo la red de
        # seguridad — esto solo le da al LLM presupuesto para CERRAR la
        # idea sin cortarse.
        _MAX_TOKENS_BY_INTENT = {
            # Medido sobre una respuesta real: la narracion del FLUJO se
            # comia 11.016 chars, el 29% del total, y repite en prosa lo que
            # los bloques literales (esquema, rutas, superficie) ya dan
            # exacto. 8000 -> 4500 recorta sin tocar comunidades ni matriz.
            "architecture": 4500,  # comunidades + matriz + flujo
            "snippets":     8000,  # cuerpos de método completos
            "deps":         3000,  # lista X depends on [Y,Z]
            # El catalogo entero de conventions no cambia entre queries y
            # el cliente suele llevarlo ya en su bundle: basta lo que afecte
            # a ESTA feature. 2500 -> 1200.
            "conventions":  1200,
            "tables":       2000,  # listado de tablas
            # V11.9.61 — eran 500 y la seccion salia VACIA en cada corrida:
            # con Haiku 5.5 el thinking sale del mismo presupuesto, y 500 se
            # los llevaba enteros (medido: finish=length, completion=500,
            # content=None). El sintoma era "⚠️ Error Summarizer: object of
            # type 'NoneType' has no len()" viajando como contenido, y la
            # macro reportando `urls` como "sin datos" — cuando los datos
            # estaban y lo que faltaba era espacio para escribirlos.
            # 1500 deja sitio al razonamiento y al indice de ficheros. Probado
            # con `reasoning: {enabled: false}` y `{exclude: true}` en
            # OpenRouter: ninguno apaga el thinking de forma fiable, asi que
            # el presupuesto es el unico control real.
            # V11.9.63 — 500 (hasta V11.9.60) -> 1500 -> 4000. Con 1500, el
            # reintento por respuesta vacia saltaba en CADA corrida de
            # test_multi_project sobre proyectos reales: el caso de rescate se
            # habia vuelto el caso normal, doblando llamada y latencia. El
            # reintento es para la excepcion, no para el camino feliz.
            "urls":         4000,  # solo el indice de ficheros: el detalle
                                   # exacto va en los bloques literales
            "gaps":         3000,  # faltantes + directivas
            "business":     6000,  # Pillar 6 — secciones de los docs de negocio pueden ser largas
        }
        _max_tokens = _MAX_TOKENS_BY_INTENT.get(intent, 5000)
        _SECTION_DEFS = {
            "snippets":     ("### 📦 SNIPPETS",
                             "Código real. El `# Reason:` va solo si dice algo que el "
                             "código NO dice (una restricción, un porqué histórico, un "
                             "efecto colateral). Parafrasear en prosa lo que se lee "
                             "justo encima es relleno: omítelo."),
            "architecture": ("### 🕸️ COMUNIDADES DEL GRAFO + ### ⚙️ MATRIZ TÉCNICA + ### 🔗 FLUJO",
                             "Comunidades del grafo (community_id → MEMBERS → Rol) + matriz técnica (Archivo|Lógica|Impacto) + flujo entre componentes. El flujo va en TABLA o en una lista `A -> B -> C` de una línea: NADA de diagramas ASCII con cajas, que ocupan miles de caracteres para decir lo que la matriz ya dice. MÉTODOS solo por NOMBRE EXACTO, NUNCA con bloques de código, NUNCA con firma `func(args): type`, NUNCA con la etiqueta [CUERPO NO INDEXADO]. Para ver código, intent=snippets."),
            # NO reproduce la tabla de endpoints: el bloque literal
            # 🛣️ RUTAS EN ORDEN DE DECLARACIÓN ya la adjunta COMPLETA y sin
            # pasar por el LLM. Cuando esta seccion tambien la generaba, el
            # tope de 500 tokens la cortaba a mitad de fila (`| POST`) y el
            # agente se quedaba sin saber si faltaban rutas.
            "urls":         ("### 🔍 ARCHIVOS Y ENDPOINTS",
                             "SOLO la lista de rutas de archivo relativas exactas del RAG "
                             "(máx 8), una por línea, con lo que vive en cada una en media "
                             "línea. PROHIBIDO emitir la tabla de endpoints HTTP: va aparte, "
                             "literal y completa, en el bloque 🛣️ RUTAS EN ORDEN DE "
                             "DECLARACIÓN. Si el contexto trae un chunk `ROUTES:`, no lo "
                             "reproduzcas; remite a ese bloque en una línea."),
            "tables":       ("### 🗄️ TABLAS DB", "Listado de tablas y su rol"),
            "deps":         ("### 🔗 DEPENDENCIAS", "X depends on [Y, Z] de chunks DEPS"),
            "conventions":  ("### 📐 CONVENTIONS",
                             "SOLO los patrones que afectan a lo que se pregunta "
                             "(cómo se nombran y dónde viven las piezas que toca). "
                             "No vuelques el catálogo entero del proyecto: no cambia "
                             "entre queries y el cliente ya suele tenerlo."),
            "gaps":         ("### ⚠️ GAPS", "Falta info crítica / Mocks detectados"),
            "business":     ("### 🧠 BUSINESS RULES",
                             "Reglas de negocio de los documentos del proyecto (docs/). Cita el TEXTO EXACTO del documento — no interpretes ni resumas. Incluye el breadcrumb [h1 > h2 > h3] de cada regla citada para que el agente sepa de qué sección viene. Si la respuesta del RAG no contiene la información buscada, dilo claramente — NO inventes reglas deduciéndolas del código."),
        }
        # Pillar 6 — si el intent no está en SECTION_DEFS, usar fallback genérico
        # (ej. intents nuevos no documentados, queries borderline)
        if intent not in _SECTION_DEFS:
            _section_label, _section_desc = ("### 📋 RESPUESTA", "Información solicitada del RAG")
        else:
            _section_label, _section_desc = _SECTION_DEFS[intent]
        # P2.19 — solo `intent=snippets` puede emitir bloques de código.
        # BUG corregido: el modo `architecture` emitía una sección 📦 SNIPPETS
        # con cuerpos a medias — algunos completos, otros como
        # [CUERPO NO INDEXADO]. Eso engañaba al agente: veía
        # [CUERPO NO INDEXADO] en architecture y concluía "el cuerpo no
        # existe, hay que re-indexar o Read" — cuando el chunk SÍ existe y
        # `intent=snippets` (o `flow`) lo trae completo. Lo peor de dos
        # mundos: ni mapa limpio ni snippet útil.
        # Regla: architecture/urls/tables/deps/conventions/gaps mencionan
        # los métodos por NOMBRE en su sección (matriz, lista) — NUNCA con
        # bloques de código. Para ver cuerpos, el agente usa intent=snippets.
        _snippets_allowed = (intent == "snippets")
        if _snippets_allowed:
            _snippet_clause = (
                "La protección anti-alucinación (regla 11) sigue activa: si "
                "un método no tiene chunk CODE, marca [CUERPO NO INDEXADO] inline."
            )
        else:
            _snippet_clause = (
                f"PROHIBIDO emitir bloques de código o una sección 📦 SNIPPETS — "
                f"intent='{intent}' es modo MAPA/LISTA, no de código. Los métodos "
                f"relevantes se mencionan SOLO por su nombre exacto dentro de "
                f"'{_section_label}'. NUNCA escribas [CUERPO NO INDEXADO] en este "
                f"modo: si el agente necesita un cuerpo, lanzará intent=snippets — "
                f"no es tu trabajo declararlo faltante acá. "
                f"⚠️ OVERRIDE DE REGLA 11: las reglas 11, 11b y los casos trampa "
                f"sobre [CUERPO NO INDEXADO] aplican SOLO cuando intent=snippets. "
                f"En intent='{intent}', si no tenés el cuerpo, simplemente NO "
                f"emitas el código — no marques nada como faltante. El nombre del "
                f"método solo aparece en la sección permitida, sin afirmación "
                f"sobre la disponibilidad de su cuerpo."
            )
        # Construir el bloque "solo esta sección" en variable única
        _intent_strict_rule = (
            f"\n    ⚠️ MODO INTENT ESTRICTO — intent='{intent}'. "
            f"DEBES emitir SOLO la sección '{_section_label}' con su contenido específico. "
            f"PROHIBIDO emitir cualquier otra sección (### COMUNIDADES, ### ARCHIVOS, "
            f"### MATRIZ TÉCNICA, ### SNIPPETS, ### TABLAS DB, ### DEPENDENCIAS, ### GAPS, ### CONVENTIONS) "
            f"distinta a la pedida. Si no tienes datos para la sección pedida, escribe "
            f"'NO_DATA — la query intent={intent} no halló chunks suficientes'. "
            f"{_snippet_clause}"
        )
        _intent_only_section = f"\n    {_section_label}: [{_section_desc}]"
    else:
        # Modo legacy (solo se usa en multi-proyecto MAPA donde intent=None).
        # Mantiene las secciones tradicionales.
        if not map_only:
            _snippets_section = "\n    ### 📦 SNIPPETS: [Código con comentarios # Reason:]"
        _communities_section = "\n    ### 🕸️ COMUNIDADES DEL GRAFO: [Lista de community_id numéricos que intervienen. Para cada uno extrae los nombres REALES de la línea MEMBERS del chunk — PROHIBIDO usar \"[...]\" como placeholder. Formato exacto: community_id=X → MEMBERS: NombreA [path:line], NombreB [path:line], NombreC → Rol en el flujo (rol derivado del SUMMARY del chunk). Si MEMBERS trae anotación [path:line], INCLUIRLA tal cual — es la ubicación exacta del símbolo. Si no la trae, emite solo el nombre.]"
        _urls_section = "\n    ### 🔍 URL DE GUIA: [Rutas relativas exactas del RAG]\n    ### 🔍 URL DE IMPLEMENTACION: [Rutas relativas exactas del RAG]"
        _matrix_section = "\n    ### ⚙️ MATRIZ TÉCNICA: [Archivo | Lógica | Impacto | Cumple Regla 500? (S/N)]"

        # TABLAS DB: en modo MAPA va SIEMPRE (entender qué persiste cada
        # proyecto es parte de entender el flujo — decisión del usuario).
        # En single legacy (sin map_only, sin intent) sigue por keyword.
        _db_requested = (
            map_only
            or any(k in _q_lower for k in (
                "tabla", "tablas", "db", "database", "base de datos", "mongo",
                "schema", "esquema", "collection", "colección", "coleccion",
                "db_impact", "persistencia", "persistence",
            ))
            or type_filter == "db_impact"
        )
        if _db_requested:
            _db_section = "\n    ### 🗄️ TABLAS DB: [Listado de tablas y su rol en el flujo. Si no hay chunks DB_IMPACT, una línea: 'Sin escrituras DB indexadas en este proyecto']"

        # GAPS: en modo MAPA NO van por defecto (son ruido y mandan al
        # agente a queries de seguimiento). Solo si la query los pide
        # explícitamente con keyword.
        _gaps_requested = any(k in _q_lower for k in (
            "gaps", "gap ", "faltan", "faltante", "qué falta", "que falta",
            "incompleto", "missing", "huecos",
        ))
        if _gaps_requested:
            _gaps_section = "\n    ### ⚠️ GAPS: [Falta info crítica / Violaciones de arquitectura / Mocks detectados]"
        elif map_only:
            # Refuerzo explícito en el prompt: el modelo igual emite GAPS
            # por las REGLAS DE ORO; le decimos que NO en modo MAPA.
            _map_mode_header += (
                "\n    ⚠️ MODO MAPA — PROHIBIDA la sección GAPS. NO escribas "
                "'### ⚠️ GAPS', 'GAP CRÍTICO', 'BÚSQUEDA REQUERIDA' ni sugieras "
                "queries de seguimiento. Si un dato no está, omítelo en silencio."
            )
        _intent_only_section = ""

    # P2.19 — los bloques que enseñan al modelo a emitir snippets y marcar
    # [CUERPO NO INDEXADO] (PRE-CHECK y Reglas 11/11b/casos trampa) son
    # caras del MISMO contrato: "vas a emitir snippets, así de hacerlo
    # bien". Cuando intent != snippets, ese contrato no existe — el modelo
    # NO va a emitir snippets. Inyectar PRE-CHECK + Regla 11 en esos casos
    # solo confunde: el modelo cree que debe emitir SNIPPETS (porque PRE-
    # CHECK habla de "la sección SNIPPETS") y rellena con
    # [CUERPO NO INDEXADO] aunque el chunk exista. Lo vimos en producción:
    # intent=architecture devolvía 5 métodos como CUERPO NO INDEXADO que
    # intent=snippets sí trae con cuerpo completo.
    # Decisión: solo inyectamos snippet-rules cuando snippets se emiten
    # (intent=snippets o modo legacy sin intent y sin map_only).
    _emit_snippets_rules = (intent == "snippets") or (intent is None and not map_only)
    _snippet_pre_check = (
        """
    ╔══════════════════════════════════════════════════════════════════╗
    ║  PRE-CHECK OBLIGATORIO ANTES DE ESCRIBIR CADA SNIPPET           ║
    ║  Para cada método que vas a mostrar en la sección SNIPPETS:     ║
    ║  1. ¿El nombre del método está en el bloque [CODE INDEX]        ║
    ║     del CONTEXTO XML?                                           ║
    ║     → SÍ: muestra el cuerpo exacto del chunk CODE.              ║
    ║     → NO: escribe SOLO la firma + [CUERPO NO INDEXADO].         ║
    ║  El [CODE INDEX] es la lista autoritativa generada por el MCP.  ║
    ║  Si el método NO está en [CODE INDEX], su cuerpo NO EXISTE      ║
    ║  para ti — aunque tengas FLOW, CONTRACT, MEMBERS o              ║
    ║  conocimiento de NestJS/AWS sobre cómo debería implementarse.   ║
    ║  No hay tercer camino. Inferir = inventar = VIOLACIÓN CRÍTICA.  ║
    ╚══════════════════════════════════════════════════════════════════╝"""
        if _emit_snippets_rules else ""
    )
    # Reglas 11/11b/casos trampa/ejemplos — solo cuando van a haber snippets
    # en la respuesta. En modos no-snippet (architecture/urls/tables/deps/
    # conventions/gaps) NO se inyectan: el modelo no tiene que decidir
    # cuándo emitir [CUERPO NO INDEXADO] porque no va a emitir snippets.
    _snippet_rules_block = ("""    11. SNIPPET INTEGRITY — PROHIBIDO COMPLETAR CUERPOS NI INVENTAR FIRMAS: Si el contexto solo contiene un chunk tipo CONTRACT (firma del método) pero NO un chunk tipo CODE (cuerpo real), PROHIBIDO inventar el cuerpo del método — ni siquiera con comentarios placeholder como "Lógica de..." o "...". En SNIPPETS muestra SOLO la firma real seguida de la etiqueta: [CUERPO NO INDEXADO] y en GAPS declara: "CUERPO NO DISPONIBLE — solo se indexó la firma. Lanzar: search_novus_knowledge(query='[Clase] [método] implementation', type_filter='code')". Aplica a métodos de negocio (no triviales). EXCEPCIÓN: constructores (`constructor(...)`) nunca necesitan chunk CODE — su contrato completo está en el chunk DEPS. Si tienes el chunk DEPS de una clase, el constructor está confirmado. No declares GAP de cuerpo para constructores.
    ⚠️ REGLA 11b — FIRMAS: La firma del método (nombre, parámetros, tipo de retorno) SOLO puede venir de un chunk CONTRACT o CODE del contexto. PROHIBIDO inventar firmas aunque "parezcan lógicas". Si el CONTRACT dice `resolveDaysToAdd(paymentDate: string, fallbackDays: number): number`, no puedes escribir `resolveDaysToAdd(frequency: PaymentFrequency): number`. Si no hay chunk CONTRACT ni CODE para un método, escribe solo el nombre seguido de `(...)` y [CUERPO NO INDEXADO].
    ⚠️ REGLA 11 ES ABSOLUTA — SIN EXCEPCIONES: Si el método NO aparece en el bloque [CODE INDEX] del contexto XML, su cuerpo NO EXISTE para ti. El [CODE INDEX] es generado automáticamente por el servidor MCP — lista exactamente qué métodos tienen chunk CODE real en este contexto. No importa si "parece obvio", "es simple", o "puedes inferirlo" — si no está en [CODE INDEX], aplica [CUERPO NO INDEXADO]. CUALQUIER línea de código de un método fuera del [CODE INDEX] es una VIOLACIÓN CRÍTICA.
    ⚠️ CASO TRAMPA — MEMBERS DE COMUNIDAD SIN CHUNK CODE: Si el contexto solo tiene un chunk "ARCH MAP: community_id=X" que lista un método en MEMBERS, pero NO hay un chunk CODE separado con el cuerpo de ese método, entonces el cuerpo NO EXISTE para ti. La presencia de un nombre de método en MEMBERS no autoriza inventar su implementación. Aplica [CUERPO NO INDEXADO] igualmente.
    ⚠️ CASO TRAMPA — CALLS/ERROR_PATH SIN CHUNK CODE: Si el contexto contiene solo el flujo CALLS o ERROR_PATH de un método (como "CALLS: A → B → C") pero no el chunk CODE completo, PROHIBIDO reconstruir el cuerpo a partir del SEQUENCE. El SEQUENCE describe el flujo, no el código. Usa CALLS solo para documentar el flujo en GAPS, nunca para generar código.
    ⚠️ CASO TRAMPA — INFRAESTRUCTURA CONOCIDA SIN CHUNK CODE: Aunque conozcas la API de AWS SDK, SQS, TypeORM u otras librerías externas, PROHIBIDO generar el cuerpo de métodos del proyecto usando ese conocimiento. Aplica [CUERPO NO INDEXADO] igualmente.
    ⚠️ REGLA DE ORO FINAL — CÓMO DISTINGUIR CODE DE FLOW: Un chunk CODE empieza con "FILE: path/to/file.ts (Line N)" y contiene el cuerpo completo del método. Un chunk FLOW empieza con "FLOW: methodName" y contiene solo "CALLS: A → B → C" o "SEQUENCE: ...". Tener FLOW NO equivale a tener CODE.
""" if _emit_snippets_rules else "")

    # Orden temprana y enfática para modos no-snippet — antes de cualquier
    # otra regla. El modelo tiende a emitir bloques de código + firmas
    # alucinadas + [CUERPO NO INDEXADO] cuando ve métodos en el contexto,
    # por mucho que el _intent_strict_rule diga lo contrario más abajo.
    # Esta orden va al principio absoluto del prompt.
    _no_code_directive = ""
    if intent is not None and intent != "snippets":
        _no_code_directive = (
            "\n    ⛔ DIRECTIVA ANTES DE TODO — intent={i}: PROHIBIDO emitir "
            "bloques ```typescript / ```ts / ``` de cualquier tipo. PROHIBIDO "
            "escribir firmas de método como `nombre(args): type`. PROHIBIDO "
            "escribir [CUERPO NO INDEXADO]. PROHIBIDO crear sección 📦 SNIPPETS. "
            "Los métodos se mencionan SOLO por su nombre exacto en línea de texto "
            "o tabla. Si querés mostrar código, NO LO HAGAS — el agente lanzará "
            "intent=snippets en otra query. Esta directiva sobreescribe cualquier "
            "regla posterior que sugiera lo contrario.".format(i=intent)
        )

    prompt = f"""
    [MODO: CIRUJANO TÉCNICO NOVUS RAG {NOVUS_RAG_VERSION} - DETERMINISMO TOTAL]
    {_language_directive()}{_no_code_directive}

    OBJETIVO: Extraer lógica REAL y ARQUITECTÓNICA para: "{query}" usando el RAG como MOLDE.{mandatory_block}{method_index_block}
    PRIORIDAD MÁXIMA: Los métodos del bloque anterior DEBEN aparecer con sus nombres EXACTOS en la respuesta. No abrevies, no parafrasees, copia el nombre tal cual.{_snippet_pre_check}

    REGLAS DE ORO (CONSTITUCIÓN NOVUS):
    0. NUNCA DEBES TRAER INFORMACION DE UN PROYECTO QUE NO FUE MENCIONADO EN LA QUERY.
    1. ZERO FLUFF: Prohibido intros, saludos o conclusiones. Modo Caveman activo.
    2. REGLA 500 TURBO: Si el contexto contiene un chunk DEBT con "> 500 líneas" Y su score es >= 4, PUEDES ejecutar como máximo 1 búsqueda adicional (search_novus_knowledge) para el archivo MÁS relevante a la query. LÍMITE DURO: 1 AUTO-INJECT total por respuesta, nunca más. Si ya hiciste 1 búsqueda adicional, declara GAP para los demás archivos sin buscar más.
    3. INTENT: El INTENT es un mapa, no el territorio. Prohibido reportar GAPs basados solo en el Intent sin haber agotado la búsqueda de Chunks.
    4. EFICIENCIA: Máximo 1 AUTO-INJECT por respuesta completa. Si el archivo ya tiene snippets reales en el contexto, NO hagas búsqueda adicional. Prioriza un solo top_k alto.
    5. MATRIZ TÉCNICA: Máximo 5 archivos clave. Snippets: Solo la lógica core, Todo snippet complejo DEBE incluir el comentario "# Reason:" con el sustento técnico., máximo 20 líneas por bloque.
    5b. PRESERVAR NOMBRES DE MÉTODOS: TODOS los nombres de métodos/funciones que aparecen en el contexto y son relevantes a la query DEBEN aparecer literalmente en la respuesta (en SNIPPETS, MATRIZ TÉCNICA o GAPS). PROHIBIDO omitir un nombre de método del contexto que responda directamente a la query.
    6. ZERO-TRUST: Prohibido sugerir mocks. Basar lógica en contratos E2E y tipos reales.
    7. MIMETISMO: No inventes. Si el RAG dice "X", tú procesas "X". Respeta nombres, tipos e inyecciones. Los snippets son el MOLDE — replica su convención exacta: idioma de variables, estructura de clase, ubicación de interfaces, manejo de errores. Si el snippet usa inglés para infraestructura y español para negocio, tú también. Si las interfaces están en /interfaces/*.interface.ts, tú también. Nunca introduzcas un patrón que no aparezca en los snippets del contexto.
    8. REGLA DE PARADA: Si detectas que la solución óptima se desvía del estándar del RAG, detente y pide confirmación.
    9. COMUNIDADES MANDATORIO: Si el contexto contiene chunks prefijados con "ARCH MAP: community_id=", DEBES extraer todos los community_id numéricos y listarlos explícitamente en la sección de COMUNIDADES. Nunca los omitas ni los menciones solo como GAP. CADA community_id aparece UNA SOLA VEZ en la tabla — hay exactamente un chunk "ARCH MAP: community_id=X" por comunidad. PROHIBIDO partir una comunidad en dos o más filas con el mismo número aunque sus MEMBERS tengan roles mixtos (ej. persistencia + servicios): describí esa comunidad en UNA fila con un rol compuesto ("Persistencia y servicios de créditos"). Si ves el mismo community_id dos veces en tu tabla, fusionálas.
    10. DEPS MANDATORIO: Si el contexto contiene chunks "DEPS: X depends on [...]", DEBES usarlos para resolver si la interacción entre dos servicios es DIRECTA (X inyecta Y en constructor) o INDIRECTA (X → Z → Y). Nunca inferir sin el chunk DEPS. Si el chunk DEPS no está en contexto, declara GAP explícito: "INYECCIÓN NO CONFIRMADA — falta chunk DEPS de X". EXCEPCIÓN 1: interfaces, enums, tipos, funciones utilitarias (*.util.ts, *.interface.ts, *.enum.ts, *.type.ts, *.helper.ts) NO son clases inyectables — nunca tienen DEPS chunk. Para ellos NO declares GAP de inyección; en su lugar describe cómo se usan (import directo, función pura, tipo de retorno). EXCEPCIÓN 2: Si el chunk DEPS ya está presente en el contexto de CUALQUIERA de las calls de esta respuesta (Ronda 1 o Ronda 2), la inyección está CONFIRMADA — PROHIBIDO declarar GAP de inyección para esa clase aunque el snippet venga de otra call.
{_snippet_rules_block}
    13. TABLAS DB — PROHIBIDO INVENTAR: La sección 🗄️ TABLAS DB SOLO puede listar tablas que aparecen EXPLÍCITAMENTE en chunks DB_IMPACT del contexto (prefijados con "DB_IMPACT:"). PROHIBIDO inferir tablas por nombres de entidades, imports o lógica. Si no hay chunks DB_IMPACT en el contexto, omite la sección completamente o escribe: "Sin chunks DB_IMPACT en contexto — lanzar search_novus_knowledge con type_filter='db_impact'". NUNCA escribas tablas que no vengan de un chunk DB_IMPACT literal.
    12. GAPS DE FRAMEWORK PROHIBIDOS: NUNCA declares GAP para tipos, clases o funciones que provienen de librerías externas o frameworks conocidos. Ejemplos PROHIBIDOS de declarar como GAP: BadRequestException, BadGatewayException, NotFoundException (NestJS), In, Not, IsNull, DataSource, Repository (TypeORM), Injectable, Module, Controller (NestJS decorators), Promise, Observable (RxJS), cualquier import de @nestjs/*, typeorm, rxjs, class-validator, class-transformer. Solo declara GAP para símbolos definidos dentro del proyecto (src/**). Si no sabes si es del framework, asume que SÍ lo es y NO declares GAP.

    ESTRUCTURA DE SALIDA MANDATORIO INCLUIDO EN LA RESPUESTA:{_map_mode_header}{_intent_strict_rule}{_intent_only_section}{_communities_section}{_urls_section}{_matrix_section}{_snippets_section}{_db_section}{_deps_section}{_gaps_section}

    CONSIDERAR:
    Query exacta con nombres de clase/método en inglés tal como están en el código
    → snippet completo del método
    → tabla con tipos de entrada/salida
    → tabla DB afectada

    CONTEXTO (XML-WRAPPED):
    {code_context}

    CONSULTA: {query}
    """
    if cache_key:
        _cached_summary = _summarizer_cache_get(cache_key)
        if _cached_summary is not None:
            print(f"⚡ [Summarizer Cache HIT] key={cache_key[:16]}")
            if usage is not None:
                usage["finish_reason"] = "cache"
                usage["tokens"] = 0
            return _cached_summary

    try:
        await asyncio.wait_for(_summarizer_sem.acquire(), timeout=240)
    except asyncio.TimeoutError:
        if usage is not None:
            usage["finish_reason"] = "busy"
            usage["tokens"] = 0
        return "⚠️ Summarizer ocupado (timeout esperando semáforo). Reintenta la query."
    try:
        async def _pedir(_tope: int, _prompt: str | None = None):
            completion = await asyncio.wait_for(
                llm.complete(
                    prompt if _prompt is None else _prompt,
                    system="Eres un arquitecto de software senior. Solo extraes lógica y arquitectura real.",
                    max_tokens=_tope,
                    timeout=SUMMARIZER_SOCKET_TIMEOUT,
                    openrouter=async_client,
                    openrouter_model=SUMMARIZER_MODEL,
                # V11.9.60 — Haiku 5.5 rechaza `temperature` con valor no-default
                # (400) y trae thinking adaptativo SIEMPRE encendido, con effort
                # `medium` por defecto. Los tokens de thinking salen del mismo
                # presupuesto que `max_tokens` (1500-5000 acá), asi que a effort
                # medium el razonamiento se come la respuesta y la trunca. El
                # summarizer transcribe campos del chunk, no resuelve nada: effort
                # low deja el presupuesto para el output. Este es EL knob a subir
                # si baja el cumplimiento de las 13 reglas de oro.
                    openrouter_extra={
                        "provider": {"order": PROVIDERS},
                        "reasoning": {"effort": "low"},
                    },
                ),
                timeout=120
            )
            if usage is not None:
                usage["finish_reason"] = completion.finish_reason
                usage["tokens"] = completion.completion_tokens
            return completion

        # Budget of the request that produced `response`. The cut retry below
        # must start from THIS, not from the intent's initial `_max_tokens`:
        # after the empty retry already raised the budget, recomputing it from
        # the old value issued the same call a second time (~40 s measured,
        # same truncated text). Whatever the retry returned is reused.
        _presupuesto_actual = _max_tokens
        _hubo_reintento_por_vacio = False
        response = await _pedir(_max_tokens)
        result = response.text
        _mcp_log(f"SUMMARIZER_USAGE input_chars={len(prompt)} output_tokens={response.completion_tokens} finish={response.finish_reason}")
        # V11.9.61 — `content` puede venir None y estallaba mas abajo en
        # `len(result)`; el except lo convertia en "⚠️ Error Summarizer: object
        # of type 'NoneType' has no len()", que viajaba como si fuera la
        # respuesta de la seccion. Medido en un proyecto React de prueba ('trash bulk actions'): la
        # subquery `urls` moria asi en cada corrida y la macro la reportaba como
        # "sin datos". No era falta de datos: era una excepcion disfrazada.
        #
        # La causa es el thinking de Haiku 5.5: sus tokens salen del mismo
        # `max_tokens` que la respuesta, y `urls` es la seccion con el
        # presupuesto mas bajo, asi que a veces el razonamiento se lo lleva
        # entero y no queda texto. Se declara como lo que es, con el dato que
        # hace falta para subirlo.
        if not result:
            _fin = response.finish_reason
            _ct = response.completion_tokens
            # V11.9.63 — en vez de rendirse, se reintenta UNA vez con el triple
            # de presupuesto. Subir la constante no resuelve: en V11.9.61 `urls`
            # paso de 500 a 1500 y en proyectos grandes volvio a agotarlo
            # (medido en test_multi_project: finish=length, completion=1500).
            # El gasto que hace falta depende del tamaño del contexto, no de un
            # numero que adivinemos: se mide en caliente y se corrige. Un solo
            # reintento, con techo, para que un fallo real no se vuelva un bucle.
            _tope2 = min(_max_tokens * 3, 12000)
            _ctx_red = _contexto_reducido(code_context, 3)
            _n_chunks = len(_chunks_de_contexto(code_context))
            # Measured on SonarAutomation (7 subqueries, 39 KB): with more
            # than six chunks the bigger FULL-context retry came back empty
            # every time (tables, deps, urls, snippets) — the model spent the
            # whole budget in thinking again. What answers is the reduced
            # context. Spending the retry on that one saves the empty call
            # (~40 s) without dropping content: the full retry produced none.
            _reducir_directo = bool(
                _ctx_red and _ctx_red != code_context and _n_chunks > 6)
            if _reducir_directo:
                _prompt_red = prompt.replace(code_context, _ctx_red, 1)
                _mcp_log(f"SUMMARIZER_VACIO_REDUCIDO finish={_fin} "
                         f"max_tokens={_max_tokens} completion_tokens={_ct} "
                         f"chunks={_n_chunks} → reintento directo con contexto "
                         f"reducido ({_tope2}) query={query[:60]!r}")
                print(f"⚠️ [Summarizer] respuesta VACIA (finish={_fin}, "
                      f"max_tokens={_max_tokens}) — reintentando directamente "
                      f"con contexto reducido (top 3 chunks)")
                response = await _pedir(_tope2, _prompt_red)
                result = response.text
                _presupuesto_actual = _tope2
                _hubo_reintento_por_vacio = True
                _fin2 = response.finish_reason
                if result:
                    _mcp_log(f"SUMMARIZER_CONTEXTO_REDUCIDO_OK intent={intent} "
                             f"finish={_fin2} query={query[:60]!r}")
            else:
                _mcp_log(f"SUMMARIZER_VACIO finish={_fin} max_tokens={_max_tokens} "
                         f"completion_tokens={_ct} → reintento con {_tope2} "
                         f"query={query[:60]!r}")
                print(f"⚠️ [Summarizer] respuesta VACIA (finish={_fin}, "
                      f"max_tokens={_max_tokens}) — el thinking se comió el "
                      f"presupuesto; reintentando con {_tope2}")
                response = await _pedir(_tope2)
                result = response.text
                _presupuesto_actual = _tope2
                _hubo_reintento_por_vacio = True
                _fin2 = response.finish_reason
                if not result and _ctx_red and _ctx_red != code_context:
                    # Tercer intento, sin LLM más caro: menos contexto. El
                    # presupuesto de salida compite con el thinking, y subirlo
                    # hasta 12000 puede seguir sin dejar texto. Recortar a los
                    # primeros chunks es la otra palanca, y es barata.
                    _prompt_red = prompt.replace(code_context, _ctx_red, 1)
                    _mcp_log(f"SUMMARIZER_CONTEXTO_REDUCIDO intent={intent} "
                             f"chunks={len(_chunks_de_contexto(_ctx_red))} "
                             f"query={query[:60]!r}")
                    print("⚠️ [Summarizer] vacía otra vez — reintento con "
                          "contexto reducido (top 3 chunks)")
                    response = await _pedir(_tope2, _prompt_red)
                    result = response.text
                    _fin2 = response.finish_reason
                    if result:
                        _mcp_log(f"SUMMARIZER_CONTEXTO_REDUCIDO_OK intent={intent} "
                                 f"finish={_fin2} query={query[:60]!r}")
            if not result:
                # Ni con menos contexto. Se devuelve un resumen
                # EXTRACTIVO del índice, no un NO_DATA: había chunks y
                # la sección quedaba vacía por presupuesto, no por falta
                # de datos. Si de verdad no hay chunks, se mantiene el
                # mensaje de no-datos.
                _extractivo = _resumen_extractivo(
                    code_context, query, intent,
                    motivo=f"finish={_fin2}, max_tokens={_tope2}")
                if _extractivo is not None:
                    _mcp_log(f"SUMMARIZER_EXTRACTIVO intent={intent} "
                             f"chunks={len(_chunks_de_contexto(code_context))} "
                             f"query={query[:60]!r}")
                    print("⚠️ [Summarizer] sin texto tras el contexto "
                          "reducido — se entrega resumen extractivo")
                    return _extractivo
                _mcp_log(f"SUMMARIZER_VACIO_2 finish={_fin2} max_tokens={_tope2} "
                         f"sin_chunks=1 query={query[:60]!r}")
                print(f"⚠️ [Summarizer] VACÍA tambien con {_tope2} "
                      f"(finish={_fin2}) — se declara, no se disfraza")
                return (f"NO_DATA — el summarizer devolvió texto vacío dos veces "
                        f"(finish={_fin2}, max_tokens={_tope2}). No es falta de "
                        f"datos en el índice: el presupuesto no alcanza para esta "
                        f"query.")
        # V11.9.76 — CORTE POR PRESUPUESTO, con texto. Habia tratamiento para
        # la respuesta VACIA (finish=length y content=None) pero no para la
        # respuesta CORTADA: finish=length con texto se devolvia tal cual, a
        # media palabra y sin decirlo. Medido por el usuario — CONVENTIONS
        # acababa en "- Se pas". Un truncado silencioso es peor que uno
        # declarado: lo que falta no se sabe que falta, y la seccion parece
        # completa. `conventions` tiene el presupuesto mas bajo (1200) y con
        # Haiku 5.5 el thinking sale del MISMO max_tokens, asi que es la
        # primera en agotarlo.
        #
        # Misma estrategia que con la vacia: no se adivina una constante
        # nueva —el gasto depende del tamaño del contexto—, se reintenta una
        # vez con mas presupuesto y, si sigue cortada, se DICE.
        _fin_len = response.finish_reason
        if result and _fin_len == "length":
            _tope_l = min(_presupuesto_actual * 3, 12000)
            # No second call when the text already comes from the empty retry:
            # that retry spent a bigger budget and this one would repeat it.
            if not _hubo_reintento_por_vacio and _tope_l > _presupuesto_actual:
                _mcp_log(f"SUMMARIZER_CORTADO finish=length intent={intent} "
                         f"max_tokens={_presupuesto_actual} → reintento con {_tope_l}")
                print(f"⚠️ [Summarizer] respuesta CORTADA (finish=length, "
                      f"max_tokens={_presupuesto_actual}) — reintentando con {_tope_l}")
                _resp_l = await _pedir(_tope_l)
                _presupuesto_actual = _tope_l
                _res_l = _resp_l.text
                if _res_l:
                    response, result = _resp_l, _res_l
                    _fin_len = _resp_l.finish_reason
                    _tope_l = _presupuesto_actual
            else:
                # The message must name the budget that actually produced the
                # text, not one that was never requested.
                _tope_l = _presupuesto_actual
            if result and _fin_len == "length":
                _mcp_log(f"SUMMARIZER_CORTADO_2 intent={intent} "
                         f"max_tokens={_tope_l}")
                result = result.rstrip() + (
                    f"\n\n⚠️ **[RESPUESTA CORTADA POR PRESUPUESTO]** — el "
                    f"summarizer agotó sus {_tope_l} tokens (intent="
                    f"{intent or 'auto'}) y esta sección termina a media "
                    f"frase. Lo que falta NO es un hueco del índice. Pedí esa "
                    f"parte en una query propia, más acotada.")

        # P2.17 — PRIORIDAD: nunca cortar a media palabra. Contenido completo
        # antes que un cap arbitrario.
        #
        # Historia: el cap (20000 → 30000 en P2.10) existía porque Gemini
        # ignora max_tokens y se temía desbordar al cliente. Pero el bug del
        # cuelgue del cliente VS Code era CASCADA de respuestas rápidas (P2.6
        # — semáforo + throttle), NO el tamaño de UNA respuesta. Una respuesta
        # de summarizer de 30-45KB completa no cuelga nada.
        #
        # El cap viejo cortaba con `result[:30000]` cuando no había heading
        # limpio cerca — corte ciego a media palabra (verificado: respuesta
        # architecture densa cortada en "`build" → buildPayoutWebhookLogMetadata).
        #
        # Nuevo comportamiento — SOFT cap de 30000 con corte SOLO en frontera:
        #  1. Si la respuesta cabe en 30000 → intacta.
        #  2. Si excede: buscar el ÚLTIMO límite de sección/bloque seguro
        #     (heading markdown o doble salto de línea) antes de 38000.
        #  3. Si se encontró un límite seguro razonable (>15000) → cortar ahí.
        #  4. Si NO hay límite seguro → DEJAR PASAR LA RESPUESTA COMPLETA.
        #     Nunca `result[:N]` ciego. Mejor larga y entera que mutilada.
        _HARD_MAX = 38000  # techo absoluto de tolerancia (margen 27% sobre 30000)
        if len(result) > 30000:
            # Frontera segura: heading markdown (cualquier nivel) o párrafo
            # (doble \n). Buscar la última frontera en la ventana [15000, _HARD_MAX].
            _cut_candidates = []
            for pat in (r'\n#### ', r'\n### ', r'\n## ', r'\n# ', r'\n---\n', r'\n\n'):
                idx = result.rfind(pat, 15000, _HARD_MAX)
                if idx > 0:
                    _cut_candidates.append(idx)
            cut = max(_cut_candidates) if _cut_candidates else -1
            if cut > 15000:
                result = result[:cut].rstrip() + "\n"
            # else: NO se encontró frontera segura → respuesta COMPLETA intacta.
            # Sacrificar el cap antes que cortar a media palabra.
        # MAP MODE: filtro post determinístico. El modelo a veces emite
        # SNIPPETS aunque le dijimos "no" en el prompt (las REGLAS DE ORO
        # 5/11 son muy explícitas pidiéndolo). Lo cortamos aquí.
        #
        # BUG HISTÓRICO: el modelo emite el header de snippets en MUCHAS
        # variantes — `### 📦 SNIPPETS`, `## 📦 SNIPPETS`, `📦 SNIPPETS`
        # pelado, `### SNIPPETS`, etc. El filtro viejo solo matcheaba
        # `### 📦 SNIPPETS` exacto y dejaba pasar el resto, inflando el
        # multi a ~15KB/bloque. Ahora detectamos cualquier variante por
        # regex y cortamos desde ahí hasta la siguiente sección conocida
        # del MAPA (emoji de sección) o el fin del texto.
        if map_only:
            _snip_re = re.compile(
                r'^\s{0,3}#{0,3}\s*(?:📦\s*)?SNIPPETS\b.*$',
                re.MULTILINE | re.IGNORECASE,
            )
            m = _snip_re.search(result)
            if m:
                i = m.start()
                rest = result[m.end():]
                # Próxima sección del MAPA: línea que empieza (con o sin
                # heading ###) por uno de los emojis de sección o por
                # 'CROSS-PROJECT'. Si no hay, SNIPPETS era lo último.
                _next_re = re.compile(
                    r'^\s{0,3}(?:#{1,3}\s*)?'
                    r'(?:🕸️|🔍|⚙️|🗄️|🔗|🌉|⚠️|📐|📋)'
                    r'|^\s{0,3}(?:#{1,3}\s*)?CROSS-PROJECT',
                    re.MULTILINE,
                )
                nm = _next_re.search(rest)
                if nm:
                    result = result[:i].rstrip() + "\n\n" + rest[nm.start():]
                else:
                    result = result[:i].rstrip() + "\n"

            # GAPS off en MAPA (salvo que el usuario los pidiera con
            # keyword → _gaps_requested). El modelo los emite igual por
            # las REGLAS DE ORO; los cortamos determinísticamente.
            # GAPS suele ser la última sección, así que cortar desde su
            # header hasta el fin es lo común; si hay otra sección del
            # MAPA después (raro), la preservamos.
            #
            # P2.10 — EXCEPCIÓN: preservar GAPS si contiene directivas
            # accionables ("CUERPO NO DISPONIBLE", "search_novus_knowledge").
            # Esos GAPS son la guía exacta que el agente necesita para
            # no caer al filesystem. Sin ellos, el agente ve "no tengo X"
            # pero no sabe cómo pedir X de vuelta → improvisa con grep/Read.
            _has_actionable_gap = (
                'CUERPO NO DISPONIBLE' in result
                or 'search_novus_knowledge' in result
                or 'CUERPO NO INDEXADO' in result
            )
            if not _gaps_requested and not _has_actionable_gap:
                # El modelo disfraza GAPS con MUCHOS títulos: '### ⚠️ GAPS',
                # 'GAP CRÍTICO', 'BÚSQUEDA REQUERIDA', pero TAMBIÉN
                # '🔴 HALLAZGOS', '🎯 CONCLUSIÓN', '🔧 ACCIONES REQUERIDAS',
                # '⚠️ RESULTADO: GAP/DATOS NO INDEXADOS', '🗂️ COMUNIDADES
                # RELEVANTES ANALIZADAS' (cuando no encontró nada). Todos
                # son la misma cosa: "no lo tengo, búscalo en otra query".
                # Cortamos cualquiera de esos headers en modo MAPA.
                # NOTA: los emojis de advertencia (⚠️ = U+26A0 U+FE0F,
                # 🔴, etc.) son secuencias multi-codepoint. Una clase
                # [⚠️🔴...] NO los matchea de forma fiable. Usamos un
                # prefijo permisivo `[^\w\n]*` que consume cualquier
                # emoji/símbolo/espacio antes del keyword.
                _gap_re = re.compile(
                    r'^[^\w\n]{0,8}#{0,3}[^\w\n]{0,4}'
                    r'(?:'
                    r'GAPS?\b'
                    r'|GAP\s+CR[IÍ]TICO'
                    r'|B[UÚ]SQUEDA(?:S)?\s+(?:REQUERIDA|ADICIONAL)'
                    r'|ACCIONES?\s+REQUERIDAS?'
                    r'|HALLAZGOS?\b'
                    r'|CONCLUSI[OÓ]N\b'
                    r'|RESULTADO\s*:\s*(?:GAP|DATOS\s+NO\s+INDEXADOS)'
                    r'|DATOS?\s+NO\s+INDEXADOS?'
                    r'|REQUIERE\s+B[UÚ]SQUEDA'
                    r')'
                    r'.*$',
                    re.MULTILINE | re.IGNORECASE,
                )
                gm = _gap_re.search(result)
                if gm:
                    gi = gm.start()
                    grest = result[gm.end():]
                    _gnext_re = re.compile(
                        r'^\s{0,3}(?:#{1,3}\s*)?'
                        r'(?:🕸️|🔍|⚙️|🗄️|🔗|🌉|📐|📋|📦)'
                        r'|^\s{0,3}(?:#{1,3}\s*)?CROSS-PROJECT',
                        re.MULTILINE,
                    )
                    gnm = _gnext_re.search(grest)
                    if gnm:
                        result = result[:gi].rstrip() + "\n\n" + grest[gnm.start():]
                    else:
                        result = result[:gi].rstrip() + "\n"
        if cache_key:
            _summarizer_cache_put(cache_key, result)
            await _save_summarizer_cache()
        return result
    except asyncio.TimeoutError:
        if usage is not None:
            usage["finish_reason"] = "timeout"
            usage["tokens"] = 0
        return "⚠️ Summarizer timeout (>60s). Intenta con una query más específica."
    except llm.LLMUnavailableError as e:
        # No cacheado: el fallo no debe sobrevivir a la caída del proveedor.
        _mcp_log(f"SUMMARIZER_SIN_LLM intent={intent} {e}")
        if usage is not None:
            usage["finish_reason"] = "unavailable"
            usage["tokens"] = 0
        return f"⚠️ Summarizer sin LLM: {e}. Esta sección no se generó; no es falta de datos en el índice."
    except Exception as e:
        if usage is not None:
            usage["finish_reason"] = "error"
            usage["tokens"] = 0
        return f"⚠️ Error Summarizer: {str(e)}"
    finally:
        _summarizer_sem.release()


# Presupuesto de la validación de frescura. Se aplica al CONJUNTO de la
# respuesta: si no cabe, los ficheros que faltan salen como `unchecked`, nunca
# como sanos. Un timeout es desconocimiento, no un certificado de salud.
_FRESHNESS_MAX_FILES = 200
_FRESHNESS_MAX_BYTES = 8 * 1024 * 1024
_FRESHNESS_MAX_SEC = 0.25

# Pseudo-paths que no son ficheros del proyecto: no se validan.
_FRESHNESS_SKIP = ('graph.json', 'project-conventions', 'B-LOGIC.md')


def _git_out(args: list[str], cwd: str) -> str | None:
    """stdout de un comando git, o None si git falla / no hay repo."""
    import subprocess
    try:
        r = subprocess.run(["git", *args], cwd=cwd, check=False,
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _rama_se_movio(rows: list, project_root: str,
                   owner_branch: str | None,
                   cwd_project: str | None = None,
                   ) -> tuple[str, str] | None:
    """(sha_indexado, sha_actual) si el tip de la rama se movio, o None.

    Es la comprobacion de frescura REDUCIDA A UN `git rev-parse`, sin mirar
    paths. Los fast-path (conventions, business) devuelven documentos
    sinteticos —`project-conventions`, `B-LOGIC.md`— que
    `_validate_answer_files` salta por diseno (`_FRESHNESS_SKIP`), asi que ahi
    no quedaba nada que validar y respondian aunque el indice ya no describiera
    la rama.

    V11.9.80 — SOLO SE PUEDE COMPROBAR CONTRA EL REPO QUE TENEMOS DELANTE.
    `project_root` es el cwd del servidor, asi que comparar el `commit_sha` de
    OTRO proyecto contra el HEAD de este repo compara dos cosas que no tienen
    por que coincidir nunca. Medido por el usuario: pidiendo `un proyecto React de prueba` desde
    `un monorepo grande` salia "la rama se movio: 64160192 -> 223649cf",
    donde el primero es el commit indexado de un proyecto React de prueba —correcto, el indice
    estaba fresco— y el segundo el HEAD de un monorepo grande. Y como `analyze_feature`
    lanza una subquery `conventions`, el rechazo se llevaba por delante la
    macro entera: `projects=` quedaba inservible desde cualquier otro sitio.

    Sin `commit_sha` (indices viejos) tambien devuelve None: no se inventa un
    veredicto.
    """
    # Filas del proyecto que de verdad vive en este cwd; las de otro proyecto
    # no se pueden verificar desde aqui, y no verificable NO es desfasado.
    propias = [r for r in rows
               if (not cwd_project or not r.get('project')
                   or r['project'] == cwd_project)
               and (not owner_branch or not r.get('branch')
                    or r['branch'] == owner_branch)]
    if not propias:
        return None
    sha_indexado = next((r.get('commit_sha') for r in propias
                         if r.get('commit_sha')), None)
    if not sha_indexado or not owner_branch:
        return None
    sha_actual = _git_out(["rev-parse", owner_branch], project_root)
    if not sha_actual or sha_actual == sha_indexado:
        return None
    return (sha_indexado, sha_actual)


def _validate_answer_files(results: list, project_root: str,
                           owner_project: str | None = None,
                           owner_branch: str | None = None,
                           ) -> tuple[list[str], list[str], list[str], list[str],
                                      tuple[str, str] | None]:
    """Valida los ficheros que sostienen la respuesta.

    Devuelve (stale, unchecked, otra_rama, modificados, motivo_commit), donde
    `motivo_commit` es (sha_indexado, sha_actual) cuando el rechazo se debe a
    que la rama se movio — para poder decirlo asi en vez de listar ficheros.

    LA REFERENCIA ES LA RAMA COMMITEADA, NO EL ARBOL DE TRABAJO. Es la decision
    de diseno que ordena todo lo demas, asi que vale explicarla:

    Un dev indexa `main`, saca una rama y edita 20 ficheros. Esos 20 ficheros no
    son "la actualidad de main": son un borrador. Un `git checkout` los deshace
    y nunca existieron para nadie mas. El indice de main sigue describiendo main
    con total fidelidad, asi que debe seguir respondiendo. Medir frescura contra
    el disco convertia cada edicion en un desfase y dejaba el RAG mudo justo
    mientras se trabaja.

    Lo que SI desfasa el indice es que el tip de la rama se MUEVA: un merge, un
    pull, un commit. Ahi la realidad commiteada cambio y el indice ya no la
    describe. Un `git rev-parse` lo detecta — una llamada a git en vez de leer y
    hashear hasta 200 ficheros.

    Los cuatro estados:
      - `stale`:       el commit de la rama se movio desde el indexado (o, sin
                       commit_sha, los bytes del fichero no son los indexados).
                       Esto rechaza la respuesta.
      - `unchecked`:   no se pudo comprobar dentro del presupuesto. Desconocido
                       != sano. Tambien rechaza.
      - `otra_rama`:   el chunk describe otra rama que la del arbol de trabajo.
                       NO es un error: se responde diciendo de que rama habla.
      - `modificados`: tienes cambios sin commitear en esos ficheros. NO es un
                       error: el indice esta bien, tu disco es el que divergio.
                       Se avisa para que el agente relea el fichero antes de
                       editarlo (que el contrato ya le obliga a hacer).
    """
    from datetime import datetime, timezone

    TOLERANCE_SEC = 2.0
    stale: list[str] = []
    unchecked: list[str] = []
    otra_rama: list[str] = []
    modificados: list[str] = []
    motivo_commit: tuple[str, str] | None = None
    seen: set[str] = set()
    deadline = time.monotonic() + _FRESHNESS_MAX_SEC
    bytes_read = 0

    candidates = []
    for res in results:
        path = res.get('path', '')
        if not path or path in seen or path in _FRESHNESS_SKIP:
            continue
        # `project_root` es el cwd, asi que solo resuelve los paths del proyecto
        # ancla. Un chunk de OTRO proyecto (multi, o un single con
        # `projects=[...]` explicito) no tiene fichero que mirar aqui: no se
        # puede afirmar que este fresco NI que este stale, y marcarlo rechazaba
        # toda respuesta cross-project. Queda fuera de la validacion.
        if owner_project and res.get('project') and res['project'] != owner_project:
            continue
        seen.add(path)
        # Lo mismo un nivel mas abajo: proyecto correcto, rama distinta. Si no
        # se pudo averiguar la rama del arbol de trabajo (HEAD suelto, o el cwd
        # no es un repo), no hay juicio que hacer y se valida como siempre.
        if owner_branch and res.get('branch') and res['branch'] != owner_branch:
            otra_rama.append(f"{path} (rama '{res['branch']}')")
            continue
        candidates.append(res)

    if not candidates:
        return stale, unchecked, otra_rama, modificados, motivo_commit

    # ── Camino rapido: comparar commits ──────────────────────────────────────
    # Dos llamadas a git para TODA la respuesta, sin tocar un solo fichero.
    sha_indexado = next((r.get('commit_sha') for r in candidates
                         if r.get('commit_sha')), None)
    sha_actual = (_git_out(["rev-parse", owner_branch], project_root)
                  if (sha_indexado and owner_branch) else None)

    if sha_indexado and sha_actual:
        if sha_actual != sha_indexado:
            # La rama se movio: merge, pull o commit. El indice describe un
            # commit que ya no es el de la rama.
            stale.extend(r['path'] for r in candidates)
            motivo_commit = (sha_indexado, sha_actual)
            return stale, unchecked, otra_rama, modificados, motivo_commit
        # Mismo commit → el indice es fiel a la rama. Lo unico que queda es
        # avisar de los borradores sin commitear, que no son un desfase.
        sucios = _git_out(["diff", "--name-only", "HEAD"], project_root)
        if sucios:
            tocados = set(sucios.splitlines())
            modificados.extend(r['path'] for r in candidates
                               if r['path'] in tocados)
        return stale, unchecked, otra_rama, modificados, motivo_commit

    # ── Camino de respaldo: hash del disco ───────────────────────────────────
    # Sin commit_sha (indice de antes de esta version) o sin git. Se mantiene el
    # chequeo de dos niveles de siempre: mtime como puerta barata, y solo si se
    # movio, leer y hashear.
    for i, res in enumerate(candidates):
        path = res['path']
        if (i >= _FRESHNESS_MAX_FILES or bytes_read >= _FRESHNESS_MAX_BYTES
                or time.monotonic() > deadline):
            unchecked.extend(r['path'] for r in candidates[i:])
            break

        indexed_at = res.get('indexed_at', '')
        abs_path = path if os.path.isabs(path) else os.path.join(project_root, path)

        try:
            if not os.path.exists(abs_path):
                stale.append(path)
                continue
            if not indexed_at:
                unchecked.append(path)
                continue
            ts = indexed_at.rstrip('Z')
            if 'T' not in ts:
                unchecked.append(path)
                continue
            indexed_epoch = datetime.fromisoformat(ts).replace(
                tzinfo=timezone.utc).timestamp()

            if os.path.getmtime(abs_path) <= indexed_epoch + TOLERANCE_SEC:
                continue

            file_hash = res.get('file_hash') or ''
            if not file_hash:
                stale.append(path)
                continue
            size = os.path.getsize(abs_path)
            if bytes_read + size > _FRESHNESS_MAX_BYTES:
                unchecked.append(path)
                continue
            with open(abs_path, 'rb') as fh:
                raw = fh.read()
            bytes_read += len(raw)
            if hashlib.md5(raw).hexdigest() != file_hash:
                stale.append(path)
        except Exception:
            unchecked.append(path)

    return stale, unchecked, otra_rama, modificados, motivo_commit


def _check_stale_files(results: list, project_root: str) -> list[str]:
    """Solo los stale. Envoltorio de compatibilidad para los badges que no
    distinguen los estados; el camino que rechaza la respuesta usa
    `_validate_answer_files` directamente."""
    stale, _, _, _, _ = _validate_answer_files(results, project_root)
    return stale


# Primera linea de toda negativa por frescura. Es el marcador que `analyze_feature`
# reconoce para negarse una vez en vez de renderizar el rechazo como seccion.
_REFUSAL_MARK = "⛔ NOVUS RAG no puede responder desde este índice."


def _refuse_stale_answer(stale: list[str], unchecked: list[str],
                         query: str, motivo_commit: tuple[str, str] | None = None) -> str:
    """El texto con el que se RECHAZA una respuesta que el índice ya no sostiene.

    Hasta V11.9.65 esto era un badge: se avisaba del stale y se respondía
    igual, con la matriz técnica y los esquemas construidos sobre el índice
    viejo, delegando en el agente un "cotejo local" que el propio contrato le
    prohíbe (el RAG es la fuente de verdad para entender). Un aviso no es una
    garantía: el agente leía la respuesta, no el banner.

    Ahora no hay respuesta que leer. Se nombran los ficheros y la acción.
    """
    lines = [_REFUSAL_MARK]
    if motivo_commit:
        # El caso normal desde V11.9.69: la rama se movio. No se nombran
        # ficheros porque no es un fichero lo que cambio, es la rama entera.
        indexado, actual = motivo_commit
        lines += [
            "",
            f"La rama se movió desde el indexado: {indexado[:8]} → {actual[:8]}.",
            ("Un merge, un pull o un commit cambiaron la realidad commiteada, "
             "así que el índice ya no describe esta rama."),
        ]
    elif stale:
        lines.append("")
        lines.append("Estos ficheros cambiaron en disco después de indexarse "
                     "(verificado por hash, no por fecha):")
        lines += [f"  🔴 {f}" for f in stale[:40]]
        if len(stale) > 40:
            lines.append(f"  … y {len(stale) - 40} más")
    if unchecked:
        lines.append("")
        lines.append(f"No se pudo verificar la frescura de {len(unchecked)} "
                     f"fichero(s) dentro del presupuesto:")
        lines += [f"  ❔ {f}" for f in unchecked[:20]]
        if len(unchecked) > 20:
            lines.append(f"  … y {len(unchecked) - 20} más (acotá la query)")
    lines += [
        "",
        "Qué hacer, en este orden:",
        # El comando va DESPUES de su condicion a proposito. Al reves
        # ("novus-rag sync si fue un merge") el agente leia el primer comando y lo
        # ejecutaba sin evaluar la condicion: en un monorepo eso son 90 minutos
        # en vez de segundos. `novus-rag update` es el caso normal.
        ("  1. Si solo cambiaron ficheros (lo habitual): `novus-rag update`. "
         "Y repetir la query."),
        ("  2. Solo si hubo un merge o cambio la estructura (el grafo y las "
         "comunidades tambien cambian): `novus-rag sync`."),
        "  3. O acotar la query a una zona que no toque esos ficheros.",
        "",
        ("Esto NO es permiso para ir al filesystem a explorar: una respuesta "
         "construida sobre un índice que no describe el disco es peor que no "
         "tener respuesta, porque el agente actúa sobre ella."),
    ]
    return "\n".join(lines)

def _is_orphan_business_part(text: str) -> bool:
    """P3.6 — detecta chunks que son CONTINUACIÓN de una sección fragmentada
    (`[parte N/M]` con N > 1). Cuando una sección de un doc de negocio excede el
    límite de chars, el indexer la parte: la parte 1 lleva el heading original
    (legible aislada), las partes ≥2 son continuaciones sin contexto — ruido
    semántico (ej. `[10. Pruebas][parte 4/5]` colándose en una query de
    consumibles). Las descartamos tanto en el auto-inject como en el fast-path
    de intent=business.
    """
    if not text:
        return False
    lines = text.split("\n", 2)
    if len(lines) < 2:
        return False
    m = re.match(r"^\[parte\s+(\d+)\s*/\s*\d+\]", lines[1].strip())
    return bool(m and int(m.group(1)) >= 2)


async def _generate_business_query_variant(original_query: str) -> str | None:
    """P3.4 — genera una variante de la query enfocada en negocio.

    La query original suele estar en inglés técnico (nombres de clases,
    métodos camelCase). Un doc de negocio está en español de producto
    (precios, reglas, casos de uso). Una sola búsqueda vectorial deja
    afuera chunks relevantes por desalineación semántica.

    Esta función pide a Gemini Flash Lite generar una variante que
    capture el TEMA en lenguaje de negocio: español, sustantivos
    genéricos, sin nombres de código. Retorna None si falla — el caller
    cae al comportamiento de una sola query.
    """
    try:
        async with _triage_sem:
            res = await asyncio.wait_for(
                llm.complete(
                    f"Query técnica: {original_query}\n\n"
                    "Variante en español de negocio:",
                    system=(
                                "Convertís una query técnica de código a una "
                                "query corta en ESPAÑOL para buscar reglas de "
                                "negocio en un documento de producto. "
                                "Devolvé SOLO la query, sin explicaciones. "
                                "Máximo 12 palabras. Usá sustantivos de "
                                "dominio (precios, reglas, créditos, "
                                "presupuesto, comisiones, validaciones, "
                                "límites, requisitos). NO incluyas nombres de "
                                "clases, métodos camelCase, ni términos como "
                                "'service', 'controller', 'repository'."
                    ),
                    max_tokens=60,
                    timeout=TRIAGE_SOCKET_TIMEOUT,
                    # V11.9.61 — era 0.2. Esta variante se convierte en un
                    # EMBEDDING: dos palabras distintas son dos busquedas
                    # vectoriales distintas, asi que la misma query devolvia
                    # chunks de negocio distintos entre corridas. El triage ya
                    # corre a 0.0 por esta misma razon; esto era el unico punto
                    # del pipeline que sorteaba dados.
                    openrouter=_triage_client,
                    openrouter_model=TRIAGE_MODEL,
                    openrouter_temperature=0.0,
                ),
                timeout=TRIAGE_TIMEOUT,
            )
        variant = res.text.strip()
        # Sanitización: una sola línea, sin comillas, sin prefijos
        variant = variant.splitlines()[0].strip(' "\'.,')
        return variant if variant and len(variant) >= 5 else None
    except llm.LLMUnavailableError as exc:
        _mcp_log(f"BUSINESS_VARIANT_SIN_LLM {exc}")
        return None
    except (asyncio.TimeoutError, Exception):
        return None


async def _search_business_dual_query(
    table, emb_original, original_query: str, where: str, cache_key: str = "",
) -> list:
    """P3.4 — busca chunks `business_rule` con la query original + una
    variante en español de negocio. Deduplica por path+breadcrumb (primera
    línea del texto) preservando el chunk con menor distancia.

    Retorna lista ordenada por relevancia (menor _distance primero), limit=8.
    Falla suave: si la variante no se genera, devuelve solo resultados de
    la original (~equivalente al comportamiento P3.3).
    """
    # Lanzar variante + búsqueda original en paralelo. La búsqueda de la
    # variante necesita su propio embedding (otra llamada a OpenAI), así
    # que la encadenamos dentro de la tarea.
    async def _search_variant():
        variant = await _generate_business_query_variant(original_query)
        if not variant:
            return []
        try:
            variant_emb, _ = await get_embedding_async(variant)
        except Exception:
            return []
        return await _search_lancedb(
            table, variant_emb, where, 5, f"{cache_key}:variant",
        )

    original_task = _search_lancedb(table, emb_original, where, 5, cache_key)
    variant_task = _search_variant()
    original_results, variant_results = await asyncio.gather(
        original_task, variant_task,
    )

    # Deduplicar por breadcrumb (primera línea del chunk). Conservamos el
    # registro con menor _distance porque indica el match más fuerte.
    by_key: dict[str, dict] = {}
    for chunk in (original_results or []) + (variant_results or []):
        head = chunk.get("text", "").split("\n", 1)[0]
        key = f"{chunk.get('path', '')}::{head}"
        existing = by_key.get(key)
        if existing is None or chunk.get("_distance", 999) < existing.get("_distance", 999):
            by_key[key] = chunk

    # Ordenar por _distance ascendente y devolver top-8
    merged = sorted(by_key.values(), key=lambda c: c.get("_distance", 999))
    return merged[:8]


async def _search_lancedb(table, emb, where: str, limit: int, cache_key: str = "") -> list:
    """Búsqueda vectorial con cache TTL en memoria para evitar scan repetido."""
    if cache_key:
        cached = _lancedb_cache_get(cache_key)
        if cached is not None:
            print(f"⚡ [LanceDB Cache HIT] key={cache_key[:16]}")
            return cached
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(None, lambda: table.search(emb).where(where).limit(limit).to_list())
    if cache_key:
        _lancedb_cache_set(cache_key, result)
    return result

async def _fts_lancedb(table, query: str, where: str, limit: int, cache_key: str = "") -> list:
    """FTS con cache TTL — retorna lista vacía si falla."""
    if cache_key:
        cached = _lancedb_cache_get(cache_key)
        if cached is not None:
            print(f"⚡ [LanceDB FTS Cache HIT] key={cache_key[:16]}")
            return cached
    loop = asyncio.get_running_loop()
    try:
        result = await loop.run_in_executor(None, lambda: table.search(query).where(where).limit(limit).to_list())
        if cache_key:
            _lancedb_cache_set(cache_key, result)
        return result
    except Exception:
        return []


def _get_current_branch() -> str | None:
    """Devuelve la rama git del cwd, o None si no se puede detectar.

    El MCP corre como subproceso stdio lanzado por el cliente (Cline/Cursor)
    desde su propio cwd, que puede no ser un repo git. En ese caso el caller
    debe resolver la rama desde LanceDB (rama indexada más reciente)."""
    import subprocess
    try:
        result = subprocess.run(
            ['git', 'branch', '--show-current'],
            capture_output=True, text=True, timeout=5,
        )
    except Exception:
        return None
    branch = result.stdout.strip()
    return branch or None

_STOP_RELEVANCIA = frozenset("""
    tables table read reads written write writes and the for with from into by
    of in on schema db database query code surface implementation body show me
    where what which how does uses used method function functions file files
    """.split())


def _relevancia_por_consulta(consulta: str):
    """Clave de orden: primero las lineas que nombran algo de la consulta.

    Cuenta los terminos de la consulta (identificadores, y los trozos de un
    camelCase) que aparecen en la linea. `gradePending` casa con la linea de
    `gradePending`; `football` con las de `football_predictions`.
    """
    _ids = re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", consulta or "")
    _toks = set()
    for _i in _ids:
        _toks.add(_i.lower())
        _toks.update(_p.lower() for _p in re.findall(r"[A-Z]?[a-z0-9]+", _i) if len(_p) >= 4)
    _toks -= _STOP_RELEVANCIA

    def _clave(_linea: str) -> tuple[int]:
        _l = _linea.lower()
        return (-sum(1 for _t in _toks if _t in _l),)
    return _clave


async def _bloque_esquema(table, base_where: str, intent: str | None,
                          loop, consulta: str = "") -> str:
    """El bloque literal de DDL + escrituras SQL, tal cual del indice.

    Se construye APARTE del summarizer a proposito: el DDL es un hecho, no
    una sintesis, y cuando pasaba por el LLM se perdian columnas enteras.

    V11.9.73 — pero ademas se le ENTREGA al summarizer como contexto. Antes
    se calculaba despues de lanzar la sintesis, asi que el modelo no lo veia
    y podia negar lo que este bloque demuestra: medido en un proyecto React de prueba, la seccion
    TABLAS declaro "GAP: sin chunks para remind_at" mientras el bloque, dos
    pantallas mas abajo en la MISMA respuesta, listaba `remind_at TEXT
    [migracion]` y un `UPDATE notes SET ... remind_at = ?`. El agente lee la
    prosa, no el apendice.
    """
    _esquema_block = ""
    if intent in (None, "tables", "architecture", "snippets"):
        try:
            def _fetch_schema():
                # DDL + las escrituras con SQL literal. Las sentencias
                # reales (`INSERT INTO note_tags (note_id, tag_id) VALUES
                # (?, ?)`) son lo que el agente copia para escribir la
                # suya: cuando desaparecieron de la respuesta, volvio a
                # abrir el repositorio.
                return (
                    table.search()
                    .where(f"{base_where} AND type = 'db_impact' AND "
                           f"(text LIKE 'DB_SCHEMA%' OR text LIKE 'DB_SCHEMA_ALTER%' "
                           # V11.9.85 — `DB_READ` lleva `WHERE=[`, no `SQL=[`: el
                           # filtro lo dejaba fuera, asi que los chunks de lectura
                           # se indexaban y no se mostraban nunca. El emisor estaba
                           # bien; el render los tiraba.
                           f"OR text LIKE 'DB_READ%' "
                           # V11.9.115 — las funciones de Postgres, las llamadas
                           # `.rpc()` y las escrituras de Supabase (tabla,
                           # columnas y WHERE, sin `SQL=[`): se indexaban y el
                           # bloque literal no las mostraba nunca.
                           f"OR text LIKE 'DB_FUNCTION%' OR text LIKE '%rpc=[%' "
                           f"OR (text LIKE 'DB_IMPACT%' AND (text LIKE '%WHERE=[%' "
                           f"OR text LIKE '%columns=[%')) "
                           f"OR text LIKE '%SQL=[%')")
                    .select(["text"]).limit(0).to_arrow().to_pylist()
                )
            _rows_sch = await loop.run_in_executor(None, _fetch_schema)
        except Exception as _e:
            _rows_sch = []
            print(f"⚠️ [Esquema] fallo: {_e}")
        _vistas_sch = []
        # V11.9.115 — una funcion se redefine en varias migraciones (un proyecto Python:
        # football_community_consensus en 0143, 0144 y 0154). Vale la ULTIMA,
        # y se dice en cual esta: es el fichero que hay que tocar.
        _fun_por_nombre: dict[str, tuple[str, str]] = {}
        for _r in _rows_sch:
            _crudo = (_r.get("text") or "")
            # Solo el [path] FINAL: el DDL lleva corchetes propios
            # ([PK], [NOT NULL, -> notes(id)]) y cortar por el primero
            # dejaba la tabla en "COLUMNS: note_id TEXT".
            _txt = re.sub(r"\s*\[[^\[\]]*\]\s*$", "", _crudo).strip()
            if _txt.startswith("DB_FUNCTION:"):
                _mp = re.search(r"\[([^\[\]]*)\]\s*$", _crudo)
                _pth = _mp.group(1) if _mp else ""
                _mn = re.match(r"DB_FUNCTION:\s*(\w+)", _txt)
                if _mn:
                    _prev = _fun_por_nombre.get(_mn.group(1))
                    if _prev is None or os.path.basename(_pth) > os.path.basename(_prev[1]):
                        _fun_por_nombre[_mn.group(1)] = (_txt, _pth)
                continue
            if _txt and _txt not in _vistas_sch:
                _vistas_sch.append(_txt)
        _fun = [f"{_t} @ {os.path.basename(_p)}" if _p else _t
                for _t, _p in _fun_por_nombre.values()]
        _ddl = [_e for _e in _vistas_sch
                if _e.startswith("DB_SCHEMA:")]
        _esc = [_e for _e in _vistas_sch
                if "SQL=[" in _e or (_e.startswith("DB_IMPACT:") and (
                    "WHERE=[" in _e or "columns=[" in _e or "rpc=[" in _e))]
        # Las LECTURAS, aparte: en un repositorio el `WHERE` de un SELECT es
        # el contrato —`findById` excluye archivadas, `findByIdIncludingTrash`
        # no— y eso decide si un endpoint da 404 o 200.
        _lec = [_e for _e in _vistas_sch if _e.startswith("DB_READ:")]
        # Fusionar las migraciones en la linea DDL de su tabla. El CREATE
        # TABLE original de 'notes' trae 6 columnas y la tabla real tiene
        # 10: las 4 que entraron por ALTER TABLE (deleted_at entre ellas).
        # Darlo como literal incompleto obligaba a cotejarlo a mano.
        _alt_por_tabla: dict[str, list[str]] = {}
        for _e in _vistas_sch:
            if not _e.startswith("DB_SCHEMA_ALTER:"):
                continue
            _mt = re.match(r"DB_SCHEMA_ALTER: table '([^']+)'", _e)
            if _mt and "ADD COLUMNS:" in _e:
                _alt_por_tabla.setdefault(_mt.group(1), []).extend(
                    _c.strip() for _c in _e.split("ADD COLUMNS:", 1)[1].split(";")
                    if _c.strip())
        if _alt_por_tabla:
            _ddl_fus = []
            for _e in _ddl:
                _mt = re.match(r"DB_SCHEMA: table '([^']+)'", _e)
                _extra = _alt_por_tabla.pop(_mt.group(1), []) if _mt else []
                if _extra and "COLUMNS:" in _e:
                    _cab, _resto = _e.split("COLUMNS:", 1)
                    _trozos = _resto.split(" | ", 1)
                    _cols_txt = _trozos[0].rstrip()
                    _ya = {_c.strip().split()[0] for _c in _cols_txt.split(";") if _c.strip()}
                    _nuevas = [_c for _c in _extra if _c.split()[0] not in _ya]
                    if _nuevas:
                        _cols_txt = _cols_txt + "; " + "; ".join(_nuevas)
                    _e = (_cab + "COLUMNS: " + _cols_txt.strip()
                          + ((" | " + _trozos[1]) if len(_trozos) > 1 else ""))
                _ddl_fus.append(_e)
            _ddl = _ddl_fus
            # Tablas cuyo CREATE TABLE no esta en el indice: la migracion
            # sola sigue siendo el unico dato que hay de esa columna.
            for _tb, _cs in _alt_por_tabla.items():
                _ddl.append(f"DB_SCHEMA: table '{_tb}' | COLUMNS (solo migraciones, "
                            f"CREATE TABLE no indexado): {'; '.join(_cs)}")
        # V11.9.115 — EL ORDEN LO PONE LA CONSULTA. Cada grupo se cortaba por
        # las primeras N lineas en el orden de la base de datos: en un
        # proyecto pequeño cabian todas, en un proyecto Python (1.174 lineas de BD) la
        # respuesta sobre `gradePending` lleno el bloque con lecturas de los
        # workers Python y dejo fuera la de gradePending. Primero lo que
        # nombra la consulta (metodo, tabla, funcion), y dentro de cada grupo.
        _rel = _relevancia_por_consulta(consulta)
        _ddl.sort(key=_rel)
        _esc.sort(key=_rel)
        _fun.sort(key=_rel)
        _lec.sort(key=_rel)
        if _ddl or _esc or _lec or _fun:
            _cab_sch = f"\n\n{_CAB_ESQUEMA} (literal del índice)"
            _nota_sch = ("_DDL y sentencias SQL tal cual, para copiarlas sin "
                         "abrir el fichero. El `WHERE=` de una lectura es su "
                         "contrato: dice qué filas NO devuelve._")
            _partes_sch = [_cab_sch, _nota_sch]
            _partes_sch += [f"  {_e}" for _e in _ddl[:12]]
            _partes_sch += [f"  {_e}" for _e in _esc[:14]]
            _partes_sch += [f"  {_e}" for _e in _fun[:8]]
            # V11.9.86 — las lecturas de las tablas de ESTA respuesta primero.
            # Con 21 chunks y un tope de 14, el render se quedaba con los que
            # devolvia la busqueda, y `DB_READ: findById tables=[notes]` —el
            # que decide si un endpoint da 404 o 200— se caia fuera mientras
            # entraban los de `notebooks` y `tags`. Estaba indexado: era el
            # recorte el que elegia mal.
            _tablas_foco: set[str] = set()
            for _e in _ddl + _esc:
                for _m in re.finditer(r"tables?=\[([^\]]*)\]", _e):
                    _tablas_foco.update(_t.strip() for _t in _m.group(1).split(",")
                                        if _t.strip())
                for _m in re.finditer(r"table '([^']+)'", _e):
                    _tablas_foco.add(_m.group(1))

            def _prioridad(_linea: str) -> tuple:
                _m = re.search(r"tables=\[([^\]]*)\]", _linea)
                _suyas = {_t.strip() for _t in (_m.group(1).split(",") if _m else [])}
                return (_rel(_linea)[0], 0 if _suyas & _tablas_foco else 1, _linea)

            _lec.sort(key=_prioridad)
            _partes_sch += [f"  {_e}" for _e in _lec[:24]]
            _esquema_block = "\n".join(_partes_sch)
    return _esquema_block


async def _exact_symbol_answer(query, intent, table, project, branch, map_only=False):
    """Resolve explicit identities from indexed contracts, never inferred neighbours."""
    # Engram seeds are appended to the retrieval query (they bias the embedding),
    # but they are not part of the user's explicit identity: a seeded file path
    # must not be read as "the file this symbol lives in".
    query = query.split(_ENGRAM_SEED_MARK, 1)[0]
    qualified = re.search(r'\b([A-Z]\w*)\.([A-Za-z_]\w*)\b', query)
    cls = qualified.group(1) if qualified else None
    symbol = qualified.group(2) if qualified else None
    if intent in ('deps', 'architecture', 'urls') and not cls:
        match = re.search(r'\b([A-Z]\w*(?:Service|Controller|Repository))\b', query)
        cls = match.group(1) if match else None
    file_match = re.search(r'\b([\w./-]+\.(?:py|ts|tsx|js|php))\b', query)
    path_hint = file_match.group(1) if file_match else None
    if intent in ('tables', 'deps', 'urls') and not cls:
        function = re.search(r'\b([a-z_]\w*)\s+in\s+[\w./-]+\.py\b', query)
        symbol = function.group(1) if function else symbol
    if intent == 'snippets' and not symbol:
        match = re.search(r'(?:snippet|body|code)\s+of\s+([A-Za-z_]\w*)', query, re.I)
        symbol = match.group(1) if match else None
    if intent == 'snippets' and re.search(r'\b(callers|usages|call\s+sites)\b', query, re.I):
        return None
    if intent not in ('deps', 'snippets', 'architecture', 'tables', 'urls') or (intent != 'architecture' and not (cls or (symbol and path_hint))):
        return None
    safe_project, safe_branch = project.replace("'", "''"), branch.replace("'", "''")
    where = f"project = '{safe_project}' AND branch = '{safe_branch}'"
    rows = await asyncio.get_running_loop().run_in_executor(
        None, lambda: table.search().where(where + " AND type IN ('contract', 'dependencies', 'code', 'summary', 'db_impact')")
        .select(["path", "text", "type", "commit_sha", "indexed_at", "branch", "project"]).limit(None).to_list())
    if intent == 'architecture':
        from rag_evidence import render_architecture
        rendered = render_architecture(query, rows, map_only=map_only)
        if rendered:
            stale = _rama_se_movio(rows, os.getcwd(), branch, os.path.basename(os.getcwd()))
            if stale:
                return _refuse_stale_answer([], [], query, stale)
            return f"🚀 [NOVUS RAG {NOVUS_VER} | project={project} | branch={branch}]\n" + rendered
        return None
    paths = {r['path'] for r in rows if
             (not cls or re.search(r'\bin\s+' + re.escape(cls) + r'\b|^DEPS: ' + re.escape(cls) + r'\b', r['text']))
             and (not path_hint or r['path'].endswith(path_hint))}
    if not paths:
        return f'🚀 [NOVUS RAG {NOVUS_VER} | project={project} | branch={branch}]\nNO_DATA: no se encontró la identidad exacta solicitada en los contratos; especifica clase y archivo.'
    selected = [r for r in rows if r['path'] in paths]
    stale = _rama_se_movio(selected, os.getcwd(), branch, os.path.basename(os.getcwd()))
    if stale:
        return _refuse_stale_answer([], [], query, stale)
    header = f"🚀 [NOVUS RAG {NOVUS_VER} | project={project} | branch={branch}]\n"
    if len(paths) > 1:
        return header + '⚠️ Símbolo ambiguo. Especifica un archivo:\n' + '\n'.join(sorted(paths))
    if intent == 'urls':
        out = [header, '### 🔍 ARCHIVOS Y ENDPOINTS (literal del índice)', 'Archivos de la identidad solicitada:']
        out += [f'- `{path}`' for path in sorted(paths)]
        target = symbol or cls
        references = [r for r in rows if r['type'] == 'code' and r['path'] not in paths
                      and re.search(r'\b' + re.escape(target) + r'\s*\(', r['text'])]
        if references:
            out.append('Referencias indexadas al símbolo (nombre coincidente; comprobar contrato antes de asumir despacho dinámico):')
            out += [f"- `{r['path']}` — `{r['text'].splitlines()[0]}` — `{r['text'].splitlines()[1] if len(r['text'].splitlines()) > 1 else ''}`" for r in references[:12]]
        routes = [line for r in rows if r['type'] == 'contract' and r['text'].startswith('ROUTES:')
                  for line in r['text'].splitlines() if re.search(r'\b' + re.escape(target) + r'\b', line)]
        out += ['Rutas literales que mencionan el símbolo:'] + (routes or ['No se recuperó una ruta HTTP directa para este símbolo; no se infiere desde la convención de nombres.'])
        return '\n'.join(out)
    if intent == 'tables' and symbol:
        impacts = [r for r in selected if r['type'] == 'db_impact'
                   and re.match(r'DB_IMPACT: ' + re.escape(symbol) + r'\b', r['text'])]
        bodies = [r for r in selected if r['type'] == 'code'
                  and _declared_symbol(_split_chunk(r['text'])[1]) == symbol]
        if not impacts:
            return header + '### 🗄️ TABLAS DB\nNO_DATA: no se recuperó DB_IMPACT del método exacto; no se infieren escrituras desde métodos vecinos.'
        out = [header, '### 🗄️ TABLAS DB (literal del índice)', 'Operaciones declaradas por el índice para el método pedido:']
        out += [f"`{r['path']}`\n```text\n{r['text']}\n```" for r in impacts]
        out.append('Valores de campos presentes en el cuerpo literal del mismo método:')
        for body in bodies:
            for line in _split_chunk(body['text'])[1].splitlines():
                if re.match(r'\s*\w+\s*:\s*(?:\w+\.\w+|[0-9]+|[\"\'])', line):
                    out.append(f"- `{line.strip()}` — `{body['path']}`")
        out.append('Las condiciones de lectura de los repositorios requieren sus cuerpos; este bloque no afirma cubrir efectos transitivos ni transacciones.')
        return '\n'.join(out)
    if intent == 'deps' and not cls:
        return header + '### 🔗 DEPENDENCIAS\nNo aplica inyección por constructor a esta función de módulo. Solicita su cuerpo para identificar llamadas e imports; no se confunden con inyecciones.'
    if intent == 'deps':
        contracts = [r for r in selected if r['type'] == 'contract' and
                     re.search(r'constructor\(.*\) in ' + re.escape(cls) + r'\b', r['text'], re.S)]
        if contracts:
            return header + '### 🔗 DEPENDENCIAS (literal del índice)\n\nConstructor literal del índice; parámetros de entrada, no consumidores:\n\n' + '\n'.join(
                f"`{r['path']}`\n```text\n{r['text']}\n```" for r in contracts)
        return header + '### 🔗 DEPENDENCIAS\n\nNO_DATA: constructor no recuperado. No se infieren inyecciones desde comunidades.'
    candidates = []
    for row in selected:
        if row['type'] != 'code':
            continue
        line, body = _split_chunk(row['text'])
        if re.match(r"^\s*(?:(?:private|public|protected|static|async|export|def|function|readonly|override)\s+)*"
                    + re.escape(symbol) + r"\s*(?:<[^>]*>)?\s*\(", body):
            candidates.append((row, line, body))
        elif re.match(r'^\s*(?:export\s+)?(?:const|let|var)\s+' + re.escape(symbol) + r'\b', body):
            candidates.append((row, line, body))
        elif re.match(r'^\s*(?:export\s+)?(?:declare\s+)?(?:class|interface|type|enum)\s+' + re.escape(symbol) + r'\b', body, re.M):
            candidates.append((row, line, body))
    if not candidates and path_hint and intent == 'snippets':
        # "snippet of notes.routes.ts" names a FILE, not a symbol called `notes`: return the
        # file's own blocks (measured: an agent asked three times and got NO_DATA each time).
        bloques = sorted({(r['path'], *_split_chunk(r['text'])) for r in rows if r['type'] == 'code'
                          and (r['path'] == path_hint or r['path'].endswith('/' + path_hint.lstrip('./')))},
                         key=lambda b: (b[0], b[1] if isinstance(b[1], int) else 0))
        # "from line N": the rest of a file whose blocks did not fit in one answer.
        _desde = re.search(r"(?:from line|desde la l[ií]nea)\s+(\d+)", query or "", re.I)
        if _desde:
            _n = int(_desde.group(1))
            bloques = [b for b in bloques if isinstance(b[1], int) and b[1] >= _n] or bloques
        if bloques:
            out, usado, omitidos = [header, f"### 📦 CÓDIGO DE `{bloques[0][0]}` (literal del índice, por bloques)"], 0, []
            for path, line, body in bloques:
                if omitidos or usado + len(body) > 9000:
                    omitidos.append(line)
                    continue
                usado += len(body)
                out.append(f"`{path}:{line}`\n```\n{body}\n```")
            if omitidos:
                # The hint carried a literal `<función>` placeholder: an agent ran it twice and got the
                # same first blocks back. It now names the line where the rest starts.
                out.append(f"… {len(omitidos)} bloque(s) más, desde la línea {omitidos[0]}, omitidos por "
                           f"presupuesto. Lanzar: search_novus_knowledge(\"show me the snippet of {path_hint} "
                           f"from line {omitidos[0]}\", type_filter=\"code\")")
            return '\n\n'.join(out)
    if not candidates:
        return header + 'NO_DATA: el cuerpo exacto solicitado no se recuperó; no se sustituye por un homónimo.'
    if len({(r['path'], line, body) for r, line, body in candidates}) > 1:
        return header + '⚠️ Método ambiguo dentro del archivo; especifica la línea: ' + ', '.join(str(line) for _, line, _ in candidates)
    row, line, body = max(candidates, key=lambda item: len(item[2]))
    return header + f"### 📦 SNIPPETS (literal del índice)\n\n`{row['path']}:{line}`\n```\n{body}\n```"


async def _search_novus_knowledge_inner(query: str, type_filter: str = "auto",
                                         projects: list[str] | None = None,
                                         map_only: bool = False,
                                         intent: str | None = None,
                                         bloque_multi: list[str] | None = None,
                                         suppress_auto_inject_business: bool = False,
                                         suppress_conventions_fastpath: bool = False,
                                         candidates: int | None = None,
                                         depth: str = "normal",
                                         trace: dict | None = None):
    """Flujo SINGLE-PROYECTO. Las queries multi-proyecto se dividen en N
    llamadas a este inner (una por proyecto) desde el wrapper público.

    `candidates`/`depth` widen the retrieval pool before the score cutoff
    (D4). `trace` is an optional mutable sink that receives intent, top-k,
    hits, finish reason, token usage and the numeric triage summary (D6).

    map_only=True: el wrapper multi pasa esto en cada subquery para que
    el summarizer emita solo MAPA arquitectónico (comunidades, URLs,
    matriz) sin la sección 📦 SNIPPETS. Mantiene la respuesta multi
    concisa (~3KB por bloque) y evita saturar el contexto del cliente.

    Casos:
    - projects omitido/vacío → single del cwd (rama del cwd).
    - projects=['X'] (1 proyecto) → single explícito de X, usa la rama
      indexada de X (puede ser distinta a la del cwd).

    Si X tiene varias ramas indexadas, usamos la MÁS RECIENTE (mayor
    indexed_at). Política simple: el usuario re-indexa si quiere otra.
    """
    _pool_limit = _resolve_candidate_pool(candidates, depth)
    if trace is not None:
        trace.setdefault("intent", intent or "auto")
        trace.setdefault("top_k", _pool_limit)
        trace.setdefault("hits", 0)
        trace.setdefault("finish_reason", "-")
        trace.setdefault("tokens", "-")
        trace.setdefault("triage", {})
    try:
        loop = asyncio.get_running_loop()
        table = _get_table()

        current_project = os.path.basename(os.getcwd())
        # El proyecto del CWD, que `current_project` puede perder mas abajo: en
        # single explicito el anchor lo reemplaza por el proyecto consultado.
        # La validacion de frescura necesita ESTE, no el anchor: project_root es
        # el cwd, asi que solo las rutas de este proyecto se pueden resolver en
        # disco. Validar las de otro repo contra el cwd las declaraba a todas
        # inexistentes y rechazaba cualquier respuesta multi-proyecto.
        cwd_project = current_project
        # subprocess.run(git) bloquea el event loop — fuera del hilo principal
        current_branch = await loop.run_in_executor(None, _get_current_branch)
        # La rama del ARBOL DE TRABAJO, que `current_branch` tambien pierde mas
        # abajo al resolver el anchor. Es la unica con la que tiene sentido
        # comparar el disco: ver `_validate_answer_files`.
        cwd_branch = current_branch

        # Normalizar projects: solo 0 o 1 esperado (el wrapper público
        # ya divide multi en N singles).
        target_projects = [p for p in (projects or []) if p and p.strip()]
        _explicit_single = len(target_projects) >= 1

        # Validar existencia del proyecto pedido
        _anchor = target_projects[0] if _explicit_single else current_project
        try:
            project_rows = await loop.run_in_executor(
                None, lambda: table.count_rows(f"project = '{_anchor}'")
            )
        except Exception:
            project_rows = 0
        if project_rows == 0:
            return (f"❌ [NOVUS RAG] No puedo buscar: el proyecto '{_anchor}' "
                    f"no tiene ninguna indexación. Indexa el proyecto primero.")

        # Resolver rama:
        # - Si projects=['X'] explícito: usar la rama indexada más reciente
        #   de X (ignorar git/cwd). Si X tiene 1 sola rama, esa.
        # - Sin projects: usar rama del cwd; si no está indexada, se cae a la
        #   rama indexada más reciente y la respuesta lo avisa (chapa 🌿).
        _resolved_branch = current_branch
        if _explicit_single:
            try:
                rows = await loop.run_in_executor(
                    None,
                    lambda: table.search().where(f"project = '{_anchor}'").limit(50000).select(["branch", "indexed_at"]).to_list(),
                )
                # Agrupar por rama y quedarnos con el indexed_at más nuevo de cada una
                _branch_latest: dict[str, str] = {}
                for r in rows:
                    b = r.get("branch")
                    ts = r.get("indexed_at", "")
                    if not b:
                        continue
                    if b not in _branch_latest or ts > _branch_latest[b]:
                        _branch_latest[b] = ts
                if _branch_latest:
                    # La rama más recientemente indexada gana
                    _resolved_branch = max(_branch_latest, key=lambda b: _branch_latest[b])
            except Exception:
                pass
            # En single explícito el anchor REEMPLAZA al cwd
            current_project = _anchor
        else:
            # Single del cwd. Si git no devolvió rama (el MCP corre desde un cwd
            # que no es repo git — caso típico cuando Cline/Cursor lanza el
            # subproceso desde su propio root), resolver desde LanceDB usando
            # la rama indexada más reciente del proyecto.
            if current_branch is None:
                try:
                    rows = await loop.run_in_executor(
                        None,
                        lambda: table.search().where(f"project = '{_anchor}'").limit(50000).select(["branch", "indexed_at"]).to_list(),
                    )
                    _branch_latest: dict[str, str] = {}
                    for r in rows:
                        b = r.get("branch")
                        ts = r.get("indexed_at", "")
                        if not b:
                            continue
                        if b not in _branch_latest or ts > _branch_latest[b]:
                            _branch_latest[b] = ts
                    if _branch_latest:
                        _resolved_branch = max(_branch_latest, key=lambda b: _branch_latest[b])
                        current_branch = _resolved_branch
                except Exception:
                    pass
                if current_branch is None:
                    return (f"❌ [NOVUS RAG] No pude detectar la rama git del cwd y "
                            f"tampoco hay ramas indexadas para '{_anchor}'. "
                            f"Indexa el proyecto con `novus-rag sync`.")
            else:
                # Validar que la rama del cwd está indexada
                try:
                    branch_rows = await loop.run_in_executor(
                        None, lambda: table.count_rows(f"project = '{_anchor}' AND branch = '{current_branch}'")
                    )
                except Exception:
                    branch_rows = 0
                if branch_rows == 0:
                    # Trabajar en una rama sin indexar NO es un error: el indice
                    # describe la rama commiteada, y esa sigue siendo la verdad
                    # de referencia. Se responde contra ella y la validacion la
                    # marca como otra_rama (chapa 🌿). Solo se niega si el
                    # proyecto no tiene NINGUNA rama indexada.
                    _fallback_branch = None
                    try:
                        rows = await loop.run_in_executor(
                            None,
                            lambda: table.search().where(f"project = '{_anchor}'").limit(50000).select(["branch", "indexed_at"]).to_list(),
                        )
                        _latest: dict[str, str] = {}
                        for r in rows:
                            b = r.get("branch")
                            if not b:
                                continue
                            ts = r.get("indexed_at", "")
                            if b not in _latest or ts > _latest[b]:
                                _latest[b] = ts
                        if _latest:
                            _fallback_branch = max(_latest, key=lambda b: _latest[b])
                    except (OSError, AttributeError, ValueError, RuntimeError):
                        _fallback_branch = None
                    if _fallback_branch is None:
                        return (f"❌ [NOVUS RAG] '{_anchor}' no tiene ninguna rama "
                                f"indexada. Ejecuta `novus-rag sync`.")
                    current_branch = _fallback_branch
                    # `_resolved_branch` es el que alimenta el WHERE de todas
                    # las busquedas; `current_branch` ya no se usa mas abajo.
                    _resolved_branch = _fallback_branch

        evidence_intent = intent or ('architecture' if map_only and _detect_intent(query) == 'architecture' else None)
        if evidence_intent in ('deps', 'snippets', 'architecture', 'tables', 'urls') and (not map_only or evidence_intent == 'architecture'):
            exact = await _exact_symbol_answer(query, evidence_intent, table, current_project, _resolved_branch, map_only=map_only)
            if exact is not None:
                return exact

        # multi_project queda SIEMPRE False en el inner (el wrapper divide)
        multi_project = False

        # Resolver type_filter
        # P0.1: si vino intent estricto y el agente no forzó type_filter explícito,
        # mapear intent → type_filter para que el motor priorice chunks del tipo
        # correcto (ej. intent=tables → consulta chunks db_impact, no code).
        _INTENT_TO_TYPE = {
            "tables":       "db_impact",
            "deps":         "dependencies",
            "snippets":     "code",
            "conventions":  "conventions",
            "architecture": "architecture",
            "business":     "business_rule",  # Pillar 6 — docs de negocio
            "documentation": "documentation",  # doc/ y docs/ del proyecto
            # urls/gaps NO tienen chunk dedicado en LanceDB — son intents
            # de presentación (filtran qué sección emite el summarizer).
            # Se mapean explícitamente a None para que .get() devuelva None
            # y type_filter quede en "auto" (el MCP busca en todos los
            # tipos y la sección final la decide el prompt del summarizer
            # según el intent recibido).
            "urls":         None,
            "gaps":         None,
        }
        if intent and type_filter == "auto":
            _mapped = _INTENT_TO_TYPE.get(intent)
            # V11.9.82 — con intent=conventions el filtro se cerraba a
            # type='conventions', asi que la subquery recuperaba UNICAMENTE el
            # catalogo del proyecto y nada del codigo de la feature. El
            # summarizer no tenia con que, y la mitad de arriba de la seccion
            # salia "NO_DATA: no hallo chunks suficientes" — con el catalogo
            # entero debajo. Hacer que las dos mitades convivan (V11.9.81) no
            # sirve de nada si la de arriba no tiene contexto que resumir.
            # En la macro el catalogo se inyecta aparte y literal, asi que
            # aqui lo que hace falta es CODIGO.
            if _mapped and not (intent == "conventions"
                                and suppress_conventions_fastpath):
                type_filter = _mapped
            # _mapped == None (urls/gaps) → type_filter sigue "auto" intencionalmente

        resolved_type = None
        if type_filter == "auto":
            resolved_type = detect_type_hint(query)
        elif type_filter in VALID_TYPES:
            resolved_type = type_filter
        # "all" o inválido → sin filtro de tipo

        type_label = resolved_type or "all"
        # Code queries must not receive documentation chunks: they are not
        # evidence of implementation and must not displace a code body.
        code_query = is_code_query(intent, type_filter, resolved_type)

        # FAST PATH: queries de conventions/naming → retornar directo sin summarizer
        _is_conventions_query = _wants_conventions(query, intent, resolved_type)
        # Fast-path conventions solo en single (cada proyecto tiene sus
        # propias conventions; en multi se resuelve por el flujo normal).
        _conv_doc = ""
        if _is_conventions_query and not multi_project:
            conv_table = _get_table()
            base_where_conv = f"project = '{current_project}' AND branch = '{_resolved_branch}'"
            emb_conv, embed_cache_hit_conv = await get_embedding_async(query)
            conv_results = await _search_lancedb(conv_table, emb_conv, f"{base_where_conv} AND type = 'conventions'", 1,
                                                  f"{current_project}:{_resolved_branch}:conv_fast")
            if conv_results:
                _motivo_conv = await loop.run_in_executor(
                    None, _rama_se_movio, conv_results, os.getcwd(), cwd_branch,
                    cwd_project)
                if _motivo_conv:
                    return _refuse_stale_answer([], [], query, _motivo_conv)
                conv_text = conv_results[0].get('text', '') + await loop.run_in_executor(
                    None, _bloque_nombres, current_project)
                if suppress_conventions_fastpath:
                    # V11.9.81 — en `analyze_feature` cortar aqui devuelve el
                    # catalogo GENERICO del proyecto y nada de la feature. Es
                    # autoritativo, pero el agente necesita ademas lo
                    # especifico: que el flag de UI se llama `onlyWithReminder`
                    # con el prefijo `only*`, que las fechas van en ISO con
                    # normalizacion UTC en servidor, que `handleUpdate`
                    # reemplaza la nota en `setNotes` por id. Sin eso el plan
                    # bautiza mal el filtro nuevo. Asi que el documento NO se
                    # devuelve solo: se mete en el contexto como hecho y se
                    # emite literal al final, y la seccion la escribe el
                    # summarizer sobre el codigo de la feature.
                    _conv_doc = conv_text
                else:
                    cache_badge = "⚡ [Embed Cache HIT — 0ms · $0]\n" if embed_cache_hit_conv else ""
                    # V11.9.123 — el badge de cache va TRAS el header: antes
                    # lo anteponia y desplazaba la atribucion fuera del head
                    # del contrato (test_multi_project).
                    return (f"🚀 [NOVUS RAG {NOVUS_VER} - CONVENTIONS FAST | project={current_project} | branch={_resolved_branch}]\n"
                            f"{cache_badge}✅ [Sin summarizer — conventions retornadas directamente]\n\n{conv_text}")

        # FAST PATH: queries de business rules (Pillar 6) → retornar las top-K
        # secciones de los docs de negocio SIN pasar por summarizer. Razón: las reglas
        # de negocio son TEXTO AUTORITATIVO del documento; pasar por un LLM
        # que las "reinterprete" añade latencia + costo + riesgo de
        # alucinación. Devolvemos los chunks tal cual fueron indexados (con
        # su breadcrumb [h1 > h2 > h3]).
        _is_business_query = (intent == "business") or (resolved_type == "business_rule")
        if _is_business_query and not multi_project:
            br_table = _get_table()
            base_where_br = f"project = '{current_project}' AND branch = '{_resolved_branch}'"
            emb_br, embed_cache_hit_br = await get_embedding_async(query)
            # Traemos top-12 y filtramos por relevancia: para "lógica de
            # negocio completa de X" el cap de 5 dejaba afuera secciones del
            # mismo capítulo (ej. §7.2/7.3/7.4 cuando se pregunta por §7.1).
            # El umbral L2 < 1.15 corta el ruido de otros capítulos del doc.
            # Fetch 12 (no 10) para compensar los chunks huérfanos que se
            # descartan después.
            _BR_FETCH = 12
            _BR_DISTANCE_THRESHOLD = 1.15
            br_raw = await _search_lancedb(
                br_table, emb_br,
                f"{base_where_br} AND type = 'business_rule'", _BR_FETCH,
                f"{current_project}:{_resolved_branch}:business_fast",
            )
            # Filtrar: umbral de relevancia + descartar continuaciones huérfanas
            # (`[parte N/M]` con N≥2 son ruido sin su parte 1). Garantizamos al
            # menos las 3 más relevantes no-huérfanas si la query es rara.
            _br_clean = [r for r in br_raw if not _is_orphan_business_part(r.get("text", ""))]
            br_results = [r for r in _br_clean if r.get("_distance", 999) < _BR_DISTANCE_THRESHOLD]
            if not br_results and _br_clean:
                br_results = _br_clean[:3]
            elif not br_results and br_raw:
                br_results = br_raw[:3]
            if br_results:
                _motivo_br = await loop.run_in_executor(
                    None, _rama_se_movio, br_results, os.getcwd(), cwd_branch,
                    cwd_project)
                if _motivo_br:
                    return _refuse_stale_answer([], [], query, _motivo_br)
                cache_badge = "⚡ [Embed Cache HIT — 0ms · $0]\n" if embed_cache_hit_br else ""
                br_text = "\n\n---\n\n".join(r.get('text', '') for r in br_results)
                return (f"🚀 [NOVUS RAG {NOVUS_VER} - BUSINESS RULES | project={current_project} | branch={_resolved_branch}]\n"
                        f"{cache_badge}✅ [Sin summarizer — texto exacto de los docs de negocio ({len(br_results)} secciones, L2<{_BR_DISTANCE_THRESHOLD})]\n\n"
                        f"### 🧠 BUSINESS RULES\n\n{br_text}")
            else:
                return (f"🚀 [NOVUS RAG {NOVUS_VER} - BUSINESS RULES | project={current_project} | branch={_resolved_branch}]\n"
                        f"⚠️ NO_DATA — este proyecto no tiene reglas de negocio indexadas, o ninguna regla "
                        f"de negocio matchea la query.\n\n"
                        f"Si esperabas reglas de negocio:\n"
                        f"  1. Ponlas en la carpeta docs/ de la raíz (p. ej. docs/business-rules.md): se indexan los .md que hablan de reglas, requisitos o políticas.\n"
                        f"  2. Ejecuta `novus-rag sync` para indexarlo (cada `##` y `###` se vuelve una regla).\n"
                        f"  3. Si ya está indexado, reformula la query con palabras del documento.")

        print(f"🔍 [Titan {NOVUS_RAG_VERSION}] Query='{query}' | Proyecto='{current_project}' | Rama='{_resolved_branch}' | Tipo='{type_label}'")

        # Construir where clauses.
        # MULTI: project IN (...) SIN filtro de branch (cada proyecto tiene
        #        su propia rama indexada). Scope EXACTO: solo estos proyectos.
        # SINGLE: project = X AND branch = Y (comportamiento previo).
        # NOTA: el scaffolding `multi_project=True` + `project_branch` está
        # preservado para la futura funcionalidad multi-rama (comparar
        # main vs develop del mismo proyecto en una sola query). Hoy el
        # wrapper público divide multi en N singles internos → multi_project
        # siempre llega como False (línea 887), pero el código sigue listo
        # para cuando se retome esa feature.
        if multi_project:
            _proj_list = ",".join(f"'{p}'" for p in target_projects)
            base_where = f"project IN ({_proj_list})"
            # Si el caller pasó project_branch en multi, filtrar a esa rama
            # (ya validamos arriba que existe en TODOS los proyectos).
            if project_branch:
                base_where = f"{base_where} AND branch = '{project_branch}'"
        else:
            # _resolved_branch = rama del cwd (single implícito) o la rama
            # indexada del proyecto pedido explícitamente (single explícito).
            base_where = f"project = '{current_project}' AND branch = '{_resolved_branch}'"
        type_where = f"{base_where} AND type = '{resolved_type}'" if resolved_type else base_where
        arch_where = f"{base_where} AND type = 'architecture'"
        # Excluir siempre architecture y conventions del vector/fts search — vienen por canales separados
        if resolved_type:
            code_type_where = f"{base_where} AND type = '{resolved_type}' AND type != 'architecture' AND type != 'conventions'"
        else:
            code_type_where = f"{base_where} AND type != 'architecture' AND type != 'conventions'"
        if code_query:
            code_type_where += f" AND {documentation_sql_exclusion()}"

        # Embedding async — no bloquea el event loop
        emb, embed_cache_hit = await get_embedding_async(query)

        # Cache keys para LanceDB (project+branch+query_hash+type)
        q_hash = hashlib.md5(query.encode()).hexdigest()[:12]
        ck_arch   = f"{current_project}:{_resolved_branch}:{q_hash}:arch"
        ck_vector = f"{current_project}:{_resolved_branch}:{q_hash}:{type_label}:vec"
        ck_fts    = f"{current_project}:{_resolved_branch}:{q_hash}:{type_label}:fts"
        ck_conv   = f"{current_project}:{_resolved_branch}:{q_hash}:conv"

        # Las 3 búsquedas LanceDB + conventions en paralelo con cache TTL
        # Siempre incluir canal CODE paralelo cuando type_filter no es ya 'code' o 'all'
        # Esto garantiza que los cuerpos de métodos llegan al contexto aunque Claude llame
        # con type_filter='flow' o 'dependencies' en rondas de resolución de GAPs.
        code_parallel_where = f"{base_where} AND type = 'code'"
        ck_code_parallel = f"{current_project}:{_resolved_branch}:{q_hash}:code_parallel"

        arch_task         = _search_lancedb(table, emb, arch_where, 30, ck_arch)
        vector_task       = _search_lancedb(table, emb, code_type_where, _pool_limit, ck_vector)
        fts_task          = _fts_lancedb(table, query, code_type_where, _pool_limit, ck_fts)
        conv_task         = _search_lancedb(table, emb, f"{base_where} AND type = 'conventions'", 1, ck_conv)
        async def _empty(): return []
        code_parallel_task = (
            _search_lancedb(table, emb, code_parallel_where, _pool_limit, ck_code_parallel)
            if resolved_type not in (None, 'code')
            else _empty()
        )

        arch_chunks, vector_results, fts_results, conv_chunks, code_parallel_results = await asyncio.gather(
            arch_task, vector_task, fts_task, conv_task, code_parallel_task
        )
        if code_query:
            arch_chunks = filter_code_evidence(arch_chunks, code_query)
        print(f"🕸️ [Arch-Direct] {len(arch_chunks)} arch chunks traídos directamente")

        # Combinar resultados de código — code_parallel_results siempre al final
        # para que type_filter solicitado tenga prioridad en la deduplicación por path::type
        combined_code = list({res['path'] + '::' + res.get('type', ''): res for res in (fts_results + vector_results + code_parallel_results)}.values())
        if len(combined_code) < 5 and resolved_type:
            if resolved_type == 'architecture':
                # Para architecture: complementar con flow/code — FTS primero para keywords exactos
                code_complement_where = f"{base_where} AND (type = 'flow' OR type = 'code' OR type = 'contract')"
                v_fb, fts_fb = await asyncio.gather(
                    _search_lancedb(table, emb, code_complement_where, _pool_limit),
                    _fts_lancedb(table, query, code_complement_where, _pool_limit),
                )
                combined_code = list({res['path'] + '::' + res.get('type', ''): res for res in (fts_fb + v_fb)}.values())
            else:
                print(f"    ⚠️ Pocos resultados con type='{resolved_type}', ampliando a búsqueda general de código...")
                no_arch_where = f"{base_where} AND type != 'architecture'"
                if code_query:
                    no_arch_where += f" AND {documentation_sql_exclusion()}"
                v_fb, fts_fb = await asyncio.gather(
                    _search_lancedb(table, emb, no_arch_where, _pool_limit),
                    _fts_lancedb(table, query, no_arch_where, _pool_limit),
                )
                combined_code = list({res['path'] + '::' + res.get('type', ''): res for res in (fts_fb + v_fb + combined_code)}.values())

        non_arch_chunks = combined_code
        if code_query:
            # Defense in depth: cached/searched rows may still carry docs.
            non_arch_chunks = filter_code_evidence(non_arch_chunks, code_query)

        # Arch-Largest-Code: para archivos de comunidades críticas (boosteados), reemplazar
        # el chunk CODE que ganó la deduplicación por el chunk CODE más grande del mismo archivo.
        # Razón: la deduplicación guarda el de mayor score vectorial (ej. orderBulk, 1243c),
        # pero el chunk de clase completa (7542c) contiene TODOS los métodos y es más útil.
        # Esta corrección se hace ANTES del triage para que Gemini evalúe el chunk correcto.
        # Identificamos los archivos candidatos por nombre (sufijo .service|.consumer|.processor).
        _RICH_SUFFIX = re.compile(r'\.(service|consumer|processor|repository|schedulers?|cron)\.ts$', re.IGNORECASE)
        _code_by_path: dict[str, dict] = {
            r['path']: r for r in non_arch_chunks if r.get('type') == 'code'
        }
        paths_to_upgrade: list[str] = [
            path for path in _code_by_path
            if _RICH_SUFFIX.search(path)
        ]
        if paths_to_upgrade:
            # Buscar los chunks CODE más grandes de esos archivos directamente en LanceDB
            path_filter = ' OR '.join(f"path = '{p}'" for p in paths_to_upgrade[:10])
            try:
                def _fetch_largest():
                    return (
                        table.search()
                        .where(f"({path_filter}) AND type = 'code'")
                        .limit(len(paths_to_upgrade) * 8)
                        .select(_cols("text", "path", "type", "project", "branch", "indexed_at", "file_hash", "commit_sha"))
                        .to_list()
                    )
                largest_rows = await loop.run_in_executor(None, _fetch_largest)
                # Para cada path, quedarnos con el chunk más grande
                _largest_by_path: dict[str, dict] = {}
                for row in largest_rows:
                    p = row['path']
                    if len(row.get('text', '')) > len(_largest_by_path.get(p, {}).get('text', '')):
                        _largest_by_path[p] = row
                # Reemplazar en non_arch_chunks cuando el chunk actual NO es el chunk de clase
                # completa. Detectamos el chunk de clase porque su cuerpo (tras FILE: ...\n)
                # empieza con "class " o "@Injectable" seguido de "class ". Si el chunk actual
                # es un método aislado (empieza con "async ", "private ", nombre del método, etc.),
                # lo reemplazamos por el chunk de clase completa que contiene todos los métodos.
                # Excepción: si el candidato más grande tampoco es la clase completa, no reemplazar.
                upgraded = 0
                _CLASS_START = re.compile(r'^(@\w+[^\n]*\n\s*)?(?:export\s+)?(?:abstract\s+)?class\s+\w', re.MULTILINE)
                for i, chunk in enumerate(non_arch_chunks):
                    path = chunk.get('path', '')
                    if chunk.get('type') != 'code' or path not in _largest_by_path:
                        continue
                    candidate = _largest_by_path[path]
                    current_len = len(chunk.get('text', ''))
                    candidate_len = len(candidate.get('text', ''))
                    if candidate_len <= current_len:
                        continue
                    # Extraer cuerpo del chunk actual (saltar línea FILE:)
                    current_body = chunk.get('text', '')
                    if current_body.startswith('FILE:'):
                        current_body = current_body[current_body.find('\n')+1:]
                    # Solo reemplazar si el chunk actual NO es ya la clase completa
                    # y el candidato SÍ es la clase completa (comienza con class)
                    candidate_body = candidate.get('text', '')
                    if candidate_body.startswith('FILE:'):
                        candidate_body = candidate_body[candidate_body.find('\n')+1:]
                    current_is_class = bool(_CLASS_START.match(current_body.strip()))
                    candidate_is_class = bool(_CLASS_START.match(candidate_body.strip()))
                    if not current_is_class and candidate_is_class:
                        non_arch_chunks[i] = candidate
                        print(f"⬆️  [Arch-Largest-Code] {os.path.basename(path)}: {current_len}c → {candidate_len}c")
                        upgraded += 1
            except Exception as e:
                print(f"⚠️ [Arch-Largest-Code] Error: {e}")

        matched_filenames = {os.path.basename(r.get('path', '')) for r in non_arch_chunks}

        # Triage paralelo con Gemini Flash Lite + arch scoring lanzados concurrentemente
        print(f"🧠 [Triage] {len(non_arch_chunks)} chunks → Gemini Flash Lite (semáforo=40, timeout={TRIAGE_TIMEOUT}s)...")

        GENERIC_STEMS = {'service', 'repository', 'module', 'entity', 'controller', 'guard', 'interceptor', 'filter', 'dto', 'enum', 'interface', 'utils', 'util', 'helper', 'constant', 'config', 'index', 'main', 'spec'}

        def _norm(f):
            return f.replace('.spec.ts', '').replace('.ts', '').replace('.js', '').lower()

        matched_norm = {s for s in (_norm(f) for f in matched_filenames) if s not in GENERIC_STEMS and len(s) > 8}

        def _members_of(text):
            for line in text.split('\n'):
                if line.lower().startswith('members:'):
                    raw = line[len('members:'):].strip()
                    return {m.strip().lower() for m in raw.replace(',', ' ').split() if len(m.strip()) > 4}
            return set()

        def _compute_arch_scores():
            scores = []
            for res in arch_chunks:
                text = res.get('text', '')
                members = _members_of(text)
                has_match = any(_norm(m.replace(',', '').strip()) in matched_norm for m in members)
                if has_match:
                    score = 4
                    comm = text.split('\n')[0]
                    print(f"🕸️ [Arch-Boost] {comm} → exact member match")
                elif resolved_type == 'architecture':
                    score = 3
                else:
                    score = 2
                scores.append(score)
            return scores

        # Triage IO-bound + arch scoring CPU-bound corren en paralelo
        # Si embed cache hit → la query ya se hizo antes → reutilizar triage scores cacheados
        triage_task = get_all_scores(query, non_arch_chunks, use_cache=embed_cache_hit)
        arch_scores_task = asyncio.get_running_loop().run_in_executor(None, _compute_arch_scores)

        non_arch_scores, arch_scores = await asyncio.gather(triage_task, arch_scores_task)

        # Arch-Code-Boost: archivos en comunidades con score ≥ 4 heredan score mínimo 3 en sus code chunks.
        # Evita que el triage descarte cuerpos de métodos de archivos arquitectónicamente relevantes.
        _file_re = re.compile(r'[\w-]+[.\-](?:service|consumer|processor|repository|module|controller|cron|schedulers?)\.ts', re.IGNORECASE)

        def _pascal_to_kebab(name: str) -> str:
            """PaymentEventsConsumer → automatic-payments-consumer"""
            import re as _re
            s = _re.sub(r'(?<=[a-z0-9])(?=[A-Z])', '-', name)
            return s.lower()

        arch_boosted_files: set[str] = set()
        for res, sc in zip(arch_chunks, arch_scores):
            if sc >= 4:
                text = res.get('text', '')
                # Filenames explícitos con extensión .ts en cualquier parte del texto
                for match in _file_re.findall(text):
                    bn = _norm(match)  # e.g. "automatic-payments.consumer"
                    arch_boosted_files.add(bn)
                    # También variante con guión en lugar de punto antes del sufijo
                    arch_boosted_files.add(bn.replace('.', '-'))
                # Class names en MEMBERS (PascalCase sin extensión) → convertir a kebab
                for m in _members_of(text):
                    m_clean = m.strip().lstrip('.')
                    if '.' in m_clean:
                        bn = _norm(m_clean)
                        arch_boosted_files.add(bn)
                        arch_boosted_files.add(bn.replace('.', '-'))
                    elif m_clean and m_clean[0].isupper():
                        kebab = _pascal_to_kebab(m_clean)
                        arch_boosted_files.add(kebab)
                        # También variante con punto: automatic-payments-consumer → automatic-payments.consumer
                        # Sufijos conocidos de NestJS
                        for suffix in ('consumer', 'processor', 'service', 'repository', 'module', 'controller', 'cron', 'schedulers', 'scheduler'):
                            if kebab.endswith(f'-{suffix}'):
                                base = kebab[: -(len(suffix) + 1)]
                                arch_boosted_files.add(f'{base}.{suffix}')
                                break
        print(f"🔋 [Arch-Code-Boost] {len(arch_boosted_files)} archivos boosteados")

        boosted_non_arch_scores = []
        for res, sc in zip(non_arch_chunks, non_arch_scores):
            fname_norm = _norm(os.path.basename(res.get('path', '')))
            if res.get('type') == 'code' and fname_norm in arch_boosted_files and sc < 3:
                print(f"🔋 [Arch-Code-Boost] {os.path.basename(res.get('path',''))} score {sc}→3 (arch member)")
                boosted_non_arch_scores.append(3)
            else:
                boosted_non_arch_scores.append(sc)

        # Reunir todo
        all_results = arch_chunks + non_arch_chunks
        all_scores = list(arch_scores) + boosted_non_arch_scores

        # Construcción de contexto ordenado por tipo (prioritarios primero)
        # Cuando type_filter='code', los chunks CODE suben al frente (prioridad 2).
        # En búsquedas generales, CODE va en posición 5 — antes de db_impact/error_path/health
        # porque los cuerpos de métodos son más valiosos para responder preguntas de implementación.
        code_priority = 2 if resolved_type == 'code' else 3
        # business_rule prioridad 0 (junto a conventions) — si la query pide
        # lógica de negocio, las reglas del documento deben encabezar el contexto.
        TYPE_PRIORITY = {"conventions": 0, "business_rule": 0, "architecture": 1, "code": code_priority, "contract": 4, "dependencies": 5, "flow": 6, "db_impact": 7, "error_path": 8, "health": 9, "summary": 10}
        # Umbral mínimo por tipo — chunks pesados (code, health, summary) requieren mayor relevancia
        # Cuando type_filter='architecture', bajar umbral de arch a 2 — todas las comunidades
        # son candidates; MAX_CHARS las filtra por espacio. Sin esto, solo Arch-Boost pasa.
        arch_min = 2 if resolved_type == 'architecture' else 4
        MIN_SCORE_BY_TYPE = {
            "code":         3,  # 6000 chars c/u — score 2 es ruido caro
            "health":       3,  # también pesados
            "summary":      3,
            "flow":         3,
            "contract":     2,
            "dependencies": 2,
            "db_impact":    2,
            "error_path":   2,
            "conventions":  2,
            "architecture": arch_min,
            "business_rule": 2,  # Pillar 6 — secciones de los docs de negocio
        }

        def _effective_score(res, score):
            rtype = res.get('type', 'code')
            # Deuda técnica Regla 500 siempre pasa
            if rtype == 'health' and 'Violates Regla 500' in res.get('text', ''):
                return max(score, 3)
            # Conventions: boost si score >= 2
            if rtype == 'conventions':
                return max(score, 3) if score >= 2 else score
            return score

        def _min_score(res):
            base = MIN_SCORE_BY_TYPE.get(res.get('type', 'code'), 2)
            # type=all significa que Claude quiere arquitectura + código — bajar threshold de code
            if res.get('type') == 'code' and resolved_type is None:
                return 2
            return base

        scored_results = sorted(
            [(res, _effective_score(res, score)) for res, score in zip(all_results, all_scores)
             if _effective_score(res, score) >= _min_score(res)],
            # Desempate por tamaño descendente: si tipo y score son iguales, el chunk más
            # grande va primero — garantiza que el chunk de clase completa (con todos los
            # métodos) entre antes que el chunk del constructor (414 chars) del mismo archivo.
            key=lambda x: (TYPE_PRIORITY.get(x[0].get('type', 'code'), 9), -x[1], -len(x[0].get('text', '')))
        )

        # Prepend conventions si no llegó por la búsqueda vectorial
        existing_paths = {r.get('path') for r, _ in scored_results}
        for conv in conv_chunks:
            if conv.get('path') not in existing_paths:
                scored_results.insert(0, (conv, 4))

        # Arch-Code-Inject: para archivos boosteados, forzar el chunk CODE más grande al contexto.
        # El triage (Gemini) a veces da score < 3 al chunk de clase completa (difuso semánticamente)
        # pero score 3 a chunks de métodos individuales del mismo archivo. Resultado: el LLM recibe
        # el constructor o orderBulk pero no processMessage/processPaidOrders.
        # Solución: buscar en TODOS los chunks (incluidos los que no pasaron score mínimo) el chunk
        # CODE más grande de cada archivo boosteado, y forzarlo en scored_results con score 3.
        _scored_paths_by_file: dict[str, int] = {}  # path → tamaño máximo de chunk CODE ya en scored_results
        for res, _ in scored_results:
            if res.get('type') == 'code':
                path = res.get('path', '')
                tlen = len(res.get('text', ''))
                if tlen > _scored_paths_by_file.get(path, 0):
                    _scored_paths_by_file[path] = tlen

        injected = 0
        for res in non_arch_chunks:
            if res.get('type') != 'code':
                continue
            path = res.get('path', '')
            fname_norm = _norm(os.path.basename(path))
            if fname_norm not in arch_boosted_files:
                continue
            tlen = len(res.get('text', ''))
            # Solo inyectar si es más grande que cualquier chunk CODE del mismo archivo ya presente
            if tlen > _scored_paths_by_file.get(path, 0):
                scored_results.append((res, 3))
                _scored_paths_by_file[path] = tlen
                print(f"💉 [Arch-Code-Inject] {os.path.basename(path)} ({tlen}c) → forzado score 3")
                injected += 1
        if injected:
            # Re-sort para colocar los inyectados en la posición correcta
            scored_results.sort(key=lambda x: (TYPE_PRIORITY.get(x[0].get('type', 'code'), 9), -x[1], -len(x[0].get('text', ''))))

        # Query-Method-Inject: si la query menciona un método por nombre, su chunk CODE entra
        # obligatoriamente aunque el retrieval vectorial no lo haya traído.
        # Regex para detectar nombres de métodos en la query (camelCase o snake_case, 4+ chars)
        _QUERY_METHOD_RE = re.compile(r'\b([a-z_$][a-zA-Z0-9_$]{3,})\b')
        # V11.9.117 — las palabras que preceden al nombre en cada lenguaje. Solo
        # se conocian los modificadores de un metodo de clase JS/TS, asi que
        # `def token_for(` (Python), `public function store(` (PHP),
        # `function f(` (JS suelto) o `pub fn new(` (Rust) no se reconocian
        # como declaracion y la query que nombraba el metodo nunca metia su
        # codigo en el contexto: el summarizer respondia NO_DATA.
        _DEF_RE_INJECT = re.compile(
            r'^\s{0,8}(?:(?:export|default|async|private|public|protected|static|'
            r'override|abstract|final|readonly|unsafe|extern|pub(?:\([^)]*\))?|'
            r'def|function\*?|fn|func)\s+){0,6}'
            r'([a-z_$][a-zA-Z0-9_$]+)\s*[(<]',
            re.MULTILINE,
        )
        _INJECT_STOP = {
            'if', 'for', 'while', 'switch', 'catch', 'return', 'new', 'await',
            'throw', 'super', 'typeof', 'instanceof', 'from', 'import', 'export',
            'describe', 'test', 'expect', 'const', 'let', 'var', 'constructor',
            'this', 'true', 'false', 'null', 'undefined', 'void', 'type', 'interface',
        }
        query_method_tokens = {
            m.group(1) for m in _QUERY_METHOD_RE.finditer(query)
            if m.group(1) not in _INJECT_STOP and len(m.group(1)) >= 4
        }

        if intent == "architecture":
            query_method_tokens = set()  # prose such as main/entry points is not a symbol request

        if query_method_tokens:
            # P2.8: dedup por (path, método) en vez de path. Permite múltiples
            # chunks CODE del mismo archivo cuando definen métodos distintos.
            # El bug viejo (dedup por path + tamaño) descartaba el 2º método
            # largo del mismo archivo — caso típico: client-config-edit-manage
            # con varios métodos >100 líneas.
            _injected_method_chunks: set[tuple[str, str]] = set()
            for res, _ in scored_results:
                if res.get('type') != 'code':
                    continue
                path = res.get('path', '')
                text = res.get('text', '')
                body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
                for m in _DEF_RE_INJECT.finditer(body):
                    name = m.group(1)
                    if name not in _INJECT_STOP and len(name) >= 4:
                        _injected_method_chunks.add((path, name))

            _qm_injected = 0
            # Fase 1: buscar en non_arch_chunks (resultados del retrieval vectorial)
            for res in non_arch_chunks:
                if res.get('type') != 'code':
                    continue
                text = res.get('text', '')
                body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
                defined_methods = {
                    m.group(1) for m in _DEF_RE_INJECT.finditer(body)
                    if m.group(1) not in _INJECT_STOP and len(m.group(1)) >= 4
                }
                hit = defined_methods & query_method_tokens
                if not hit:
                    continue
                path = res.get('path', '')
                # Solo inyectar si trae métodos nuevos no cubiertos por chunks
                # ya presentes del mismo path. Evita duplicados exactos pero
                # permite chunks del mismo archivo con métodos distintos.
                new_methods = {m for m in hit if (path, m) not in _injected_method_chunks}
                if not new_methods:
                    continue
                scored_results.append((res, 3))
                for m in defined_methods:
                    _injected_method_chunks.add((path, m))
                tlen = len(text)
                print(f"🎯 [Query-Method-Inject] {os.path.basename(path)} ({tlen}c) → métodos: {hit}")
                _qm_injected += 1

            # Fase 2: búsqueda directa en LanceDB de TODOS los chunks que
            # definen los métodos nombrados en la query.
            #
            # P2.15 — BUG corregido: antes Fase 2 solo buscaba métodos
            # "missing" (_covered_methods se calculaba por NOMBRE, ignorando
            # el path). Si Fase 1 traía el chunk del CONTROLADOR que define
            # `updatePaymentType`, el método quedaba "cubierto" y Fase 2 NO
            # buscaba el del SERVICIO homónimo → el usuario pedía el del
            # servicio y recibía [CUERPO NO INDEXADO].
            # Fix: Fase 2 corre para TODOS los query_method_tokens. La dedup
            # por (path, método) en _injected_method_chunks evita duplicados
            # exactos, pero permite que el mismo método de archivos distintos
            # entre como chunks separados. Así controller.updatePaymentType y
            # service.updatePaymentType conviven en el contexto.
            _missing_methods = set(query_method_tokens)
            if _missing_methods:
                # P2.12 — filtrar por `text LIKE '%método%'` en la propia query
                # en vez de traer N chunks y filtrar en Python.
                # BUG corregido: el `.limit(500)` viejo cortaba proyectos
                # grandes — un microservicio NestJS tiene 812 chunks `code`,
                # y el chunk de updatePaymentType caía en la posición 801,
                # FUERA del límite → el RAG devolvía [CUERPO NO INDEXADO]
                # aunque el chunk SÍ existía en LanceDB.
                # El LIKE trae solo los chunks que mencionan el método (típico
                # 2-6 chunks), sin cap arbitrario y más rápido.
                # Sanitizar: los nombres de método ya pasaron _QUERY_METHOD_RE
                # (solo [a-zA-Z0-9_$]), no hay riesgo de inyección en el LIKE.
                _like_clauses = " OR ".join(
                    f"text LIKE '%{m}%'" for m in _missing_methods
                )

                def _fetch_db_code():
                    return (
                        table.search()
                        .where(f"{base_where} AND type = 'code' AND ({_like_clauses})")
                        .limit(500)
                        .select(_cols("path", "text", "type", "project", "branch", "indexed_at", "file_hash", "commit_sha"))
                        .to_list()
                    )
                _db_code_rows = await loop.run_in_executor(None, _fetch_db_code)
                for row in _db_code_rows:
                    text = row.get('text', '')
                    body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
                    defined_methods = {
                        m.group(1) for m in _DEF_RE_INJECT.finditer(body)
                        if m.group(1) not in _INJECT_STOP and len(m.group(1)) >= 4
                    }
                    hit = defined_methods & _missing_methods
                    if not hit:
                        continue
                    path = row.get('path', '')
                    # Mismo criterio que Fase 1: dedup por (path, método)
                    new_methods = {m for m in hit if (path, m) not in _injected_method_chunks}
                    if not new_methods:
                        continue
                    scored_results.append((row, 3))
                    for m in defined_methods:
                        _injected_method_chunks.add((path, m))
                    # P2.15 — NO restar de _missing_methods ni break: un
                    # método puede estar definido en varios archivos
                    # (controller + service homónimos). Hay que recorrer
                    # TODOS los chunks. La dedup por (path, método) en
                    # _injected_method_chunks evita inyectar el mismo chunk
                    # dos veces; recorrer todo el resultado es barato (el
                    # LIKE ya acotó a los chunks relevantes).
                    tlen = len(text)
                    print(f"🎯 [Query-DB-Inject] {os.path.basename(path)} ({tlen}c) → métodos: {hit}")
                    _qm_injected += 1

        # P2.7 — Query-Class-Inject: si la query menciona una clase/interface
        # por nombre (PascalCase, típico de DTOs/Schemas/Entities/Exceptions),
        # forzar su chunk CODE al contexto aunque el triage le haya dado score
        # bajo. Sin esto, queries como "show me the snippet of EditPlayerDto"
        # devuelven [CUERPO NO INDEXADO] aunque el chunk existe en LanceDB y
        # el vector retrieval lo trae primero — el filtro MIN_SCORE=3 lo
        # descarta porque el triage (Gemini) no le da relevancia.
        _QUERY_CLASS_RE = re.compile(r'\b([A-Z][a-zA-Z0-9]{3,})\b')
        # Sufijos comunes de clases que sí queremos forzar al contexto
        _CLASS_SUFFIX_HINTS = (
            "Dto", "Schema", "Entity", "Service", "Controller", "Repository",
            "Module", "Exception", "Guard", "Pipe", "Interceptor", "Filter",
            "Strategy", "Resolver", "Gateway", "Type", "Interface",
        )
        # Stopwords para PascalCase (palabras inglesas comunes que no son clase)
        _CLASS_STOP = {
            "Player", "Show", "Match", "Database", "Mongo", "Override",
            "PATCH", "POST", "GET", "DELETE", "PUT", "HTTP", "URL", "API",
            "FILE", "CODE", "INDEX", "FROM", "WITH",
        }
        query_class_tokens = {
            m.group(1) for m in _QUERY_CLASS_RE.finditer(query)
            if m.group(1) not in _CLASS_STOP
            and (any(m.group(1).endswith(s) for s in _CLASS_SUFFIX_HINTS)
                 or len(m.group(1)) >= 8)  # Nombres largos en PascalCase suelen ser clases reales
        }

        if query_class_tokens:
            # Regex para detectar definición de clase/interface/enum en TS/JS/Py/PHP
            _CLASS_DEF_RE = re.compile(
                r'^(?:export\s+)?(?:abstract\s+)?(?:class|interface|enum|type)\s+'
                r'([A-Z][a-zA-Z0-9]+)\b',
                re.MULTILINE,
            )
            # Recolectar paths CODE ya presentes para dedup de Query-Class-Inject.
            # Nota: P2.8 (método) ahora dedupea por (path, método), pero P2.7 (clase)
            # sigue usando dedup por path. Si la query trae métodos Y clases, este
            # bloque se ejecuta aunque ya haya corrido P2.8 — _present_code_paths
            # no existe acá, hay que recrearlo en local.
            _present_code_paths = {}
            for res, _ in scored_results:
                if res.get('type') == 'code':
                    path = res.get('path', '')
                    tlen = len(res.get('text', ''))
                    if tlen > _present_code_paths.get(path, 0):
                        _present_code_paths[path] = tlen

            _qc_injected = 0
            # Fase 1: buscar en non_arch_chunks (retrieval vectorial)
            for res in non_arch_chunks:
                if res.get('type') != 'code':
                    continue
                text = res.get('text', '')
                body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
                defined_classes = {m.group(1) for m in _CLASS_DEF_RE.finditer(body)}
                hit = defined_classes & query_class_tokens
                if not hit:
                    continue
                path = res.get('path', '')
                tlen = len(text)
                if tlen <= _present_code_paths.get(path, 0):
                    continue
                scored_results.append((res, 3))
                _present_code_paths[path] = tlen
                print(f"🏷️ [Query-Class-Inject] {os.path.basename(path)} ({tlen}c) → clases: {hit}")
                _qc_injected += 1

            # Fase 2: clases que siguen sin chunk → buscar directo en LanceDB
            _covered_classes: set[str] = set()
            for res, _ in scored_results:
                if res.get('type') != 'code':
                    continue
                text = res.get('text', '')
                body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
                for m in _CLASS_DEF_RE.finditer(body):
                    _covered_classes.add(m.group(1))

            _missing_classes = query_class_tokens - _covered_classes
            if _missing_classes:
                # P2.12 — filtrar por `text LIKE '%Clase%'` (mismo fix que P2.8
                # Fase 2). El `.limit(500)` viejo cortaba proyectos grandes.
                # Ya NO se reusa _db_code_rows de P2.8: ese está filtrado por
                # LIKE de MÉTODOS, no de clases — reusarlo perdería chunks.
                # Los nombres de clase ya pasaron _QUERY_CLASS_RE (solo
                # [A-Za-z0-9]), sin riesgo de inyección en el LIKE.
                _class_like = " OR ".join(
                    f"text LIKE '%{c}%'" for c in _missing_classes
                )

                def _fetch_db_code_classes():
                    return (
                        table.search()
                        .where(f"{base_where} AND type = 'code' AND ({_class_like})")
                        .limit(500)
                        .select(_cols("path", "text", "type", "project", "branch", "indexed_at", "file_hash", "commit_sha"))
                        .to_list()
                    )
                _db_code_rows_classes = await loop.run_in_executor(None, _fetch_db_code_classes)
                for row in _db_code_rows_classes:
                    text = row.get('text', '')
                    body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
                    defined_classes = {m.group(1) for m in _CLASS_DEF_RE.finditer(body)}
                    hit = defined_classes & _missing_classes
                    if not hit:
                        continue
                    path = row.get('path', '')
                    tlen = len(text)
                    if tlen <= _present_code_paths.get(path, 0):
                        continue
                    scored_results.append((row, 3))
                    _present_code_paths[path] = tlen
                    _missing_classes -= hit
                    print(f"🏷️ [Query-Class-DB-Inject] {os.path.basename(path)} ({tlen}c) → clases: {hit}")
                    _qc_injected += 1
                    if not _missing_classes:
                        break

            if _qc_injected:
                scored_results.sort(key=lambda x: (TYPE_PRIORITY.get(x[0].get('type', 'code'), 9), -x[1], -len(x[0].get('text', ''))))

            if _qm_injected:
                scored_results.sort(key=lambda x: (TYPE_PRIORITY.get(x[0].get('type', 'code'), 9), -x[1], -len(x[0].get('text', ''))))

        # V11.9.113 — Query-File-Inject: el fichero que la query NOMBRA entra
        # con su codigo. Los inyectores de metodo y de clase buscan nombres
        # de simbolo; un fichero sin clases ni metodos (un componente Vue
        # Options API, un modulo de constantes) no tiene ninguno, asi que
        # `surface of InvoiceModal.vue` dejaba fuera el <script> y el
        # summarizer declaraba "script no indexado" de algo indexado.
        _fi_pedidos = {_p.rsplit("/", 1)[-1] for _p in _RE_PATH_IN_TEXT.findall(query)}
        _fi_pedidos = {_p for _p in _fi_pedidos if re.fullmatch(r"[\w.\-]{3,80}", _p)}
        if _fi_pedidos and not multi_project:
            _fi_presentes = {(r.get('path'), len(r.get('text', '')))
                             for r, _ in scored_results if r.get('type') == 'code'}

            def _fetch_fichero_pedido():
                _acc = []
                for _bn in sorted(_fi_pedidos)[:3]:
                    _acc += (table.search()
                             .where(f"{base_where} AND type = 'code' AND path LIKE '%{_bn}'")
                             .limit(40)
                             .select(_cols("path", "text", "type", "project", "branch",
                                           "indexed_at", "file_hash", "commit_sha"))
                             .to_list())
                return _acc
            try:
                _fi_rows = await loop.run_in_executor(None, _fetch_fichero_pedido)
            except Exception as _e:
                _fi_rows = []
                print(f"⚠️ [Query-File-Inject] fallo: {_e}")
            # Tope propio: 24 KB del fichero pedido, los chunks mas pequenos
            # primero — son los que el retrieval vectorial pierde (un <script>
            # de 165 c junto a una plantilla de 8 KB).
            _fi_gastado = 0
            _fi_n = 0
            for _row in sorted(_fi_rows, key=lambda r: len(r.get('text', ''))):
                _k = (_row.get('path'), len(_row.get('text', '')))
                if _k in _fi_presentes:
                    continue
                if _fi_gastado + _k[1] > 24_000:
                    break
                scored_results.insert(0, (_row, 4))
                _fi_presentes.add(_k)
                _fi_gastado += _k[1]
                _fi_n += 1
            if _fi_n:
                print(f"📄 [Query-File-Inject] {_fi_n} chunks de {sorted(_fi_pedidos)} ({_fi_gastado}c)")

        # V11.9.119 — en el bloque de UN proyecto de una consulta multi, entra lo
        # que de este proyecto NOMBRA a los otros consultados. Medido en
        # un grupo de microservicios: el bloque del gateway decia "no hay settings de
        # un microservicio NestJS en el contexto" (la busqueda vectorial trajo los
        # de splitpayment), mientras el cruce final listaba las 35 rutas del
        # gateway hacia ms-customer. Las rutas "DEL GATEWAY hacia <servicio>"
        # nombran al servicio: se piden por ese nombre.
        if bloque_multi and not multi_project:
            _otros_m = [p for p in bloque_multi
                        if p != current_project and re.fullmatch(r"[\w.\-]{3,80}", p)]
            if _otros_m:
                def _fetch_que_nombra():
                    _likes = " OR ".join(f"text LIKE '%{o}%'" for o in _otros_m)
                    _cols_m = _cols("path", "text", "type", "project", "branch",
                                    "indexed_at", "file_hash", "commit_sha")
                    _a = (table.search()
                          .where(f"{base_where} AND type = 'contract' AND ({_likes})")
                          .limit(12).select(_cols_m).to_list())
                    # Y sus PROPIAS rutas, solo si este proyecto es el lado que
                    # RECIBE (no nombra a los otros): ms-customer decia "no puedo
                    # confirmar las rutas exactas" mientras el cruce final las
                    # listaba con fichero:linea. Al que llama (el gateway) no:
                    # sus rutas son las de 32 servicios y eran 36 KB.
                    if _a:
                        return _a
                    _b = (table.search()
                          .where(f"{base_where} AND type = 'contract' AND text LIKE 'ROUTES:%'")
                          .limit(12).select(_cols_m).to_list())
                    return _b
                try:
                    _nombran = await loop.run_in_executor(None, _fetch_que_nombra)
                except Exception as _e:
                    _nombran = []
                    print(f"⚠️ [Multi-Inject] fallo: {_e}")
                _ya = {(r.get('path'), (r.get('text') or '')[:120]) for r, _ in scored_results}
                for _row in _nombran:
                    if (_row.get('path'), (_row.get('text') or '')[:120]) not in _ya:
                        scored_results.insert(0, (_row, 4))

        # D8 — un chunk CODE puede ser solo la parte k de N de una funcion
        # partida. Se pide el resto al indice y se une ANTES de armar el
        # contexto, para que el summarizer vea la funcion entera y no declare
        # media funcion [CUERPO NO INDEXADO]. Los avisos de parte faltante se
        # emiten UNA vez por simbolo, fuera del codigo.
        _avisos_partes: list[str] = []
        _partes_vistas: set[str] = set()
        scored_results = await _expandir_partes_contexto(
            scored_results, table, base_where, avisos=_avisos_partes,
            vistos=_partes_vistas)

        # CAP DE CONTEXTO: en multi-proyecto tope DURO (anti-cuelgue).
        # NO se escala por N proyectos — eso fue el bug del wip.
        effective_max = MULTI_MAX_CHARS if multi_project else MAX_CHARS

        # Para archivos boosteados con múltiples chunks CODE: descartar los más pequeños
        # ahora que el más grande está garantizado en scored_results.
        _best_code_len: dict[str, int] = {}
        for res, _ in scored_results:
            if res.get('type') == 'code':
                path = res.get('path', '')
                fname_norm = _norm(os.path.basename(path))
                if fname_norm in arch_boosted_files:
                    tlen = len(res.get('text', ''))
                    if tlen > _best_code_len.get(path, 0):
                        _best_code_len[path] = tlen

        # V11.9.113 — se descarta un chunk solo si esta CONTENIDO en otro mayor
        # del mismo fichero (el metodo dentro de su clase, que es lo que esto
        # pretendia). Antes se descartaba todo lo que no fuera el mas grande, y
        # eso solo vale si el grande contiene a los demas: en un .vue la
        # plantilla (8 KB) echaba al <script> (165 c) y el summarizer declaraba
        # "script no indexado"; en un fichero partido, [parte 1/2] echaba a
        # [parte 2/2]; en Rust, un `impl` echaba a las `fn` libres.
        def _cuerpo_chunk(_t: str) -> str:
            _b = _t[_t.find("\n") + 1:] if _t.startswith("FILE:") else _t
            if _b.startswith("[parte "):
                _b = _b[_b.find("\n") + 1:]
            return _b.strip()

        _skip_code_keys: set[tuple] = set()
        for path in _best_code_len:
            _del_fichero = [r for r, _ in scored_results
                            if r.get('type') == 'code' and r.get('path') == path]
            for res in _del_fichero:
                _c = _cuerpo_chunk(res.get('text', ''))
                if _c and any(len(o.get('text', '')) > len(res.get('text', ''))
                              and _c in o.get('text', '') for o in _del_fichero):
                    _skip_code_keys.add((path, len(res.get('text', ''))))

        # Budget flexible: el contexto tiene un límite soft de effective_max chars.
        # Si el siguiente chunk es CODE y cabe completo dentro de un margen del 20%
        # sobre el límite, se permite para no truncar funciones a la mitad.
        # Si ya excede ese margen, se para. Nunca se trunca un chunk.
        CODE_OVERFLOW_MARGIN = 0.20  # 20% sobre effective_max para chunks CODE completos

        raw_context = ""
        included_chunks = []
        for res, score in scored_results:
            if (res.get('path'), len(res.get('text', ''))) in _skip_code_keys:
                continue
            fname = os.path.basename(res.get('path', 'unknown'))
            rtype = res.get('type', 'code')
            text = res.get('text', '')
            new_block = f"\n--- [{rtype.upper()}] PROYECTO: {res.get('project')} | ARCHIVO: {fname} ---\n{text}\n"
            block_len = len(new_block)
            current_len = len(raw_context)
            if current_len + block_len > effective_max:
                # Para chunks CODE: permitir overflow si el chunk cabe dentro del margen
                if rtype == 'code' and current_len + block_len <= effective_max * (1 + CODE_OVERFLOW_MARGIN):
                    pass  # lo dejamos pasar completo
                else:
                    continue  # chunk demasiado grande — saltar y evaluar el siguiente
            raw_context += new_block
            included_chunks.append(res)
            print(f"✅ [Score {score}] [{rtype}] {fname}")

        if _avisos_partes:
            raw_context += ("\n--- [PARTES FALTANTES EN EL ÍNDICE] ---\n"
                            + "\n".join(_avisos_partes) + "\n")

        # Índice de métodos, para que el summarizer conserve la ortografía.
        method_names = _nombres_de_metodos(included_chunks)
        if method_names:
            unique_methods = list(dict.fromkeys(method_names))[:60]
            raw_context += f"\n--- [METHOD INDEX] MÉTODOS EN CONTEXTO (PRESERVAR NOMBRES EXACTOS EN RESPUESTA) ---\n{', '.join(unique_methods)}\n"

        # CODE INDEX — lista autoritativa de métodos con cuerpo real en este contexto.
        # El summarizer SOLO puede mostrar cuerpo de métodos en esta lista.
        # Solo buscamos definiciones de método en el nivel de clase (primera columna lógica):
        # líneas que empiezan con modificadores opcionales seguidos del nombre del método.
        # PascalCase incluido: en React el componente ES el codigo, y
        # `export function NoteList({...})` quedaba fuera del CODE INDEX por
        # empezar en mayuscula — el agente acababa haciendo `cat` del fichero.
        # Es seguro gracias al guardia de definicion de mas abajo (la linea
        # debe abrir cuerpo con `{` o `=>`), que descarta llamadas y JSX.
        # Reconoce métodos de clase Y funciones sueltas. Sin `function` ni
        # `export` en los prefijos, `export function purgeExpiredTrash()` no
        # casaba: el método no entraba en CODE INDEX y el summarizer lo daba
        # por [CUERPO NO INDEXADO] CON EL CUERPO DELANTE. Invisible en NestJS
        # (todo son métodos de clase) y sistemático en React/Node, donde casi
        # todo son funciones de módulo.
        _DEF_RE = re.compile(
            r'^\s{0,4}'                          # indentación de clase (0-4 espacios)
            r'(?:export\s+)?(?:default\s+)?'
            r'(?:(?:async|private|public|protected|static|override)\s+){0,4}'
            r'(?:function\s*\*?\s+)?'
            r'([A-Za-z_$][a-zA-Z0-9_$]+)\s*[(<]',  # camelCase o PascalCase + ( o <T>(
            re.MULTILINE,
        )
        _CODE_STOP = {
            'if', 'for', 'while', 'switch', 'catch', 'return', 'new', 'await',
            'throw', 'super', 'typeof', 'instanceof', 'from', 'import', 'export',
            'describe', 'test', 'expect', 'const', 'let', 'var', 'constructor',
        }
        # P1.2 — Cada método en CODE INDEX lleva su path (y línea si está
        # available). El summarizer distingue `editPlayer @ controller`
        # vs `editPlayer @ service` cuando ambos tienen el mismo nombre.
        #
        # P2.14 — BUG corregido: code_indexed era `dict[name → loc]` y solo
        # registraba la PRIMERA ocurrencia (`if name not in code_indexed`).
        # Cuando un método homónimo existe en 2 archivos (caso real:
        # `updatePaymentType` en el controller Y en el service), solo se
        # listaba el primero. El summarizer veía el método apuntando al
        # controller, el usuario pedía el del service → [CUERPO NO INDEXADO]
        # aunque el chunk del service SÍ estaba en included_chunks.
        # Fix: dict[name → set de locs]. Un método con N ubicaciones lista
        # las N. El summarizer puede mostrar el cuerpo de cualquiera.
        code_indexed: dict[str, set[str]] = {}
        for chunk in included_chunks:
            if chunk.get('type') != 'code':
                continue
            text = chunk.get('text', '')
            chunk_path = chunk.get('path', '')
            # Línea: el chunk enriquecido empieza con "FILE: path (Line N)" — extraer N
            chunk_line = None
            _line_m = re.match(r'FILE:[^()\n]+\(Line\s+(\d+)\)', text)
            if _line_m:
                chunk_line = int(_line_m.group(1))
            # Saltar la primera línea "FILE: ..." del chunk enriched
            body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
            for match in _DEF_RE.finditer(body):
                name = match.group(1)
                if name in _CODE_STOP or len(name) < 4:
                    continue
                # Debe ser una DEFINICIÓN, no una llamada. Una llamada
                # indentada 2-4 espacios (`  setTagsForNote(id, tags);`) casa
                # el regex igual que una firma, y entonces el método entraba
                # en CODE INDEX sin cuerpo: el summarizer lo daba por indexado
                # —asi que el relleno por nombre no se activaba— y acababa
                # explicando que el cuerpo no estaba. Peor que no listarlo.
                _resto = body[match.end():body.find("\n", match.end()) if body.find("\n", match.end()) != -1 else len(body)]
                if "{" not in _resto and "=>" not in _resto:
                    continue
                loc = chunk_path + (f":{chunk_line}" if chunk_line else "")
                code_indexed.setdefault(name, set()).add(loc or "(unknown path)")
        # P4.2 — Relleno por CONTRATO. El relleno de más arriba solo cubre
        # métodos nombrados en la query (_missing_methods). Si la query es
        # temática ("la papelera"), llegan contratos de métodos cuyo chunk
        # `code` SÍ está en LanceDB pero no entró en el contexto, y el
        # summarizer los marca [CUERPO NO INDEXADO] — un round-trip que el
        # agente no debería pagar. Caso real: purgeExpiredTrash en
        # trash-purge.ts, con su cuerpo indexado desde el primer día.
        _contract_methods = set()
        for chunk in included_chunks:
            if chunk.get('type') != 'contract':
                continue
            m = re.search(r"CONTRACT:\s*(?:Method|Function)\s+(\w+)", chunk.get('text', ''))
            if m and len(m.group(1)) >= 4:
                _contract_methods.add(m.group(1))
        _sin_cuerpo = {m for m in _contract_methods if m not in code_indexed}

        # P4.4 — Salto de UN paso: si un chunk que vamos a enseñar LLAMA a una
        # funcion del proyecto cuya definicion no entro en el contexto, la
        # traemos. Es el caso de setTagsForNote: `update()` lo invoca, el
        # agente ve la llamada, pide el cuerpo y recibe [CUERPO NO INDEXADO]
        # con el chunk sentado en LanceDB. Solo para intents de codigo, y
        # tope de 6 nombres para no inflar el contexto.
        if intent in (None, "snippets") or type_filter == "code":
            _LLAMADAS_RUIDO = {
                "console", "require", "parse", "stringify", "json", "then",
                "catch", "push", "map", "filter", "find", "some", "every",
                "slice", "split", "join", "trim", "test", "match", "replace",
                "prepare", "setTimeout", "setInterval", "length", "keys",
                "values", "entries", "includes", "startsWith", "endsWith",
                "toString", "forEach", "reduce", "sort", "concat", "assign",
                # Hooks de React y sus setters genericos: nunca son funciones
                # del proyecto y ocupaban plazas del tope. OJO: no se puede
                # descartar `set*` en bloque — setTagsForNote es justo lo que
                # queremos traer.
                "useState", "useEffect", "useRef", "useMemo", "useCallback",
                "useContext", "useReducer", "setError", "setLoading",
            }
            # Orden de APARICION, no alfabetico: included_chunks viene
            # ordenado por relevancia, asi que lo primero que se nombra en el
            # chunk mejor puntuado es lo que el agente va a querer. Con orden
            # alfabetico, setTagsForNote caia detras de fetch* y se quedaba
            # fuera del tope — justo el caso que veniamos a arreglar.
            # Se escanea raw_context, no included_chunks: hay chunks que
            # entran al contexto mas tarde (inyeccion por metodo de la query,
            # relleno previo) y son justo los que contienen las llamadas que
            # nos interesan. Mirando solo included_chunks, el cuerpo de
            # `update()` no estaba todavia y su llamada a setTagsForNote se
            # perdia.
            _llamadas: list[str] = []
            # (?<![.\w]) descarta `row.append(` y `obj.delete(`: metodos de un
            # objeto ajeno, no funciones del proyecto. Sin esto el relleno
            # gastaba contexto trayendo chunks irrelevantes.
            for mm in re.finditer(r'(?<![.\w])([a-z_$][a-zA-Z0-9_$]{3,})\s*\(', raw_context):
                nombre = mm.group(1)
                if (nombre not in _CODE_STOP and nombre not in _LLAMADAS_RUIDO
                        and nombre not in code_indexed and nombre not in _llamadas):
                    _llamadas.append(nombre)
            _sin_cuerpo |= set(_llamadas[:6])
        if _sin_cuerpo:
            # Nombres validados por los regex de arriba ([A-Za-z_$][\w$]*), sin
            # riesgo de inyeccion en el LIKE. El tope evita un WHERE enorme.
            _sin_cuerpo = {m for m in _sin_cuerpo if re.fullmatch(r"[A-Za-z_$][\w$]*", m)}
            _clauses = " OR ".join(f"text LIKE '%{m}%'" for m in sorted(_sin_cuerpo)[:12])
            try:
                def _fetch_bodies():
                    return (
                        table.search()
                        .where(f"{base_where} AND type = 'code' AND ({_clauses})")
                        .limit(200)
                        .select(_cols("path", "text", "type", "project", "branch", "indexed_at", "file_hash", "commit_sha"))
                        .to_list()
                    )
                _rows = await loop.run_in_executor(None, _fetch_bodies)
            except Exception as e:
                _rows = []
                print(f"⚠️ [Contract-Backfill] fallo: {e}")
            _añadidos = 0
            for row in _rows:
                text = row.get('text', '')
                body = text[text.find('\n') + 1:] if text.startswith('FILE:') else text
                encontrados = {mm.group(1) for mm in _DEF_RE.finditer(body)} & _sin_cuerpo
                if not encontrados:
                    continue
                chunk_line = None
                _lm = re.match(r'FILE:[^()\n]+\(Line\s+(\d+)\)', text)
                if _lm:
                    chunk_line = int(_lm.group(1))
                loc = (row.get('path') or '') + (f":{chunk_line}" if chunk_line else "")
                for name in encontrados:
                    code_indexed.setdefault(name, set()).add(loc or "(unknown path)")
                raw_context += (
                    f"\n--- [CODE] PROYECTO: {row.get('project')} | "
                    f"ARCHIVO: {os.path.basename(row.get('path') or '')} ---\n{text}\n"
                )
                _añadidos += 1
            if _añadidos:
                print(f"🩹 [Contract-Backfill] {_añadidos} cuerpos recuperados "
                      f"para {sorted(_sin_cuerpo)[:6]}")

        if code_indexed:
            # Cada método lista TODAS sus ubicaciones, separadas por " ; "
            code_index_block = ' | '.join(
                f"{n} @ {' ; '.join(sorted(locs))}"
                for n, locs in code_indexed.items()
            )
        else:
            code_index_block = '(ninguno en este contexto)'
        raw_context += (
            f"\n--- [CODE INDEX] ÚNICOS MÉTODOS CON CUERPO REAL EN ESTE CONTEXTO "
            f"— SOLO ESTOS PUEDEN MOSTRARSE CON CÓDIGO (formato: nombre @ path[:line]) ---\n"
            f"{code_index_block}\n"
        )

        if _conv_doc:
            raw_context += (
                "\n--- [CONVENCIONES DEL PROYECTO] CATALOGO VERIFICADO, DEL "
                "INDICE ---\n"
                "Son los patrones REALES del proyecto, extraidos de su codigo. "
                "No los contradigas. Tu trabajo aqui es AMPLIARLOS con lo que "
                "esta feature anade: nombres concretos de sus flags, campos y "
                "handlers, con su path:line. No repitas el catalogo: va "
                "literal al final de la respuesta.\n"
                f"{_conv_doc}\n"
            )

        # El DDL literal, ANTES de sintetizar y dentro del contexto. Se emite
        # igual al final sin pasar por el LLM (es un hecho, no una síntesis),
        # pero el modelo tiene que VERLO: si no, niega lo que el bloque de
        # abajo demuestra. Medido en un proyecto React de prueba — la sección TABLAS declaraba
        # "GAP: sin chunks para `remind_at`" en la misma respuesta que listaba
        # `remind_at TEXT [migración]` y un `UPDATE notes SET … remind_at = ?`.
        _esquema_block = await _bloque_esquema(table, base_where, intent, loop,
                                               consulta=query)
        if _esquema_block:
            raw_context += (
                "\n--- [DDL LITERAL] ESQUEMA REAL DE LA BASE DE DATOS, DEL ÍNDICE "
                "---\n"
                "Esto es un HECHO verificado, no material a interpretar. Una "
                "columna, tabla o sentencia que aparezca aquí EXISTE: está "
                "PROHIBIDO declararla ausente, pendiente de migración, GAP o "
                "NO_DATA. Si la prosa y esto no coinciden, manda esto.\n"
                f"{_esquema_block}\n"
            )

        if not raw_context:
            # Fallback: triage mató todo (scores 1) — tomar top-5 por score sin filtro
            print("⚠️ [Titan-Fallback] raw_context vacío — relajando filtro a score >= 1, top 5 chunks")
            fallback_results = sorted(
                [(res, _effective_score(res, score)) for res, score in zip(all_results, all_scores)],
                key=lambda x: (TYPE_PRIORITY.get(x[0].get('type', 'code'), 9), -x[1], -len(x[0].get('text', '')))
            )[:5]
            for res, score in fallback_results:
                fname = os.path.basename(res.get('path', 'unknown'))
                rtype = res.get('type', 'code')
                new_block = f"\n--- [{rtype.upper()}] PROYECTO: {res.get('project')} | ARCHIVO: {fname} ---\n{res.get('text', '')}\n"
                raw_context += new_block
                print(f"⚠️ [Fallback Score {score}] [{rtype}] {fname}")
            if not raw_context:
                # Mismo criterio que en analyze_feature: un vacío sin pista
                # empuja al agente al filesystem, que es justo lo que el
                # contrato le prohíbe. Le damos por dónde volver a preguntar.
                vecinos = await _nearest_indexed(current_project, query)
                if trace is not None:
                    trace["hits"] = 0
                    trace["finish_reason"] = "no_context"
                    trace["tokens"] = 0
                    trace["triage"] = {
                        "candidates": len(all_results),
                        "limit": len(scored_results),
                        "used": 0,
                        "dropped": len(all_results),
                        "reason": "empty_context",
                    }
                return ("[Titan-Triaje] No se encontró contexto relevante con score >= 3."
                        + vecinos)

        # --- CONFLICT DETECTOR ---
        # Solo activa si la query implica modificación de código, no consultas de lectura
        WRITE_INTENT_KEYWORDS = {
            'crea', 'crear', 'añade', 'añadir', 'agrega', 'agregar', 'implementa', 'implementar',
            'modifica', 'modificar', 'cambia', 'cambiar', 'refactoriza', 'refactorizar',
            'mueve', 'mover', 'elimina', 'eliminar', 'borra', 'borrar', 'migra', 'migrar',
            'add', 'create', 'implement', 'modify', 'change', 'refactor', 'move', 'delete', 'remove',
            'update', 'rename', 'replace', 'extract', 'merge', 'split',
        }
        query_words = set(query.lower().split())
        is_write_intent = bool(query_words & WRITE_INTENT_KEYWORDS)

        conflict_alerts = []
        if is_write_intent:
            # 1. Conflicto de conventions: extrae el chunk conventions y compara contra la query
            conventions_chunks = [r for r, _ in scored_results if r.get('type') == 'conventions']
            if conventions_chunks:
                conv_text = conventions_chunks[0].get('text', '')
                convention_rules = {
                    'INYECCION': ('private readonly', ['@Inject(', '@InjectRepository']),
                    'MANEJO_ERRORES': ('throw', ['return null', 'Result pattern']),
                    'IDIOMA_VARIABLES': ('inglés', ['español', 'mixto']),
                }
                for rule_key, (expected, violations) in convention_rules.items():
                    for violation in violations:
                        if violation.lower().replace('(', '').replace(')', '') in query.lower():
                            if rule_key in conv_text and expected in conv_text:
                                # V11.9.99 — la regla de idioma dispara con la
                                # palabra suelta y no distingue un identificador
                                # de un botón: una query que dice "el texto está
                                # en español" levantaba la misma alerta que un
                                # `const monto`. Borrarla perdería el caso real,
                                # así que la alerta dice ahora sobre QUÉ aplica.
                                _alcance = (
                                    " Aplica SOLO a identificadores, nombres de "
                                    "fichero y comentarios. El texto de usuario "
                                    "(JSX, toasts, title/message) puede ir en "
                                    "cualquier idioma y NO se comenta; los "
                                    "cognados (error, color, total, modal) no "
                                    "son castellano."
                                    if rule_key == 'IDIOMA_VARIABLES' else ""
                                )
                                conflict_alerts.append(
                                    f"⚠️  CONVENCIÓN `{rule_key}`: El proyecto usa `{expected}` — "
                                    f"la query sugiere `{violation}` que viola el estándar."
                                    + _alcance
                                )

            # 2. Conflicto de comunidad: solo aplica si hay exactamente 2-3 comunidades con score alto (>=4)
            arch_high_score = [r for r, s in scored_results if r.get('type') == 'architecture' and s >= 4]
            if 2 <= len(arch_high_score) <= 3:
                comm_map = {}
                for arch_res in arch_high_score:
                    text = arch_res.get('text', '')
                    comm_match = re.search(r'community_id=(\d+)', text)
                    if not comm_match:
                        continue
                    cid = int(comm_match.group(1))
                    deps_line = next((l for l in text.split('\n') if l.startswith('EXTERNAL_DEPS:')), '')
                    dep_comms = set(int(x) for x in re.findall(r'community (\d+)', deps_line))
                    comm_map[cid] = dep_comms

                comm_ids = list(comm_map.keys())
                for i in range(len(comm_ids)):
                    for j in range(i + 1, len(comm_ids)):
                        a, b = comm_ids[i], comm_ids[j]
                        linked = b in comm_map.get(a, set()) or a in comm_map.get(b, set())
                        if not linked:
                            conflict_alerts.append(
                                f"🚧  CRUCE DE FRONTERA: community_id={a} ↔ community_id={b} "
                                f"no tienen EXTERNAL_DEP declarada — cambio de Alto Impacto. Confirmar antes de ejecutar."
                            )

        conflict_badge = ""
        if conflict_alerts:
            alerts_str = "\n".join(conflict_alerts)
            conflict_badge = f"\n🚨 [CONFLICT DETECTOR — ALERTA PREVENTIVA]\n{alerts_str}\n"
            print(f"🚨 [Conflict Detector] {len(conflict_alerts)} conflicto(s) detectado(s)")

        # Scope para cache key y header. En multi: lista ordenada de
        # proyectos; en single: project:branch (como antes).
        _scope_key = ("|".join(sorted(target_projects)) if multi_project
                      else f"{current_project}:{_resolved_branch}")
        _scope_header = (
            f"projects=[{', '.join(target_projects)}] | multi-project"
            if multi_project
            else (f"project={current_project} | branch={_resolved_branch}"
                  if _explicit_single else f"branch={_resolved_branch}")
        )

        # Summarizer cache key = hash(query + raw_context + scope + cap + mode)
        # mode separa respuestas MAPA (multi) de COMPLETAS (single) para evitar
        # colisiones: la misma query puede pedirse en single (con snippets) y
        # en multi (sin snippets) — son respuestas distintas.
        _mode_tag = "map" if map_only else "full"
        # P2.16 — `NOVUS_RAG_VERSION` en la key del summarizer cache.
        # Tercer y último cache versionado (P2.9: engram-multi, P2.13:
        # engram-single, P2.16: summarizer). Bug corregido: la key dependía
        # solo de query+contexto. Si un fix cambiaba la INTERPRETACIÓN del
        # contexto (ej: P2.14 — cómo se arma el CODE INDEX) o el prompt del
        # summarizer, el `raw_context` quedaba idéntico → cache hit →
        # respuesta pre-fix. Verificado durante P2.12-P2.15: hubo que borrar
        # ~/.novus_summarizer_cache.json a mano para ver el código nuevo.
        # Con la versión en la key, el bump invalida también este cache.
        # V11.9.60 — el MODELO también entra en la key. Sin él, cambiar
        # SUMMARIZER_MODEL devolvía las respuestas cacheadas del modelo viejo:
        # la comparación Haiku 4.5 vs 5.5 habría medido 4.5 contra 4.5. El bump
        # de versión tapa el caso puntual; el modelo en la key lo arregla para
        # siempre y permite A/B sin borrar el cache a mano.
        summarizer_cache_key = hashlib.md5(
            (query + raw_context + _scope_key + str(effective_max)
             + _mode_tag + NOVUS_RAG_VERSION + _modelo_efectivo() + _language_output()
             + "|".join(bloque_multi or [])).encode()
        ).hexdigest()[:16]

        # Si el contexto es mayoritariamente conventions, retornar directo sin summarizer
        # Las conventions son texto estructurado legible — no necesitan ser resumidas por Gemini
        conventions_only = all(r.get('type') == 'conventions' for r, _ in scored_results)
        if conventions_only and scored_results:
            conv_text = scored_results[0][0].get('text', '')
            cache_badge = "⚡ [Embed Cache HIT — 0ms · $0]\n" if embed_cache_hit else ""
            if trace is not None:
                trace["hits"] = len(scored_results)
                trace["finish_reason"] = "conventions"
                trace["tokens"] = 0
                trace["triage"] = {
                    "candidates": len(all_results),
                    "limit": len(scored_results),
                    "used": len(scored_results),
                    "dropped": max(0, len(all_results) - len(scored_results)),
                    "reason": "conventions_only",
                }
            if multi_project:
                # Multi: NO stale-check (requeriría git de N repos distintos)
                return (f"🚀 [NOVUS RAG {NOVUS_VER} - CONVENTIONS | {_scope_header}]\n"
                        f"{cache_badge}✅ [RAG MULTI-PROYECTO — {len(target_projects)} proyectos]\n\n{conv_text}")
            project_root = os.getcwd()
            loop = asyncio.get_running_loop()
            stale_files = await loop.run_in_executor(None, _check_stale_files, [r for r, _ in scored_results], project_root)
            stale_badge = f"\n✅ [RAG FRESCO — conventions]\n" if not stale_files else f"\n🔴 [STALE]\n"
            return f"🚀 [NOVUS RAG {NOVUS_VER} - CONVENTIONS | project={current_project}]{stale_badge}\n{cache_badge}{conv_text}"

        # Extraer METHOD INDEX del raw_context para inyectarlo en el prompt del summarizer
        method_index_str = _tramo_indice_metodos(raw_context)

        # En multi prefijamos el query con el scope para que el summarizer
        # active modo conciso (max_tokens reducido) y respete atribución.
        _effective_query = (
            f"[MULTI-PROYECTO: {', '.join(target_projects)}] {query}"
            if multi_project else query
        )
        # V11.9.117 — el bloque de UN proyecto dentro de una consulta multi.
        # Recibia la pregunta entera ("como llama el backend a cache-api") con
        # el contexto de su proyecto solo, y el bloque de cache-api respondia
        # "hay un problema con la consulta: no tengo el backend, eso seria
        # inventar". Es verdad y es ruido: el backend tiene su propio bloque y
        # las llamadas entre ellos se cruzan al final con su endpoint. Solo
        # para el summarizer; la busqueda usa la query tal cual.
        if bloque_multi and not multi_project and len(bloque_multi) > 1:
            _este = (projects or [current_project])[0] if (projects or current_project) else ""
            _otros = [p for p in bloque_multi if p != _este]
            _effective_query = (
                f"[BLOQUE DE `{_este}` en una consulta multi-proyecto con "
                f"{', '.join(_otros)}. Responde SOLO la parte de `{_este}`: los otros "
                f"proyectos tienen su propio bloque y las llamadas entre ellos se "
                f"cruzan al final con el endpoint que las atiende. No declares como "
                f"hueco ni como problema que aqui falte el codigo de otro proyecto.] {query}")

        _summary_usage: dict = {}
        if multi_project:
            # Multi: sin stale-check (N repos). Summarizer solo.
            summary = await summarize_with_api_async(
                _effective_query, raw_context, summarizer_cache_key,
                method_index=method_index_str, map_only=map_only,
                intent=intent, type_filter=type_filter,
                usage=_summary_usage,
            )
            timestamps = [r.get('indexed_at', '') for r, _ in scored_results if r.get('indexed_at')]
            oldest = min(timestamps) if timestamps else "desconocido"
            stale_badge = (f"\n✅ [RAG MULTI-PROYECTO — {len(target_projects)} "
                           f"proyectos indexados | desde: {oldest}]\n")
        else:
            # Single: summarizer + stale-check + (P3.2) auto-inject business
            # rules en paralelo. Cuando intent es architecture o el agente
            # pidió un "flujo", traemos en paralelo los top-3 chunks
            # business_rule más relevantes y los anexamos al final del MAPA.
            # Razón: si el usuario pregunta "flujo de X", el flujo COMPLETO
            # incluye reglas de negocio + código, no solo arquitectura.
            # Sin esto, el agente recibía solo arquitectura y necesitaba una
            # segunda query manual para traer business — lo cual no siempre
            # disparaba porque "flujo" no contiene la keyword business.
            project_root = os.getcwd()
            loop = asyncio.get_running_loop()
            # Frescura ANTES de sintetizar, no en paralelo. En CodeGraph la
            # validacion cuesta CPU; aqui la sintesis cuesta dinero, asi que
            # validar primero ahorra la llamada al modelo entera en el camino
            # stale. El caso normal son unos stat (nivel 1 de
            # _validate_answer_files), no una lectura.
            (_stale_files, _unchecked_files, _otra_rama, _modificados,
             _motivo_commit) = await loop.run_in_executor(
                None, _validate_answer_files,
                [r for r, _ in scored_results], project_root, cwd_project,
                cwd_branch)
            if _stale_files or _unchecked_files:
                return _refuse_stale_answer(_stale_files, _unchecked_files, query,
                                            _motivo_commit)
            summary_task = summarize_with_api_async(
                _effective_query, raw_context, summarizer_cache_key,
                method_index=method_index_str, map_only=map_only,
                intent=intent, type_filter=type_filter,
                usage=_summary_usage,
            )

            # P3.2 — auto-inject business: en single, para intents que
            # exploran flujo/arquitectura/datos del sistema. Si no hay
            # reglas de negocio indexadas, devuelve [] y se omite silenciosamente.
            # Excluimos:
            #   - `business` (ya va por fast-path o ya pidió el doc)
            #   - `snippets` (el agente quiere CÓDIGO, no doc; ruido)
            #   - `conventions` (fast-path)
            #   - `urls` (solo paths, no contexto)
            _BUSINESS_AUTO_INJECT_INTENTS = {
                "architecture", "tables", "deps", "gaps", None,  # None = legacy
            }
            _auto_inject_business = (
                not multi_project
                # V11.9.63 — `not multi_project` NO bastaba: el wrapper multi
                # lanza un _run_single por proyecto y esas subqueries no se
                # saben parte de un multi, asi que el guard nunca disparaba y
                # cada bloque se llevaba su auto-inject (2.673 chars medidos).
                # `map_only` si se les propaga. Y el criterio es el mismo que
                # para superficie y cuerpos: el auto-inject es un EXTRA encima
                # de la seccion pedida, y en un mapa de N proyectos pediste el
                # mapa, no la prosa de negocio de cada uno — eso se saca con
                # una query single al proyecto que interese.
                and not map_only
                and intent in _BUSINESS_AUTO_INJECT_INTENTS
                and resolved_type != "business_rule"
                # V11.9.42: analyze_feature pasa True acá porque ya trae la
                # sección 🧠 BUSINESS RULES en su propia subquery. Auto-inject
                # acá duplicaría ~3-5k tokens del summarizer por nada.
                and not suppress_auto_inject_business
            )
            if _auto_inject_business:
                br_table = _get_table()
                br_where = f"project = '{current_project}' AND branch = '{_resolved_branch}' AND type = 'business_rule'"
                # P3.4 — dos búsquedas paralelas con queries complementarias.
                # Bug detectado en producción: la query original ("architecture
                # of consumables flow ConsumablesService purchaseConsumable...")
                # tiene perfil semántico técnico/inglés. Un doc de negocio
                # habla en español de negocio ("consumibles, créditos, precios,
                # presupuesto"). Una sola búsqueda dejaba afuera secciones
                # críticas como §7.1.2 Tools (catálogo).
                # Solución: en paralelo, generamos una variante de la query
                # con Gemini Flash Lite enfocada en lenguaje de negocio,
                # buscamos con ambas, deduplicamos por path+breadcrumb.
                business_task = _search_business_dual_query(
                    br_table, emb, query, br_where,
                    cache_key=f"{current_project}:{_resolved_branch}:business_inject",
                )
            else:
                async def _empty():
                    return []
                business_task = _empty()

            summary, business_chunks = await asyncio.gather(
                summary_task, business_task,
            )
            stale_files = []  # ya validado y rechazado arriba si habia algo

        # D6 — the summarizer usage is the last request that actually ran.
        if trace is not None:
            trace["finish_reason"] = _summary_usage.get("finish_reason") or "-"
            trace["tokens"] = (
                _summary_usage.get("tokens")
                if _summary_usage.get("tokens") is not None else "-"
            )

        # P3.3 + P3.4 — filtro por umbral de relevancia.
        # Calibración con text-embedding-3-small + business_rule:
        #   - 1.05-1.15 → matches directos
        #   - 1.15-1.35 → matches contextuales (tabla relacionada)
        #   - 1.35-1.40 → frontera; mezcla relevantes con ruido
        #   - > 1.40    → ruido (capítulos no relacionados)
        # P3.4 con dual-query relaja el umbral a 1.40: la variante en
        # español acerca distancias de §7.1.2 Tools (1.34→1.10) y
        # similares, así que aceptamos hasta 1.40. §8.2 UX queda fuera
        # con su 1.3962 SOLO en la query original — la variante NO debe
        # subirla porque su lenguaje es de UX, no de negocio core.
        _BUSINESS_DISTANCE_THRESHOLD = 1.40

        if business_chunks:
            business_chunks = [
                c for c in business_chunks
                if c.get("_distance", 999) < _BUSINESS_DISTANCE_THRESHOLD
                and not _is_orphan_business_part(c.get("text", ""))
            ]

        # Construir bloque de business rules para anexar (si hay)
        _business_block = ""
        if business_chunks:
            _br_text = "\n\n---\n\n".join(c.get('text', '') for c in business_chunks)
            _business_block = (
                f"\n\n### 🧠 BUSINESS RULES RELACIONADAS (docs/ — auto-inject)\n\n"
                f"_Top-{len(business_chunks)} secciones del documento de negocio. "
                f"P3.4: el MCP hizo DOS búsquedas en paralelo — la query "
                f"original (lenguaje técnico) + una variante en español "
                f"generada por LLM (lenguaje de negocio). Resultados "
                f"deduplicados y filtrados por relevancia (L2 < "
                f"{_BUSINESS_DISTANCE_THRESHOLD}). Citá el texto exacto al "
                f"validar reglas; lanzá `intent=business` para la lista "
                f"completa sin filtros._\n\n"
                f"{_br_text}"
            )

        if _otra_rama:
            # No es un desfase: el índice describe otra rama que la del
            # árbol de trabajo. Se responde, pero diciendo de qué rama
            # habla — si no, el agente aplicaría sobre `feature-x` un mapa
            # de `main` creyéndolo actual.
            _ramas = sorted({f.split("(rama '")[1].rstrip("')")
                             for f in _otra_rama if "(rama '" in f})
            _ramas_txt = ", ".join(f"'{r}'" for r in _ramas) or "otra rama"
            _lista_or = "\n".join(f"  ↪️  {f}" for f in _otra_rama[:20])
            _resto = (f"\n  ... y {len(_otra_rama) - 20} más"
                      if len(_otra_rama) > 20 else "")
            stale_badge = (
                f"\n🌿 [OTRA RAMA — verificado contra el índice, no contra tu disco]\n"
                f"  Estás en '{cwd_branch or 'rama desconocida'}'; esto describe "
                f"{_ramas_txt}.\n"
                f"  El índice de esa rama es fiel, pero tu disco tiene otra cosa:\n"
                f"{_lista_or}{_resto}\n"
                f"  Si ya mergeaste esa rama a la indexada, corré `novus-rag sync` "
                f"antes de confiar en esto.\n")
        elif _modificados:
            # El índice está bien: describe el commit de la rama. Lo que
            # divergió es el árbol de trabajo. No es un desfase —un
            # `git checkout` lo deshace— pero el agente tiene que releer
            # esos ficheros antes de editarlos, porque sus `path:line`
            # son los del commit, no los de tu borrador.
            _lista_mod = "\n".join(f"  ✏️  {f}" for f in _modificados[:20])
            _resto_mod = (f"\n  ... y {len(_modificados) - 20} más"
                          if len(_modificados) > 20 else "")
            stale_badge = (
                f"\n✅ [RAG FRESCO — rama '{cwd_branch}' al día]\n"
                f"  Pero tienes cambios SIN COMMITEAR en estos ficheros, así "
                f"que sus `path:line` son los del último commit:\n"
                f"{_lista_mod}{_resto_mod}\n"
                f"  Releé el fichero antes de editarlo. El índice no está "
                f"desfasado: lo que cambió es tu copia local.\n")
        elif stale_files:
            stale_list = "\n".join(f"  ⚠️  {f}" for f in stale_files)
            stale_badge = f"\n🔴 [STALE — COTEJO LOCAL OBLIGATORIO] Estos archivos fueron modificados después del último re-index:\n{stale_list}\n"
        else:
            timestamps = [r.get('indexed_at', '') for r, _ in scored_results if r.get('indexed_at')]
            # V11.9.108 — decia "indexed desde: <el mas viejo>" y se leia
            # como la fecha del indice. Con `novus-rag update` solo se
            # reindexa lo que cambio, asi que el chunk mas viejo de una
            # respuesta puede ser de hace semanas mientras el sello es de
            # hoy: el badge contradecia al propio FRESCO de su izquierda.
            # No es un problema de frescura (el sha manda, y si la rama se
            # movio esto ni se imprime): es que la fecha mostrada no era
            # la del indice sino la del chunk mas antiguo que entro.
            # Ahora se dice el RANGO cuando hay varios, que ademas informa
            # de algo real — esta respuesta mezcla chunks de dos corridas.
            stale_badge = _freshness_badge(timestamps)

        _contratos_superficie: list[dict] = []
        # Superficie de cada fichero, literal desde los CONTRACT del contexto.
        # El agente seguia haciendo `grep "^export\|^function\|^const"` para
        # saber que exporta un fichero y donde: eso es exploracion, y el dato
        # ya estaba indexado. Va sin pasar por el summarizer porque es una
        # lista, no una sintesis.
        _superficie = ""
        # V11.9.63 — en modo MAPA no va. Medido sobre un multi de 2 proyectos:
        # 44.602 de 57.021 chars, el 78% de la respuesta, eran la superficie
        # entera de cada fichero. El contrato de multi pide bloques <=5KB
        # justo para no saturar al cliente con N proyectos; la superficie
        # completa de N proyectos es lo contrario de un mapa. El agente que
        # quiera la superficie de UN fichero la pide con su query single.
        if not map_only and intent in (None, "urls", "snippets", "architecture"):
            # Ficheros en juego: los de los chunks mejor puntuados. Para cada
            # uno se piden TODOS sus contratos a LanceDB, no solo los que
            # hayan caido en el contexto — si el agente va a tocar NoteList.tsx
            # necesita su superficie entera, no la mitad que vino por azar.
            _paths_juego: list[str] = []
            _basenames: list[str] = []
            _simbolos: list[str] = []
            for _r, _ in scored_results:
                _pp = _r.get("path", "")
                if _pp and _pp != "graph.json" and _pp not in _paths_juego:
                    _paths_juego.append(_pp)
            # Vecinos de comunidad. Una query puede no nombrar el fichero que
            # la feature va a tocar —"note tags assignment" no se parece a
            # NoteList.tsx— pero el grafo SI sabe que viven juntos. Los
            # MEMBERS de las comunidades en contexto traen su `path:line`
            # (P1.1), asi que de ahi salen los ficheros vecinos. Es el dato
            # que distingue a este RAG de una busqueda semantica: la relacion
            # es estructural, no de parecido.
            # Se escanea raw_context: los chunks de arquitectura entran por
            # la via Arch-Direct, que NO pasa por scored_results. Mirando solo
            # scored_results no se veia ninguna comunidad y la expansion por
            # grafo no llegaba a dispararse nunca.
            for _arch_txt in ([raw_context] if "ARCH MAP" in raw_context else []):
                for _pp in re.findall(r"\[([\w./\-]+\.\w+):\d+\]", _arch_txt):
                    if _pp not in _paths_juego:
                        _paths_juego.append(_pp)
                # Los MEMBERS mezclan dos formas: `Algo() [ruta:linea]` y la
                # etiqueta suelta `NoteList.tsx`, sin ruta. Cogiendo solo la
                # primera se perdia justo el fichero que la feature iba a
                # tocar. De la segunda guardamos el basename y lo resolvemos
                # con un LIKE sobre path.
                for _bn in re.findall(r"(?<![\w./\-])([\w\-]+\.(?:tsx|ts|jsx|js|mjs|cjs|py|php))(?![\w:])",
                                      _arch_txt):
                    if _bn not in _basenames:
                        _basenames.append(_bn)
                # Y los SIMBOLOS. NoteList no sale en los MEMBERS de ninguna
                # comunidad recuperada: aparece solo en los EXTERNAL_DEPS
                # (`NoteCard() -> NoteList()`), que es justo la señal de que
                # la feature lo toca. Se resuelven contra los CONTRACT.
                # Primero los de EXTERNAL_DEPS (`NoteCard() -> NoteList()`):
                # son las aristas que CRUZAN comunidades, que es donde una
                # feature toca. Con el orden de aparicion a secas, los
                # MEMBERS del primer bloque agotaban el tope y NoteList —que
                # solo existe como arista— nunca entraba.
                _deps_txt = "\n".join(_l for _l in _arch_txt.split("\n")
                                      if _l.startswith("EXTERNAL_DEPS:") or " -> " in _l)
                for _fuente in (_deps_txt, _arch_txt):
                    for _sym in re.findall(r"(?<![\w.])([A-Za-z_]\w{3,})\(\)", _fuente):
                        if _sym not in _simbolos:
                            _simbolos.append(_sym)
            _contratos = []
            if _paths_juego:
                _in = ", ".join("'" + _pp.replace("'", "''") + "'" for _pp in _paths_juego[:24])
                _cond = f"path IN ({_in})"
                _likes = [f"path LIKE '%/{_bn}'" for _bn in _basenames[:20]
                          if re.fullmatch(r"[\w\-]+\.\w+", _bn)]
                # `Method` Y `Function`: un componente React se indexa como
                # CONTRACT: Function SelectionActionBar(...) — buscando solo
                # `Method` el fichero de UI entraba por azar, por su path.
                # SelectionActionBar.tsx se cayo de la superficie justo asi
                # en una query que decia "bulk operations".
                for _kw in ("Method", "Function"):
                    _likes += [f"text LIKE '%{_kw} {_sy}(%'" for _sy in _simbolos[:24]
                               if re.fullmatch(r"[A-Za-z_]\w*", _sy)]
                # Y el PascalCase del grafo resuelve su propio fichero: en
                # React el componente da nombre al fichero (Foo -> Foo.tsx),
                # asi que un simbolo del grafo sin `path:line` sigue siendo
                # localizable sin depender del parecido semantico de la query.
                _comps = [_sy for _sy in _simbolos[:24] if re.fullmatch(r"[A-Z]\w+", _sy)]
                for _sy in _comps[:12]:
                    _likes += [f"path LIKE '%/{_sy}.tsx'", f"path LIKE '%/{_sy}.jsx'",
                               f"path LIKE '%/{_sy}.ts'"]
                if _likes:
                    _cond = f"({_cond} OR {' OR '.join(_likes)})"
                try:
                    def _fetch_contratos():
                        return (
                            table.search()
                            .where(f"{base_where} AND type = 'contract' AND {_cond}")
                            .select(["path", "text"])
                            .limit(0)
                            .to_arrow().to_pylist()
                        )
                    _contratos = await loop.run_in_executor(None, _fetch_contratos)
                    # Segunda pasada: un simbolo resuelve UN contrato (p.ej.
                    # `NoteList()`), pero sus props se llaman NoteListProps y
                    # no casan con ese LIKE. Con el fichero ya identificado,
                    # pedimos su superficie COMPLETA. Dos queries baratas
                    # contra una proyeccion de 2 columnas.
                    _nuevos = [c_.get("path") for c_ in _contratos
                               if c_.get("path") and c_.get("path") not in _paths_juego]
                    if _nuevos:
                        _in2 = ", ".join("'" + _pp.replace("'", "''") + "'"
                                         for _pp in dict.fromkeys(_nuevos))

                        def _fetch_resto():
                            return (
                                table.search()
                                .where(f"{base_where} AND type = 'contract' AND path IN ({_in2})")
                                .select(["path", "text"]).limit(0).to_arrow().to_pylist()
                            )
                        _vistos_t = {(c_.get("path"), c_.get("text")) for c_ in _contratos}
                        for _c in await loop.run_in_executor(None, _fetch_resto):
                            if (_c.get("path"), _c.get("text")) not in _vistos_t:
                                _contratos.append(_c)
                        # Al PRINCIPIO: son los que resolvio el grafo (una
                        # arista EXTERNAL_DEPS de la feature), no relleno.
                        # Puestos al final, el corte de 12 los descartaba
                        # justo a ellos — que es el caso de NoteList.tsx.
                        for _pp in reversed(list(dict.fromkeys(_nuevos))):
                            if _pp not in _paths_juego:
                                _paths_juego.insert(0, _pp)
                except Exception as _e:
                    print(f"⚠️ [Superficie] fallo: {_e}")
            _contratos_superficie = _contratos

            _por_fichero, _solo_rutas = _group_contracts(_contratos)
            # La superficie COMPLETA del proyecto, no solo los ficheros en
            # juego. Medido en un proyecto React de prueba: 26 de 38 ficheros, y los 12 que
            # faltaban sumaban 33 simbolos = ~1,5 KB sobre 32,4 KB (un 5%).
            # Es la seccion mas barata de la respuesta y la unica que da el
            # mapa entero, asi que en un repo pequeño va entera y el filtro
            # por relevancia a la query no se aplica. En un repo grande
            # (un grupo de servicios NestJS: 231 ficheros) eso no cabe: ahi se mantiene el recorte
            # por relevancia y los que no caben se nombran por path.
            _TODO_SI_MENOS_DE = 45
            try:
                def _fetch_all():
                    return (table.search()
                            .where(f"{base_where} AND type = 'contract'")
                            .select(["path", "text"]).limit(6000)
                            .to_arrow().to_pylist())
                _todos = await loop.run_in_executor(None, _fetch_all)
            except Exception as _e:
                _todos = []
                print(f"⚠️ [Superficie completa] fallo: {_e}")
            if _todos:
                _paths_todos = {_r.get("path") for _r in _todos if _r.get("path")}
                if len(_paths_todos) <= _TODO_SI_MENOS_DE:
                    _vistos_tt = {(_c.get("path"), _c.get("text")) for _c in _contratos}
                    for _c in _todos:
                        if (_c.get("path"), _c.get("text")) not in _vistos_tt:
                            _contratos.append(_c)
                    _contratos_superficie = _contratos
                    # Reconstruir el agrupado con los nuevos.
                    _por_fichero, _solo_rutas = _group_contracts(_contratos)

            # V11.9.110 — EL FICHERO QUE LA QUERY NOMBRA SE PIDE APARTE, por
            # su path, y no depende del tope del fetch de arriba.
            # `_fetch_all` lleva `limit(6000)`; en un monorepo grande hay
            # 33.342 contratos de 5.003 ficheros, asi que la superficie veia
            # el 15% del proyecto. Y la consecuencia no era una superficie
            # incompleta: era una respuesta FALSA. `surface of
            # plugin-runtime-sandbox.ts` devolvia la superficie de 48 ficheros
            # ajenos, y la seccion de arriba declaraba "[CUERPO NO INDEXADO]"
            # y "ARCH MAP, sin cuerpo" de ONCE simbolos cuyas firmas estaban
            # indexadas (`loadPluginModuleInSandbox(options:
            # PluginSandboxOptions) -> Promise<LoadedModule>`). Un agente que
            # lee "no indexado" no vuelve a preguntar: se va al fichero.
            _pedidos = {_p.rsplit("/", 1)[-1]
                        for _p in _RE_PATH_IN_TEXT.findall(query)}
            # Solo basenames inocuos: el valor va dentro de un string SQL.
            _pedidos = {_p for _p in _pedidos
                        if re.fullmatch(r"[\w.\-]{3,80}", _p)}
            if _pedidos:
                try:
                    def _fetch_pedidos():
                        _acc = []
                        for _bn in sorted(_pedidos)[:4]:
                            _acc += (table.search()
                                     .where(f"{base_where} AND type = 'contract' "
                                            f"AND path LIKE '%{_bn}'")
                                     .select(["path", "text"]).limit(400)
                                     .to_arrow().to_pylist())
                        return _acc
                    _dirigidos = await loop.run_in_executor(None, _fetch_pedidos)
                except Exception as _e:
                    _dirigidos = []
                    print(f"⚠️ [Superficie dirigida] fallo: {_e}")
                if _dirigidos:
                    _vistos_d = {(_c.get("path"), _c.get("text"))
                                 for _c in _contratos}
                    _nuevos_d = [_c for _c in _dirigidos
                                 if (_c.get("path"), _c.get("text")) not in _vistos_d]
                    if _nuevos_d:
                        _contratos.extend(_nuevos_d)
                        _contratos_superficie = _contratos
                        _por_fichero, _solo_rutas = _group_contracts(_contratos)
                        # Y delante en el orden: es el fichero que se pidio,
                        # no puede caerse por el tope de 48.
                        for _c in reversed(_nuevos_d):
                            _pd = _c.get("path")
                            if _pd and _pd not in _paths_juego:
                                _paths_juego.insert(0, _pd)

            if _por_fichero:
                _lineas_sup = []
                # Orden por relevancia, no alfabetico: primero los ficheros
                # de los chunks puntuados y los que resolvio el grafo (en ese
                # orden), y lo demas detras. Con orden alfabetico el corte de
                # 12 dejaba fuera justo NoteList.tsx, que entra por ser una
                # arista EXTERNAL_DEPS de la feature.
                _orden = {_r: _i for _i, _r in enumerate(_paths_juego)}
                _toks = {_t for _t in re.findall(r"[a-z]{4,}", query.lower())}

                def _rel_fichero(_r: str) -> int:
                    """0 si el fichero toca lo que la query pregunta.

                    El puesto en `scored_results` es parecido semantico, y
                    ahi un componente de UI puntua mal aunque su nombre diga
                    exactamente de que va la query: SelectionActionBar.tsx se
                    cayo del corte en una query que decia "selection". El
                    nombre del fichero y sus firmas son señal dura; van
                    delante del ranking del vector.
                    """
                    # V11.9.110 — el fichero que la query NOMBRA va primero,
                    # delante incluso de los que casan por token. Sin esto
                    # `surface of plugin-runtime-sandbox.ts` lo dejaba fuera
                    # del tope de 48: medio proyecto casa el token `plugin`,
                    # el desempate era alfabetico y `server/...` va al final.
                    # Estaba en el indice, estaba en `_por_fichero`, y la
                    # respuesta devolvia 48 ficheros ajenos y declaraba
                    # "[CUERPO NO INDEXADO]" de sus once firmas.
                    if _r.rsplit("/", 1)[-1] in _pedidos:
                        return -1
                    _hay = _r.lower() + " " + " ".join(_por_fichero[_r]).lower()
                    return 0 if any(_t in _hay for _t in _toks) else 1

                _rutas_ord = sorted(_por_fichero,
                                    key=lambda _r: (_rel_fichero(_r),
                                                    _orden.get(_r, 10_000), _r))
                # Orden de los simbolos DENTRO del fichero: por relevancia a
                # la query, no por posicion de declaracion. El codigo nuevo se
                # escribe al final del fichero, asi que un tope por posicion
                # garantiza que lo ultimo mergeado es lo primero que se cae —
                # justo el patron que hay que replicar (bulkSetTag, linea 278).

                def _rank(_firma: str) -> int:
                    _fl = _firma.lower()
                    return 0 if any(_t in _fl for _t in _toks) else 1

                _MAX_SIM = 30
                # Por encima de _TODO_SI_MENOS_DE ficheros el proyecto es
                # grande y el recorte sigue; por debajo, la superficie entera
                # cabe y el tope no debe morder.
                _MAX_FIC = _TODO_SI_MENOS_DE + 3
                for _ruta in _rutas_ord[:_MAX_FIC]:
                    _lineas_sup.append(f"  {_ruta}")
                    _firmas = _por_fichero[_ruta]
                    _ord_f = sorted(range(len(_firmas)),
                                    key=lambda _i: (_rank(_firmas[_i]), _i))
                    # V11.9.117 — el fichero que la query NOMBRA va entero. Con el
                    # tope de 30 tambien para el, `surface of <fichero grande>.py`
                    # respondia "+43 simbolos no mostrados — Lanzar: surface of
                    # <fichero grande>.py": la misma query, un bucle del que el agente
                    # no sale nunca. Si aun asi no cabe en la respuesta, lo recorta
                    # el presupuesto, que lo declara.
                    _tope_sim = (len(_firmas) if os.path.basename(_ruta) in _pedidos
                                 else _MAX_SIM)
                    for _i in _ord_f[:_tope_sim]:
                        _lineas_sup.append(f"      {_firmas[_i]}")
                    if len(_firmas) > _tope_sim:
                        _lineas_sup.append(
                            f"      … +{len(_firmas) - _tope_sim} símbolos no mostrados "
                            f"(Lanzar: search_novus_knowledge(\"surface of {_ruta.split('/')[-1]}\", "
                            f"type_filter=\"contract\"))")
                for _rp in _solo_rutas:
                    if _rp not in _por_fichero:
                        _lineas_sup.append(f"  {_rp}\n      (sin firmas: es router — "
                                           f"ver 🛣️ RUTAS EN ORDEN DE DECLARACIÓN)")
                # Los ficheros que no caben se NOMBRAN igual: el path cuesta
                # 40 chars y es la diferencia entre "este fichero existe y su
                # superficie esta indexada" y un `find` para averiguarlo.
                _resto_fic = _rutas_ord[_MAX_FIC:]
                _nota_corte = ""
                if _resto_fic:
                    _nota_corte = ("\n  … +%d ficheros con firmas indexadas, no mostradas "
                                   "(Lanzar: search_novus_knowledge(\"surface of <fichero>\", "
                                   "type_filter=\"contract\")):\n" % len(_resto_fic)
                                   + "\n".join(f"      {_r}" for _r in _resto_fic[:16]))
                _cabecera = ("_Firmas indexadas por fichero — completo para los ficheros "
                             "listados. No hace falta `grep \"^export\"`._"
                             if not _resto_fic else
                             f"_Firmas completas de los {_MAX_FIC} ficheros más "
                             "relevantes a la query; del resto, el path (su superficie "
                             "está indexada y se pide por query). No hace falta "
                             "`grep \"^export\"`._")
                _superficie = (f"\n\n{_CAB_SUPERFICIE} (literal del índice)\n"
                               + _cabecera + "\n"
                               + "\n".join(_lineas_sup) + _nota_corte)

        # Rutas LITERALES, sin pasar por el summarizer. Con la instruccion en
        # el prompt seguia listando 4 de 17 (filtra por relevancia), y quien
        # va a insertar un endpoint necesita la secuencia COMPLETA: en Express
        # una ruta literal declarada tras una parametrica no se alcanza. El
        # orden es un dato, no una opinion, asi que se adjunta tal cual.
        _rutas_block = ""
        if intent in (None, "urls", "architecture"):
            _vistos = set()
            _bloques = []
            # Los chunks ROUTES de los ficheros en juego ya los trajo el
            # bloque de superficie (son contratos); sin mirarlos, la tabla de
            # rutas aparecia o no segun como estuviese redactada la query.
            _fuentes = [{"text": _r.get("text", "")} for _r, _ in scored_results]
            _fuentes += [{"text": _c.get("text", "")} for _c in _contratos_superficie]
            for _r in _fuentes:
                _txt = _r.get("text", "")
                if not _txt.startswith("ROUTES:") or _txt in _vistos:
                    continue
                _vistos.add(_txt)
                _cuerpo = _txt.split("|", 1)[1] if "|" in _txt else _txt
                _items = [re.sub(r"\s*\[[^\[\]]*\]\s*$", "", i).strip()
                          for i in _cuerpo.split(";") if i.strip()]
                _bloques.append("\n".join(f"  {i}" for i in _items))
            if _bloques:
                _rutas_block = (f"\n\n{_CAB_RUTAS} (literal del índice)\n"
                                "_El orden importa: una ruta literal declarada después de una "
                                "paramétrica no se alcanza. Lista completa, sin filtrar._\n"
                                + "\n\n".join(_bloques))

        # El esquema LITERAL (`_esquema_block`) ya se calculo arriba, antes de
        # lanzar la sintesis, y va tambien DENTRO del contexto del summarizer
        # para que no pueda negarlo. Aqui solo se emite, sin pasar por el LLM:
        # misma leccion que con rutas y superficie — cuando el dato es una
        # lista, el summarizer la filtra por relevancia y a veces la tira
        # entera (el PRIMARY KEY compuesto de note_tags desaparecio entre dos
        # versiones sin que cambiara nada del indice).

        # Sanitized BEFORE the literal block is assembled: the fixed
        # sanitizer turns every bare `[CUERPO NO INDEXADO]` into a marker
        # with the query to launch, and those markers are what the name
        # retry below reads. Doing it afterwards left the retry blind.
        summary = _sanitize_llm_output(summary, current_project)

        # Cuerpos LITERALES del contexto, sin pasar por el LLM. La seccion
        # 📦 SNIPPETS la escribe el summarizer, y medido en un proyecto React de prueba devolvio
        # `bulkTrashAction` con la firma de la otra feature de lotes
        # (`action: 'restore' | 'delete'` por `TrashBulkAction`) y el
        # resultado de `BulkTagResult` (`changed/unchanged` por
        # `affected/skipped`), con su `path:line` exacto al lado — que es lo
        # que hace creible un cuerpo inventado. Los chunks ya estan en el
        # contexto: se adjuntan tal cual y manda este bloque.
        _cuerpos_block = ""
        # V11.9.63 — en modo MAPA tampoco. Este bloque es CODIGO literal, que
        # es exactamente lo que el modo mapa existe para no mandar. El test
        # solo vigilaba "### 📦 SNIPPETS", pero V11.9.49-V11.9.58 saco los
        # cuerpos de ahi y los movio aqui: el modo mapa siguio quitando la
        # seccion que ya no lleva codigo y dejando pasar la que si. Multi
        # llevaba desde entonces mandando cuerpos completos (8.430 chars, 14%
        # del bloque medido) sin que ningun check lo viera.
        if not map_only and intent in (None, "snippets"):
            _vistos_c, _trozos_c, _gastado_c = set(), [], 0
            _lit_map: dict[str, dict] = {}
            for _r, _ in scored_results:
                if _r.get("type") != "code":
                    continue
                _ln, _cuerpo = _split_chunk(_r.get("text") or "")
                _clave = (_r.get("path", ""), _ln)
                if not _cuerpo or _clave in _vistos_c:
                    continue
                # Tope de 3 chunks del contexto: el valor de este bloque es
                # desmentir una firma inventada, no volcar el contexto entero
                # (en una prueba se llevaba index.html y tags.routes.ts, 4 KB
                # que no pregunto nadie). Los traidos por nombre no cuentan.
                if len(_trozos_c) >= 3 or _gastado_c + len(_cuerpo) > 4000:
                    continue
                _vistos_c.add(_clave)
                _gastado_c += len(_cuerpo)
                _sym_c = _declared_symbol(_cuerpo)
                if _sym_c:
                    _lit_map[_sym_c] = {"path": _r.get("path", ""), "line": _ln,
                                        "text": _cuerpo}
                _trozos_c.append(f"`{_r.get('path', '')}:{_ln}`\n```\n{_cuerpo}\n```")
            # Y el rescate por nombre, igual que en la macro. Medido: para
            # `body of bulkTrashAction implementation` el chunk de
            # notes.repo.ts:317 NO entra en el contexto, y el summarizer no
            # dice "no lo tengo": lo FABRICA copiando la forma de su vecino
            # bulkSetTag (changed/unchanged en vez de affected/skipped) y lo
            # firma con el path:line exacto, que es lo que lo hace creible.
            # Si la query nombra un simbolo, su cuerpo se trae del indice.
            _STOP_Q = {"body", "code", "implementation", "snippet", "show",
                       "function", "method", "class", "file", "project"}
            # V11.9.117 — tambien snake_case. Solo se aceptaban camelCase y
            # PascalCase, asi que en Python, Rust o PHP "body of token_for"
            # nunca rescataba el cuerpo por nombre: medido en un proxy de suscripción, cuatro
            # funciones pedidas por nombre y ninguna en la respuesta. Una
            # palabra normal no lleva `_`, y el rescate exige ademas que el
            # nombre sea una declaracion en el indice.
            _syms_q = [_w for _w in re.findall(r"[A-Za-z_]\w{3,}", query)
                       if _w.lower() not in _STOP_Q
                       and (re.search(r"[a-z][A-Z]", _w) or _w[0].isupper()
                            or re.search(r"[A-Za-z0-9]_[A-Za-z0-9]", _w)
                            or _w.startswith("_"))]
            _avisos_c = []
            _avisos_p_c: list[str] = []
            # Bodies the summarizer marked as not indexed are retried by
            # name too: the marker says "not in THIS context", not "not in
            # the index". Measured on SonarAutomation — seven symbols came
            # back as `[CUERPO NO INDEXADO — Lanzar: body of ...]` while
            # `body of propagarNuevasEnCuenta` returned the whole function
            # from the same branch. The marker only survives when the index
            # really has no such body; code is never invented here.
            # Budget: whatever is left of the response cap after the prose
            # and the context bodies, capped so this block cannot push the
            # answer past the client limit on its own. Rescued bodies that
            # do not fit are declared with their path:line, not dropped
            # silently.
            _marked_budget = max(1_500, min(6_000, _TOPE_ANALYZE - 12_000
                                           - len(summary) - len(_cuerpos_block)))
            # Two independent rescues: the symbols named in the query and the
            # ones the summary marked. Each used to wait for the other with a
            # full index lookup; they share no state, so they run together.
            _q_rescue_task = (asyncio.ensure_future(
                _rescue_bodies(current_project, _syms_q, consulta=query))
                if _syms_q else None)
            _marked_task = asyncio.ensure_future(_rescue_marked_bodies(
                current_project, summary, query, presupuesto=_marked_budget))
            _q_rescatados = await _q_rescue_task if _q_rescue_task else {}
            for _s_q, _d in _q_rescatados.items():
                if (_d["path"], _d["line"]) in _vistos_c:
                    continue
                _vistos_c.add((_d["path"], _d["line"]))
                _lit_map[_s_q] = {"path": _d["path"], "line": _d["line"],
                                  "text": _d["text"]}
                _avisos_c.append(_s_q)
                _trozos_c.insert(
                    0, f"`{_d['path']}:{_d['line']}` ← traído por nombre exacto"
                       f"\n```\n{_d['text']}\n```")
                # D8 — si ni aun asi estan todas las partes, se declara UNA
                # vez aqui (fuera del fence). El hueco no se rellena.
                if _d.get("missing") and _s_q not in _partes_vistas:
                    _partes_vistas.add(_s_q)
                    _avisos_p_c.append(aviso_partes_faltantes(
                        _s_q, _d["missing"], _d.get("total") or 1,
                        current_project))
            _marked, _omitted_marked = await _marked_task
            _omitted_note = ""
            for _piece in _marked:
                _s_m = _piece["symbol"]
                if (_piece["path"], _piece["line"]) in _vistos_c:
                    continue
                _vistos_c.add((_piece["path"], _piece["line"]))
                _lit_map.setdefault(_s_m, {
                    "path": _piece["path"], "line": _piece["line"],
                    "text": _piece["text"]})
                _trozos_c.append(
                    f"`{_s_m}` @ `{_piece['path']}:{_piece['line']}`"
                    f"\n```\n{_piece['text']}\n```")
                if _piece.get("missing") and _s_m not in _partes_vistas:
                    _partes_vistas.add(_s_m)
                    _avisos_p_c.append(aviso_partes_faltantes(
                        _s_m, _piece["missing"], _piece.get("total") or 1,
                        current_project))
            if _omitted_marked:
                for _s_o, _p_o, _l_o in _omitted_marked:
                    summary = _mark_omitted_not_missing(summary, _s_o, _p_o, _l_o)
                _omitted_note = (
                    "\n\n_**" + str(len(_omitted_marked)) + " cuerpos omitidos "
                    "por presupuesto** (están indexados y su path:line es real — "
                    "pedirlos con search_novus_knowledge(\"body of <símbolo>\", "
                    "type_filter=\"code\"):_\n"
                    + "\n".join(f"  `{_s}` @ `{_p}:{_l}`"
                                for _s, _p, _l in _omitted_marked))
            if _trozos_c:
                _aviso = ("\n⚠️ " + ", ".join(f"`{_a}`" for _a in _avisos_c)
                          + " NO estaba en el contexto recuperado de esta query: "
                            "se trajo del índice por nombre exacto.\n"
                          if _avisos_c else "")
                _cuerpos_block = (
                    "\n\n### 📎 CUERPOS LITERALES (literal del índice)\n"
                    "_Byte a byte como están en el fichero. Donde 📦 SNIPPETS "
                    "muestra `[CUERPO LITERAL → path:line]`, el código es el de "
                    "aquí: lo escribe el índice, no el LLM._\n"
                    + _aviso
                    + ("".join(f"\n{a}\n" for a in _avisos_p_c))
                    + "\n\n".join(_trozos_c)
                    + _omitted_note)

        # Si el literal existe, el cuerpo redactado se sustituye por un
        # puntero a el. No es "avisar de que puede diferir": es que no haya
        # dos versiones del mismo cuerpo en la misma respuesta.
        if _cuerpos_block:
            summary = _body_to_pointer(summary, _lit_map, "📎 CUERPOS LITERALES",
                                       contexto=raw_context)
            summary = _apuntar_cuerpos_presentes(summary, _lit_map)
        else:
            # Sin cuerpos literales no habia nada que sustituir y nadie
            # miraba los fences: el codigo redactado salia como del fichero.
            summary = _marcar_cuerpos_del_llm(summary, {}, "el índice",
                                              contexto=raw_context)
        # El summarizer no ve la superficie (se pide aparte): puede negar un
        # simbolo que la seccion de abajo lista. Se cuadra aqui, en codigo.
        summary = _reconcile_negation(summary, query, _contratos_superficie,
                                        presentes=set(_lit_map) if _cuerpos_block else set())
        cache_badge = "⚡ [Embed Cache HIT — 0ms · $0]\n" if embed_cache_hit else ""
        # D4 — numeric, structured triage summary. `candidates` is everything
        # triage scored, `limit` what survived the score cutoff, `used` what
        # fit in the context budget, and `dropped` the remainder.
        _triage_low = any(r.get('_triage_low_confidence') for r, _ in scored_results)
        _tri_candidates = len(all_results)
        _tri_limit = len(scored_results)
        _tri_used = len(included_chunks)
        _tri_reason = "low_confidence" if _triage_low else "ok"
        if trace is not None:
            trace["hits"] = _tri_used
            trace["triage"] = {
                "candidates": _tri_candidates,
                "limit": _tri_limit,
                "used": _tri_used,
                "dropped": max(0, _tri_candidates - _tri_used),
                "reason": _tri_reason,
            }
        _mcp_log(
            f"TRIAGE_STATS query='{query[:60]}' candidates={_tri_candidates} "
            f"limit={_tri_limit} used={_tri_used} "
            f"dropped={max(0, _tri_candidates - _tri_used)} "
            f"reason={_tri_reason} pool={_pool_limit}"
        )
        if _triage_low:
            cache_badge += _triage_summary_line(
                _tri_candidates, _tri_limit, _tri_used, _tri_reason) + "\n"

        if multi_project:
            return f"🚀 [NOVUS RAG {NOVUS_VER} - TITAN TURBO | type={type_label} | {_scope_header}]{stale_badge}{conflict_badge}\n{cache_badge}{summary}"
        # El catalogo de conventions va literal, sin pasar por el LLM: es un
        # artefacto del indice, igual que el DDL. Lo de arriba lo AMPLIA con
        # lo especifico de la feature; esto garantiza que lo general no se
        # pierda por el camino.
        _conv_block = (
            "\n\n### 📐 CONVENCIONES DEL PROYECTO (literal del índice)\n"
            "_Catálogo completo, extraído del código por Pillar 5. Lo de arriba "
            "lo amplía con lo propio de esta feature._\n\n" + _conv_doc
        ) if _conv_doc else ""
        # V11.9.110 — el reparto del tope, igual que en `analyze_feature`.
        # La cabecera, la prosa y los cuerpos literales son la respuesta y no
        # se tocan; los tres bloques literales se enfocan y se recortan
        # declarando lo que falta. El catalogo de conventions y las business
        # rules van al final y cuentan para el tope, pero no se recortan: son
        # el pilar entero o nada.
        _fijo = (f"🚀 [NOVUS RAG {NOVUS_VER} - TITAN TURBO | "
                 f"type={type_label} | {_scope_header}]{stale_badge}"
                 f"{conflict_badge}\n{cache_badge}{summary}{_cuerpos_block}")
        _cola = f"{_conv_block}{_business_block}"
        # V11.9.121 — en una consulta multi cada bloque tiene SU PARTE del tope,
        # no el tope entero: con dos bloques de hasta 40 KB y la seccion de
        # cruces, un grupo de microservicios salio a 65 KB y el cliente la volco a un fichero.
        _tope_bloque = (max(6_000, (_TOPE_ANALYZE - 12_000) // len(bloque_multi))
                        if bloque_multi and len(bloque_multi) > 1 else _TOPE_ANALYZE)
        # Si el summarizer no pudo responder (cuota del LLM agotada), no
        # arrastrar los bloques crudos (schema/rutas/superficie): son ruido
        # frente a la pregunta y generan afirmaciones falsas. Se conserva el
        # bloque de conventions (lo que se pidió) y el mensaje de fallo.
        if isinstance(summary, str) and summary.startswith("⚠️ Summarizer sin LLM"):
            _esquema_block = ""
            _rutas_block = ""
            _superficie = ""
            _business_block = ""
        _texto = _presupuesto_single(
            _fijo,
            {"esquema": _esquema_block, "rutas": _rutas_block,
             "superficie": _superficie},
            query, intent,
            tope=max(_tope_bloque // 2, _tope_bloque - len(_cola)))
        _texto += _cola
        if len(_texto) > _TOPE_ANALYZE:
            _texto = _aviso_al_limite(len(_texto)) + _texto
        return _texto

    except Exception as e:
        return f"⚠️ Error Crítico en modo Turbo: {str(e)}"

_RE_NO_BODY_TAG = re.compile(r"\[CUERPO NO INDEXADO\](?!\s*—\s*Lanzar)")


def _parece_simbolo(_w: str) -> bool:
    """¿Tiene forma de identificador de código, y no de palabra del idioma?

    camelCase, snake_case o PascalCase. Un `recordatorio` o un `vencido`
    sueltos no lo son, y emitir una query por ellos manda al agente a un
    resultado vacío y de ahí al filesystem — que es justo lo que el remedio
    existe para evitar.
    """
    return bool(re.search(r"[a-z][A-Z]", _w) or "_" in _w
                or (_w[:1].isupper() and not _w.isupper()))


def _sanitize_llm_output(txt: str, project: str | None = None) -> str:
    """Arregla los dos defectos que el tope de salida del summarizer deja en
    la respuesta, y hace ejecutable la directiva del pie.

    1. Fila de tabla cortada a mitad (`| POST`) o fence de código sin cerrar:
       el agente no puede distinguir "no hay más" de "me cortaron", y la
       única salida que le queda es `sed`. Se corta en el último límite
       limpio y se dice que se cortó.
    2. `[CUERPO NO INDEXADO]` sin query que lanzar. El pie le prohíbe caer al
       filesystem y le manda ejecutar "ESA query" — si no hay query, la
       instrucción es inejecutable. Se anota con la query literal copiable.
    """
    if not txt:
        return txt
    lineas = txt.rstrip().split("\n")
    while lineas:
        _u = lineas[-1].strip()
        # Fila de tabla incompleta: empieza por "|" y no cierra con "|",
        # o tiene menos celdas que el separador mínimo de markdown.
        if _u.startswith("|") and (not _u.endswith("|") or _u.count("|") < 3):
            lineas.pop()
            lineas.append("  _(⚠️ tabla cortada por el tope de salida — "
                          "la lista completa va en los bloques literales)_")
            break
        break
    txt = "\n".join(lineas)
    if txt.count("```") % 2:
        txt += "\n```\n_(⚠️ bloque de código cortado por el tope de salida)_"

    _proj = f", projects=[\"{project}\"]" if project else ""

    # Nombres que NO son el simbolo que falta: son las tools del propio RAG y
    # el andamiaje de la query. Sin esta lista, un GAP redactado como
    # "Lanzar: search_novus_knowledge(query='TagManager implementation')
    # [CUERPO NO INDEXADO]" daba como simbolo mas cercano
    # `search_novus_knowledge` y se emitia
    # `search_novus_knowledge("body of search_novus_knowledge implementation")`
    # — una query que no devuelve nada, y el agente acaba en el filesystem.
    _NO_SIMBOLO = {
        "search_novus_knowledge", "analyze_feature", "verify_file", "review_change",
        "novus_rag_contract", "list_indexed_projects", "query", "type_filter",
        "projects", "Lanzar", "console", "log", "require", "import",
    }
    # Metodos que todo el mundo llama y nadie declara: salir de aqui con
    # `json` como simbolo que falta fue el fallo medido en V11.9.89 —
    # `res.json(...)` en la prosa de un endpoint y el remedio pedia
    # "body of json implementation".
    _NO_SIMBOLO_LLAMADA = {
        "json", "send", "status", "then", "catch", "map", "filter", "find",
        "push", "parse", "stringify", "includes", "split", "join", "slice",
        "test", "match", "replace", "trim", "toString", "keys", "values",
        "all", "get", "set", "has", "add", "delete", "run", "prepare",
    }

    def _anotar(m: re.Match) -> str:
        _antes = txt[max(0, m.start() - 240):m.start()]
        # 1) Lo que la propia query del GAP nombra: `query='TagManager ...'`.
        # V11.9.95 — con el mismo filtro de forma que las otras dos ramas.
        # Sin el salia `search_novus_knowledge("body of **recordatorio**
        # implementation")`: `recordatorio` es una palabra del idioma, no un
        # simbolo, y la query no devuelve nada. Si ninguna rama saca un
        # candidato con forma de identificador, se emite el placeholder
        # `<símbolo>`, que al menos no se puede seguir a ningun sitio falso.
        _sym = None
        _q = [_w for _w in re.findall(r"query\s*=\s*['\"]([A-Za-z_]\w{2,})", _antes)
              if _parece_simbolo(_w)]
        if _q:
            _sym = _q[-1]
        # 2) La ultima llamada que NO sea una tool del RAG ni un builtin.
        if not _sym:
            _ids = [i for i in re.findall(r"(?:^|[`\s.>,(:])([A-Za-z_]\w{2,})\s*\(",
                                          _antes, re.M)
                    if i not in _NO_SIMBOLO and i not in _NO_SIMBOLO_LLAMADA]
            _sym = _ids[-1] if _ids else None
        # V11.9.90 — de los BACKTICKS solo pasa lo que tiene forma de
        # simbolo. Medido: la prosa decia "estado `vencido`" y "respuesta
        # `json`", y de ahi salieron `search_novus_knowledge("body of vencido
        # implementation")` y `"body of json implementation"`. Ni `json` ni
        # `vencido` son simbolos de nada: son una palabra del idioma y un
        # metodo de Express. La query no devuelve nada y el agente, que ha
        # hecho lo que se le decia, acaba en el filesystem — que es justo lo
        # que el remedio existe para evitar. Una pista inventada es peor que
        # el placeholder `<símbolo>`: el placeholder no se puede seguir.
        if not _sym:
            _ids = [i for i in re.findall(r"`([A-Za-z_]\w{2,})`", _antes)
                    if i not in _NO_SIMBOLO and _parece_simbolo(i)]
            _sym = _ids[-1] if _ids else None
        if not _sym:
            return ("[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge("
                    f"\"implementation of <símbolo>\"{_proj})]")
        return ("[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge("
                f"\"body of {_sym} implementation\", type_filter=\"code\"{_proj})]")

    return _RE_NO_BODY_TAG.sub(_anotar, txt)


async def _run_single(query: str, type_filter: str, project: str, timeout: int,
                       map_only: bool = False,
                       intent: str | None = None,
                       todos: list[str] | None = None,
                       candidates: int | None = None,
                       depth: str = "normal") -> tuple[str, str]:
    """Ejecuta UNA subquery single para un proyecto específico.
    Retorna (project, respuesta). Cada subquery es independiente con su
    rama auto-resuelta.

    map_only=True (caso multi default): el summarizer omite 📦 SNIPPETS y
    devuelve solo el mapa arquitectónico. Mantiene multi conciso (~3KB).

    intent (P1.5): si el wrapper multi detectó un intent compacto (snippets,
    deps, urls, tables, gaps), lo propaga acá y desactiva map_only para que
    el summarizer emita SOLO esa sección por proyecto (igual que un single
    con intent estricto). Cada bloque sigue ~2-3KB.
    """
    try:
        result = await asyncio.wait_for(
            _search_novus_knowledge_inner(
                query, type_filter, projects=[project],
                map_only=map_only, intent=intent, bloque_multi=todos,
                candidates=candidates, depth=depth,
            ),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        result = f"⚠️ [TIMEOUT {timeout}s] subquery a '{project}'"
    except Exception as e:
        result = f"⚠️ Error en '{project}': {e}"
    return (project, result)


# ============================================================
# AUTO-CACHE EN ENGRAM (multi-proyecto)
# El MCP guarda automáticamente cada mapa multi en engram con un tag
# estable, y antes de generar uno nuevo verifica si ya existe uno
# reciente. Sin depender del agente: el caché funciona aunque el
# CLAUDE.md no exija mem_search/mem_save.
# ============================================================
_ENGRAM_BIN = "/opt/homebrew/bin/engram"
_ENGRAM_CACHE_TTL_HOURS = 168  # 7 días — suficiente para una sesión típica

# P2.6 — PROTECCIÓN DEL CLIENTE VS CODE
# El cliente Claude Code de VS Code procesa el stream stdio del MCP de forma
# serial: si las respuestas llegan más rápido de lo que la UI alcanza a
# dibujar, el stream se cuelga y aparece `MCP error -32000: Connection closed`.
# El cache hizo esto peor — respuestas instantáneas (<1s) en cascada saturan
# al cliente más que respuestas lentas (15s) que dan tiempo a renderizar.
#
# Dos frenos complementarios:
#  1. Semáforo global de 1: solo UNA query en vuelo en el wrapper público
#     a la vez. Si llegan más, esperan. Los singles internos paralelos
#     dentro de UN multi NO se ven afectados (esos viven en _run_single,
#     bajo este semáforo).
#  2. Throttle de 800ms en cache hits: respuestas instantáneas son las que
#     más colapsan al cliente. Añadir 800ms les da aire a la UI para
#     dibujar la respuesta anterior antes de recibir la siguiente.
def _server_cfg() -> dict:
    try:
        import novus_config as _cfg
        return _cfg.cargar() or {}
    except Exception:
        return {}


def _concurrencia() -> int:
    """How many public RAG calls run at once in this server.

    One process serves every agent of its client. The old limit of 1 came from an early IDE client
    whose UI hung on fast answers; with a planner and sub-agents it queued all of them (14 planners
    took ~20 min each instead of 1-6). Default: the sub-agents plus the planner, at least 4.
    `server.max_concurrent` or NOVUS_MAX_CONCURRENT override it (1 brings the old behaviour back)."""
    try:
        env = os.environ.get("NOVUS_MAX_CONCURRENT")
        if env:
            return max(1, int(env))
        c = _server_cfg()
        if (c.get("server") or {}).get("max_concurrent"):
            return max(1, int(c["server"]["max_concurrent"]))
        return max(4, int((c.get("executors") or {}).get("max_parallel") or 0) + 1)
    except Exception:
        return 4


def _pausa_cache_ms() -> int:
    """A pause before cache hits, for clients whose UI hangs on instant answers. Off by default."""
    try:
        env = os.environ.get("NOVUS_CACHE_HIT_PAUSE_MS")
        if env:
            return max(0, int(env))
        return max(0, int((_server_cfg().get("server") or {}).get("cache_hit_pause_ms") or 0))
    except Exception:
        return 0


_RAG_GLOBAL_SEM = asyncio.Semaphore(_concurrencia())
_CACHE_HIT_THROTTLE_MS = _pausa_cache_ms()


# P2.5 — Stopwords excluidas al construir el hash semántico de la query.
# Mezcla inglés (mayoría de queries) + español + verbos genéricos de RAG.
# El objetivo es quedarse con identificadores reales (nombres de clase, método,
# concepto de dominio) que distinguen una consulta de otra.
_CACHE_STOPWORDS = {
    # Inglés general
    "the", "a", "an", "of", "in", "on", "at", "to", "for", "by", "with",
    "and", "or", "but", "is", "are", "was", "were", "be", "been", "being",
    "this", "that", "these", "those", "it", "its", "as", "from", "into",
    "show", "me", "how", "what", "where", "when", "why", "which", "who",
    # Intent keywords — ya entran al tag por separado (intent=...)
    "architecture", "flow", "communities", "modules", "map", "analyze",
    "snippet", "snippets", "code", "body", "implementation", "source",
    "paths", "files", "urls", "location", "routes",
    "table", "tables", "db", "database", "mongo", "schema", "collection", "persistence",
    "deps", "dependencies", "injection", "depends", "constructor", "injects",
    "conventions", "naming", "stack", "language", "decorators",
    "gaps", "missing", "incomplete",
    # Conectores de query típicos
    "project", "proyecto", "service", "controller",  # tan genéricos que no discriminan
    # Español
    "de", "del", "la", "el", "los", "las", "un", "una", "unos", "unas",
    "y", "o", "que", "para", "por", "con", "sin", "como",
}


def _query_keywords_hash(query: str, max_keywords: int = 5) -> str:
    """P2.5 — Hash corto y estable de las keywords semánticas de la query.

    Extrae hasta `max_keywords` tokens no-stopword (longitud >=3), normaliza
    a minúsculas, ordena alfabéticamente para que "X Y" y "Y X" colisionen,
    y devuelve los primeros 10 chars del MD5.

    Si tras filtrar no quedan keywords, devuelve "generic" → todas esas
    queries comparten cache (es razonable: "show me" sin nombres no tiene
    nada que distinguir).
    """
    import re as _re
    tokens = _re.findall(r"[A-Za-z_]{3,}", query.lower())
    kws = [t for t in tokens if t not in _CACHE_STOPWORDS]
    if not kws:
        # P3.1 — fallback NO-colisionante. Antes devolvía "generic", lo que
        # hacía que TODAS las queries solo-stopwords dentro del mismo intent
        # compartieran cache (ej. "deps architecture flow" y "deps modules"
        # ambas → "deps-generic" → quien guarde primero gana, los otros leen
        # contenido equivocado). Ahora hasheamos la query normalizada
        # completa: queries idénticas siguen colisionando (correcto, mismo
        # cache hit), queries distintas no. El prefijo "q" deja claro que
        # es fallback de query cruda, no de keywords semánticas.
        norm = _re.sub(r"\s+", " ", query.lower().strip())
        return "q" + hashlib.md5(norm.encode()).hexdigest()[:9]
    # Dedup preservando orden, luego ordenar y truncar
    seen: set[str] = set()
    unique: list[str] = []
    for k in kws:
        if k not in seen:
            seen.add(k)
            unique.append(k)
    picked = sorted(unique)[:max_keywords]
    return hashlib.md5("|".join(picked).encode()).hexdigest()[:10]


def _index_stamp(projects: list[str]) -> str:
    """Huella del estado del indice: el indexed_at mas reciente por proyecto.

    Barata (una proyeccion de 1 columna, cacheada 60s) y suficiente: cualquier
    reindexado mueve el timestamp y cambia el tag de cache.
    """
    global _INDEX_STAMP_CACHE
    key = "+".join(sorted(projects))
    now = time.time()
    hit = _INDEX_STAMP_CACHE.get(key)
    if hit and now - hit[0] < 60:
        return hit[1]
    try:
        table = _get_table()
        where = " OR ".join(f"project = '{p}'" for p in projects) if projects else None
        q = table.search().select(["indexed_at"]).limit(0)
        if where:
            q = q.where(where)
        rows = q.to_arrow().to_pylist()
        stamp = max((r.get("indexed_at") or "" for r in rows), default="")
    except Exception:
        stamp = ""
    # Hash, NO la fecha literal: un ISO dentro del tag rompe el parser de
    # frescura de _engram_get_cached_map, que busca "la primera fecha del
    # bloque" y encontraria la del propio tag.
    stamp = hashlib.md5(stamp.encode()).hexdigest()[:8] if stamp else ""
    _INDEX_STAMP_CACHE[key] = (now, stamp)
    return stamp


def _engram_cache_tag(projects: list[str], type_filter: str,
                       intent: str | None = None,
                       query: str | None = None) -> str:
    """Tag estable: depende de (proyectos + type_filter + intent + keywords
    semánticas de la query + versión del MCP).

    P2.5 — incluye hash de keywords no-stopword: queries distintas con
    mismos proyectos+type ya no colisionan.

    P2.9 — incluye `NOVUS_RAG_VERSION` en el tag. Cuando hacemos bump
    (ej: P2.8 cambió el shape al permitir múltiples métodos por archivo),
    el cache se invalida automáticamente. Sin esto, fixes al pipeline
    quedan invisibles para queries cacheadas — el agente recibe respuestas
    pre-fix con boquetes que el nuevo código ya no produciría.

    Regla de bump: subir patch en _version.py cuando un cambio afecte qué
    contenido entra a la respuesta (boost, dedup, regex, filtros). NO bumpar
    por cambios cosméticos (logs, comentarios, refactor sin cambio de shape).
    """
    base = ("#multi-arch-" + "+".join(sorted(projects)) +
            f"-type-{type_filter}")
    # El estado del INDICE forma parte de la identidad de la respuesta. Sin
    # esto, un `novus-rag sync` no invalidaba nada: el agente seguia recibiendo
    # respuestas del indice viejo, incluyendo GAPs de chunks que ya existian.
    # Nos mordio al validar el extractor de esquema: la tool decia "no hay
    # chunk DB_IMPACT para note_tags" con el chunk recien indexado.
    _stamp = _index_stamp(projects)
    if _stamp:
        base += f"-idx-{_stamp}"
    if intent:
        base += f"-intent-{intent}"
    if query is not None:
        base += f"-q-{_query_keywords_hash(query)}"
    # P2.9 — versión del MCP en el tag: bump = cache invalidation automática
    base += f"-v-{NOVUS_VER}"
    return base


async def _engram_get_cached_map(loop, tag: str, ttl_hours: int) -> str | None:
    """Busca en engram un mapa cacheado por tag. Si hay hit reciente
    (< ttl_hours), retorna su contenido; si no, None.

    Implementación: subprocess de `engram search`. NO bloquea el event
    loop (corre en run_in_executor). Falla silenciosa: si engram no
    está available, retorna None y se procede sin caché."""
    import subprocess
    from datetime import datetime, timedelta, timezone

    def _query():
        try:
            r = subprocess.run(
                [_ENGRAM_BIN, "search", tag, "--limit", "5"],
                capture_output=True, text=True, timeout=8,
            )
            if r.returncode != 0:
                return None
            return r.stdout
        except Exception:
            return None

    out = await loop.run_in_executor(None, _query)
    if not out:
        return None
    # El miss de engram se imprime como: No memories found for: "<tag>".
    # Es decir, el mensaje de fallo CONTIENE el tag, asi que `tag in out` no
    # distingue hit de miss — solo funcionaba de rebote porque ese texto no
    # trae fechas y el parser de frescura de abajo acababa devolviendo None.
    if "No memories found" in out or "no memories found" in out:
        return None
    if tag not in out:
        return None
    # Parseo simple: las líneas con "Created: <ISO>" indican fecha.
    # Tomamos la primera y verificamos TTL.
    threshold = datetime.now(timezone.utc) - timedelta(hours=ttl_hours)
    # Buscar bloque que contenga el tag y extraer su Created
    blocks = out.split("\n---\n") if "\n---\n" in out else [out]
    for block in blocks:
        if tag not in block:
            continue
        # Engram emite "Created: 2026-05-19 01:00:00" formato local
        # o similar. Buscamos cualquier ISO en el bloque.
        import re as _re
        m = _re.search(r"(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})", block)
        if not m:
            continue
        try:
            ts_str = m.group(1).replace(" ", "T")
            ts = datetime.fromisoformat(ts_str)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if ts < threshold:
                continue
            # `engram search` RECORTA el contenido largo y lo envuelve en su
            # propio listado. Devolver el bloque tal cual le entregaba al
            # agente una respuesta a medias ("...el cuerpo comple...") con
            # pinta de completa — peor que no cachear. Limpiamos el envoltorio
            # y, si hay señal de recorte, tratamos el hit como miss: se paga
            # una llamada al RAG y se devuelve la respuesta entera.
            lineas = [
                l for l in block.strip().split("\n")
                if not l.startswith("Found ")
                and not _re.match(r"\s*\[\d+\]\s+#\d+", l)
                and not _re.match(r"\s*\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}\s*\|", l)
            ]
            contenido = "\n".join(lineas).strip()
            if not contenido or contenido.rstrip().endswith(("...", "…")):
                _mcp_log(f"CACHE truncado -> se ignora el hit tag={tag}")
                return None
            return contenido
        except Exception:
            continue
    return None


def _cross_call_matches_focus(
    verb: str,
    path: str,
    caller: str,
    destination: str,
    query: str,
) -> bool:
    """Keep cross-call edges whose endpoint or caller matches task terms."""
    focus_query = re.sub(
        r"(?<!\w)(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9]+(?=\b|$)",
        " ",
        query,
    )
    identifiers = re.findall(
        r"\b(?:[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+|"
        r"[a-z][A-Za-z0-9]*[A-Z][A-Za-z0-9]*)\b",
        focus_query,
    )
    edge = f"{verb} {path} {caller} {destination}".lower()
    if any(identifier.lower() in edge for identifier in identifiers):
        return True

    normalized_query = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", focus_query).lower()
    terms = set(re.findall(r"[a-z0-9]+", normalized_query))
    terms -= {
        "a", "an", "and", "api", "add", "change", "create", "delete",
        "edit", "feature", "field", "for", "from", "get", "how", "implement",
        "implementation", "in", "into", "of", "on", "project", "response",
        "return", "route", "task", "the", "to", "update", "with", "backend",
        "frontend", "service", "contract",
    }
    if not terms:
        return True
    terms |= {"manage"} if "management" in terms else set()

    normalized_edge = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", edge)
    edge_terms = set(re.findall(r"[a-z0-9]+", normalized_edge))
    edge_terms |= {
        term[:-1] if term.endswith("s") and len(term) > 3 else term
        for term in edge_terms
    }
    matches = terms & edge_terms
    minimum_matches = 2 if len(terms) > 1 else 1
    return len(matches) >= minimum_matches


def _owner_project_relationships(projects: list[str]) -> list[str]:
    """Sin datos estáticos del propietario (antes, project_identity.json): roles,
    relaciones y servicios legados los dice el usuario al agente cuando importan; un
    fichero fijo se queda viejo y viajaba con el repo a otros usuarios. El RAG solo
    afirma lo que sale del índice."""
    return []

def _cross_project_relationship_summary(
    projects: list[str],
    matched_edge_count: int,
) -> str:
    """State whether the requested project set has indexed HTTP edges."""
    names = list(dict.fromkeys(projects))
    if len(names) < 2:
        return ""
    joined = " y ".join(f"`{name}`" for name in names)
    owner_relations = _owner_project_relationships(names)
    owner_note = (
        "\n\nRelación de producto/arquitectura declarada por el propietario "
        "(no implica una llamada HTTP directa):\n- "
        + "\n- ".join(owner_relations)
        if owner_relations else
        ""
    )
    if matched_edge_count:
        return (
            f"✅ CONEXIÓN HTTP INDEXADA: se detectaron {matched_edge_count} "
            f"relaciones entre los proyectos consultados ({joined}); las rutas "
            "y sus evidencias aparecen arriba."
            + owner_note
        )
    summary = (
        f"⚠️ NO SE DETECTÓ COMUNICACIÓN HTTP entre {joined}. No se encontró una "
        "arista HTTP indexada que los conecte; haberlos incluido juntos en la "
        "consulta no establece relación."
    )
    if owner_relations:
        return (
            summary
            + owner_note
            + "\n\nLa relación declarada es de producto/arquitectura; el índice "
            "no demuestra una llamada HTTP directa entre ellos."
        )
    return (
        summary
        + " Para el alcance HTTP indexado, trátalos como proyectos separados. "
        "Esto no descarta eventos, colas, gRPC, bases compartidas ni llamadas "
        "dinámicas no indexadas."
    )


async def _build_cross_project_section(
    projects: list[str],
    focus_query: str | None = None,
) -> str:
    """🌉 CROSS-PROJECT CALLS: cada llamada HTTP entre proyectos, con el endpoint
    que la atiende.

    V11.9.117-118. Lo que hace y por que, medido en un grupo de servicios NestJS (3 NestJS) y en
    un grupo de microservicios (gateway KrakenD con 595 rutas hacia ~30 microservicios):
      - Une cada llamada con la ruta que la sirve en los proyectos consultados
        (`➜ atiende`), exacto y si no por sufijo (absorbe `setGlobalPrefix`).
      - Si la llamada NOMBRA su destino (`TO x`, lo pone el gateway), manda el
        destino: `/ping` de ms-marketing salia "atendido" por ms-customer.
      - Una fachada (sirve la ruta Y la llama) no es el destino.
      - Llamadas a servicios FUERA de la consulta: una linea por servicio, no
        una por llamada (eran 500 lineas y 88 KB por dos servicios pedidos).
      - Sin tope silencioso (era `limit(500)` y el gateway tiene 595: las de
        customer se quedaban fuera) y solo la RAMA ACTIVA de cada proyecto
        (mezclaba las 8 ramas viejas de un microservicio NestJS).
    """
    if not projects:
        return ""
    _relation_summary = _cross_project_relationship_summary(projects, 0)
    import re as _re
    loop = asyncio.get_running_loop()
    try:
        table = _get_table()
        _ramas = {}
        for _p in projects:
            _ramas[_p] = await _latest_branch(_p)
        _scope = " OR ".join(
            (f"(project = '{_p}' AND branch = '{_b}')" if _b else f"(project = '{_p}')")
            for _p, _b in _ramas.items())

        def _fetch(_tipo_where: str):
            return table.search().where(f"({_scope}) AND {_tipo_where}").limit(100000).select(
                ["project", "text"]).to_list()
        rows = await loop.run_in_executor(None, _fetch, "type = 'cross_call'")
        if not rows:
            return _relation_summary
        rrows = await loop.run_in_executor(None, _fetch, "type = 'contract' AND text LIKE 'ROUTES:%'")
    except Exception:
        return ""

    def _tokens(_n: str) -> frozenset:
        return frozenset(t for t in _re.split(r"[-_\s.]+", (_n or "").lower()) if t)

    def _project_de(_nombre: str) -> str | None:
        """El proyecto consultado que ES ese servicio: mismas palabras, o una de
        sobra (`un microservicio NestJS` ~ `un microservicio NestJS`)."""
        _t = _tokens(_nombre)
        if not _t:
            return None
        for _p in projects:
            _tp = _tokens(_p)
            if _t == _tp or (_tp <= _t and len(_t - _tp) <= 1) or (_t <= _tp and len(_tp - _t) <= 1):
                return _p
        return None

    def _norm_ruta(_x: str) -> str:
        _x = _re.sub(r"\{[^}]*\}|:[A-Za-z_$][\w$]*|\*", "{id}", _x.split("?")[0])
        return _x.rstrip("/") or "/"

    _CC_RE = _re.compile(r"CROSS_CALL:\s+(\S+)\s+(\S+)\s+FROM\s+(\S+)(?:\s+TO\s+(\S+))?")
    by_proj: dict[str, list[tuple[str, str, str, str]]] = {}
    path_owners: dict[str, list[str]] = {}
    for r in rows:
        _m = _CC_RE.search(r.get("text", ""))
        if not _m:
            continue
        by_proj.setdefault(r.get("project", ""), []).append(
            (_m.group(1), _m.group(2), _m.group(3), _m.group(4) or ""))
        path_owners.setdefault(_m.group(2), []).append(r.get("project", ""))
    if not by_proj:
        return _relation_summary

    proveedores: list[tuple[str, str, str, str]] = []
    for r in rrows:
        for _v, _ruta, _fic, _ln in _re.findall(
                r"\b(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD|ALL) (/\S*) en (\S+?):(\d+)",
                r.get("text", "")):
            proveedores.append((r.get("project", ""), _v, _norm_ruta(_ruta), f"{_fic}:{_ln}"))

    _llama: dict[str, set] = {}
    for _pj, _calls in by_proj.items():
        for _vb, _pp, _mt, _ds in _calls:
            _llama.setdefault(_pj, set()).add((_vb.upper(), _norm_ruta(_pp)))

    def _quien_atiende(_proj: str, _verbo: str, _ruta: str, _destino_p: str | None) -> tuple[list, bool]:
        _c = _norm_ruta(_ruta)
        _cands = [p for p in proveedores
                  if p[0] != _proj and p[1] in (_verbo.upper(), "ALL") and p[2] != "/"]
        if _destino_p:
            _cands = [p for p in _cands if p[0] == _destino_p]

        def _sin_fachadas(_lista: list) -> list:
            _term = [p for p in _lista if (_verbo.upper(), _c) not in _llama.get(p[0], set())]
            return _term or _lista
        _exactos = _sin_fachadas([p for p in _cands if p[2] == _c])
        if _exactos:
            return _exactos, True
        return _sin_fachadas([p for p in _cands if _c.endswith(p[2]) or p[2].endswith(_c)]), False

    _TOPE_LINEAS = 120   # ~12 KB: la parte del tope que le toca en una respuesta multi
    lines = [
        "\n═══════════════════════════════════════════════════════",
        "🌉 CROSS-PROJECT CALLS (HTTP outbound detectado)",
        "═══════════════════════════════════════════════════════",
        "_`➜` = el endpoint que atiende la llamada, en otro de los proyectos consultados "
        "(ruta indexada, con su fichero:línea). `✗` = el destino no declara esa ruta, o "
        "ninguno de los consultados la sirve. Las llamadas a servicios que no están en la "
        "consulta van agrupadas al final de cada proyecto._",
    ]
    _omitidas = 0
    _matched_edges = 0
    # Un emparejamiento por nombre aproximado (`un microservicio Laravel heredado` ~ `un microservicio NestJS`,
    # "una palabra de sobra") solo vale si alguna llamada a ese destino encuentra quién la
    # atiende. `un microservicio Laravel heredado` es OTRO servicio (sin indexar): 12 rutas salían "✗ no declara".
    _falsos: set[str] = set()
    _por_dest: dict[str, list] = {}
    for _proj in projects:
        for _v, _pp, _m, _d in by_proj.get(_proj, []):
            if _d:
                _por_dest.setdefault(_d, []).append((_proj, _v, _pp))
    for _d, _lst in _por_dest.items():
        _dpx = _project_de(_d)
        if _dpx and _tokens(_d) != _tokens(_dpx) and len(_lst) >= 2 and \
                not any(_quien_atiende(_pj, _v, _pp, _dpx)[0] for _pj, _v, _pp in _lst[:40]):
            _falsos.add(_d)
    for proj in projects:
        calls = by_proj.get(proj, [])
        if not calls:
            continue
        lines.append(f"\n📂 {proj}:")
        seen = set()
        fuera: dict[str, int] = {}
        for verb, ppath, method, destino in calls:
            if focus_query and not _cross_call_matches_focus(
                verb, ppath, method, destino, focus_query
            ):
                continue
            key = (verb, ppath, method, destino)
            if key in seen:
                continue
            seen.add(key)
            _dp = _project_de(destino) if destino and destino not in _falsos else None
            if destino and not _dp:
                fuera[destino] = fuera.get(destino, 0) + 1
                continue
            if _dp:
                _matched_edges += 1
            if len(lines) >= _TOPE_LINEAS:
                _omitidas += 1
                continue
            other_owners = [p for p in path_owners.get(ppath, []) if p != proj]
            arrow = f"  🔗 también la llama: {', '.join(sorted(set(other_owners)))}" if other_owners else ""
            _hacia = f"  → {destino}" if destino else ""
            lines.append(f"  • {verb:6s} {ppath}  ← {method}(){_hacia}{arrow}")
            _ats, _exacto = _quien_atiende(proj, verb, ppath, _dp)
            if _ats:
                _matched_edges += 1
                for _a in _ats[:2]:
                    lines.append(f"      ➜ atiende {_a[0]}: {_a[3]}"
                                 + ("" if _exacto else "  (por sufijo de ruta)"))
            elif _dp:
                lines.append(f"      ✗ {_dp} no declara esta ruta (¿controller sin indexar o path distinto?)")
            else:
                lines.append("      ✗ ningún proyecto consultado declara esta ruta")
        if fuera:
            _top = sorted(fuera.items(), key=lambda kv: (-kv[1], kv[0]))
            lines.append(f"  … {sum(fuera.values())} llamadas a {len(fuera)} servicios fuera de esta "
                         "consulta (añádelos a `projects` para ver quién las atiende): "
                         + ", ".join(f"{k} ({v})" for k, v in _top[:20])
                         + (f", +{len(_top) - 20} más" if len(_top) > 20 else ""))
    if _omitidas:
        lines.append(f"\n_… {_omitidas} llamadas más entre los proyectos consultados, omitidas por "
                     "tamaño. Para verlas, consulta menos proyectos a la vez o pregunta por la "
                     "ruta concreta._")
    _relation_summary = _cross_project_relationship_summary(projects, _matched_edges)
    if _relation_summary:
        lines.append(f"\n{_relation_summary}")
    if len(lines) <= 4:
        return _relation_summary
    return "\n".join(lines) + "\n"


def _is_cacheable_response(result: str | None) -> bool:
    """P0.2: filtra respuestas que NO deben cachearse en engram.
    Reject: errores explícitos, vacíos, NO_DATA del intent estricto,
    timeouts y mensajes de proyecto no indexado. Si las cacheamos,
    una falla aislada contamina la cache 7 días."""
    if not result or len(result) < 200:
        return False
    head = result[:300]
    bad_markers = ("⚠️", "❌", "NO_DATA", "RAG TIMEOUT", "Error Crítico",
                   "no está indexada", "INTENT NO DETECTADO")
    return not any(m in head for m in bad_markers)


async def _engram_save_map(loop, tag: str, content: str, project_hint: str) -> bool:
    """Guarda un mapa multi en engram. Falla silenciosa.
    Retorna True si se guardó OK."""
    import subprocess

    def _save():
        try:
            # Title corto, content = mapa completo. type=architecture
            # para que aparezca en mem_search por tipo. topic = el tag
            # (engram lo usa como agrupador).
            title = f"multi-arch cached map ({tag})"
            r = subprocess.run(
                [_ENGRAM_BIN, "save", title, content,
                 "--type", "architecture",
                 "--project", project_hint,
                 "--topic", tag],
                capture_output=True, text=True, timeout=10,
            )
            return r.returncode == 0
        except Exception:
            return False

    return await loop.run_in_executor(None, _save)


def _search_timeout() -> int:
    """Search timeout in seconds (P10-B): config/env override, 180s default."""
    try:
        import novus_config
        return novus_config.query_timeout()
    except (ImportError, AttributeError, TypeError, ValueError, OSError):
        return 180


async def _indexed_project_names() -> list[str]:
    """Nombres con índice, sin lanzar ninguna búsqueda de contenido.

    Si el índice no se puede leer devuelve [] y el llamador sigue por la ruta
    normal: un fallo de lista no debe convertirse en un bloqueo de búsqueda.
    """
    try:
        table = _get_table()
        loop = asyncio.get_running_loop()
        rows = await loop.run_in_executor(
            None,
            lambda: table.search().select(["project"]).limit(0).to_arrow().to_pylist(),
        )
    except (OSError, ValueError, RuntimeError, AttributeError, TypeError) as e:
        _mcp_log(f"INDEXED_PROJECTS failed: {e}")
        return []
    return sorted({r.get("project") for r in rows if r.get("project")})


def _unknown_project_message(project: str, indexed: list[str]) -> str:
    """Guía para un proyecto no indexado: candidatos y `projects=` explícito."""
    if indexed:
        _cands = ", ".join(indexed[:12])
        _more = f" (y {len(indexed) - 12} más)" if len(indexed) > 12 else ""
        _lines = [
            (f"⚠️ [Proyecto no indexado: {project}] El contexto actual no corresponde "
             "a ningún proyecto indexado."),
            f"📚 Candidatos indexados: {_cands}{_more}",
            "👉 Indica el proyecto de forma explícita, por ejemplo:",
            ('   search_novus_knowledge("architecture of ...", '
             f'projects=["{indexed[0]}"])'),
            "No se ha buscado automáticamente en otros proyectos.",
        ]
    else:
        _lines = [
            f"⚠️ [Proyecto no indexado: {project}] No hay proyectos indexados.",
            "Ejecuta `novus-rag sync` dentro de un proyecto y vuelve a consultar.",
            "No se ha buscado automáticamente en otros proyectos.",
        ]
    return "\n".join(_lines)


@mcp.tool()
@_with_directive
@_i18n.in_language
@_doc_language
async def search_novus_knowledge(query: str, type_filter: str = "auto",
                                 projects: list[str] | str | None = None,
                                 candidates: int | None = None,
                                 depth: str = "normal"):
    """
    Search the NOVUS RAG. THIS is the tool to understand the code: do NOT use
    Read/grep/find to explore, map flows or find where something lives — the RAG
    returns `path:line`. The filesystem is only for changing files.

    Args:
    - query: search text with exact class/method names and an intent keyword
      (architecture, snippet, where is, tables, deps, conventions, gaps,
      business rule) or an explicit type_filter.
    - type_filter: "auto" detects the type from the query's keywords.
        Values: auto, architecture, summary, code, contract, dependencies,
        health, db_impact, flow, error_path, conventions, business_rule, all
    - projects: optional list of projects.
        Omitted/empty → the current directory's project. If that directory is
                        not indexed, the indexed candidates are offered and an
                        explicit projects= is requested; nothing is searched
                        automatically in other projects.
        1 name       → that project (its indexed branch is resolved).
        ≥2 names     → multi-project MAP: one block per project with
                       communities, matrix, routes and tables, and NO code.
                       For a method's code, run a single query on that project.
        Use list_indexed_projects() for the exact names.
    - candidates: optional int. Widens the retrieval pool before the triage
      cutoff (default 25 per channel). Use it when the answer says the triage
      dropped candidates and you want more of them considered.
    - depth: "normal" (default) or "deep" (doubles the pool). Higher
      `candidates` or `deep` only widens the pool; ranking rules are unchanged.

    Independent RAG calls may run in parallel; a query built from another answer goes after it.
    """
    _proj = None
    if isinstance(projects, str):
        _proj = projects.split(",")[0].strip() if projects.strip() else None
    elif isinstance(projects, list) and projects:
        _proj = projects[0]
    if not _proj:
        _proj = os.path.basename(os.getcwd())
    _record_telemetry("search_novus_knowledge", _proj)
    async with _RAG_GLOBAL_SEM:
        # DB reads are lines inside the db_impact chunks; there is no "db_read" type. The RAG's own
        # cut-section hint used to suggest it and the call came back as INTENT NO DETECTADO.
        if type_filter in ("db_read", "db_reads", "reads"):
            type_filter = "db_impact"
        answer = await _search_novus_knowledge_public_impl(
            query, type_filter, projects, candidates=candidates, depth=depth)
    return _compact_mcp_answer(answer)


async def _search_novus_knowledge_public_impl(query: str, type_filter: str,
                                                projects: list[str] | str | None,
                                                candidates: int | None = None,
                                                depth: str = "normal"):
    """Implementación real del wrapper público. Separada para que el semáforo
    de P2.6 envuelva todo el cuerpo sin tener que indentar 200 líneas."""
    _pool_limit = _resolve_candidate_pool(candidates, depth)
    _pool_tag = ("" if candidates is None and str(depth).lower() != "deep"
                 else f"-cand-{_pool_limit}")
    _q_short = query[:70].replace("\n", " ")
    _t0 = time.perf_counter()
    # `projects="NOVUS-STACK"` en vez de `["NOVUS-STACK"]` es el error mas
    # facil de cometer desde un cliente MCP, y hasta V11.9.65 devolvia un
    # ValidationError crudo de pydantic. CodeGraph documenta por que eso es
    # caro: un error temprano le ensena al agente que el toolset esta roto y
    # deja de llamarlo el resto de la sesion. Una condicion esperada se
    # corrige, no se castiga.
    if isinstance(projects, str):
        projects = [p.strip() for p in projects.split(",")] if projects else None
    _valid = [p for p in (projects or []) if p and p.strip()]
    _n = len(_valid)

    # === MULTI-PROYECTO = N SINGLES INTERNOS EN PARALELO ===
    if _n >= 2:
        # Timeout proporcional, cap 2x el base. Cada subquery puede tardar
        # ~30-40s como un single normal; paralelas tardan ~max, no suma.
        # P10-B — el default vive en novus_config (180s); los overrides
        # NOVUS_RAG_QUERY_TIMEOUT / [mcp] query_timeout siguen mandando.
        _timeout_each = _search_timeout()
        _timeout_total = min(_timeout_each + 15 * (_n - 1), _timeout_each * 2)

        # P1.5 — INTENT EN MULTI: si la query trae intent compacto
        # (snippets/deps/urls/tables/gaps), cada subquery devuelve SOLO
        # esa sección por proyecto (no el MAPA completo). architecture y
        # conventions o sin intent → MAPA tradicional (map_only=True).
        _multi_intent, _nota_intent_multi = _resolve_intent(query, type_filter)
        _COMPACT_INTENTS = {"snippets", "deps", "urls", "tables", "gaps"}
        _use_intent_mode = _multi_intent in _COMPACT_INTENTS
        _sub_map_only = not _use_intent_mode
        _sub_intent = _multi_intent if _use_intent_mode else None
        _mode_label = f"intent={_multi_intent}" if _use_intent_mode else "MAPA"
        _mcp_log(
            f"RECV  multi query='{_q_short}' type={type_filter} projects={_valid} "
            f"mode={_mode_label} timeout={_timeout_total}s"
        )

        # === AUTO-CACHE ENGRAM: chequear ANTES de procesar ===
        # P2.5 — el tag incluye un hash de keywords de la query para evitar
        # colisiones (antes, dos queries distintas con mismos proyectos+type
        # compartían cache y el agente recibía mapas irrelevantes).
        _cache_tag_pre = _engram_cache_tag(_valid, type_filter,
                                            intent=_sub_intent, query=query) + _pool_tag
        _loop = asyncio.get_running_loop()
        _cached = await _engram_get_cached_map(_loop, _cache_tag_pre, _ENGRAM_CACHE_TTL_HOURS)
        if _cached:
            # P2.6 — throttle: cache hits instantáneos en cascada cuelgan al
            # cliente VS Code. 800ms le dan aire para dibujar la respuesta
            # anterior antes de recibir la siguiente.
            if _CACHE_HIT_THROTTLE_MS:
                await asyncio.sleep(_CACHE_HIT_THROTTLE_MS / 1000)
            _dt = time.perf_counter() - _t0
            _mcp_log(f"DONE  multi CACHED query='{_q_short}' dt={_dt:.1f}s tag={_cache_tag_pre}")
            _cached_mode = (f"intent={_sub_intent}" if _sub_intent else "MAPA")
            _cached_tip = (
                f"💡 Modo intent={_sub_intent}: cada bloque trae SOLO esa sección por proyecto."
                if _sub_intent else
                f"💡 Si necesitas snippets de código, haz una query SINGLE al proyecto correspondiente."
            )
            return _con_nota(_nota_intent_multi, (
                f"🌐 [NOVUS RAG MULTI-PROYECTO {NOVUS_RAG_VERSION} | CACHED ENGRAM | proyectos: {', '.join(_valid)} | type={type_filter} | mode={_cached_mode}]\n"
                f"⚙️ Mapa recuperado de engram (tag={_cache_tag_pre}). Sin llamar al RAG.\n"
                f"📂 Proyectos: {_valid}\n\n"
                f"{_cached}\n\n"
                f"{_cached_tip}"
            ))

        try:
            results = await asyncio.wait_for(
                asyncio.gather(*[
                    _run_single(query, type_filter, p, _timeout_each,
                                 map_only=_sub_map_only, intent=_sub_intent,
                                 todos=list(_valid), candidates=candidates,
                                 depth=depth)
                    for p in _valid
                ]),
                timeout=_timeout_total,
            )
            # Combinar respuestas en un solo bloque con headers por proyecto.
            sections = []
            for proj, resp in results:
                sections.append(
                    f"\n═══════════════════════════════════════════════════════\n"
                    f"📂 PROYECTO: {proj}\n"
                    f"═══════════════════════════════════════════════════════\n"
                    f"{resp}"
                )

            # P1.3 — Sección CROSS-PROJECT CALLS: solo tiene sentido en
            # modo MAPA. En modo intent compacto cada bloque ya viene
            # filtrado a una sola sección — añadir cross_calls confundiría.
            _cross_block = "" if _use_intent_mode else await _build_cross_project_section(_valid)

            # Construir respuesta combinada
            if _use_intent_mode:
                _mode_line = (
                    f"⚙️ Modo: intent={_sub_intent} — cada bloque trae SOLO esa sección por\n"
                    f"   proyecto (no MAPA completo). Para el mapa arquitectónico, relanza\n"
                    f"   sin keyword de intent compacto (snippets/deps/urls/tables/gaps).\n"
                )
            else:
                _mode_line = (
                    f"⚙️ Modo: MAPA arquitectónico (sin snippets). Para ver código de un\n"
                    f"   método específico, haz una query single al proyecto correspondiente.\n"
                )
            combined = (
                f"🌐 [NOVUS RAG MULTI-PROYECTO {NOVUS_RAG_VERSION} | FRESH | proyectos: {', '.join(_valid)} | type={type_filter} | mode={_mode_label}]\n"
                + _mode_line
                + f"📂 Proyectos: {_valid}\n"
                + "".join(sections)
                + _cross_block
            )

            # === AUTO-SAVE A ENGRAM (no-bloqueante para el caller) ===
            # Guardamos el mapa fresh para que la PRÓXIMA query con los
            # mismos proyectos+type lo recupere desde engram. El save es
            # subprocess, no esperamos su resultado para responder rápido.
            # P0.2: solo cachear respuestas útiles (no errores ni NO_DATA).
            _saved = False
            if _is_cacheable_response(combined):
                _saved = await _engram_save_map(
                    _loop, _cache_tag_pre, combined,
                    project_hint=os.path.basename(os.getcwd()),
                )
            _save_note = ("✅ Cacheado en engram (próxima query similar lo usará)"
                          if _saved else
                          "⚠️ Engram save falló (sin caché, próxima query repetirá el multi)")
            combined += (
                f"\n\n═══════════════════════════════════════════════════════\n"
                f"💾 {_save_note}\n"
                f"   Tag: {_cache_tag_pre}\n"
                f"═══════════════════════════════════════════════════════"
            )
            _dt = time.perf_counter() - _t0
            _mcp_log(f"DONE  multi query='{_q_short}' dt={_dt:.1f}s len={len(combined)} projects={_n}")
            return _con_nota(_nota_intent_multi, combined)
        except asyncio.TimeoutError:
            _dt = time.perf_counter() - _t0
            _mcp_log(f"TIMEOUT multi query='{_q_short}' dt={_dt:.1f}s timeout={_timeout_total}s")
            return (f"⚠️ [RAG MULTI TIMEOUT {_timeout_total}s] {_n} proyectos en paralelo. "
                    f"Reduce la lista o usa type_filter más específico.")
        except asyncio.CancelledError:
            # P10-B — la cancelación del cliente NO se disfraza de timeout ni
            # de error crítico: se propaga a quien canceló la tarea.
            raise
        except Exception as e:
            _dt = time.perf_counter() - _t0
            _mcp_log(f"ERROR multi query='{_q_short}' dt={_dt:.1f}s exc={type(e).__name__}: {e}\n{traceback.format_exc()}")
            return f"⚠️ Error Crítico multi: {str(e)}"

    # === SINGLE (sin projects, o 1 proyecto explícito) ===
    # P10-B — mismo helper que el multi: default 180s, overrides intactos.
    _timeout = _search_timeout()
    # Proyecto efectivo del single (para el tag)
    _single_proj = _valid[0] if _valid else os.path.basename(os.getcwd())

    # V11.9.62 — el RECV se emite AQUI, antes del gate de intent. Estaba
    # despues, asi que una query rechazada por no llevar keyword no dejaba
    # ninguna linea RECV: en el log, "la rechazo el contrato" y "nunca llego
    # al servidor" eran el mismo silencio — justo lo que este log existe para
    # distinguir (ver la nota de arriba del fichero). Ahora toda llamada que
    # entra queda registrada, y el REJECT se lee como lo que es: una respuesta,
    # no una ausencia.
    _mcp_log(f"RECV  query='{_q_short}' type={type_filter} projects={projects} timeout={_timeout}s")

    # INTENT estricto: la query debe traer una keyword (inglés) que indique
    # qué sección quiere, O un type_filter explícito que ya lo diga (ver
    # _resolve_intent). Sin ninguna de las dos → REJECT: ese fail-fast es la
    # decisión A del usuario y sigue en pie. Lo que cambió (V11.9.107) es que
    # un type_filter explícito ya no se ignoraba en esta capa mientras la capa
    # de recuperación sí lo respetaba. No se cachea el error.
    _intent, _nota_intent = _resolve_intent(query, type_filter)
    if _intent is None:
        _dt = time.perf_counter() - _t0
        _mcp_log(f"REJECT query='{_q_short}' dt={_dt:.2f}s reason=no-intent")
        return _intent_error_message()

    # P10-B — un cwd no indexado (o un proyecto escrito a mano que no existe en
    # el índice) NO dispara una búsqueda en otros proyectos: se ofrecen los
    # candidatos y se pide un `projects=` explícito. Si la lista no se puede
    # leer (_indexed == []), se sigue por la ruta normal en vez de bloquear.
    _indexed = await _indexed_project_names()
    if _indexed and _single_proj not in _indexed:
        _dt = time.perf_counter() - _t0
        _mcp_log(f"UNKNOWN_PROJECT query='{_q_short}' project={_single_proj} "
                 f"dt={_dt:.2f}s")
        return _unknown_project_message(_single_proj, _indexed)

    # Tag estable single: proyecto + intent + hash de keywords + versión MCP.
    # P2.5 — hash de keywords: queries con keywords equivalentes (distinto
    # orden o palabras de relleno) comparten cache; keywords distintas → tags
    # distintos → no se contaminan.
    # P2.13 — sufijo `-v-<NOVUS_RAG_VERSION>`. Bug corregido: P2.9 versionó
    # SOLO el cache multi (`_engram_cache_tag`), pero el cache single se
    # construye inline acá y quedó SIN versión → inmune a la invalidación
    # por bump. Síntoma: tras subir versión, una query single seguía
    # devolviendo el resultado cacheado del MCP viejo (verificado: query de
    # `updatePaymentType` devolvía V11.9.13 cacheado tras bump a V11.9.14).
    _q_hash = _query_keywords_hash(query)
    # P3.1 — incluir type_filter en el tag. Antes el tag solo discriminaba
    # por intent; dos queries con mismo intent pero distinto type_filter
    # (ej. type_filter="auto" vs type_filter="business_rule" explícito)
    # compartían cache y se contaminaban. "auto" se preserva como literal
    # para distinguirlo de un type resuelto concreto.
    _tf_tag = type_filter or "auto"
    # El estado del indice entra en el tag igual que en el camino multi: sin
    # esto un novus-rag sync no invalida nada y el agente sigue recibiendo la
    # respuesta del indice viejo (GAPs de chunks que ya existen).
    _idx_tag = _index_stamp([_single_proj]) if _single_proj else ""
    _single_tag = (f"#single-{_single_proj}-{_intent}-{_tf_tag}-{_q_hash}"
                   f"{'-idx-' + _idx_tag if _idx_tag else ''}{_pool_tag}-v-{NOVUS_VER}")
    _mcp_log(f"INTENT query='{_q_short}' intent={_intent} type={type_filter}"
             + (f" nota={_nota_intent}" if _nota_intent else ""))

    # AUTO-CACHE check: si misma query+proyecto+type ya está en engram
    # (< 7 días), devolver instantáneo.
    _loop = asyncio.get_running_loop()
    _cached = await _engram_get_cached_map(_loop, _single_tag, _ENGRAM_CACHE_TTL_HOURS)
    if _cached:
        # P2.6 — throttle: ver bloque multi arriba para racional.
        if _CACHE_HIT_THROTTLE_MS:
            await asyncio.sleep(_CACHE_HIT_THROTTLE_MS / 1000)
        _dt = time.perf_counter() - _t0
        _mcp_log(f"DONE  CACHED query='{_q_short}' dt={_dt:.1f}s tag={_single_tag}")
        # Reconstruir respuesta con marca CACHED (cache viejo incluido:
        # la normalizacion se aplica tambien a lo ya guardado)
        return _con_nota(_nota_intent, (
            f"⚡ [NOVUS RAG SINGLE | CACHED ENGRAM | project={_single_proj} | type={type_filter}]\n"
            f"⚙️ Respuesta recuperada de engram. Sin llamar al RAG.\n\n"
            f"{_normalizar_seccion(_cached, _intent)}"
        ))

    try:
        result = await asyncio.wait_for(
            _search_novus_knowledge_inner(query, type_filter, projects, intent=_intent,
                                          candidates=candidates, depth=depth),
            timeout=_timeout,
        )
        # V11.9.123 — normalizar ANTES del auto-save: el cache hereda la
        # seccion titulada y las lecturas futuras salen conformes aunque el
        # modelo de la ruta activa omita la cabecera.
        result = _normalizar_seccion(result, _intent)
        _dt = time.perf_counter() - _t0
        _hdr = result.split("\n")[0][:90] if result else "(vacío)"
        _mcp_log(f"DONE  query='{_q_short}' dt={_dt:.1f}s len={len(result)} hdr='{_hdr}'")
        # AUTO-SAVE en engram (P0.2: solo respuestas útiles — sin errores,
        # NO_DATA, timeouts o mensajes de no-indexado)
        if _is_cacheable_response(result):
            await _engram_save_map(_loop, _single_tag, result, project_hint=_single_proj)
        # El aviso de idioma va en la cabecera y no se cachea: pide repetir la
        # consulta en el idioma del código, no forma parte de la respuesta.
        _nota_idioma = await _nota_idioma_busqueda(_single_proj, query)
        if _nota_idioma:
            result = f"{_nota_idioma}\n\n{result}"
        return _con_nota(_nota_intent, result)
    except asyncio.TimeoutError:
        _dt = time.perf_counter() - _t0
        _mcp_log(f"TIMEOUT query='{_q_short}' dt={_dt:.1f}s timeout={_timeout}s")
        return (f"⚠️ [RAG TIMEOUT {_timeout}s] Query demasiado amplia. Usa type_filter "
                f"más específico o query más corta.")
    except asyncio.CancelledError:
        # P10-B — la cancelación del cliente se propaga; no es un timeout ni
        # un error que deba convertirse en respuesta.
        raise
    except Exception as e:
        _dt = time.perf_counter() - _t0
        _mcp_log(f"ERROR query='{_q_short}' dt={_dt:.1f}s exc={type(e).__name__}: {e}\n{traceback.format_exc()}")
        return f"⚠️ Error Crítico: {str(e)}"


async def _nearest_indexed(project: str, query: str, limit: int = 60) -> str:
    """Qué hay indexado cerca de una query que no devolvió nada.

    Sin esto, un `NO_DATA` deja al agente sin siguiente paso y el contrato le
    prohíbe el filesystem: el resultado real (NOV-52) fue que se fue a `cat`.
    Dándole los ficheros, símbolos y comunidades más próximos, el movimiento
    barato pasa a ser otra query. Cuesta un embedding, no una llamada al LLM.
    """
    try:
        table = _get_table()
        emb, _ = await get_embedding_async(query)
        loop = asyncio.get_running_loop()
        # Rama: la indexada más recientemente para ese proyecto. limit(0) es
        # SIN límite; un limit alto pero finito ya nos ocultó proyectos enteros.
        meta = await loop.run_in_executor(
            None,
            lambda: table.search().where(f"project = '{project}'")
                         .select(["branch", "indexed_at"]).limit(0).to_arrow().to_pylist(),
        )
        latest: dict[str, str] = {}
        for r in meta:
            b, ts = r.get("branch"), r.get("indexed_at", "")
            if b and (b not in latest or ts > latest[b]):
                latest[b] = ts
        branch = max(latest, key=lambda b: latest[b]) if latest else None
        where = f"project = '{project}'" + (f" AND branch = '{branch}'" if branch else "")
        rows = await _search_lancedb(table, emb, where, limit)
    except Exception as e:
        _mcp_log(f"NEAREST failed project={project}: {e}")
        return ""
    if not rows:
        return ""

    paths, symbols, communities = [], [], []
    for r in rows:
        p_ = r.get("path") or ""
        if p_ and p_ != "graph.json" and p_ not in paths:
            paths.append(p_)
        txt = (r.get("text") or "")
        if r.get("type") == "contract":
            m = re.search(r"CONTRACT:\s*(?:Method|Function)\s+(\w+)", txt)
            if m and m.group(1) not in symbols:
                symbols.append(m.group(1))
        elif r.get("type") == "architecture":
            m = re.search(r"community_id=(\d+)", txt)
            if m and m.group(1) not in communities:
                communities.append(m.group(1))

    if not (paths or symbols):
        return ""
    out = ["\n🧭 LO MÁS CERCANO QUE SÍ ESTÁ INDEXADO (por similitud, no es una respuesta):"]
    if paths:
        out.append("  archivos:    " + ", ".join(paths[:6]))
    if symbols:
        out.append("  símbolos:    " + ", ".join(symbols[:8]))
    if communities:
        out.append("  comunidades: " + ", ".join(communities[:4]))
    probe = symbols[0] if symbols else os.path.basename(paths[0]).split(".")[0]
    out.append(
        f"\n  Reformulá con uno de esos nombres en vez de abrir ficheros. Ej:\n"
        f'    search_novus_knowledge("architecture of {probe}", projects=["{project}"])\n'
        f'    search_novus_knowledge("snippet of {probe}", projects=["{project}"])'
    )
    return "\n".join(out)


@mcp.tool()
@_doc_language
async def novus_rag_contract(section: str | None = None) -> str:
    """
    Returns the full NOVUS RAG agent contract.

    CALL IT ONCE before your first query, and ALWAYS if you are a subagent: the
    MCP `instructions` only carry the core (clients truncate them); the rest is
    here — building queries, Round 2 before declaring a gap, multi-project,
    compiler-in-the-loop and code style.

    Args:
        section: optional. Title (or part of it) of one section, to fetch only
            that — useful with short contexts. Without it, the whole contract.
            An unknown name returns the list of sections.
    """
    if section:
        found = contract_section(section)
        if found:
            return found
        idx = "\n".join(f"  - {t}" for t in contract_sections())
        if _language_output() == "es":
            return f"⚠️ No hay ninguna sección que coincida con {section!r}.\n\nSecciones availables:\n{idx}"
        return f"⚠️ No section matches {section!r}.\n\nAvailable sections:\n{idx}"
    return AGENT_CONTRACT


@mcp.tool()
@_i18n.in_language
@_doc_language
async def list_indexed_projects() -> str:
    """
    Lists the projects indexed in the RAG with their indexed branch.
    Use it before search_novus_knowledge(projects=[...]) to get the exact names.
    Each project has ONE indexed branch (the one checked out when running
    `novus-rag sync`). To index another branch, sync on that branch.
    """
    loop = asyncio.get_running_loop()
    table = _get_table()
    try:
        # limit(0) = SIN limite en LanceDB. Con limit(50000) sobre una tabla de
        # 118k filas el escaneo se truncaba y proyectos enteros desaparecian de
        # la lista: el agente los veia como no indexados aunque estuvieran en la
        # DB. La proyeccion a 3 columnas (sin el vector) hace el scan completo
        # mas rapido que el truncado: 118.750 filas en ~23 ms.
        rows = await loop.run_in_executor(
            None,
            lambda: table.search()
                         .select(["project", "branch", "indexed_at"])
                         .limit(0)
                         .to_arrow()
                         .to_pylist(),
        )
    except Exception as e:
        return f"⚠️ Error listando proyectos: {e}"
    from collections import defaultdict
    # Por proyecto, rama → indexed_at más reciente
    pb: dict[str, dict[str, str]] = defaultdict(dict)
    # Conteo de chunks por (proyecto, rama) — señal de densidad del índice.
    # Un proyecto con pocos chunks suele estar mal indexado; el agente puede
    # evitar lanzar queries multi contra él.
    counts: dict[tuple[str, str], int] = defaultdict(int)
    for r in rows:
        p = r.get("project")
        b = r.get("branch")
        ts = r.get("indexed_at", "")
        if not p or not b:
            continue
        counts[(p, b)] += 1
        if b not in pb[p] or ts > pb[p][b]:
            pb[p][b] = ts
    if not pb:
        return "❌ Sin proyectos indexados. Ejecuta `novus-rag sync` en un proyecto."
    lines = []
    for p in sorted(pb):
        branches = pb[p]
        if len(branches) == 1:
            b = next(iter(branches))
            n = counts[(p, b)]
            warn = "  ⚠️ índice escaso" if n < 50 else ""
            lines.append(f"  - {p}  [rama: {b} | {n} chunks | indexed: {pb[p][b][:10]}]{warn}")
        else:
            # 2+ ramas: el RAG usa la más reciente. Aviso informativo.
            latest = max(branches, key=lambda b: branches[b])
            n = counts[(p, latest)]
            warn = "  ⚠️ índice escaso" if n < 50 else ""
            others = sorted(b for b in branches if b != latest)
            lines.append(
                f"  - {p}  [rama activa: {latest} | {n} chunks | indexed: {pb[p][latest][:10]}; "
                f"también indexada: {others}]{warn}"
            )
    return "📚 Proyectos indexados:\n" + "\n".join(lines)


# ============================================================
# ANALYZE_FEATURE — Macro-tool compuesta (V11.9.42)
# Reemplaza el pipeline serial de 5 queries del CLAUDE.md por UNA sola
# llamada que ejecuta las 7 subqueries (business, conventions, architecture,
# deps, snippets) en PARALELO con asyncio.gather. Cada subquery preserva
# su intent estricto y sus reglas anti-alucinación (P2.19) — no se mezclan
# secciones en un super-prompt.
#
# Beneficios:
#  - 1 round-trip MCP en vez de 5 (ahorro de orquestación del agente cliente)
#  - asyncio.gather paralelo (cap por _summarizer_sem=4 + 1 fast-path)
#  - Sin auto-inject duplicado de reglas de negocio: business va UNA vez, no se
#    re-inyecta en architecture/deps (que era el ruido más caro del baseline)
#
# La macro NO sustituye a search_novus_knowledge: para queries puntuales
# de UNA sección, sigue siendo más eficiente la herramienta primitiva.
# ============================================================

# Las 7 subqueries enriquecidas con keywords obligatorias para que
# _detect_intent las routee al intent correcto. El template `{f}` se
# sustituye por el feature_name pedido por el agente.
_ANALYZE_FEATURE_SUBQUERIES = [
    ("business",     "business rule for {f}"),
    # `conventions` solo: la keyword `injection` ya estaba activando intent=deps
    # cuando la query incluía `service`. Mantengo conventions + naming + stack.
    ("conventions",  "conventions naming stack decorators of {f}"),
    ("architecture", "architecture of {f} flow communities modules"),
    # `who injects` y `depends on` son las keywords de intent=deps. Sacar
    # `service` final (evita colisión con intent=conventions cuando el
    # detector recorre la lista de keywords por prioridad).
    ("deps",         "who injects in {f} depends on constructor"),
    ("snippets",     "show me the snippet of {f} core method implementation"),
    # P4.3 — Las dos secciones que faltaban, medidas viendo trabajar a un
    # agente real: con las otras cinco en la mano seguia haciendo `grep` del
    # esquema y `sed` del fichero de rutas. No es que el indice no los
    # tuviera; es que la macro no los pedia.
    ("tables",       "db tables schema columns and primary key written by {f}"),
    # urls se queda, pero por sus BLOQUES LITERALES, no por su prosa: es la
    # subquery cuyo contexto resuelve los ficheros vecinos del grafo (de ahi
    # salen las props de NoteList). Su parte narrada repetia lo que los
    # bloques ya dan exacto, asi que se le recorta el presupuesto a 500
    # tokens en _MAX_TOKENS_BY_INTENT.
    ("urls",         "routes paths and files where {f} lives"),
]

# Engram seeds (D5): a matching task/decision from the project memory biases the
# retrieval queries with its paths and its title. The marker separates those
# hints from the user's query so identity resolution never treats a seeded path
# as an explicit symbol location.
_ENGRAM_SEED_MARK = "\n[engram-seed]"
_ENGRAM_SEED_INTENTS = ("architecture", "urls", "snippets")

# Headers visuales por sección. Usan los mismos emojis que la respuesta
# legacy para que el agente cliente reconozca el formato sin cambios.
_ANALYZE_FEATURE_HEADERS = {
    "business":     "## 🧠 BUSINESS RULES (docs/)",
    "conventions":  "## 📐 CONVENTIONS",
    "architecture": "## 🕸️ ARCHITECTURE",
    "deps":         "## 🔗 DEPENDENCIES",
    "snippets":     "## 📦 SNIPPETS",
    "urls":         "## 🔍 ARCHIVOS Y RUTAS",
    "tables":       "## 🗄️ TABLAS DB Y ESQUEMA",
}


_RE_PATH_IN_TEXT = re.compile(r"[\w.\-/]+\.(?:tsx|ts|mts|cts|jsx|js|mjs|cjs|py|go|java|rb|php|cs|kt|swift|vue|svelte|rs)\b")


_RE_CHUNK_HEADER = re.compile(r"^FILE:\s*(\S+)\s*\(Line\s+(\d+)\)\s*\n?", re.M)


def _split_chunk(text: str) -> tuple[int | str, str]:
    """Separa la cabecera `FILE: <path> (Line N)` del cuerpo del chunk.

    `line` NO es una columna de la tabla — la linea vive DENTRO del texto. Al
    pedirla en el select, LanceDB lanzaba `No field named line`, el except lo
    tragaba y el rescate devolvia vacio: el marcador decia "no recuperado"
    por un error de esquema, no porque faltara el cuerpo.
    """
    m = _RE_CHUNK_HEADER.match(text or "")
    if not m:
        return "?", (text or "").strip()
    return int(m.group(2)), text[m.end():].strip()


_RE_PART_MARK = re.compile(r"^\[parte\s+\d+/\d+\]\s*$")


def _declaration_line(text: str) -> str:
    """Return the line that carries the declaration, skipping index headers.

    A chunk split by the indexer starts with `[parte k/N]` right after the
    `FILE:` header, so the raw first line of the body is the marker, not the
    declaration. Checking only that line rejected every chunked function even
    though its body was indexed and reachable: the rescue then reported a
    missing body that `body of <symbol>` returns fine.
    """
    _line, body = _split_chunk(text or "")
    for line in (body or "").split("\n"):
        if not line.strip():
            continue
        if _RE_PART_MARK.match(line.strip()):
            continue
        return line
    return ""


def select_body_candidate(symbol: str, rows: list[dict],
                          hints: dict[str, list[str]] | None = None,
                          query: str = "") -> dict | None:
    """Pick the index row that DECLARES `symbol` (pure, no LanceDB).

    The declaration has to be on the first real line of the chunk: a chunk
    that merely calls the symbol is not its body. When the symbol has
    homonyms, the path hint written next to it in the answer wins, then the
    row whose path shares the most tokens with the query, then the longest
    body (the body, not a lone signature).
    """
    pattern = rf"\b{re.escape(symbol)}\s*(?:=\s*(?:async\s*)?)?\("
    all_matches = [r for r in (rows or [])
                   if re.search(pattern, _declaration_line(r.get("text") or ""))]
    if not all_matches:
        return None
    matches = all_matches
    _hints = (hints or {}).get(symbol) or []
    if _hints and len(matches) > 1:
        filtered = [r for r in matches
                    if any((r.get("path") or "").endswith(h)
                           or h.endswith((r.get("path") or "").split("/")[-1])
                           for h in _hints)]
        if filtered:
            matches = filtered
    tokens = {t for t in re.findall(r"[a-z]{4,}", (query or "").lower())}

    def _affinity(row: dict) -> int:
        path = (row.get("path") or "").lower()
        return sum(1 for t in tokens if t in path)

    chosen = max(matches, key=lambda r: (_affinity(r), len(r.get("text") or "")))
    others = sorted({(r.get("path") or "") for r in all_matches}
                    - {chosen.get("path", "")})
    return {"path": chosen.get("path", ""),
            "text": chosen.get("text") or "",
            "others": others}


async def _expandir_partes_contexto(scored_results: list, table,
                                    base_where: str,
                                    avisos: list[str] | None = None,
                                    vistos: set[str] | None = None) -> list:
    """Sustituye cada chunk CODE `[parte k/N]` por la funcion COMPLETA.

    D8 — antes, `body of propagarNuevasEnCuenta` traia solo `[parte 1/2]`:
    el summarizer veia media funcion y declaraba la otra mitad [CUERPO NO
    INDEXADO], obligando a una segunda query. Las partes son filas del mismo
    path con `[parte k/N]` y su linea real en `FILE: ... (Line N)`; se piden
    al indice y se unen en orden (body_parts.unir_partes). Si falta alguna,
    se deja lo disponible y se declara UNA vez con la query exacta — nunca se
    rellena con codigo generado.
    """
    loop = asyncio.get_running_loop()
    _cache: dict[tuple[str, str], list[str]] = {}
    _consumidas: set[str] = set()
    _vistos = vistos if vistos is not None else set()
    _planes: list[tuple[dict, int, dict | None]] = []
    for _res, _score in scored_results:
        if _res.get("type") != "code":
            _planes.append((_res, _score, None))
            continue
        _txt = _res.get("text") or ""
        _p = parte_de(_txt)
        if not _p["k"] or _txt in _consumidas:
            _planes.append((_res, _score, None))
            continue
        _path = _res.get("path") or _p["path"] or ""
        _proj = _res.get("project") or ""
        _clave = (_proj, _path)
        if _clave not in _cache:
            _wh = (f"{base_where} AND type = 'code' AND "
                   f"path = '{_path.replace(chr(39), chr(39) * 2)}'")
            if _proj:
                _wh += f" AND project = '{_proj.replace(chr(39), chr(39) * 2)}'"

            def _fetch(_wh=_wh):
                return (table.search().where(_wh)
                        .select(["path", "text"]).limit(0)
                        .to_arrow().to_pylist())
            try:
                _filas = await loop.run_in_executor(None, _fetch)
            except (OSError, AttributeError, ValueError, RuntimeError) as _e:
                print(f"⚠️ [Partes de chunk] fallo: {_e}")
                _filas = []
            _cache[_clave] = [r.get("text") or "" for r in _filas]
        _u = unir_partes(_txt, _cache[_clave])
        if not _u["partido"]:
            _planes.append((_res, _score, None))
            continue
        # La parte 1 es la que sobrevive: una 2/N que ya tiene su 1/N en el
        # mismo grupo se descarta (se vera entera dentro de la 1). Si la 1
        # no esta, la parte suelta se une a lo que haya y se declara el hueco.
        if _p["k"] != 1 and 1 in _u["found"]:
            _consumidas.add(_txt)
            _planes.append((_res, _score, None))
            continue
        if _u["text"] and _u["text"] != _txt:
            _planes.append((_res, _score, _u))
        else:
            _planes.append((_res, _score, None))
        for _otro in _cache[_clave]:
            if _otro == _txt:
                continue
            _q = parte_de(_otro)
            if _q["k"] in _u["found"] and _q["n"] == _u["total"]:
                _consumidas.add(_otro)
        if not _u["complete"] and avisos is not None:
            _sym = _declared_symbol(parte_de(_u["text"])["body"]) or _path
            _av = aviso_partes_faltantes(_sym, _u["missing"], _u["total"],
                                         _proj or None)
            if _sym not in _vistos:
                _vistos.add(_sym)
                avisos.append(_av)
    _out: list = []
    for _res, _score, _u in _planes:
        if _res.get("type") == "code" and (_res.get("text") or "") in _consumidas:
            continue
        if _u is not None:
            _res["text"] = _u["text"]
        _out.append((_res, _score))
    return _out


_RE_DECL = re.compile(
    r"(?m)^(?P<ind>[ \t]*)(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:function\s+|const\s+|let\s+|var\s+)?(?P<sym>[A-Za-z_]\w*)\s*"
    r"(?:=\s*(?:async\s*)?)?\([^\n]*\)[^\n{]*\{[ \t]*$")


# `if (x) {` encaja con el patron de una declaracion y NO lo es: marcarlo como
# simbolo hacia que el aviso de "codigo del modelo" saliera sobre un `if`.
# Parecen llamadas y no son funciones del proyecto: ruido que gastaria el
# presupuesto del salto.
_NO_SON_LLAMADAS = {
    "prepare", "run", "get", "all", "map", "filter", "join", "push", "split",
    "slice", "find", "some", "every", "reduce", "sort", "concat", "includes",
    "indexOf", "trim", "replace", "toString", "valueOf", "parse", "stringify",
    "keys", "values", "entries", "assign", "from", "isArray", "now", "json",
    "status", "send", "log", "error", "warn", "then", "catch", "resolve",
    "fetch", "require", "Number", "String", "Boolean", "Array", "Object",
    "Date", "Math", "JSON", "Promise", "Error", "console", "useState",
    "useEffect", "useMemo", "useCallback", "useRef",
}

_PALABRAS_CLAVE = {
    "if", "for", "while", "switch", "catch", "try", "do", "else", "return",
    "function", "class", "interface", "type", "const", "let", "var", "new",
    "typeof", "await", "async", "export", "default", "import", "from", "with",
    "case", "break", "continue", "throw", "finally", "yield", "in", "of",
}


def _declared_symbol(body: str) -> str | None:
    """Nombre que declara la primera linea de un cuerpo, o None."""
    m = _RE_DECL.match(body.strip().split("\n", 1)[0] + "")
    if m and m.group("sym") not in _PALABRAS_CLAVE:
        return m.group("sym")
    m2 = re.match(r"\s*(?:(?:export|async|private|public|protected|static|override)\s+)*(?:function\s+)?"
                  r"([A-Za-z_]\w*)\s*(?:=\s*(?:async\s*)?)?\(", body)
    if m2 and m2.group(1) not in _PALABRAS_CLAVE:
        return m2.group(1)
    return None


async def _cuerpos_de_llamadas(project: str, usados: dict[str, dict],
                               presupuesto: int = 6000) -> dict[str, dict]:
    """Los cuerpos de lo que llaman los cuerpos ya traidos, UN SALTO.

    Un cuerpo literal da una falsa sensacion de completitud: tienes el codigo
    delante y aun no sabes que hace. Medido por el usuario sobre
    `setReminder`:

        const existing = findById(id);          // <- cuerpo no traido
        if (!existing) return null;
        db.prepare(`UPDATE notes SET remind_at = ? WHERE id = ?
                    AND deleted_at IS NULL AND archived = 0`)

    Sin `findById` no se puede saber si devuelve una nota archivada: si no las
    excluye, la funcion responde 200 con `{...existing, remindAt}` y una fecha
    que el UPDATE nunca escribio, porque el WHERE filtra y nadie mira
    `changes`. El dato que decide eso estaba a un salto, indexado, y no se
    traia.

    UN SALTO Y DEL MISMO FICHERO, a proposito: transitivo se lleva medio
    proyecto, y entre modulos el nombre es ambiguo. El `hints` fuerza el
    mismo path para que no entre un homonimo de otro repo-module.
    """
    if not usados:
        return {}
    _pedir: dict[str, list[str]] = {}
    for _s, _r in usados.items():
        _path = _r.get("path") or ""
        _txt = _r.get("text") or ""
        if not _path or not _txt:
            continue
        for _m in re.finditer(r"(?<![0-9A-Za-z_.])([A-Za-z_]\w{2,})\s*\(", _txt):
            _c = _m.group(1)
            # V11.9.87 — LA IDENTIDAD DE UN CUERPO ES NOMBRE+FICHERO, no el
            # nombre. Saltar cualquier `_c in usados` hacia que, si ya habia
            # un `findById` de notebooks.repo.ts traido por su cuenta, el de
            # notes.repo.ts —el que llama `setReminder` y el que decide el
            # 404— no se pidiera nunca. El sintoma era "el salto no se
            # dispara", y lo que pasaba es que lo tapaba un homonimo.
            _ya = usados.get(_c)
            if (_c == _s or _c in _PALABRAS_CLAVE or _c in _NO_SON_LLAMADAS
                    or (_ya and (_ya.get("path") or "") == _path)):
                continue
            _pedir.setdefault(_c, [])
            if _path not in _pedir[_c]:
                _pedir[_c].append(_path)
    if not _pedir:
        return {}
    # Tope: esto es contexto extra en CADA respuesta, no un volcado.
    _nombres = list(_pedir)[:8]
    _res = await _rescue_bodies(project, _nombres, presupuesto=presupuesto,
                                hints={k: _pedir[k] for k in _nombres})
    # Solo los que de verdad viven en el MISMO fichero que quien los llama.
    return {_k: _v for _k, _v in _res.items()
            if any((_v.get("path") or "").endswith(_p.split("/")[-1])
                   for _p in _pedir.get(_k, []))}


_RE_NO_RECUPERADO = re.compile(
    r"CUERPO NO (?:RECUPERADO|INDEXADO|DISPONIBLE)", re.IGNORECASE)


def _apuntar_cuerpos_presentes(texto: str, presentes: dict[str, dict]) -> str:
    """Los "[CUERPO NO INDEXADO — Lanzar: ...]" de simbolos cuyo cuerpo SI va en
    la respuesta pasan a ser punteros a ese cuerpo.

    V11.9.117 — la macro lo hacia y la query single no. Medido en un proxy de suscripción, "body
    of token_for and renew_session": los dos cuerpos al final, rescatados por
    nombre, y la prosa diciendo "CUERPO NO INDEXADO — Lanzar: body of
    token_for". Un agente que obedece el Lanzar relanza la misma query y
    recibe lo mismo: un bucle.
    """
    for _s, _r in (presentes or {}).items():
        texto = re.sub(
            r"\[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge\(\"body of "
            + re.escape(_s) + r"[^\n]*?\)\]",
            lambda _m, _r=_r: (f"[CUERPO LITERAL → {_r.get('path', '')}:{_r.get('line', '')}, "
                               f"código en 📎 CUERPOS LITERALES]"),
            texto)
    return _limpiar_no_recuperado(texto, presentes or {})


def _limpiar_no_recuperado(texto: str, usados: dict[str, dict]) -> str:
    """Quita de las listas de "CUERPO NO RECUPERADO" lo que SI se trajo.

    El marcador por simbolo lo pone el motor, pero el modelo lo imita y
    escribe listas suyas —"setReminder, validateRemindAt, filter: CUERPO NO
    RECUPERADO"— cuando los dos primeros estan en el apendice. No engaña (el
    desmentido lo corrige dos lineas despues), pero es prosa falsa que el
    guardia tiene que limpiar en vez de que no exista.
    """
    if not usados:
        return texto
    salida = []
    for linea in texto.split("\n"):
        if not _RE_NO_RECUPERADO.search(linea):
            salida.append(linea)
            continue
        # Si el desmentido ya corrigio esta linea, la correccion sobra:
        # apilar dos marcas para un solo hecho es ruido que gasta la
        # credibilidad de las dos. Medido por el usuario: tres marcadores en
        # una linea, con un nombre repetido y el verbo en singular.
        if "DESMENTIDO POR EL ÍNDICE" in linea:
            salida.append(linea)
            continue
        # El SUJETO de la linea es lo que va antes del marcador: en
        # "`_keychain_get` — CUERPO NO DISPONIBLE — solo aparece en `token_for`"
        # el que falta es _keychain_get, y token_for esta citado de pasada.
        # Corregir sobre token_for pegaba la correccion a la linea equivocada.
        _m_marca = _RE_NO_RECUPERADO.search(linea)
        _antes = linea[:_m_marca.start()] if _m_marca else linea
        _citados = list(dict.fromkeys(re.findall(r"`([A-Za-z_]\w{2,})`", _antes)))
        if not _citados:
            _citados = list(dict.fromkeys(re.findall(r"`([A-Za-z_]\w{2,})`", linea)))
        _si = [c for c in _citados if c in usados]
        if not _si:
            salida.append(linea)
            continue
        if len(_si) == len(_citados):
            # Todos estan: la linea entera sobra, pero no se borra en
            # silencio — se sustituye por el hecho.
            salida.append(
                "  ✅ **[CUERPO DISPONIBLE: "
                + ", ".join(f"`{c}`" for c in _si)
                + (" están" if len(_si) > 1 else " está")
                + " al final de esta respuesta, en 📎 CUERPOS LITERALES. "
                  "La línea anterior decía lo contrario.]**")
            continue
        salida.append(
            linea + "  ✅ **[CORRECCIÓN: "
            + ", ".join(f"`{c}`" for c in _si)
            + (" SÍ están" if len(_si) > 1 else " SÍ está")
            + " en 📎 CUERPOS LITERALES]**")
    return "\n".join(salida)


def _quitar_avisos_respaldados(texto: str, usados: dict[str, dict]) -> str:
    """Ajusta los avisos de "codigo del modelo" con lo que la macro rescato.

    Cada subquery marca con su propio mapa de literales y el rescate de la
    macro llega despues, asi que hay que repasar. Pero NO basta con que el
    simbolo se haya rescatado: lo que importa es si el cuerpo que se ESTA
    MOSTRANDO es el del indice. Si la sustitucion por puntero no llego a
    hacerse —las llaves no cuadraban, el formato era raro— el fence sigue
    teniendo codigo del LLM, y quitarle la marca por tener el literal en otra
    parte lo devuelve al problema de origen: codigo inventado sin avisar.
    Medido: `handleSubmit`, `fetchNotes` y `updateNote` salian enteros,
    escritos por el modelo y sin marca, porque estaban en `usados`.

    Asi que el aviso solo se quita si el fence lleva el puntero. Si no lo
    lleva pero el literal existe, el aviso cambia y dice donde esta.
    """
    if not usados:
        return texto
    lineas = texto.split("\n")
    salida: list[str] = []
    i = 0
    while i < len(lineas):
        _l = lineas[i]
        if not _l.lstrip().startswith("⚠️ **[CÓDIGO DEL MODELO"):
            salida.append(_l)
            i += 1
            continue
        # Mirar el fence que viene detras.
        j = i + 1
        while j < len(lineas) and not lineas[j].lstrip().startswith("```"):
            j += 1
        k = j + 1
        while k < len(lineas) and not lineas[k].lstrip().startswith("```"):
            k += 1
        _bloque = "\n".join(lineas[j + 1:k])
        _sym = next((x for x in usados if f"`{x}`" in _l), None)
        import textwrap
        _exact_copy = any(textwrap.dedent(_bloque).strip() == textwrap.dedent(r.get('text', '')).strip()
                          for r in usados.values() if isinstance(r, dict))
        if "[CUERPO LITERAL →" in _bloque or _exact_copy:
            i += 1                      # sustituido: el aviso sobra
            continue
        if _sym:
            _ind = _l[:len(_l) - len(_l.lstrip())]
            _r = usados[_sym]
            salida.append(
                f"{_ind}⚠️ **[CÓDIGO DEL MODELO — este cuerpo lo escribió el "
                f"LLM. El literal de `{_sym}` SÍ está en el índice "
                f"(`{_r.get('path', '')}:{_r.get('line', '')}`) y va al final "
                f"de esta respuesta: usa ese, no este.]**")
            i += 1
            continue
        salida.append(_l)
        i += 1
    return "\n".join(salida)


def _en_region_literal(lineas: list[str], i: int) -> bool:
    """¿La línea `i` está dentro de un bloque que la respuesta declara literal
    del índice?

    El criterio es el encabezado más cercano por arriba: los bloques que el
    propio RAG emite sin pasar por el summarizer se titulan "… (literal del
    índice)", y eso ES el respaldo de su código — no necesita puntero. Lo que
    cuelga de un `### 📦 SNIPPETS` o de cualquier otro encabezado, sí.
    """
    for _j in range(i, -1, -1):
        _l = lineas[_j]
        if _l.startswith("#"):
            return "literal del índice" in _l
    return False


def _regiones_literales(texto: str) -> str:
    """El texto de las secciones que la respuesta declara "(literal del índice)".

    V11.9.114 — en la macro el marcador solo comparaba con 📎 CUERPOS
    LITERALES, y un fence de SNIPPETS identico byte a byte al cuerpo de
    🧩 CUERPOS DE LOS FICHEROS DE LA MATRIZ salia con "CÓDIGO DEL MODELO".
    Todo bloque literal es respaldo, venga de la seccion que venga.
    """
    _out, _dentro = [], False
    for _l in texto.split("\n"):
        if _l.startswith("#"):
            _dentro = "literal del índice" in _l
            continue
        if _dentro:
            _out.append(_l)
    return "\n".join(_out)


# La linea de ubicacion que el modelo antepone a un fence copiado, en las
# formas medidas: `// a/b.ts:36`, `// a/b.vue (Line 296)`,
# `<!-- B.vue (Line 1) -->`, `# FILE: a.py (Line 3-9)`.
_RE_LINEA_UBICACION = re.compile(
    r"^(?://|#|<!--)\s*(?:FILE:\s*)?[\w.\-/]+"
    r"(?::\d+(?:[-–]\d+)?|\s*\((?:Line|L[ií]nea)s?\s*\d+(?:\s*[-–]\s*\d+)?\))?\s*(?:-->)?$",
    re.I)


def _fence_copiado_del_contexto(cuerpo: str, contexto: str) -> bool:
    """True si el fence es una copia de lo que el summarizer tenia delante.

    V11.9.113 — sin cuerpos literales en la respuesta, `_marcar_cuerpos_del_llm`
    no corria, y un fence REDACTADO salia como codigo del fichero. Medido en
    un proyecto Laravel, `surface of InvoiceModal.vue`: la plantilla reescrita con
    comentarios que no existen (`<!-- Reason: ... -->`, `<!-- bloque "Billing
    to" ... -->`, cero `<!--` en el fichero real). Pero marcar todo fence sin
    puntero tampoco vale: el modelo a menudo copia el chunk tal cual, y un
    aviso falso ensena al agente a ignorar los verdaderos. Se compara linea a
    linea con el contexto: copiado es que TODAS sus lineas con contenido esten
    alli. La linea de ubicacion que el modelo antepone (`// path:36`) no
    cuenta.
    """
    if not contexto:
        return False
    _ctx = {_l.strip() for _l in contexto.split("\n") if _l.strip()}
    _ls = [_l.strip() for _l in cuerpo.split("\n")
           if _l.strip() and not _RE_LINEA_UBICACION.match(_l.strip())]
    return bool(_ls) and all(_l in _ctx for _l in _ls)


def _marcar_cuerpos_del_llm(txt: str, literales: dict[str, dict],
                            destino: str, contexto: str = "") -> str:
    """Marca los bloques de codigo que NO vienen del indice.

    El caveat de SNIPPETS afirmaba en bloque que "los cuerpos de esta seccion
    vienen del indice", y eso solo es cierto de los que se SUSTITUYERON.
    Medido por el usuario: el cuerpo de `update` —que no estaba en CUERPOS
    LITERALES— salia en un fence ```ts bajo esa etiqueta, escrito por el
    modelo, y ademas roto (un objeto literal sin comas, que no compila). Es el
    pecado que `_body_to_pointer` existe para evitar, y el peor de todos:
    codigo inventado con sello de autenticidad, justo en la pieza que la
    feature tiene que tocar.

    No se borra —puede orientar— pero se dice de quien es.
    """
    # Lo que cuenta como respaldo: el contexto que vio el summarizer y los
    # cuerpos literales de la propia respuesta. En la macro no hay un contexto
    # unico, pero un fence identico a un cuerpo literal no es del modelo.
    contexto = "\n".join([contexto] + [str(_v.get("text", "")) for _v in literales.values()
                                         if isinstance(_v, dict)])
    lineas = txt.split("\n")
    salida: list[str] = []
    i = 0
    while i < len(lineas):
        _l = lineas[i]
        if not _l.lstrip().startswith("```"):
            salida.append(_l)
            i += 1
            continue
        # Fence abierto: buscar su cierre.
        j = i + 1
        while j < len(lineas) and not lineas[j].lstrip().startswith("```"):
            j += 1
        cuerpo = "\n".join(lineas[i + 1:j])
        sym = _declared_symbol(cuerpo)
        # V11.9.83 — se marca TODO fence sin respaldo, tenga simbolo o no.
        # La primera version solo marcaba los que podia parsear como
        # declaracion, asi que un FRAGMENTO —`if (input.remindAt !==
        # undefined) { … }`, que es como el modelo enseña media validacion—
        # se escapaba siempre. Y el valor de la marca es que su ausencia
        # signifique algo: si un fence puede estar sin marcar y aun asi ser
        # inventado, la marca no vale para nada.
        # La UNICA prueba de que un cuerpo viene del indice es que lleve el
        # puntero. Que el simbolo este en `literales` no basta: la
        # sustitucion puede no haberse hecho —si las llaves no cuadran, o el
        # cierre no esta al mismo indentado, se deja el texto intacto a
        # proposito— y entonces el fence sigue siendo del LLM. Medido:
        # `handleSubmit` salia entero, escrito por el modelo y sin marca,
        # porque su nombre si estaba en el mapa.
        _respaldado = ("[CUERPO LITERAL →" in cuerpo
                       or _fence_copiado_del_contexto(cuerpo, contexto))
        # V11.9.90 — DOS razones mas para no marcar, las dos medidas en la
        # corrida de V11.9.89:
        #  a) el fence vive dentro de un bloque que la respuesta declara
        #     "(literal del índice)". Esta funcion se llama tambien desde la
        #     macro, sobre el texto ya montado, y ahi dentro estan los
        #     🧩 CUERPOS DE LOS FICHEROS DE LA MATRIZ — codigo del indice sin
        #     puntero, porque no hace falta: la cabecera del bloque ya dice de
        #     donde viene. Salieron nueve avisos de "no lo copies" sobre la
        #     interfaz `Note` real. Un aviso falso gasta la credibilidad del
        #     verdadero, y con nueve el agente aprende a ignorarlos todos
        #     —incluidos los tres legitimos de SNIPPETS.
        #  b) el fence YA lleva el aviso de la subquery justo encima. La
        #     subquery marca con su mapa y la macro repasa con el suyo, asi
        #     que cada fence de SNIPPETS salia con la misma marca dos veces,
        #     identica y seguida.
        _ya_marcado = bool(salida) and salida[-1].lstrip().startswith(
            "⚠️ **[CÓDIGO DEL MODELO")
        if not _respaldado and not _ya_marcado and cuerpo.strip() \
                and not _en_region_literal(lineas, i):
            _ind = _l[:len(_l) - len(_l.lstrip())]
            if sym:
                _aviso_f = (
                    f"{_ind}⚠️ **[CÓDIGO DEL MODELO, NO DEL ÍNDICE — `{sym}` "
                    f"no está en {destino}. No lo copies: puede no compilar. "
                    f'Pídelo con search_novus_knowledge("body of {sym}", '
                    f'type_filter="code")]**')
            else:
                _aviso_f = (
                    f"{_ind}⚠️ **[CÓDIGO DEL MODELO, NO DEL ÍNDICE — fragmento "
                    f"sin respaldo en {destino}. No lo copies: puede no "
                    f"compilar ni corresponder al fichero. Pide el cuerpo "
                    f"entero del método que lo contiene.]**")
            salida.append(_aviso_f)
        salida.extend(lineas[i:min(j + 1, len(lineas))])
        i = j + 1
    return "\n".join(salida)


def _body_to_pointer(txt: str, literales: dict[str, dict], destino: str,
                     contexto: str = "") -> str:
    """Sustituye por un PUNTERO el cuerpo que el LLM redactó de cada símbolo
    cuyo cuerpo literal tenemos.

    Un puntero no puede estar mal; un cuerpo redactado sí. Medido en un proyecto React de prueba:
    tres llamadas, tres cuerpos distintos para `bulkTrashAction`, los tres
    firmados con su linea real (317) — uno con los campos de `BulkTagResult`
    (`changed/unchanged`), otro con un `{success, processed, failed}` y un
    `isArray()` que no existen en el proyecto. Plausible, con la ruta y la
    linea correctas: es lo que haria a otro agente implementar otro contrato.
    Avisar de que "puede diferir" no basta; si el cuerpo esta en el indice,
    el LLM no lo escribe.

    La sustitucion va de la llave de apertura a su pareja, contando
    anidamiento, y SOLO si la llave de cierre esta al mismo indentado que la
    declaracion. Si no cuadra (llaves dentro de un string, formato raro), se
    deja el texto intacto: preferimos no tocar antes que cortar código.
    """
    if not txt:
        return txt
    if not literales:
        # Sin simbolos que sustituir no hay punteros que poner, pero los
        # fences se miran igual: un cuerpo sin nombre (`export default {`)
        # deja el mapa vacio y la plantilla redactada salia sin aviso.
        return _marcar_cuerpos_del_llm(txt, literales, destino, contexto=contexto)
    # SOLO dentro de un bloque de codigo. Esto recorta de la llave de apertura
    # a su pareja, y en PROSA eso no delimita nada: medido en un proyecto React de prueba, el
    # modelo escribio "`repo.create(...)` ... no esta en {…} Solo se conoce la
    # llamada." fuera de un fence, y la sustitucion se llevo el texto de en
    # medio dejando "no está enSolo se conoce la llamada". Un cuerpo redactado
    # vive siempre en un fence; lo de fuera es prosa y no se toca.
    _fences = []
    _abierto = None
    for _mf in re.finditer(r"^[ \t]*```", txt, re.MULTILINE):
        if _abierto is None:
            _abierto = _mf.end()
        else:
            _fences.append((_abierto, _mf.start()))
            _abierto = None

    def _en_fence(_a: int, _b: int) -> bool:
        return any(_i0 <= _a and _b <= _i1 for _i0, _i1 in _fences)

    _cambios = []
    for m in _RE_DECL.finditer(txt):
        _sym = m.group("sym")
        _lit = literales.get(_sym)
        if not _lit:
            continue
        _ind = m.group("ind")
        _abre = txt.rindex("{", m.start(), m.end())
        _prof, _i = 0, _abre
        while _i < len(txt):
            if txt[_i] == "{":
                _prof += 1
            elif txt[_i] == "}":
                _prof -= 1
                if _prof == 0:
                    break
            _i += 1
        if _prof != 0:
            continue
        _linea_cierre = txt.rfind("\n", 0, _i) + 1
        if txt[_linea_cierre:_i] != _ind:
            continue
        if not _en_fence(m.start(), _i):
            continue
        if _en_region_literal(txt.split('\n'), txt.count('\n', 0, m.start())):
            continue
        # V11.9.92 — EL FICHERO DEL FENCE MANDA. `literales` esta indexado
        # por NOMBRE, y cuando dos ficheros declaran el mismo se injertaba el
        # del otro. Medido en el bloque de cuerpos de la matriz: bajo la
        # cabecera `src/server/trash-purge.ts:13` salia la firma de
        # `purgeExpiredTrash` de notes.repo.ts y un puntero a
        # notes.repo.ts:254 — path de uno, firma y cuerpo del otro. El de
        # verdad (`purgeExpiredTrash(): void`) estaba en el apendice, bien.
        # Si el bloque declara su fichero y no es el del literal, no se toca:
        # es la misma leccion de V11.9.87, la identidad es nombre+fichero.
        _ctx = txt[max(0, m.start() - 400):m.start()]
        _m_cab = None
        for _m_cab in re.finditer(r"`([\w.\-/]+\.\w+):\d+`", _ctx):
            pass
        if _m_cab and _m_cab.group(1) != (_lit.get("path") or ""):
            continue
        _cambios.append((m.start(), _abre + 1, _i, _ind, _sym, _lit))
    for _ini_decl, _ini, _fin, _ind, _sym, _lit in reversed(_cambios):
        # La FIRMA tambien sale del literal cuando lo tenemos: el LLM escribia
        # `action: 'restore' | 'delete'` donde el fichero dice
        # `action: TrashBulkAction`. Equivalente a ojo, distinto como
        # contrato — y es lo que otro agente copia al implementar.
        _firma_lit = ""
        _t_lit = (_lit.get("text") or "").strip()
        if _t_lit:
            _l0 = _t_lit.split("\n", 1)[0].rstrip()
            if _l0.endswith("{"):
                _firma_lit = _l0[:-1].rstrip()
        _cab = (f"{_ind}{_firma_lit} {{" if _firma_lit else txt[_ini_decl:_ini])
        txt = (txt[:_ini_decl]
               + _cab
               + f"\n{_ind}  [CUERPO LITERAL → {_lit['path']}:{_lit['line']}, "
                 f"código en {destino}]\n{_ind}"
               + txt[_fin:])

    # El `# Reason:` y los GAP se redactan ANTES del reintento, asi que un
    # cuerpo ya entregado seguia llevando al lado su "sin chunk CODE —
    # Lanzar: ...". Una llamada al RAG que no hace falta, y una contradiccion
    # dentro del mismo bloque.
    # V11.9.82 — MARCAR LO QUE NO VIENE DEL INDICE. El caveat afirmaba en
    # bloque que "los cuerpos de esta seccion vienen del indice", y eso solo
    # es cierto de los que se SUSTITUYERON. Medido por el usuario: el cuerpo
    # de `update` —que no estaba en CUERPOS LITERALES— salia en un fence ```ts
    # bajo esa etiqueta, escrito por el modelo, y ademas roto: un objeto
    # literal sin comas, que no compila. Es exactamente el pecado que esta
    # funcion existe para evitar, y el peor de todos: codigo falso con sello
    # de autenticidad, en la pieza que la feature tiene que tocar.
    txt = _marcar_cuerpos_del_llm(txt, literales, destino, contexto=contexto)

    _CAVEAT = ("_Los cuerpos marcados con un puntero a " + destino + " vienen "
               "del índice, byte a byte. También son evidencia las regiones "
               "literales y las copias verificadas contra el índice. Los cuerpos "
               "sin respaldo van marcados como código del modelo y no son fiables. Las tablas de tipos y los "
               "`# Reason:` son prosa: si contradicen el literal, manda el "
               "literal._")
    if _cambios and "### 📦 SNIPPETS" in txt and _CAVEAT not in txt:
        txt = txt.replace("### 📦 SNIPPETS", "### 📦 SNIPPETS\n" + _CAVEAT, 1)

    _entregados = set(literales)
    _RE_FALSO = re.compile(
        r"sin chunk CODE|CODE INDEX|cuerpo no (?:available|presente|indexado)"
        r"|no aparece en (?:el )?contexto", re.I)

    def _sin_clausula_falsa(_linea: str) -> str:
        """Quita SOLO la clausula que afirma que no hay cuerpo.

        Por clausulas y no por regex sobre la linea entera: con `[^.;—]*` se
        llevaba por delante "# Reason: Metodo en ARCH MAP community_id=3",
        que es informacion buena.
        """
        _tr = re.split(r"(\.\s+|;\s+|\s+—\s+|,\s+)", _linea)
        _out = []
        for _k in range(0, len(_tr), 2):
            _frag = _tr[_k]
            _sep = _tr[_k + 1] if _k + 1 < len(_tr) else ""
            _mf = _RE_FALSO.search(_frag)
            if _mf:
                # Dentro de la clausula, cortar justo antes de la afirmacion y
                # soltar el conector que la introducia ("...community_id=3
                # pero sin chunk CODE" -> "...community_id=3").
                _pre = re.sub(r"[\s,;:]*\b(?:pero|aunque|ya que|porque|y|e|aun(?:que)?)\s*$",
                              "", _frag[:_mf.start()]).rstrip(" ,;:-—[(")
                if len(_pre.strip()) > 12:
                    _out.append(_pre)
                continue
            _out.append(_frag + _sep)
        return "".join(_out).rstrip().rstrip(",;—").rstrip()
    # Por BLOQUES, no por proximidad: en la lista **GAPS:** el bullet parte el
    # simbolo y su `Lanzar:` en lineas distintas, asi que mirando solo la
    # linea del Lanzar el barrido no lo veia. Y con una ventana de N lineas se
    # tragaba el `Lanzar:` del bullet siguiente, que podia ser un hueco real.
    # Un bloque = un bullet o un encabezado y lo que cuelga de el.
    _RE_BLOQUE = re.compile(r"^\s*(?:[-*+]\s|#{1,6}\s|\d+\.\s)")
    _RE_SOLO_QUERY = re.compile(
        r"^[\s`>*-]*(?:search_novus_knowledge|analyze_feature)\s*\(.*$")
    _bloques: list[list[str]] = [[]]
    for _l in txt.split("\n"):
        if _RE_BLOQUE.match(_l) or not _l.strip():
            _bloques.append([])
        _bloques[-1].append(_l)

    _out_l: list[str] = []
    for _bl in _bloques:
        # V11.9.96 — SOLO UN PUNTERO REAL quita el `Lanzar:`. Que el nombre
        # del simbolo aparezca en el bloque no prueba nada: con esa regla se
        # neutralizo el aviso de recorte del propio bloque DB_READ —"14
        # lineas omitidas por presupuesto, Lanzar: …"— y quedo "(cuerpo
        # entregado en 📎 CUERPOS LITERALES — no hace falta lanzar nada)"
        # sobre 14 lecturas que no se entregaron. Es la promesa falsa del
        # invariante aplicada a bloques: se le dice al agente que no pida lo
        # que no tiene.
        _entregado_aqui = any("[CUERPO LITERAL →" in _l for _l in _bl)
        if not _entregado_aqui:
            _out_l.extend(_bl)
            continue
        _neutralizado = False
        for _l in _bl:
            if "Lanzar:" in _l:
                _l = re.sub(r"\s*Lanzar:.*$", "", _l)
                _l = _sin_clausula_falsa(_l)
                _l += (" _(cuerpo entregado en " + destino
                       + " — no hace falta lanzar nada)_")
                _neutralizado = True
            elif _neutralizado and _RE_SOLO_QUERY.match(_l):
                # La query colgaba en la linea siguiente al `Lanzar:`.
                continue
            else:
                _l2 = _sin_clausula_falsa(_l)
                if _l2 != _l:
                    _l = _l2
            _out_l.append(_l)
    return "\n".join(_out_l)


def _group_contracts(contracts: list[dict]) -> tuple[dict[str, list[str]], list[str]]:
    """Agrupa chunks CONTRACT por fichero -> lista de firmas.

    Devuelve tambien los ficheros cuyo unico contrato es un ROUTES: no tienen
    firmas que listar, pero omitirlos los borraba de la seccion y el agente
    leia "firmas indexadas por fichero" sin notes.routes.ts, concluia que no
    estaba indexado y hacia `sed` al router.
    """
    por_fichero: dict[str, list[str]] = {}
    solo_rutas: list[str] = []
    for r in contracts:
        txt = r.get("text", "")
        if txt.startswith("ROUTES:"):
            rp = r.get("path", "")
            if rp and rp not in solo_rutas:
                solo_rutas.append(rp)
            continue
        # V11.9.84 — EL `[^\[]*` CORTABA EL TIPO. Ese patron existia para
        # parar antes del ` [src/server/x.ts]` final del chunk, pero para
        # tambien en el `[` de un array: `-> Tag[]` se publicaba como
        # `-> Tag`, y `Note { … tags: Tag[]; … }` se quedaba en `tags: Tag`
        # perdiendo el resto de la interfaz. Eso no es una firma incompleta,
        # es una FIRMA FALSA: `-> Tag` y `-> Tag[]` son contratos distintos, y
        # quien lea el primero escribe `const tag = findAll()` y rompe. El
        # indice tenia el tipo entero (`-> Tag[]`): se perdia solo al
        # renderizar la superficie.
        #
        # Ahora se quita el path del final —que va precedido de espacio y
        # lleva `/` o `.` dentro, cosa que un `[]` de array nunca tiene— y
        # luego se captura hasta el final sin cortar por caracter.
        _sin_path = _sin_sufijos(txt, r.get("path", "") or "")
        # V11.9.109 — EL PREFIJO ERA OBLIGATORIO Y PHP NO LO EMITE. La rama
        # PHP de `_extract_contract` devuelve `CONTRACT: store($input: array):
        # void [path]`, sin `Method `, asi que NINGUN contrato PHP casaba y la
        # superficie salia vacia para todo PHP: medido 0 de 400 en un proyecto Laravel,
        # con 2.049 contratos indexados. Se arregla en el LECTOR y no en el
        # emisor a proposito — asi vale para los indices ya construidos, sin
        # reindexar los cinco Laravel.
        m = re.match(r"CONTRACT:\s*(?:(?:Method|Function)\s+)?([\w$]+\(.*)$", _sin_path)
        if not m:
            # Interfaces: dan las props de un componente, que es lo que hace
            # falta para tocarlo sin abrirlo. Struct/Enum son lo mismo en Rust
            # (V11.9.112): sin ellos el lector los tiraba, y
            # `_simbolos_de_superficie` creia que el simbolo se llamaba "Struct".
            m = re.match(r"CONTRACT:\s*(?:Interface|Struct|Enum)\s+([\w$]+\s*\{.*)$", _sin_path)
        if not m:
            continue
        ruta = r.get("path", "") or "(sin path)"
        # El chunk acaba en " in <fichero>"; agrupamos por path, asi que
        # repetirlo en cada firma es ruido pagado en cada respuesta.
        firma = re.sub(r"\s+in\s+[\w.\-/]+$", "", " ".join(m.group(1).split()))
        por_fichero.setdefault(ruta, [])
        if firma not in por_fichero[ruta]:
            por_fichero[ruta].append(firma)
    return por_fichero, solo_rutas


async def _latest_branch(project: str) -> str | None:
    """Rama indexada mas recientemente de un proyecto."""
    loop = asyncio.get_running_loop()
    table = _get_table()

    def _branch() -> str | None:
        rows = (table.search().where(f"project = '{project}'")
                .limit(50000).select(["branch", "indexed_at"]).to_list())
        _latest: dict[str, str] = {}
        for r in rows:
            b = r.get("branch")
            if b:
                _latest[b] = max(_latest.get(b, ""), r.get("indexed_at", "") or "")
        return max(_latest, key=lambda b: _latest[b]) if _latest else None

    try:
        return await loop.run_in_executor(None, _branch)
    except Exception as _e:
        print(f"⚠️ [Rama] fallo: {_e}")
        return None


async def _index_header_stamp(project: str) -> dict:
    """Rama, fecha y tamaño del índice que se va a consultar.

    OJO CON EL NOMBRE. Nacio como `_index_stamp` en V11.9.59 y con eso
    SOBRESCRIBIA a la `_index_stamp(projects: list[str]) -> str` de mas
    arriba, que es otra cosa: el sello que invalida el cache de engram tras
    un novus-rag sync. Python no avisa de un homonimo a nivel de modulo, gana el
    ultimo. Consecuencias, vivas desde V11.9.59 hasta V11.9.62:
      - camino SINGLE: `search_novus_knowledge` con proyecto explicito
        reventaba siempre con "can only concatenate str (not coroutine) to
        str". Roto del todo, en produccion.
      - camino MULTI: `_index_stamp(projects)` devolvia una CORUTINA, que es
        truthy, asi que el tag quedaba "-idx-<coroutine object at 0x...>" con
        una direccion distinta en cada llamada: el cache de engram multi no
        acertaba jamas, en silencio.
    No salio antes porque `analyze_feature` (la ruta default) no pasa por el
    impl publico, y el unico test que lo tocaba mandaba una query sin keyword
    de intent que moria en el REJECT antes de llegar aqui.

    La cabecera de analyze_feature decía proyecto y versión, no rama ni
    fecha — y es justo el dato que convierte "no encuentro plantillas" en
    "claro, indexo main y eso vive en otra rama". El dato ya existía en
    list_indexed_projects(); acá solo se mueve a donde se lee.
    """
    loop = asyncio.get_running_loop()
    table = _get_table()
    _p = project.replace("'", "''")

    def _stamp() -> dict:
        rows = (table.search().where(f"project = '{_p}'")
                .limit(50000).select(["branch", "indexed_at"]).to_list())
        _latest: dict[str, str] = {}
        _n: dict[str, int] = {}
        for r in rows:
            b = r.get("branch")
            if not b:
                continue
            _latest[b] = max(_latest.get(b, ""), r.get("indexed_at", "") or "")
            _n[b] = _n.get(b, 0) + 1
        if not _latest:
            return {}
        b = max(_latest, key=lambda k: _latest[k])
        return {"branch": b, "indexed_at": (_latest[b] or "")[:10], "chunks": _n[b]}

    try:
        return await loop.run_in_executor(None, _stamp)
    except Exception as _e:
        print(f"⚠️ [Sello de índice] fallo: {_e}")
        return {}


# Palabras que no distinguen una feature de otra: si no aparecen en el índice
# no es noticia, y avisarlo sería el ruido que el modo silencioso evita.
_KW_GENERICAS = {
    "flow", "flujo", "system", "sistema", "feature", "funcionalidad", "module",
    "modulo", "módulo", "modules", "support", "soporte", "management", "gestion",
    "gestión", "handling", "logic", "logica", "lógica", "code", "codigo",
    "código", "data", "datos", "para", "with", "from", "that", "this", "the",
    "and", "del", "las", "los", "una", "uno", "por", "como", "donde", "sobre",
    "entre", "todo", "toda", "page", "pagina", "página", "view", "vista",
    "flows", "features", "part", "parte", "stuff", "cosas", "new", "nuevo",
    "nueva", "main", "core", "base", "full", "whole", "completo",
    # V11.9.73 — el vocabulario con el que se DESCRIBE un sistema, no con el
    # que se nombra. Un agente escribe "persistence layer of X" y `persistence`
    # no aparece como fichero ni simbolo en ningun proyecto normal: avisar de
    # que "no esta en el indice" es ruido que desacredita una respuesta buena.
    "persistence", "persistencia", "architecture", "arquitectura", "layer",
    "capa", "capas", "layers", "structure", "estructura", "implementation",
    "implementacion", "implementación", "integration", "integracion",
    "integración", "workflow", "pipeline", "process", "proceso", "procesos",
    "operation", "operacion", "operación", "behavior", "behaviour",
    "comportamiento", "mechanism", "mecanismo", "strategy", "estrategia",
    "pattern", "patron", "patrón", "design", "diseno", "diseño", "overview",
    "resumen", "detail", "detalles", "general", "overall", "related",
    "relacionado", "associated", "asociado", "usage", "uso", "setup",
    "configuracion", "configuración", "settings", "ajustes", "backend",
    "frontend", "client", "cliente", "server", "servidor", "app", "aplicacion",
    "aplicación", "project", "proyecto", "codebase", "repo", "repositorio",
}


# Como declara una ausencia el summarizer. No se busca "GAP" a secas: la
# seccion GAPS es legitima y util; lo que se desmiente es la frase que niega un
# simbolo CONCRETO del que la misma respuesta trae el cuerpo.
# Solo marcas INEQUIVOCAS de "esto no esta en el indice". Un "no existe" a
# secas no vale: la primera version marcaba "devuelve la nota actualizada o
# null si no existe", que es una condicion del codigo, no una negacion del
# indice. Un desmentido sobre una frase correcta es el mismo pecado que se
# esta arreglando, solo que en el otro sentido.
# Donde termina un bloque literal dentro de una seccion: el siguiente
# encabezado o separador. Sin esto se asumia que el bloque llega hasta el
# final y se tragaba la prosa que viniera detras.
_RE_FIN_BLOQUE = re.compile(r"\n(?:#{2,4} |---\s*$)", re.MULTILINE)


_RE_AUSENCIA = re.compile(
    r"NO_DATA|sin chunks?\b|"
    # V11.9.92 — `no aparece` TAMPOCO ES UNA NEGACION DEL INDICE por si solo.
    # Medido: "`findAll` también aplica `n.deleted_at IS NULL`, así que las
    # notas en papelera o archivadas no aparecen" —una frase sobre que FILAS
    # devuelve la query, correcta— se leyo como "no indexado" y se llevo
    # pegado "`deleted_at` SÍ está en el índice: 40 chunks". Mismo arreglo
    # que `sin evidencia` en esta misma ronda: la frase tiene que hablar del
    # indice para que una prueba del indice la contradiga.
    # El vocabulario de "esto habla del indice" incluye como lo nombra cada
    # seccion: ARCHITECTURE dice "no figura en ningún MEMBERS de comunidad",
    # que es una ausencia del grafo indexado tanto como "no esta en el
    # indice". Dejarlo fuera rompia un caso que test_contradicciones ya
    # cubria — y ese test estaba en lo cierto.
    r"no (?:aparecen?|figuran?)(?=[^.\n]{0,60}"
    r"(?:[ií]ndice|contexto|chunk|RAG|indexad|METHOD INDEX|CODE INDEX|"
    r"MEMBERS|comunidad|community|grafo))|"
    # V11.9.91 — `sin evidencia` A SECAS NO ES UNA NEGACION DEL INDICE.
    # Medido: la prosa decia "Sistema de toasts. Sin evidencia de disparo por
    # recordatorio" —una afirmacion sobre el comportamiento, verdadera— y el
    # guardian la leyo como "no indexado": cuatro desmentidos y, detras,
    # ~60 lineas de cuerpos de toasts en el apendice, mientras `fetchNotes`
    # —que la prosa cita como el unico enlace cliente→servidor del filtro—
    # se caia por presupuesto. Solo cuenta si la frase habla del indice.
    r"sin evidencia(?=[^.\n]{0,60}"
    r"(?:[ií]ndice|contexto|chunk|RAG|indexad|existencia))|"
    r"no (?:est[áa]|estan|est[áa]n) indexad|no indexad|"
    r"no (?:est[áa]|estan|est[áa]n) en (?:el|los|ning[úu]n|la)\s*"
    r"(?:[ií]ndice|contexto|chunk|METHOD INDEX|CODE INDEX|RAG)|"
    # Como ARCHITECTURE escribe sus GAPs, que es distinto de como los escribe
    # DEPENDENCIES: "no se confirma que incluyan remind_at. GAP", "requiere
    # nueva migracion". La primera version solo cubria DEPENDENCIES y por eso
    # dejo tres GAPs falsos en pie en la misma respuesta.
    r"no se confirma|sin confirmar|queda por confirmar|"
    r"no est[áa]n? confirmad|"
    r"requiere (?:una )?(?:nueva )?migraci|hay que (?:crear|anadir|añadir) "
    r"(?:la )?(?:columna|campo)|"
    # V11.9.81 — el modelo redacta la ausencia distinto en cada llamada, y el
    # desmentido dependia de acertar la frase: "sin simbolo en contexto",
    # "NO ENCONTRADO en contexto", "CUERPO NO DISPONIBLE" y "sin ocurrencias"
    # pasaban limpias mientras "no aparece" se marcaba. Un GAP falso sin
    # marcar hace que el agente reimplemente lo que ya existe.
    r"sin (?:ocurrencias|s[ií]mbolo|cuerpo|datos)\b|"
    r"no encontrad|no disponible|sin resultados",
    re.IGNORECASE)

# Una ausencia ACOTADA a un artefacto concreto puede ser cierta: `hasReminder`
# de verdad NO es una columna del DDL —es un parametro—, asi que desmentir esa
# linea seria el mismo pecado al reves. La prueba que tenemos ("existe en el
# indice", "su cuerpo vive en X") no contradice una negacion de ese tipo.
# Lo que precede a un nombre cuando la frase AFIRMA que existe. Si el nombre
# viene detras de uno de estos, la frase no lo esta negando — lo esta usando.
_RE_AFIRMATIVO = re.compile(
    # `no hay` lleva dentro el afirmativo `hay`: sin estos lookbehind, la
    # negacion mas comun del corpus se leia como afirmacion y el guardian
    # dejaba de marcar lo que si debia.
    r"(?<!no\s)(?<!ni\s)(?<!sin\s)"
    r"\b(?:s[óo]lo\s+existe|solo\s+hay|s[íi]\s+(?:existe|est[áa]|hay)|"
    r"existen?|hay|detecta|usa|llama\s+a|define|aplica|incluye|contiene|"
    r"trae|devuelve|implementa|expone|es\s+)\s*[^.;]{0,30}$",
    re.IGNORECASE)


# Como se llaman los tipos de chunk del indice. Aparecen en la prosa igual
# que un simbolo del proyecto y algunos llevan guion bajo, asi que colaban
# por el filtro de "parece un identificador".
_TIPOS_DE_CHUNK = {
    "DB_READ", "DB_SCHEMA", "DB_SCHEMA_ALTER", "DB_IMPACT", "CONTRACT",
    "ROUTES", "CODE", "DEPS", "FLOW", "ERROR_PATHS", "MEMBERS", "NO_DATA",
    "CONVENTIONS", "ARCH", "METHOD", "B_LOGIC",
}


# Una negacion CUALIFICADA no habla de si el simbolo esta indexado, sino de
# que no hay cierto ARTEFACTO suyo: un chunk de un tipo, un metodo con ese
# nombre, una ruta, o algo que haga X. Contra eso, "existe en el indice" no
# es una refutacion — solo lo es tener el cuerpo delante.
_RE_NEGACION_CUALIFICADA = re.compile(
    r"chunk\s+(?:CODE|CONTRACT|DEPS|ROUTES|de\s+ruta|de\s+c[óo]digo)|"
    r"\bque\s+(?:implement|haga|compare|dispare|llame|valide)|"
    r"\b(?:m[ée]todo|funci[óo]n|ruta|endpoint|handler)\s+(?:propio|suelto|"
    r"dedicado|con\s+ese\s+nombre|llamado)?|"
    r"no\s+confirmad|sin\s+confirmar|"
    # "sin evidencia de RENDER de recordatorio en contexto" habla del render,
    # no de si `NoteCard` esta indexado — y se llevaba "`NoteCard` SÍ está en
    # el índice: 33 chunks". Cualquier "sin evidencia de <algo>" es
    # cualificada, salvo cuando ese algo es la existencia misma.
    r"sin\s+evidencia\s+de\s+(?!su\s+existencia)\w+",
    re.IGNORECASE)

_RE_AUSENCIA_ACOTADA = re.compile(
    r"\bDDL\b|DB_IMPACT|\bcolumna\b|\btabla\b|\besquema\b|\bschema\b|"
    r"MEMBERS|\bcommunity\b|\bcomunidad\b",
    re.IGNORECASE)


async def _probar_en_indice(project: str, branch: str | None,
                            nombres: list[str],
                            include_docs: bool = False) -> dict[str, str]:
    """{nombre: donde vive} para los que SI estan en el indice.

    Segunda fuente de prueba, al lado del rescate de cuerpos. El rescate solo
    encuentra DECLARACIONES de funcion (`text LIKE '%nombre(%'`), asi que no
    podia probar un parametro como `hasReminder` —que esta en 3 chunks— ni una
    columna como `remind_at`. Para desmentir un "no existe" no hace falta el
    cuerpo: basta con senalar donde esta.

    Documentation chunks are excluded by default: a docs/*.md mention does not
    prove that code exists, and using it to "contradict" a code section is the
    exact failure this guards against. Callers that really want documentation
    must pass include_docs=True.
    """
    if not nombres or not branch:
        return {}
    loop = asyncio.get_running_loop()
    table = _get_table()
    _p = project.replace("'", "''")
    _b = branch.replace("'", "''")
    _sanos = [n for n in dict.fromkeys(nombres)
              if re.fullmatch(r"[A-Za-z_]\w{2,}", n)][:12]
    if not _sanos:
        return {}

    def _buscar() -> dict[str, str]:
        out: dict[str, str] = {}
        _doc_filter = "" if include_docs else f" AND {documentation_sql_exclusion()}"
        for _n in _sanos:
            _e = _n.replace("'", "''")
            try:
                filas = (table.search()
                         .where(f"project = '{_p}' AND branch = '{_b}' AND "
                                f"text LIKE '%{_e}%'{_doc_filter}")
                         .select(["path", "text", "type"]).limit(40).to_arrow().to_pylist())
            except Exception:
                continue
            if not include_docs:
                # The SQL predicate is the fast path; this keeps synthetic or
                # cached rows honest too.
                filas = filter_code_evidence(filas, True)
            filas = [r for r in filas if not (r.get('type') == 'conventions' and
                     re.search(r'\b' + re.escape(_n) + r'\s*:\s*NO_DATA', r.get('text', '')))]
            if not filas:
                continue
            _paths = list(dict.fromkeys(f.get("path", "") for f in filas if f.get("path")))
            if _paths:
                out[_n] = (f"{len(filas)} chunk(s) en "
                           + ", ".join(_paths[:3])
                           + ("…" if len(_paths) > 3 else ""))
        return out

    try:
        return await loop.run_in_executor(None, _buscar)
    except Exception as _e:
        print(f"⚠️ [Prueba en indice] fallo: {_e}")
        return {}


_RE_FIRMA = re.compile(r"(?:^|[^0-9A-Za-z_])([A-Za-z_]\w*)\s*\(([^)]*)\)")


def _params_de(firma: str, nombre: str) -> list[str] | None:
    """Parameter names with balanced parentheses, including TS decorators."""
    from rag_evidence import split_parameters
    match = re.search(r'\b' + re.escape(nombre) + r'\s*\(', firma)
    if not match:
        return None
    start = match.end()
    depth = 1
    for end in range(start, len(firma)):
        if firma[end] == '(':
            depth += 1
        elif firma[end] == ')':
            depth -= 1
            if depth == 0:
                raw = firma[start:end]
                raw = re.sub(r'@\w+(?:\([^\n]*?\))?\s*', '', raw)
                return [name for p in split_parameters(raw)
                        if (name := _nombre_de_parametro(p))]
    return None


def _nombre_de_parametro(_p: str) -> str:
    """El NOMBRE de un parametro, en cualquier notacion.

    V11.9.116 — se comparaba lo que hay antes de `:`, y con PHP eso no es el
    nombre: `$input: array` (como se indexaba) daba `$input` y `array $input`
    (el cuerpo literal) daba `array $input`. Resultado: "FIRMA INCOMPLETA" en
    cada metodo PHP con tipos, medido en un proyecto Laravel, que es un aviso falso — y un
    aviso falso gasta la credibilidad del verdadero. En PHP el nombre es la
    variable; en TS/JS/Python, lo que queda sin tipo, defecto ni modificadores
    (`private readonly repo: Repo` -> `repo`).
    """
    _p = _p.strip()
    _m = re.search(r"\$\w+", _p)
    if _m:
        return _m.group(0)
    _p = _p.split("=")[0].split(":")[0]
    _p = _p.lstrip(".").rstrip("?").strip()
    _trozos = _p.split()
    return _trozos[-1] if _trozos else ""


async def _firmas_reales(project: str, branch: str | None,
                         rutas: list[str]) -> dict[tuple[str, str], list[str]]:
    """{(path, simbolo): params reales} leidos de la PRIMERA linea del chunk code.

    Se consulta el indice a proposito, en vez de depender de que el cuerpo se
    haya rescatado: el rescate tiene presupuesto y el que no cabe se queda sin
    cotejar. Fue justo lo que paso — `findAll` quedo corregido y `fetchNotes`,
    con el mismo recorte, no, porque su cuerpo no entro en el presupuesto.
    """
    if not rutas or not branch:
        return {}
    loop = asyncio.get_running_loop()
    table = _get_table()
    _p = project.replace("'", "''")
    _b = branch.replace("'", "''")
    _rs = ", ".join("'" + r.replace("'", "''") + "'" for r in rutas[:12])

    def _buscar() -> dict[tuple[str, str], list[str]]:
        try:
            filas = (table.search()
                     .where(f"project = '{_p}' AND branch = '{_b}' AND "
                            f"type = 'code' AND path IN ({_rs})")
                     .select(["path", "text"]).limit(600).to_arrow().to_pylist())
        except (OSError, AttributeError, ValueError, RuntimeError) as _e:
            print(f"⚠️ [Firmas reales] fallo: {_e}")
            return {}
        out: dict[tuple[str, str], list[str]] = {}
        for _f in filas:
            _txt = _f.get("text") or ""
            # La cabecera `FILE: x (Line N)` va delante del cuerpo.
            _cuerpo = _txt.split("\n", 1)[1] if _txt.startswith("FILE:") else _txt
            # La firma puede ocupar varias lineas (un parametro por linea);
            # se toma hasta el primer `)` para no perderla por el salto.
            _cab = _cuerpo[:600]
            _firma = _cab
            _m = re.match(r"\s*(?:(?:private|public|protected|async|static|export|def|function|override)\s+)*([A-Za-z_]\w*)\s*\(", _firma)
            if not _m:
                continue
            _nom = _m.group(1)
            _ps = _params_de(_firma, _nom)
            if _ps is not None:
                out.setdefault((_f.get("path") or "", _nom), _ps)
        return out

    try:
        return await loop.run_in_executor(None, _buscar)
    except (OSError, AttributeError, ValueError, RuntimeError):
        return {}


def _reconcile_surface(texto: str, cuerpos: dict[str, dict],
                            reales: dict[tuple[str, str], list[str]] | None = None,
                            ) -> str:
    """Marca las firmas de la SUPERFICIE que el cuerpo literal desmiente.

    La superficie sale de los chunks `contract` y el cuerpo del chunk `code`:
    son dos extracciones distintas del mismo fichero, y pueden discrepar. Lo
    hacian — el extractor de contratos recortaba a 5 parametros SIN MARCA, asi
    que `findAll` se publicaba con 5 de sus 6 y se perdia justo
    `hasReminder`. Una firma a medias que parece entera hace escribir una
    llamada que no compila, y el cuerpo que la desmiente vive en otra seccion.

    Esto corrige la respuesta SIN reindexar, y sigue valiendo despues: si las
    dos extracciones vuelven a discrepar por otro motivo, se ve.
    """
    # Hay DOS fuentes: los cuerpos rescatados y las firmas pedidas al indice.
    # Salir con `if not cuerpos` dejaba sin cotejar justo el caso que motivo la
    # segunda fuente — un simbolo cuyo cuerpo no cupo en el presupuesto.
    if not cuerpos and not reales:
        return texto
    salida, fichero = [], ""
    for linea in texto.split("\n"):
        _m_fic = re.match(r"^ {2}(\S+\.\w+)\s*$", linea)
        if _m_fic:
            fichero = _m_fic.group(1)
            salida.append(linea)
            continue
        _m_sig = re.match(r"^ {6}([A-Za-z_]\w*)\s*\(", linea)
        if not _m_sig:
            salida.append(linea)
            continue
        _nom = _m_sig.group(1)
        _cuerpo = cuerpos.get(_nom)
        # Solo si el cuerpo literal es del MISMO fichero: un homonimo tiene
        # otra firma con todo el derecho.
        _real = None
        if _cuerpo and (_cuerpo.get("path") or "").endswith(fichero):
            _real = _params_de((_cuerpo.get("text") or "").split("\n", 1)[0], _nom)
        if _real is None and reales:
            _real = reales.get((fichero, _nom))
        if _real is None:
            salida.append(linea)
            continue
        _pub = _params_de(linea, _nom)
        if _pub is not None and _real != _pub:
            linea = _pegar_marca(
                linea,
                f"⚠️ **[FIRMA INCOMPLETA — la real, del cuerpo literal: "
                f"`{_nom}({', '.join(_real)})`]**")
        salida.append(linea)
    return "\n".join(salida)


# Un puntero al cuerpo literal: `[CUERPO LITERAL → path:123, código en …]`.
_RE_PUNTERO = re.compile(
    r"\[CUERPO LITERAL → ([^\]\n]+?):(\d+), código en ([^\]\n]+)\]")


def _simbolos_apuntados(texto: str) -> list[str]:
    """Simbolos a los que la respuesta PROMETE un cuerpo literal.

    El marcador lo coloca `_body_to_pointer`, pero el modelo tambien lo imita
    —lo ve en las instrucciones— y escribe sus propias viñetas con el. Si el
    simbolo esta en el indice, mas vale rescatar su cuerpo y cumplir la
    promesa que descartar el puntero.
    """
    fuera = []
    for _m in _RE_PUNTERO.finditer(texto):
        _ini = texto.rfind("\n", 0, _m.start()) + 1
        for _s in re.findall(r"`([A-Za-z_]\w{2,})`", texto[_ini:_m.start()]):
            if _s not in fuera:
                fuera.append(_s)
    return fuera[:8]


def _validar_punteros(texto: str, usados: dict[str, dict],
                      fantasmas: set[str] | None = None) -> str:
    """Descarta los punteros que no apuntan a un literal de esta respuesta.

    Es el peor fallo posible de este sistema y el que el contrato entero
    existe para evitar: un `path:line` con pinta de dato duro que lleva a OTRO
    codigo. Medido por el usuario — SNIPPETS escribio
    "`filter`: [CUERPO LITERAL → notes.repo.ts:335]" y la 335 es
    `setReminder`. Ningun chunk del indice declara `filter`, asi que el
    puntero no lo puso el codigo: lo invento el modelo copiando el formato y
    una linea que habia visto. Quien lo sigue se lleva el cuerpo equivocado
    creyendo que es el suyo.

    Un hueco declarado es recuperable; un puntero falso no, porque no se
    anuncia. Asi que lo que no esta respaldado se marca como tal.
    """
    if not _RE_PUNTERO.search(texto):
        return texto
    _validos = {(_r.get("path", ""), str(_r.get("line", "")))
                for _r in usados.values()}

    def _sub(_m: re.Match) -> str:
        # V11.9.90 — DE QUIEN es el puntero, no solo si el par existe. Medido
        # por el usuario: "**5. setReminder** — [CUERPO LITERAL →
        # validation.ts:7]" (es `validateRemindAt`) y "**6. findAll** —
        # [CUERPO LITERAL → notes.repo.ts:335]" (es `setReminder`). Los dos
        # pares EXISTEN en esta respuesta, cada uno como cuerpo de otro
        # simbolo, asi que la validacion por par los dejaba pasar: el agente
        # va, lee, y se trae el metodo equivocado creyendo que es el suyo.
        # Con el simbolo delante no hay que descartar nada — se corrige, que
        # el path:line bueno lo tenemos literal del indice.
        _linea = texto[texto.rfind("\n", 0, _m.start()) + 1:_m.start()]
        _duenos = [_s for _s in re.findall(r"[A-Za-z_]\w{2,}", _linea)
                   if _s in usados]
        if _duenos:
            _r = usados[_duenos[-1]]
            _bueno = (_r.get("path", ""), str(_r.get("line", "")))
            if _bueno != (_m.group(1), _m.group(2)) and all(_bueno):
                return (f"[CUERPO LITERAL → {_bueno[0]}:{_bueno[1]}, código en "
                        f"📎 CUERPOS LITERALES — ✅ CORREGIDO: la respuesta "
                        f"apuntaba a {_m.group(1)}:{_m.group(2)}, que es el "
                        f"cuerpo de otro símbolo]")
            return _m.group(0)
        # V11.9.91 — un simbolo NOMBRADO que no es de esta respuesta invalida
        # el puntero, aunque el par exista. Medido: "- `filter`: [CUERPO
        # LITERAL → src/server/notes.repo.ts:335]" — la :335 es `setReminder`,
        # y el cuerpo del filtro es `findAll` @ :7, que iba correcto en el
        # apendice. Ningun chunk declara `filter`, asi que el puntero lo
        # copio el modelo de otra linea: el par existe, pero es de otro. Con
        # el par a secas pasaba la validacion, que es el agujero de siempre
        # visto desde el otro lado.
        # V11.9.92 — el nombre puede venir con su llamada dentro de los
        # backticks. Medido: la linea era "- `filter(...)` [CUERPO LITERAL →
        # validation.ts:7]" y el patron exigia `nombre` a secas, asi que no
        # reconocia a `filter`, se caia al test por par, el par existia
        # —era el cuerpo de `validateRemindAt`— y el puntero cruzado pasaba
        # otra vez. Mismo bug de la ronda anterior, salvado por un parentesis.
        _nombrados = re.findall(r"`([A-Za-z_]\w{2,})\s*(?:\([^`]*\))?`", _linea)
        if _nombrados and not any(_s in usados for _s in _nombrados):
            # V11.9.97 — SI EL SIMBOLO NO EXISTE, NO HAY QUERY QUE PEDIR.
            # `filter` lleva seis rondas apareciendo: el modelo lo inventa a
            # partir de la palabra "filtro" de la consulta, y nosotros le
            # dabamos trato de simbolo real — su bullet y su
            # `Lanzar: body of filter`, una query que no devolvera nada
            # jamas. Arreglar el puntero no bastaba: el problema era tratar
            # un nombre inventado como si existiera. Si el indice no lo
            # declara en ningun sitio, se dice eso.
            if _nombrados[-1] in (fantasmas or set()):
                return (f"[SÍMBOLO INEXISTENTE — `{_nombrados[-1]}` no lo "
                        "declara ningún chunk de este proyecto: lo nombró el "
                        "modelo, probablemente a partir de la consulta. No "
                        "hay nada que pedir; el puntero apuntaba a "
                        f"{_m.group(1)}:{_m.group(2)}, que es de otro símbolo]")
            return ("[PUNTERO DESCARTADO — apuntaba a "
                    f"{_m.group(1)}:{_m.group(2)}, que es el cuerpo de otro "
                    f"símbolo, no de `{_nombrados[-1]}`. Lanzar: "
                    "search_novus_knowledge(\"body of "
                    f"{_nombrados[-1]}\", type_filter=\"code\")]")
        if (_m.group(1), _m.group(2)) in _validos:
            return _m.group(0)
        return ("[PUNTERO DESCARTADO — apuntaba a "
                f"{_m.group(1)}:{_m.group(2)}, que no es el cuerpo de este "
                "símbolo. Lanzar: search_novus_knowledge(\"body of <símbolo>\", "
                "type_filter=\"code\")]")

    return _RE_PUNTERO.sub(_sub, texto)


# El ENCABEZADO del bloque de literales, no una mencion cualquiera.
# Titulos de los bloques literales. UNA sola fuente: son a la vez lo que se
# emite y lo que el deduplicador de `analyze_feature` busca para no repetirlos.
# Escribirlos dos veces fue el bug de V11.9.85 (el bloque salio 3 veces).
_CAB_ESQUEMA = "### 🗄️ ESQUEMA, ESCRITURAS Y LECTURAS"
_CAB_RUTAS = "### 🛣️ RUTAS EN ORDEN DE DECLARACIÓN"
_CAB_SUPERFICIE = "### 🔏 SUPERFICIE DE LOS FICHEROS"


_RE_CAB_LITERALES = re.compile(r"\s*#{2,4}\s*.{0,4}\s*CUERPOS LITERALES")


# PRESUPUESTO DE LA RESPUESTA. Medido en un proyecto React de prueba V11.9.88: 54 KB, por encima
# del limite de resultado de tool del cliente, que la trunca por el final —
# donde viven justo los CUERPOS LITERALES. Un plan escrito con una respuesta
# truncada se parece a uno escrito sin RAG: no dice nada falso, le faltan
# huecos (la papelera, el `WHERE deleted_at IS NULL`, `validateRemindAt`).
# Mejor 30 KB honestos que 54 KB que nadie abre. Lo que no cabe se declara,
# con la query para pedirlo: un agente que sabe que le falta algo lo pide;
# uno al que le cortaron la cola sigue como si la respuesta estuviese entera.
# 40 KB, decisión del usuario tras ver el reparto: "mantén los 40 KB con
# recortes declarados; no fuerces 30 a costa de esquema o rutas". Forzar 30
# costaba un bloque entero, y lo que había que arreglar era el REPARTO.
_TOPE_ANALYZE = 40_000
# Lo que se reserva para la prosa + los bloques: por debajo de esto no se
# recorta nada de los cuerpos, porque el problema no son ellos.
_MIN_CUERPOS = 8_000
# Topes por bloque literal. Medido tras filtrar por foco en un proyecto React de prueba: la prosa
# son 17 KB, los cuerpos 9 KB y los cuatro bloques 22 KB — el tope se
# incumplía con los bloques solos. El orden de concesión es: la prosa no se
# toca (es la respuesta), los cuerpos tienen reserva (son lo que el agente no
# puede deducir), y los bloques se recortan por líneas DECLARANDO lo que falta.
_TOPES_BLOQUE = {
    # El remedio tiene que pedir el tipo que falta: lo cortado son sobre todo
    # LECTURAS (DB_READ) y el texto mandaba a `db_impact`, que son DDL y
    # escrituras. Una query que no devuelve lo que falta es un callejon.
    "esquema": (4_500, ('search_novus_knowledge("tables reads of <tabla>", '
                        'type_filter="db_impact") para las lecturas, o '
                        '"schema of <tabla>" con type_filter="db_impact" '
                        'para DDL y escrituras')),
    "rutas": (6_000, ('search_novus_knowledge("paths of <fichero>", '
                      'type_filter="routes")')),
    "superficie": (4_500, ('search_novus_knowledge("surface of <fichero>", '
                           'type_filter="contract")')),
}
_RE_SUP_FICHERO = re.compile(r"^ {2}(\S+\.\w+)\s*$")


def _recortar_bloque(bloque: str, tope: int, pedir: str) -> str:
    """Un bloque literal recortado por líneas, diciendo cuántas faltan y cómo
    pedirlas.

    Recortar en silencio es el fallo que esto arregla en el otro extremo: el
    cliente trunca por el final y el agente no se entera. Un bloque que dice
    "faltan 31 líneas, Lanzar: …" le da al agente la misma información que
    tener las 31 líneas, al precio de una.
    """
    if len(bloque) <= tope:
        return bloque
    _lineas = bloque.split("\n")
    # Una nota de recorte YA declarada (la del filtro por foco) es de lo
    # ultimo del bloque, y este corte va por el final: si se la lleva, el
    # agente pierde justo el aviso de que hay mas. Se saca y se re-pega.
    _notas_previas: list[str] = []
    while _lineas and (not _lineas[-1].strip()
                       or _lineas[-1].lstrip().startswith("_")):
        _notas_previas.insert(0, _lineas.pop())
    # La cabecera (titulo + nota en cursiva) va entera: sin ella el bloque no
    # se sabe leer.
    _cab, _resto = _lineas[:3], _lineas[3:]
    # V11.9.110 — la nota de recorte y las notas previas CUENTAN para el tope.
    # Sin esto el bloque devuelto se pasaba del tope que se le dio por los
    # ~300 chars de la propia nota, una vez por bloque: con tres bloques la
    # respuesta acababa ~900 chars por encima del presupuesto. Pequeño, pero
    # el tope existe justo para no depender de un margen de cortesia.
    _coste_notas = len(
        f"\n  _… 0000 líneas más de este bloque, omitidas por "
        f"presupuesto de tamaño (la respuesta entera no cabe en un "
        f"resultado de tool). Están en el índice. Lanzar: {pedir}._"
    ) + sum(len(_n) + 1 for _n in _notas_previas)
    _tope_util = max(200, tope - _coste_notas)
    _out, _gastado = [], sum(len(_l) + 1 for _l in _cab)
    for _l in _resto:
        if _gastado + len(_l) + 1 > _tope_util:
            break
        _gastado += len(_l) + 1
        _out.append(_l)
    _fuera = len(_resto) - len(_out)
    if not _fuera:
        return bloque
    return ("\n".join(_cab + _out).rstrip()
            + f"\n  _… {_fuera} líneas más de este bloque, omitidas por "
              f"presupuesto de tamaño (la respuesta entera no cabe en un "
              f"resultado de tool). Están en el índice. Lanzar: {pedir}._"
            + ("\n" + "\n".join(_notas_previas).rstrip()
               if any(_n.strip() for _n in _notas_previas) else ""))


# V11.9.110 — EL PRESUPUESTO LLEGA A LA QUERY SINGLE. `analyze_feature` filtra
# y recorta sus bloques literales desde V11.9.88; `search_novus_knowledge`
# concatenaba los suyos en crudo. En un proyecto pequeño no se nota; medido en
# un monorepo grande (122.050 chunks) la respuesta salia a 99 KB en una
# query de arquitectura y a 120 KB en `surface of <fichero>` — por encima del
# limite de resultado de tool del cliente, que la vuelca a un fichero. El
# agente acaba grepeando ESE fichero, que es exactamente lo que el RAG existe
# para evitar. El reparto del tope manda sobre los topes por conteo: 48
# ficheros x 30 simbolos son 4 KB en un proyecto React de prueba y 107 KB aqui.
# Que bloque se queda con lo que sobra del tope depende de la intencion: en
# una query `type_filter="contract"` la superficie NO es un anexo, es la
# respuesta, y darle los 4,5 KB de anexo la dejaria inservible.
_BLOQUE_PREFERIDO = {
    "snippets": "superficie",
    "architecture": "superficie",
    "urls": "rutas",
    "tables": "esquema",
}


def _aviso_al_limite(tam: int) -> str:
    """El aviso va en la PRIMERA linea, porque el cliente trunca por el final.

    Un aviso al final de una respuesta truncada no lo lee nadie: se lo lleva
    el mismo corte que anuncia.
    """
    return (f"⚠️ **RESPUESTA AL LÍMITE DE TAMAÑO** ({tam // 1000} KB sobre un "
            f"tope de {_TOPE_ANALYZE // 1000} KB). Si no ves el último bloque "
            "de la respuesta, tu cliente la ha truncado: lo que falta son "
            "bloques literales del índice, no prosa. Pedilos con "
            "search_novus_knowledge(\"surface of <fichero>\", "
            "type_filter=\"contract\") antes de escribir un plan.\n\n")


def _paths_de_superficie(bloque: str) -> set[str]:
    """Los paths que el bloque de superficie lista, uno por grupo."""
    _out = set()
    for _l in bloque.split("\n"):
        _m = _RE_SUP_FICHERO.match(_l)
        if _m:
            _out.add(_m.group(1))
    return _out


def _foco_de_paths(textos: list[str], availables: set[str]) -> set[str]:
    """Los paths de `availables` que alguno de los textos nombra.

    Dos formas, porque las dos aparecen: el path entero (lo que escribe el
    summarizer, `server/src/services/board-auth.ts`) y el basename suelto
    (lo que escribe el humano en la query, `board-auth.ts`). Resolver aqui el
    basename deja `_filtrar_superficie` intacto —lo usa `analyze_feature` y
    tiene tests— y arregla el caso que mas duele: `surface of <fichero>` es
    la query que el propio RAG te dice que lances, y devolvia la superficie
    de 46 ficheros en vez de la del que preguntaste.
    """
    if not availables:
        return set()
    _texto = " ".join(textos)
    _nombrados = {_p.strip("`,.()|\"'") for _p in _RE_PATH_IN_TEXT.findall(_texto)}
    if not _nombrados:
        return set()
    _basenames = {_n for _n in _nombrados if "/" not in _n}
    _foco = {_d for _d in availables if _d in _nombrados}
    if _basenames:
        _foco |= {_d for _d in availables
                  if _d.rsplit("/", 1)[-1] in _basenames}
    return _foco


def _presupuesto_single(fijo: str, bloques: dict[str, str], query: str,
                        intent: str | None,
                        tope: int = _TOPE_ANALYZE) -> str:
    """Arma la respuesta single sin pasarse del limite del cliente.

    `fijo` es la cabecera + la prosa + los cuerpos literales: no se toca, es
    la respuesta. Los tres bloques literales (esquema, rutas, superficie) se
    enfocan primero —la superficie de los ficheros que nadie nombra se
    colapsa a su path— y despues se recortan por lineas DECLARANDO lo que
    falta y con que query pedirlo. Recortar diciendolo y truncar en silencio
    no son lo mismo: un agente que sabe que le falta algo lo pide.
    """
    _orden = ("esquema", "rutas", "superficie")
    _vivos = [_k for _k in _orden if bloques.get(_k)]
    if len(fijo) + sum(len(bloques[_k]) for _k in _vivos) <= tope:
        return fijo + "".join(bloques[_k] for _k in _vivos)

    bloques = dict(bloques)
    _sup = bloques.get("superficie", "")
    if _sup:
        _paths = _paths_de_superficie(_sup)
        _foco = _foco_de_paths([query, fijo], _paths)
        # Enfocar solo si el foco deja fuera algo Y no lo deja todo fuera:
        # un foco vacio no es "ningun fichero interesa", es "no se nombro
        # ninguno", y ahi la superficie entera es la mejor respuesta.
        if _foco and len(_foco) < len(_paths):
            bloques["superficie"] = _filtrar_superficie(_sup, _foco)

    _resto = tope - len(fijo)
    _topes = {_k: _TOPES_BLOQUE[_k][0] for _k in _vivos}
    _sobra = _resto - sum(min(len(bloques[_k]), _topes[_k]) for _k in _vivos)
    if _sobra > 0:
        _pref = _BLOQUE_PREFERIDO.get(intent or "", "superficie")
        if _pref not in _topes:
            _pref = _vivos[-1]
        _topes[_pref] += _sobra
    return fijo + "".join(
        _recortar_bloque(bloques[_k], _topes[_k], _TOPES_BLOQUE[_k][1])
        for _k in _vivos)


# ---------------------------------------------------------------------------
# Presupuesto DURO de analyze_feature. Los topes por bloque de arriba reparten
# la prosa y los anexos, pero no garantizan que la respuesta ENTERA quepa: si
# la prosa sola ya pasa del tope (medido en SonarAutomation: 49 KB con tope de
# 40 KB), el aviso se añadía después y el cliente truncaba el bloque
# `### 📎 CUERPOS LITERALES` a mitad. Aquí se aplica el presupuesto ANTES de
# entregar: prosa y secciones secundarias primero, superficie después, y los
# cuerpos literales como UNIDADES ENTERAS — o entran completos o se omiten
# enteros y se listan con su query. Nunca se corta un cuerpo a la mitad.
# ---------------------------------------------------------------------------
_MARCA_CUERPOS_LIT = "\n### 📎 CUERPOS LITERALES"
_RE_UNIDAD_CUERPO = re.compile(r"(?m)^`([^`\n]+)` @ `([^`\n]+):(\d+)`")
_RE_OMITIDO_CUERPO = re.compile(r"(?m)^\s*`([^`\n]+)` @ `([^`\n]+):(\d+)`\s*$")
_SECCIONES_SECUNDARIAS = (
    "## 🧠 BUSINESS RULES",
    "## 📐 CONVENTIONS",
    "## 🔗 DEPENDENCIES",
    "## 🔍 ARCHIVOS Y RUTAS",
    "## 🗄️ TABLAS DB Y ESQUEMA",
)
_CABS_BLOQUES_LIT = (_CAB_ESQUEMA, _CAB_RUTAS, _CAB_SUPERFICIE)
# Margen para el aviso de límite, que se antepone y también cuenta.
_MARGEN_AVISO_ANALYZE = 700


def _partir_cuerpos_literales(texto: str):
    """(prefijo, intro, unidades, cola) del bloque 📎, o None si no lo hay.

    Cada unidad es un cuerpo completo: cabecera `` `símbolo` @ `path:line` ``
    más su fence. Es la unidad que el presupuesto puede omitir; nunca se parte.
    """
    _i = texto.find(_MARCA_CUERPOS_LIT)
    if _i == -1:
        return None
    _prefijo = texto[:_i]
    _prefijo = _prefijo.removesuffix("\n\n---")
    _prefijo = _prefijo.rstrip("\n")
    _sec = texto[_i + 1:]
    _m = _RE_UNIDAD_CUERPO.search(_sec)
    if not _m:
        return (_prefijo, _sec.rstrip("\n"), [], "")
    _intro = _sec[:_m.start()]
    _resto = _sec[_m.start():]
    _mc = re.search(r"(?m)^_\*\*\d+ cuerpos omitidos", _resto)
    _cola = ""
    if _mc:
        _cola = _resto[_mc.start():]
        _resto = _resto[:_mc.start()]
    _unidades = [u.strip("\n") for u in
                 re.split(r"(?m)(?=^`[^`\n]+` @ `[^`\n]+:\d+`)", _resto)
                 if u.strip()]
    return (_prefijo, _intro.rstrip("\n"), _unidades, _cola.rstrip("\n"))


def _unir_cuerpos_literales(intro: str, unidades: list[str], cola: str) -> str:
    _t = intro
    if unidades:
        _t += "\n\n" + "\n\n".join(unidades)
    if cola.strip():
        _t += "\n\n" + cola.strip("\n")
    return _t


def _recortar_prosa_analyze(sec: str, permitido: int) -> str:
    """Recorta una sección de prosa en frontera de línea, declarándolo."""
    _nota = ("\n\n_… resto de esta sección omitido por presupuesto de tamaño "
             "(la respuesta entera no cabe en un resultado de tool). Pedirla "
             "acotada con search_novus_knowledge(\"<intent> of <símbolo>\")._")
    if permitido <= len(_nota) + 60:
        return _nota.lstrip("\n")
    _cab, _sep, _resto = sec.partition("\n")
    _tope_resto = permitido - len(_cab) - len(_nota) - 1
    if _tope_resto < 80:
        return _nota.lstrip("\n")
    _corte = _resto.rfind("\n", 0, _tope_resto)
    if _corte < 60:
        _corte = _tope_resto
    return _cab + "\n" + _resto[:_corte].rstrip() + _nota


def _es_seccion_secundaria(sec: str) -> bool:
    _s = sec.lstrip()
    return any(_s.startswith(_h) for _h in _SECCIONES_SECUNDARIAS)


def _es_bloque_literal(sec: str) -> bool:
    _s = sec.lstrip()
    return any(_s.startswith(_h) for _h in _CABS_BLOQUES_LIT)


def _ajustar_analyze_a_tope(texto: str, tope: int = _TOPE_ANALYZE,
                            avisar: bool = True) -> str:
    """Deja la respuesta de analyze_feature en <= `tope`, sin partir cuerpos.

    Orden de concesión: (1) prosa y secciones secundarias, (2) superficie,
    (3) cuerpos literales ENTEROS, empezando por el último. Lo omitido se
    declara con `path:line` y la query que lo trae. `avisar=False` se usa para
    el recorte intermedio (antes de añadir los cuerpos), donde un aviso de
    "respuesta al límite" todavía sería falso.
    """
    if len(texto) <= tope:
        return texto

    _partido = _partir_cuerpos_literales(texto)
    if _partido:
        _prefijo, _intro, _unidades, _cola = _partido
    else:
        _prefijo, _intro, _unidades, _cola = texto, "", [], ""

    _secciones = _prefijo.split("\n\n---\n\n") if _prefijo.strip() else []
    _trim = False
    _limite = tope - (_MARGEN_AVISO_ANALYZE if avisar else 0)

    def _cuerpo() -> str | None:
        if _partido is None:
            return None
        return _unir_cuerpos_literales(_intro, _unidades, _cola)

    def _total() -> int:
        _t = "\n\n---\n\n".join(_secciones)
        _c = _cuerpo()
        if _c is not None:
            _t += ("\n\n---\n\n" if _t else "") + _c
        return len(_t)

    def _exceso() -> int:
        return _total() - _limite

    # (1) Prosa: secundarias primero, luego las primarias (architecture,
    # snippets). Se recorta la sección más grande en cada vuelta, siempre en
    # frontera de línea.
    for _solo_secundarias in (True, False):
        _agotadas: set[int] = set()
        while _exceso() > 0:
            _cands = [j for j, _s in enumerate(_secciones)
                      if j not in _agotadas
                      and not _es_bloque_literal(_s)
                      and (_es_seccion_secundaria(_s) if _solo_secundarias
                           else not _es_seccion_secundaria(_s))]
            if not _cands:
                break
            _cands.sort(key=lambda j: -len(_secciones[j]))
            _j = _cands[0]
            _actual = len(_secciones[_j])
            _permitido = max(0, _actual - _exceso() - 100)
            _nueva = _recortar_prosa_analyze(_secciones[_j], _permitido)
            if len(_nueva) >= _actual:
                _agotadas.add(_j)
                continue
            _trim = True
            _secciones[_j] = _nueva
            if len(_nueva) <= len(_recortar_prosa_analyze("x", 0)) + 5:
                _agotadas.add(_j)

    # (2) Superficie: el anexo que primero se sacrifica. Si ni recortada
    # cabe, se omite entera — nunca queda una promesa sin bloque.
    for _cab in (_CABS_BLOQUES_LIT[2], _CABS_BLOQUES_LIT[0], _CABS_BLOQUES_LIT[1]):
        if _exceso() <= 0:
            break
        _j = next((j for j, _s in enumerate(_secciones)
                   if _s.lstrip().startswith(_cab)), None)
        if _j is None:
            continue
        _clave = {_CABS_BLOQUES_LIT[0]: "esquema",
                  _CABS_BLOQUES_LIT[1]: "rutas",
                  _CABS_BLOQUES_LIT[2]: "superficie"}[_cab]
        _tope_b, _pedir_b = _TOPES_BLOQUE[_clave]
        _nuevo_tope = len(_secciones[_j]) - _exceso() - 60
        if _nuevo_tope < 400:
            _secciones[_j] = (f"{_cab}\n_Bloque omitido entero por presupuesto "
                              f"de tamaño. Lanzar: {_pedir_b}._")
        else:
            _secciones[_j] = _recortar_bloque(_secciones[_j], _nuevo_tope, _pedir_b)
        _trim = True

    # (3) Cuerpos literales, de atrás hacia delante y ENTEROS. Cada uno que
    # sale pasa al manifiesto con su símbolo, su path:line y su query; sus
    # punteros se degradan para que nadie crea que el cuerpo va adjunto.
    _nuevos_omitidos: list[tuple[str, str, str]] = []
    while _exceso() > 0 and _unidades:
        _m = _RE_UNIDAD_CUERPO.match(_unidades[-1])
        if _m:
            _nuevos_omitidos.insert(0, (_m.group(1), _m.group(2), _m.group(3)))
        _unidades.pop()
        _trim = True
    if _nuevos_omitidos:
        _previos = [(m.group(1), m.group(2), m.group(3))
                    for m in _RE_OMITIDO_CUERPO.finditer(_cola or "")]
        _todos = _previos + [o for o in _nuevos_omitidos if o not in _previos]
        _cola = ("_**" + str(len(_todos)) + " cuerpos omitidos por presupuesto** "
                 "(la respuesta completa no cabe en un resultado de tool; se "
                 "priorizó por cercanía a la consulta). Están indexados y su "
                 "path:line es real — pedirlos con search_novus_knowledge("
                 "\"body of <símbolo>\", type_filter=\"code\"):_\n"
                 + "\n".join(f"  `{_s}` @ `{_p}:{_l}`" for _s, _p, _l in _todos))

    # (4) Último recurso: todavía por encima. Se sacrifican secciones enteras
    # desde el final (sin tocar fences) hasta que quepa.
    while _exceso() > 0 and _secciones:
        _j = max(range(len(_secciones)), key=lambda j: len(_secciones[j]))
        _nueva = _recortar_prosa_analyze(_secciones[_j], 0)
        if len(_nueva) < len(_secciones[_j]):
            _secciones[_j] = _nueva
        elif len(_secciones) > 1:
            _secciones.pop(_j)
        else:
            break
        _trim = True

    _salida = "\n\n---\n\n".join(_secciones)
    _c = _cuerpo()
    if _c is not None:
        _salida += ("\n\n---\n\n" if _salida else "") + _c

    if _nuevos_omitidos:
        _salida = _degradar_punteros_omitidos(_salida, _nuevos_omitidos)
        _salida = _sanear_promesas(_salida)

    if _trim and len(_salida) > tope:
        # Corte de seguridad en frontera de línea, fuera de fences.
        _corte = _salida.rfind("\n", 0, tope - 80)
        if _corte > 0:
            _salida = _salida[:_corte].rstrip() + "\n"

    if avisar and _trim:
        _mcp_log(f"ANALYZE_TOPE recortado_a={len(_salida)} tope={tope} "
                 f"cuerpos_omitidos={len(_nuevos_omitidos)}")
        _aviso = _aviso_al_limite(len(_salida))
        _sobra = len(_aviso) + len(_salida) - tope
        if _sobra > 0 and _salida:
            _corte = _salida.rfind("\n", 0, max(1, len(_salida) - _sobra - 40))
            if _corte > 0:
                _salida = _salida[:_corte].rstrip() + "\n"
        _salida = _aviso + _salida
    return _salida


def _filtrar_superficie(bloque: str, foco: set[str]) -> str:
    """La superficie de los ficheros que la respuesta NO nombra se colapsa a
    su path.

    El bloque trae las firmas completas de hasta 40 ficheros y casi ninguno
    toca la feature que se preguntó: en la corrida medida eran la mayor parte
    del peso de 54 KB. El path se queda —cuesta 40 chars y es la diferencia
    entre "existe y su superficie está indexada" y un `find`—, las firmas se
    piden por query. Filtrar no es tirar: es cambiar 300 chars por un puntero.
    """
    if not foco:
        return bloque
    _lineas = bloque.split("\n")
    _out: list[str] = []
    # Los ficheros en FOCO van delante, y los colapsados detrás. Importa
    # porque despues de este filtro viene el tope de tamano, que corta por el
    # final: con el orden original, las 40 firmas de `notes.repo.ts` gastaban
    # el bloque y el corte se llevaba las de `NoteCard.tsx` —con ellas
    # `isReminderOverdue`, el derivado que la propia respuesta nombra—.
    # Lo que se recorte, que sean los paths sueltos, que valen una linea.
    _cola_colapsada: list[str] = []
    _colapsados: list[str] = []
    _dentro_de_descartado = False
    for _l in _lineas:
        _m = _RE_SUP_FICHERO.match(_l)
        if _m:
            _dentro_de_descartado = _m.group(1) not in foco
            if _dentro_de_descartado:
                _colapsados.append(_m.group(1))
                _cola_colapsada.append(_l)
            else:
                _out.append(_l)
            continue
        # Solo las firmas de un fichero descartado se van. Cualquier otra
        # linea cierra el grupo: la nota de corte ("… +12 ficheros") lista
        # sus paths con la misma sangria de 6 espacios que una firma, y
        # tratarla como parte del ultimo grupo la borraba cuando ese ultimo
        # grupo caia fuera del foco — justo los paths que el bloque emite
        # para que no haga falta un `find`.
        if not _l.startswith("      "):
            _dentro_de_descartado = False
        elif _dentro_de_descartado:
            continue
        _out.append(_l)
    if not _colapsados:
        return bloque
    return ("\n".join(_out + _cola_colapsada).rstrip()
            + f"\n\n  _Firmas completas solo de los ficheros que esta respuesta "
              f"nombra. De los otros {len(_colapsados)} va el path (su superficie "
              f"está indexada): pedirlas con "
              f"search_novus_knowledge(\"surface of <fichero>\", "
              f"type_filter=\"contract\")._")


def _degradar_punteros_omitidos(texto: str,
                                omitidos: list[tuple[str, str, str]]) -> str:
    """Todo puntero a un cuerpo que el presupuesto dejó fuera pasa a la forma
    que SÍ se puede seguir.

    Es el invariante que cierra esta familia de fallos: `[CUERPO LITERAL →
    path:line, código en 📎 CUERPOS LITERALES]` es una PROMESA, y el pie de
    la respuesta la refuerza ("no pide nada: ese código va al final"). Si el
    cuerpo no está, el agente no lo pide y se queda sin él — le hemos dicho
    que no hace falta. Comprobable de una pasada: ningún `→ 📎 CUERPOS
    LITERALES` sin su cuerpo detrás.
    """
    if not omitidos:
        return texto
    for _sym, _path, _line in omitidos:
        if not _path:
            continue
        _rx = re.compile(
            r"\[CUERPO LITERAL → " + re.escape(f"{_path}:{_line}") + r"[^\]]*\]")
        texto = _rx.sub(
            f"[CUERPO OMITIDO POR PRESUPUESTO — está indexado en "
            f"{_path}:{_line}, pero NO va en esta respuesta. Lanzar: "
            f"search_novus_knowledge(\"body of {_sym}\", type_filter=\"code\")]",
            texto)
    return texto


def _mark_omitted_not_missing(text: str, symbol: str, path: str,
                              line: str) -> str:
    """A body that did not fit is indexed, not missing: say which.

    The rescue found it (`path:line` is real), but the section budget left it
    out. Leaving `CUERPO NO INDEXADO` there would send the agent to the
    filesystem for a body that `body of` returns in one call.
    """
    if not path:
        return text
    pattern = re.compile(
        r"\[CUERPO NO INDEXADO[^\n]*?body of " + re.escape(symbol)
        + r"[^\n]*\]")
    return pattern.sub(
        f"[CUERPO OMITIDO POR PRESUPUESTO — está indexado en {path}:{line}, "
        f"pero NO va en esta respuesta. Lanzar: "
        f"search_novus_knowledge(\"body of {symbol}\", type_filter=\"code\")]",
        text)


def _sanear_promesas(texto: str) -> str:
    """Barrido final: ninguna línea puede decir "no hace falta lanzar nada"
    si no lleva un puntero vivo al lado.

    El `Lanzar:` se neutraliza cuando la subquery cree que el cuerpo va
    adjunto, pero el recorte por presupuesto llega DESPUÉS y puede degradar
    ese puntero. Entonces queda la frase sin su respaldo, que es la promesa
    falsa otra vez. Esto se ejecuta al final, cuando ya está decidido todo lo
    que entra: si la línea no tiene puntero, la frase se cambia por la query.
    """
    if "no hace falta lanzar nada" not in texto:
        return texto
    _out = []
    for _l in texto.split("\n"):
        if ("no hace falta lanzar nada" in _l
                and "[CUERPO LITERAL →" not in _l):
            _syms = re.findall(r"`([A-Za-z_]\w{2,})(?:\([^`]*\))?`", _l)
            _sym = next((_s for _s in _syms if _parece_simbolo(_s)), None)
            _q = (f'search_novus_knowledge("body of {_sym}", '
                  f'type_filter="code")' if _sym else
                  'search_novus_knowledge("body of <símbolo>", '
                  'type_filter="code")')
            _l = re.sub(r"\s*_\(cuerpo entregado en [^)]*\)_",
                        f" _(NO entregado: omitido por presupuesto. "
                        f"Lanzar: {_q})_", _l)
        _out.append(_l)
    return "\n".join(_out)


def _aclarar_rutas_de_cliente(texto: str, n_rutas: int) -> str:
    """Desambigua el `RUTAS:` del catálogo de conventions cuando la misma
    respuesta trae rutas de servidor.

    Las dos cosas son ciertas a la vez: el catálogo de Pillar 5 mira el
    CLIENTE —y un proyecto React de prueba no tiene router de cliente— mientras el bloque literal
    lista los endpoints de Express. Pero puestas a dos bloques de distancia
    se leen como una contradicción, y el lector no sabe a cuál creer. Se
    aclara en la línea misma, no en una nota al pie.
    """
    _m = re.search(r"^RUTAS:\s*No se puede determinar.*$", texto, re.MULTILINE)
    if not _m or not n_rutas:
        return texto
    return texto[:_m.start()] + (
        _m.group(0).replace("RUTAS:", "RUTAS (del catálogo de CLIENTE):", 1)
        + f"\n  _Esto es del catálogo de cliente. Las {n_rutas} rutas de "
          "SERVIDOR de esta respuesta están en 🛣️ RUTAS EN ORDEN DE "
          "DECLARACIÓN: no se contradicen._") + texto[_m.end():]


def _filtrar_rutas(bloque: str, foco: set[str], terminos: list[str]) -> str:
    """Las rutas de los ficheros que la respuesta nombra van PRIMERO, y dentro
    de cada fichero se conserva el orden de declaración.

    V11.9.91 — el fallo que cierra, y era el peor de su ronda: el bloque se
    cortaba por presupuesto en la ruta 20 y en las 11 omitidas estaban
    `POST /:id/reminder` y `DELETE /:id/reminder` — los dos endpoints de la
    feature que se había preguntado. Y como no aparecían, la prosa concluyó
    TRES veces que no existían ("no visible en la muestra", "sin endpoint de
    recordatorios en el contexto") y el modelo acabó inventando ese bloque de
    SNIPPETS. Un informe que le dice al lector que el endpoint que tiene que
    modificar quizá no existe es peor que no tener informe.

    El orden entre ficheros no es el dato —cada router monta en su prefijo—;
    el orden DENTRO de un fichero sí, y eso no se toca. Así que se reordenan
    los grupos, nunca las líneas, y las rutas que nombran un término de la
    consulta suben su grupo a la cabeza.
    """
    if not foco and not terminos:
        return bloque
    _lineas = bloque.split("\n")
    # Cabecera: hasta la primera entrada sangrada.
    _i0 = next((_i for _i, _l in enumerate(_lineas) if _l.startswith("  ")),
               len(_lineas))
    _cab, _resto = _lineas[:_i0], _lineas[_i0:]
    # UN GRUPO POR FICHERO, juntando los tramos del mismo fichero aunque
    # lleguen separados. Dos intentos fallaron antes de esto y los dos por
    # mirar la forma del texto en vez del dato:
    #  - cortar por linea en blanco: el deduplicador de la macro fusiona
    #    bloques quedandose solo con las lineas sangradas, y se lleva los
    #    separadores — el bloque llegaba como un unico grupo.
    #  - cortar por cambio de path: el mismo fichero aparece en tramos no
    #    contiguos, asi que `notes.routes.ts` salia troceado en grupos
    #    pequenos que casaban pocos terminos, mientras `templates.routes.ts`
    #    sumaba dos con `repo.findAll` y `POST /from-note`.
    # El fichero es la unidad real: su orden interno es el contrato y el
    # orden entre ficheros no significa nada (cada router monta en su
    # prefijo).
    _por_path: dict[str, list[str]] = {}
    _path_prev = ""
    for _l in _resto:
        if not _l.strip():
            continue
        _m_p = _RE_PATH_IN_TEXT.search(_l)
        _p = _m_p.group(0) if _m_p else _path_prev
        _path_prev = _p
        _por_path.setdefault(_p, []).append(_l)
    _paths = list(_por_path)
    _grupos = list(_por_path.values())
    # El foco se compara contra el PATH del grupo, no por subcadena contra su
    # texto: la prosa escribe a veces la ruta a medias (`routes.ts`) y
    # `"routes.ts" in texto` es cierto para CUALQUIER fichero de rutas — con
    # lo que todos los grupos quedaban "en foco" y el desempate no existia.
    _base_foco = {_f.rsplit("/", 1)[-1] for _f in foco if _f}
    _en_foco = {_p for _p in _paths
                if _p in foco or _p.rsplit("/", 1)[-1] in _base_foco}

    _rx_t = [re.compile(r"(?<![0-9A-Za-z_])" + re.escape(_t)
                        + r"(?![0-9A-Za-z_])", re.IGNORECASE)
             for _t in terminos if len(_t) >= 4]

    def _peso(_i: int) -> tuple[int, int]:
        """(0 si la prosa nombra su fichero, -líneas que casan la consulta).

        MANDA EL FOCO, no el léxico. Tres criterios léxicos fallaron contra
        el bloque real y los tres por lo mismo: `templates.routes.ts` casa
        `note` (por `POST /from-note`) y `findAll` (por `repo.findAll`), que
        son términos de la consulta tanto como `reminder`. Contar términos,
        contar líneas y ponderar por rareza empatan los dos ficheros.

        LÍMITE CONOCIDO: cuando la prosa nombra los dos routers, el empate
        es real y gana el orden original. No se arregla con más heurística
        léxica, y no hace falta que se arregle: lo que el lector no puede
        perder son las rutas de la feature, y de eso responden el
        presupuesto de 6 KB y `_rutas_de_la_feature`, no este orden.
        """
        _g = _grupos[_i]
        return (0 if _paths[_i] in _en_foco else 1,
                -sum(1 for _l in _g if any(_r.search(_l) for _r in _rx_t)))

    _ordenados = sorted(range(len(_grupos)), key=lambda _i: (*_peso(_i), _i))
    _nuevo = "\n".join(_cab + [l for _i in _ordenados for l in _grupos[_i] + [""]])
    return _nuevo.rstrip()


def _rutas_de_la_feature(bloque: str, recortado: str, terminos: list[str]) -> str:
    """Las rutas que nombran la consulta y que el tope dejó fuera, repescadas
    aparte y dichas como lo que son: fuera de secuencia.

    El bloque promete "lista completa, sin filtrar" y su valor es el orden.
    Cuando el presupuesto corta, el orden del tramo que queda sigue siendo
    bueno, pero un endpoint de la feature que falta se lee como que no
    existe — y eso es lo que llevó a la prosa a negar `/:id/reminder` tres
    veces. Se repescan solo esas, etiquetadas, sin tocar el tramo contiguo.
    """
    _rx = [re.compile(r"(?<![0-9A-Za-z_])" + re.escape(_t) + r"(?![0-9A-Za-z_])",
                      re.IGNORECASE) for _t in terminos if len(_t) >= 4]
    if not _rx:
        return ""
    _fuera = [_l for _l in bloque.split("\n")
              if _l.startswith("  ") and _l not in recortado
              and any(_r.search(_l) for _r in _rx)]
    if not _fuera:
        return ""
    return ("\n  _Rutas de la consulta que el recorte dejó fuera del tramo de "
            "arriba — van aquí porque su ausencia se lee como que no existen. "
            "FUERA DE SECUENCIA: para el orden completo del fichero, "
            "search_novus_knowledge(\"paths of <fichero>\", "
            "type_filter=\"routes\")._\n"
            + "\n".join(_fuera[:8]))


def _filtrar_esquema(bloque: str, prosa: str) -> str:
    """Las tablas que la respuesta no nombra salen del bloque de esquema.

    Mismo criterio que la superficie, con una salvaguarda: si el filtro se
    quedaría sin nada —la prosa no nombró ninguna tabla— se devuelve el
    bloque entero. El DDL de 7 tablas para una feature que toca una es peso;
    el DDL de ninguna es un GAP que el agente no sabe que tiene.
    """
    _tablas = set()
    for _m in re.finditer(r"table '([^']+)'|(?:tables?|reads|writes)=\[([^\]]*)\]", bloque):
        if _m.group(1):
            _tablas.add(_m.group(1))
        else:
            _tablas.update(_t.strip() for _t in (_m.group(2) or "").split(",")
                           if _t.strip())
    _foco = {_t for _t in _tablas if re.search(r"\b" + re.escape(_t) + r"\b",
                                               prosa, re.IGNORECASE)}
    if not _foco or _foco == _tablas:
        return bloque
    _out, _fuera = [], 0
    for _l in bloque.split("\n"):
        if not _l.startswith("  ") or not re.search(
                r"\b(?:DB_SCHEMA|DB_READ|DB_IMPACT|DB_FUNCTION|SQL=\[|rpc=\[)", _l):
            _out.append(_l)
            continue
        if any(re.search(r"\b" + re.escape(_t) + r"\b", _l) for _t in _foco):
            _out.append(_l)
        else:
            _fuera += 1
    if not _fuera:
        return bloque
    return ("\n".join(_out).rstrip()
            + f"\n  _{_fuera} sentencias de tablas que esta respuesta no nombra, "
              f"omitidas por presupuesto (tablas en foco: "
              f"{', '.join(sorted(_foco))}). Lanzar: "
              f"search_novus_knowledge(\"schema of <tabla>\", "
              f"type_filter=\"db_impact\")._")


def _orden_de_cuerpos(usados: dict[str, dict], query: list[str],
                      huecos: list[str], render: list[str],
                      nombrados: set[str] | None = None,
                      desmienten: set[str] | None = None) -> list[str]:
    """Las claves de `usados` ordenadas por cercanía a la consulta.

    El presupuesto gasta en este orden, así que lo que no cabe es lo último.
    1. los símbolos de la propia consulta — es lo que se preguntó;
    2. los huecos: la prosa los apunta y PROMETE el literal;
    3. los renderizados: la prosa ya muestra un cuerpo del LLM y este lo
       sustituye — sin él se lee código inventado;
    4. lo que la prosa NOMBRA: si el informe habla de `fetchNotes` dos veces
       como el único enlace cliente→servidor del filtro, su cuerpo va antes
       que cualquier cosa que nadie ha mencionado;
    5. el vecino por llamada (tiene además reserva propia);
    6. lo que arrastró un desmentido. V11.9.91 — esto estaba repartido al
       revés: entraron cuatro cuerpos de toasts (useToast, toastReducer,
       ToastProvider, ToastContainer, ~60 líneas que no tocan la feature)
       traídos por un desmentido, y `fetchNotes` se quedó entre los omitidos.
       Un cuerpo que nadie pidió no puede desplazar al que la prosa cita.
    """
    nombrados = nombrados or set()
    desmienten = desmienten or set()

    def _rango(_k: str) -> int:
        _base = _k.split(" (")[0]
        # ANTES QUE NADA: el cuerpo que desmiente una negacion de la prosa.
        # Si la respuesta dice "el cuerpo de `findAll` no está indexado" y lo
        # tenemos, ese cuerpo no es un extra — es la prueba de que la frase
        # de arriba es falsa. Sin el, el informe se queda con la negacion
        # sola y el agente concluye que el filtro de su consulta no existe.
        # Medido: `findAll` cayo del apendice y la prosa lo nego CUATRO
        # veces en la misma respuesta.
        if _base in desmienten:
            return -1
        if usados[_k].get("_por_desmentido"):
            return 6
        if any(_base.lower() == _q.lower() for _q in query):
            return 0
        if _base in huecos:
            return 1
        if _base in render:
            return 2
        if _base in nombrados:
            return 3
        if usados[_k].get("_por_llamada"):
            return 5
        return 4
    return sorted(usados.keys(), key=lambda _k: (_rango(_k), 0))


def _afirmacion(linea: str) -> str:
    """La linea sin su sugerencia de remedio (`Lanzar: ...`).

    La guardia de "ausencia acotada" mira si la negacion se refiere a un
    artefacto concreto (el DDL, una columna) en cuyo caso puede ser cierta.
    Pero el remedio que el modelo pega detras suele nombrar justo esos
    artefactos —"Lanzar search_novus_knowledge con type_filter='db_impact'"—
    y eso hacia que una negacion FALSA pasara por acotada. La afirmacion
    termina donde empieza el remedio.
    """
    _m = re.search(r"\bLanzar\b", linea, re.IGNORECASE)
    return linea[:_m.start()] if _m else linea


def _pegar_marca(linea: str, marca: str) -> str:
    """Añade una marca a una linea RESPETANDO que pueda ser fila de tabla.

    Pegarla detras del `|` final la saca de la celda y rompe la tabla entera
    en markdown: el aviso acaba suelto debajo, desalineado, y la tabla deja de
    renderizarse. Dentro de la celda tampoco puede ir un `|`, que partiria la
    columna, asi que se escapa.
    """
    _l = linea.rstrip()
    if _l.startswith("|") and _l.endswith("|") and _l.count("|") >= 2:
        return _l[:-1].rstrip() + " " + marca.replace("|", "\\|") + " |"
    return linea + "  " + marca


async def _has_conventions(project: str, branch: str | None) -> bool:
    """¿Tiene este proyecto su documento de conventions (Pillar 5) indexado?"""
    if not branch:
        return True          # sin rama no se afirma nada
    loop = asyncio.get_running_loop()
    table = _get_table()
    _p = project.replace("'", "''")
    _b = branch.replace("'", "''")

    def _contar() -> bool:
        try:
            return table.count_rows(
                f"project = '{_p}' AND branch = '{_b}' AND "
                f"type = 'conventions'") > 0
        except (OSError, AttributeError, ValueError, RuntimeError):
            return True
    try:
        return await loop.run_in_executor(None, _contar)
    except (OSError, AttributeError, ValueError, RuntimeError):
        return True


async def _duenos_de(project: str, branch: str | None,
                     nombres: list[str]) -> dict[str, list[str]]:
    """{nombre: funciones cuyo CUERPO lo contiene}, de los chunks `code`.

    Un simbolo que no es una declaracion no tiene cuerpo propio que rescatar
    —`hasReminder` es un PARAMETRO y `remind_at` una COLUMNA—, pero su logica
    vive dentro de alguna funcion que si lo tiene. Y es ahi donde esta el dato
    que hace falta: el SQL del filtro de recordatorios esta en el cuerpo de
    `findAll`, no en ningun sitio llamado `hasReminder`.

    Sin esto, que ese cuerpo llegara dependia de que el modelo lo nombrara en
    su prosa — o sea, de la suerte. Con esto se pide por lo que el usuario
    pregunta, no por lo que el modelo acerto a escribir.
    """
    if not nombres or not branch:
        return {}
    loop = asyncio.get_running_loop()
    table = _get_table()
    _p = project.replace("'", "''")
    _b = branch.replace("'", "''")
    _sanos = [n for n in dict.fromkeys(nombres)
              if re.fullmatch(r"[A-Za-z_]\w{2,}", n)][:8]
    if not _sanos:
        return {}
    _likes = " OR ".join("text LIKE '%" + n.replace("'", "''") + "%'"
                         for n in _sanos)

    def _buscar() -> dict[str, list[str]]:
        try:
            filas = (table.search()
                     .where(f"project = '{_p}' AND branch = '{_b}' AND "
                            f"type = 'code' AND ({_likes})")
                     .select(["path", "text"]).limit(300).to_arrow().to_pylist())
        except (OSError, AttributeError, ValueError, RuntimeError) as _e:
            print(f"⚠️ [Dueños] fallo: {_e}")
            return {}
        out: dict[str, list[str]] = {}
        for _f in filas:
            _ln, _cuerpo = _split_chunk(_f.get("text") or "")
            if not _cuerpo:
                continue
            _dueno = _declared_symbol(_cuerpo)
            if not _dueno:
                continue
            for _n in _sanos:
                # En el cuerpo, no solo en la firma: lo que interesa es donde
                # se USA. Y el dueño no puede ser el propio simbolo.
                if _dueno != _n and re.search(
                        rf"(?<![0-9A-Za-z_]){re.escape(_n)}(?![0-9A-Za-z_])",
                        _cuerpo):
                    _l = out.setdefault(_n, [])
                    if _dueno not in _l:
                        _l.append(_dueno)
        return out

    try:
        return await loop.run_in_executor(None, _buscar)
    except (OSError, AttributeError, ValueError, RuntimeError):
        return {}


def _simbolos_negados(texto: str) -> list[str]:
    """Identificadores que alguna linea declara ausentes.

    Se leen solo los que van entre backticks: en una frase en prosa es la
    unica marca fiable de "esto es un simbolo" y evita recoger palabras
    sueltas. Que esten negados NO significa que falten — eso lo decide el
    indice despues, con un reintento por nombre.
    """
    fuera, en_codigo, en_literales = [], False, False
    for linea in texto.split("\n"):
        if linea.lstrip().startswith("```"):
            en_codigo = not en_codigo
            continue
        # Engancha, no se salta solo esta linea: a partir del bloque literal
        # todo es prueba, y la prueba no se desmiente. Mismo criterio que
        # `_desmentir_ausencias`, que si enganchaba — tenerlos distintos era el
        # fallo (se recogia un simbolo que luego nunca se podia marcar).
        if _RE_CAB_LITERALES.match(linea):
            en_literales = True
        if en_codigo or en_literales:
            continue
        if (not _RE_AUSENCIA.search(linea)
                or _RE_AUSENCIA_ACOTADA.search(_afirmacion(linea))):
            continue
        # Con backticks o sin ellos, mientras parezca un identificador.
        _cands = re.findall(r"`([A-Za-z_]\w{2,})`", linea)
        _cands += [m for m in re.findall(r"(?<![0-9A-Za-z_`])([A-Za-z_]\w{3,})"
                                         r"(?![0-9A-Za-z_`])", linea)
                   if re.search(r"[a-z][A-Z]", m) or "_" in m]
        for _s in _cands:
            # V11.9.92 — los NOMBRES DE TIPO DE CHUNK no son simbolos del
            # proyecto. `DB_READ` lleva guion bajo, asi que pasaba el filtro
            # de "parece un identificador" y salia el desmentido "`DB_READ`
            # SÍ está en el índice: 21 chunk(s)" — cierto y sin sentido: la
            # frase hablaba de que no hay una lectura concreta, no de que
            # falte el tipo de chunk. Un aviso que no responde a nada gasta
            # la credibilidad de los que si.
            if _s not in fuera and _s.upper() not in _TIPOS_DE_CHUNK:
                fuera.append(_s)
    return fuera[:12]


def _desmentir_ausencias(texto: str, pruebas: dict[str, str]) -> str:
    """Marca las lineas que niegan un simbolo cuyo cuerpo trae esta respuesta.

    No reescribe la prosa —eso es inventar— sino que le pega al lado el hecho
    que la contradice, con el puntero a donde esta la prueba. El riesgo que
    cubre es concreto: un agente (o un humano) lee "setReminder no existe" en
    ARCHITECTURE, concluye que hay que implementarlo, y no llega nunca a los
    CUERPOS LITERALES del final donde esta el metodo entero.
    """
    if not pruebas:
        return texto
    # Sin exigir backticks: el modelo escribe `hasReminder` unas veces y
    # hasReminder a secas otras, y de eso no puede depender que se marque un
    # GAP falso. Se exige en cambio que el nombre PAREZCA un identificador
    # (>=4 chars con mayuscula interior o guion bajo), para no marcar una
    # palabra corriente que coincida.
    patrones = {s: re.compile(rf"(?<![0-9A-Za-z_]){re.escape(s)}(?![0-9A-Za-z_])")
                for s in pruebas
                if len(s) >= 4 and (re.search(r"[a-z][A-Z]", s) or "_" in s
                                    or s[0].isupper())}
    salida, en_codigo, en_literales = [], False, False
    for linea in texto.split("\n"):
        if linea.lstrip().startswith("```"):
            en_codigo = not en_codigo
        # A partir del bloque de literales no se desmiente nada: es la prueba.
        # Solo el ENCABEZADO engancha. Con `"CUERPOS LITERALES" in linea` lo
        # hacia cualquier mencion, y la nota de SNIPPETS —"(punteros a 📎
        # CUERPOS LITERALES)"— sale al principio: a partir de ahi dejaba de
        # marcarse TODO. Por eso un GAP falso se marcaba arriba y el mismo
        # GAP, mas abajo, pasaba limpio.
        if _RE_CAB_LITERALES.match(linea):
            en_literales = True
        if en_codigo or en_literales or not _RE_AUSENCIA.search(linea):
            salida.append(linea)
            continue
        # V11.9.91 — el simbolo tiene que estar CERCA de la negacion, no en
        # cualquier parte de la linea. Medido: la frase era "Decorators:
        # NO_DATA — no aparecen decoradores en el contexto" y el desmentido
        # contestaba "`Router` SÍ está en el índice" porque `Router` salia en
        # otro punto de la misma linea. El desmentido tiene que responder a
        # lo que la frase niega; si responde a otra cosa, es ruido con pinta
        # de correccion, y ademas arrastra su cuerpo al apendice.
        _m_aus = _RE_AUSENCIA.search(linea)
        # V11.9.92b — LA MISMA ORACION, Y EN SU PARTE NEGATIVA. La ventana de
        # ±90 caracteres cruzaba el punto y recogia nombres de la frase de al
        # lado, que suele ser justo la que AFIRMA. Medido:
        #   "Scheduler: NO_DATA. Solo existe `startTrashPurgeScheduler`
        #    (papelera)"  → desmentia `startTrashPurgeScheduler`, que la
        #    propia frase dice que existe;
        #   "db.ts detecta migraciones (`hasDeletedAt`, `hasPinned`)"
        #    → los dos desmentidos, y la frase los afirma.
        # Un desmentido que contesta a una afirmacion no es un aviso: es
        # ruido con formato de alarma, y ya van tres rondas pagandolo.
        # Solo el punto y el punto y coma cierran oracion. El guion largo NO:
        # introduce la explicacion de la misma frase ("NO_DATA — no hay chunk
        # CODE de ..."), y tomarlo por separador dejaba la oracion en
        # "_DATA". Y un separador que no aparece no mueve el limite: con
        # `rfind` a -1 el inicio se iba a 1 o 2 y cortaba la frase por la
        # mitad.
        _ini_or = max([linea.rfind(_p, 0, _m_aus.start()) + len(_p)
                       for _p in (". ", "; ")
                       if linea.rfind(_p, 0, _m_aus.start()) != -1] or [0])
        _fin_or = min([_i for _i in
                       (linea.find(_s, _m_aus.end()) for _s in (". ", "; "))
                       if _i != -1] or [len(linea)])
        _oracion = linea[_ini_or:_fin_or]
        negados = [s for s, rx in patrones.items()
                   if (_m := rx.search(_oracion))
                   and not _RE_AFIRMATIVO.search(_oracion[max(0, _m.start() - 40):
                                                          _m.start()])]
        # La guardia de "ausencia acotada" deja pasar la negacion que nombra
        # un artefacto concreto, porque de ese puede ser cierta. Pero cuando
        # la prueba que tenemos es el CUERPO, no hay nada que acotar: medido
        # en la corrida de V11.9.89, SNIPPETS cerraba con "NO_DATA — no hay
        # chunk CODE, CONTRACT ni DB_IMPACT de `setReminder`" —acotadisima, y
        # falsa— mientras el metodo entero iba al final de la misma
        # respuesta. Dos secciones de un mismo informe diciendo lo contrario,
        # y la que miente es la que el agente lee antes.
        if _RE_AUSENCIA_ACOTADA.search(_afirmacion(linea)):
            negados = [s for s in negados if "cuerpo literal" in pruebas[s]]
        # V11.9.92 — LA PRUEBA TIENE QUE CONTRADECIR LA FRASE. Hasta aqui el
        # guardian disparaba por "un nombre cerca de un 'no hay'" sin leer
        # QUE se afirma, y una prueba de mera presencia ("`remind_at` SÍ está
        # en el índice: 11 chunks") se pegaba a frases que nadie contradice:
        #   · "no hay chunk que implemente comparación de remind_at con la
        #      fecha actual"   (es verdad: no existe tal código)
        #   · "no hay chunk CODE de un método hasReminder"
        #      (es verdad: `hasReminder` es un parámetro, no un método; sus
        #       5 chunks no son un cuerpo)
        #   · "Sin chunk de ruta, no confirmada como directa"
        # Tres avisos de alarma sobre prosa correcta. Una negacion
        # CUALIFICADA —que habla de un tipo de chunk, de un metodo, de una
        # ruta, o lleva una subordinada— solo la contradice tener el CUERPO;
        # "existe en el indice" no dice nada de ella.
        if _RE_NEGACION_CUALIFICADA.search(_afirmacion(linea)):
            negados = [s for s in negados if "cuerpo literal" in pruebas[s]]
        if negados:
            _marca = ("⚠️ **[DESMENTIDO POR EL ÍNDICE: "
                      + "; ".join(f"`{s}` {pruebas[s]}" for s in negados)
                      + "]**")
            linea = _pegar_marca(linea, _marca)
        salida.append(linea)
    return "\n".join(salida)


# ── Idioma del código vs idioma de la consulta ────────────────────────────
# El pilar de conventions YA guarda el idioma del código (`IDIOMA_VARIABLES`,
# `IDIOMA_FUNCIONES`). Cuando la consulta llega en el otro idioma y sus palabras
# no están en el índice, gastar 7 subqueries en material genérico es caro y
# engañoso: se dice una vez y se piden las queries en el idioma del código.
_NOMBRE_IDIOMA = {"es": "español", "en": "inglés"}

# Palabras función, no vocabulario de dominio: distinguen el idioma de la
# consulta sin traducir nada ni inventar sinónimos.
_PARADAS_ES = frozenset({
    "el", "la", "los", "las", "de", "del", "al", "que", "y", "o", "para",
    "por", "con", "sin", "una", "un", "unos", "unas", "se", "su", "sus",
    "es", "como", "cuando", "donde", "sobre", "entre", "desde", "hasta",
    "nuevo", "nueva", "nuevos", "nuevas", "este", "esta", "estos", "estas",
})
_PARADAS_EN = frozenset({
    "the", "of", "and", "to", "for", "with", "from", "that", "this", "is",
    "are", "was", "were", "be", "in", "on", "into", "by", "at", "as", "or",
    "new", "how", "when", "where", "which", "an", "it", "its",
})


def _idioma_consulta(texto: str) -> str | None:
    """Idioma de la CONSULTA por sus palabras función. None si no se puede.

    No traduce: solo cuenta marcadores inequívocos (`the/of/and/to` frente a
    `el/la/de/que/y`). Con menos de dos marcas no se afirma nada, para no
    convertir un nombre de dominio en un falso aviso de idioma.
    """
    palabras = re.findall(r"[a-záéíóúüñ]+", (texto or "").lower())
    es = sum(1 for p in palabras if p in _PARADAS_ES)
    en = sum(1 for p in palabras if p in _PARADAS_EN)
    if en >= 2 and en > es:
        return "en"
    if es >= 2 and es > en:
        return "es"
    return None


async def _code_language_state(project: str,
                               branch: str | None = None
                               ) -> tuple[str, bool] | None:
    """(language, is_mixed) of the identifiers, or None when it cannot tell.

    A `mixto` verdict counts as Spanish present: the index says identifiers are
    Spanish mixed with English, which is enough to ask for the query in Spanish
    (the notice says exactly that). It used to be dropped, so the language
    notice never fired in the measured case:
    `IDIOMA_VARIABLES: mixto — fuentes, track`.
    """
    loop = asyncio.get_running_loop()
    _p = project.replace("'", "''")
    _where = f"project = '{_p}' AND type = 'conventions'"
    if branch:
        _where += f" AND branch = '{branch.replace(chr(39), chr(39) * 2)}'"

    def _leer() -> tuple[str, bool] | None:
        # El aviso de idioma es un extra: sin índice no se puede opinar, y eso
        # no puede tumbar la consulta (en CI no hay base y `_get_table` crashea).
        try:
            table = _get_table()
        except Exception as _e:
            _mcp_log(f"IDIOMA_CODIGO sin índice project={project}: {_e}")
            return None
        rows = (table.search().where(_where).select(["text"]).limit(5).to_list())
        for r in rows:
            texto = r.get("text") or ""
            for campo in ("IDIOMA_VARIABLES", "VARIABLE_LANGUAGE",
                          "IDIOMA_FUNCIONES", "FUNCTION_LANGUAGE",
                          "IDIOMA_METODOS", "METHOD_LANGUAGE"):
                m = re.search(rf"(?m)^\s*{campo}\s*:\s*([^\n]+)", texto)
                if not m:
                    continue
                valor = m.group(1).strip().lower()
                if valor.startswith(("mixto", "mixed", "mezcla")):
                    return ("es", True)
                if valor.startswith(("español", "espanol", "spanish")):
                    return ("es", False)
                if valor.startswith(("inglés", "ingles", "english")):
                    return ("en", False)
        return None

    try:
        return await loop.run_in_executor(None, _leer)
    except Exception as _e:
        _mcp_log(f"IDIOMA_CODIGO failed project={project}: {_e}")
        return None


async def _idioma_codigo(project: str, branch: str | None = None) -> str | None:
    """Language of the code identifiers, read from the index.

    It comes from the `conventions` chunk the project already indexed
    (`IDIOMA_VARIABLES` wins; `IDIOMA_FUNCIONES`/`IDIOMA_METODOS` are the
    fallback). Returns "es", "en" or None — NO_DATA or a project without
    conventions says nothing and therefore produces no notice. A `mixto`
    verdict returns "es": Spanish is present.
    """
    _state = await _code_language_state(project, branch)
    return _state[0] if _state else None


def _texto_aviso_idioma(project: str, faltantes: list[str],
                        encontradas: list[str], idioma_codigo: str,
                        idioma_consulta: str, mixed: bool = False) -> str:
    """Una línea clara: el código está en X, la consulta en Y, repetila en X."""
    _cod = _NOMBRE_IDIOMA.get(idioma_codigo, idioma_codigo)
    _q = _NOMBRE_IDIOMA.get(idioma_consulta, idioma_consulta)
    _kws = ", ".join(f"'{_w}'" for _w in faltantes)
    _verbo = "no aparece" if len(faltantes) == 1 else "no aparecen"
    if mixed and idioma_codigo == "es":
        _head = (f"🌐 El código de {project} mezcla español e inglés "
                 f"(los identificadores van sobre todo en español)")
    else:
        _head = f"🌐 El código de {project} está en {_cod}"
    linea = (f"{_head}; {_kws} {_verbo} "
             f"porque la consulta está en {_q}. Repetí la consulta en {_cod} "
             f"para una respuesta exacta.")
    if encontradas:
        _ok = ", ".join(f"'{_w}'" for _w in encontradas)
        linea += f" En tu consulta sí existen {_ok}: son del código, no de la idea."
    return linea


async def _nota_idioma_busqueda(project: str, query: str) -> str:
    """Aviso de idioma para `search_novus_knowledge`, o '' si no aplica."""
    _idq = _idioma_consulta(query)
    if not _idq:
        return ""
    _state = await _code_language_state(project)
    if not _state:
        return ""
    _idc, _is_mixed = _state
    if _idc == _idq:
        return ""
    _falta, _hay = await _kw_sin_match(project, query)
    if not _falta:
        return ""
    _mcp_log(f"IDIOMA_AVISO search project={project} code={_idc} "
             f"query={_idq} missing={_falta}")
    return _texto_aviso_idioma(project, _falta, _hay, _idc, _idq, _is_mixed)


async def _respuesta_corta_idioma(project: str, feature: str, consulta: str,
                                  branch: str | None, idioma_codigo: str,
                                  idioma_consulta: str, faltantes: list[str],
                                  encontradas: list[str], dt: float,
                                  mixed: bool = False) -> str:
    """Respuesta corta cuando NINGUNA palabra de la feature está en el índice
    y el idioma del código no es el de la consulta: el aviso + 2-3 queries
    construidas SOLO con el vocabulario que el índice ya devuelve."""
    _sello = await _index_header_stamp(project)
    _rama = _sello.get("branch") or branch
    _cab_idx = (f" | rama={_rama} | indexed={_sello.get('indexed_at', '?')}"
                if _rama else "")
    _aviso = _texto_aviso_idioma(project, faltantes, encontradas,
                                 idioma_codigo, idioma_consulta, mixed)
    vecinos = await _nearest_indexed(project, consulta)
    _simbolos: list[str] = []
    _archivos: list[str] = []
    for _linea in (vecinos or "").splitlines():
        _l = _linea.strip()
        if _l.startswith("símbolos:"):
            _simbolos = [s.strip() for s in _l.split(":", 1)[1].split(",")
                         if s.strip()]
        elif _l.startswith("archivos:"):
            _archivos = [s.strip() for s in _l.split(":", 1)[1].split(",")
                         if s.strip()]
    _consultas: list[str] = []
    for _s in _simbolos[:2]:
        _consultas.append(
            f'search_novus_knowledge("snippet of {_s}", projects=["{project}"])')
    for _p in _archivos:
        if len(_consultas) >= 3:
            break
        _stem = os.path.basename(_p).split(".")[0]
        if _stem and _stem not in _simbolos:
            _consultas.append(
                f'search_novus_knowledge("architecture of {_stem}", '
                f'projects=["{project}"])')
    _sug = ""
    if _consultas:
        _sug = ("\n\n### 🔁 Probá con el vocabulario que SÍ está indexado\n"
                + "\n".join(f"- `{_c}`" for _c in _consultas))
    return (
        f"🎯 [ANALYZE_FEATURE {NOVUS_VER} | project={project}{_cab_idx} | "
        f"feature='{feature}' | sections=0/"
        f"{len(_ANALYZE_FEATURE_SUBQUERIES)} | dt={dt:.1f}s | motivo=idioma]\n"
        f"⛔ **No se lanzaron las {len(_ANALYZE_FEATURE_SUBQUERIES)} "
        "subqueries**: ninguna palabra de la feature está en el índice y el "
        f"código está en {_NOMBRE_IDIOMA.get(idioma_codigo, idioma_codigo)}."
        f"\n\n{_aviso}{_sug}"
        + (f"\n{vecinos}" if vecinos else "")
    )


async def _kw_sin_match(project: str, feature_name: str,
                        branch: str | None = None,
                        ) -> tuple[list[str], list[str]]:
    """(sin coincidencias, con coincidencias) de las keywords de la feature.

    Devuelve LAS DOS LISTAS a proposito. Saber que falta `template` no dice
    nada por si solo: si el resto de la query si matcheo, la respuesta habla
    de la feature y el aviso tiene que ser una nota, no un desmentido.

    El caso medido: feature='note templates' sobre un proyecto React de prueba, donde `template`
    no aparece ni como fichero, ni como símbolo, ni como tabla — y aun así
    salieron siete secciones sobre cuadernos y etiquetas. Las secciones no
    estaban vacías (había material parecido), así que el modo silencioso no
    se dispara y el sustituto se lee como respuesta. Esto es detectable sin
    inventar nada: contar coincidencias de la keyword. Cuesta dos count_rows
    (~10ms), no un embedding.
    """
    loop = asyncio.get_running_loop()
    table = _get_table()
    _p = project.replace("'", "''")
    # La rama importa: el aviso dice "no está en un proyecto React de prueba::main", y eso solo es
    # cierto si se cuenta sobre la rama que de verdad se consultó.
    _where_base = f"project = '{_p}'"
    if branch:
        _where_base += f" AND branch = '{branch.replace(chr(39), chr(39) * 2)}'"

    _cands: list[str] = []
    for _w in re.split(r"[^0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+", feature_name.lower()):
        # Un CamelCase pegado ya se busca entero; lo que filtramos son las
        # palabras cortas y las genéricas.
        if len(_w) < 4 or _w in _KW_GENERICAS or _w in _cands or _w.isdigit():
            continue
        _cands.append(_w)
    if not _cands:
        return [], []

    def _faltan() -> tuple[list[str], list[str]]:
        out, hay = [], []
        for _w in _cands[:6]:
            # Singular/plural y derivados: `templates` cuenta como match de
            # `template`, así que se busca la raíz, no la palabra literal.
            _raiz = _w[:-1] if _w.endswith("s") and len(_w) > 4 else _w
            _raiz = _raiz.replace("'", "''").replace("%", "")
            if not _raiz:
                continue
            try:
                _hit = table.count_rows(
                    f"{_where_base} AND ({documentation_sql_exclusion()}) "
                    f"AND (lower(path) LIKE '%{_raiz}%' "
                    f"OR lower(text) LIKE '%{_raiz}%')")
            except Exception:
                return [], []
            (out if _hit == 0 else hay).append(_w)
        return out, hay

    try:
        return await loop.run_in_executor(None, _faltan)
    except Exception as _e:
        print(f"⚠️ [Keyword sin match] fallo: {_e}")
        return [], []


async def _rescue_bodies(project: str, symbols: list[str],
                            presupuesto: int = 5000,
                            hints: dict[str, list[str]] | None = None,
                            consulta: str = "") -> dict[str, dict]:
    """Busca en el índice, POR NOMBRE EXACTO, los cuerpos que el summarizer
    marcó como no indexados.

    `[CUERPO NO INDEXADO]` se emitía cuando el cuerpo no estaba en el
    contexto de ESA subquery — no cuando falta del índice. Medido:
    analyze_feature marcó `bulkTrashAction` como no indexado y un
    search_novus_knowledge contra el mismo índice, misma rama y mismo minuto
    lo devolvió en notes.repo.ts:317. Las dos frases llevan al agente a
    sitios opuestos: "no indexado" significa ir al filesystem, "no
    recuperado" significa volver a preguntar. Así que antes de emitir el
    marcador se reintenta por nombre, que ya lo tenemos de la propia matriz.
    """
    if not symbols:
        return {}
    _br = await _latest_branch(project)
    if not _br:
        return {}
    loop = asyncio.get_running_loop()
    table = _get_table()
    # El tope sube a la vez que el de quien llama: dejarlo en 16 aqui recortaba
    # la lista otra vez, por el mismo sitio y sin decirlo.
    _sanos = [s for s in dict.fromkeys(symbols) if re.fullmatch(r"[A-Za-z_]\w{2,}", s)][:20]
    if not _sanos:
        return {}
    # Los chunks `code` son codigo crudo (`export function bulkTrashAction(`),
    # no contratos: el LIKE va contra el nombre a secas. Con el prefijo
    # `Method `/`Function ` —que es la forma de los CONTRACT— esta query no
    # devolvia nunca nada y el rescate parecia confirmar el hueco.
    _likes = " OR ".join(f"text LIKE '%{_s}%'" for _s in _sanos)
    try:
        def _fetch():
            return (table.search()
                    .where(f"project = '{project}' AND branch = '{_br}' AND "
                           f"type = 'code' AND ({_likes})")
                    .select(["path", "text"]).limit(200).to_arrow().to_pylist())
        rows = await loop.run_in_executor(None, _fetch)
    except Exception as _e:
        print(f"⚠️ [Rescate de cuerpos] fallo: {_e}")
        return {}
    # The declaration must be on the first REAL line of the chunk (the
    # `[parte k/N]` marker is not part of it). A chunk that only calls
    # bulkTrashAction is not its body, and returning it as such is the same
    # lie with another face.
    _elegidos: list[tuple[str, dict]] = []
    for _s in _sanos:
        _chosen = select_body_candidate(_s, rows, hints=hints, query=consulta)
        if _chosen:
            _elegidos.append((_s, _chosen))
    if not _elegidos:
        return {}

    # D8 — the rescued body may be only `[parte k/N]` of a split function.
    # The other parts of the SAME path are fetched and joined: the literal of
    # `body of <symbol>` has to be the whole function. This used to be one DB
    # round-trip per symbol, one after another; the paths are all known before
    # joining, so they are fetched concurrently and rebuilt in symbol order
    # (the budget walks that order).
    _paths_partidos: list[str] = []
    for _s, _chosen in _elegidos:
        if (unir_partes(_chosen["text"], [])["partido"]
                and _chosen["path"] not in _paths_partidos):
            _paths_partidos.append(_chosen["path"])

    async def _fetch_partes(_path: str):
        _path_p = (_path or "").replace("'", "''")
        _proj_p = project.replace("'", "''")
        _br_p = _br.replace("'", "''")

        def _query():
            return (table.search()
                    .where(f"project = '{_proj_p}' AND branch = '{_br_p}' "
                           f"AND type = 'code' AND path = '{_path_p}'")
                    .select(["path", "text"]).limit(0)
                    .to_arrow().to_pylist())
        try:
            return _path, await loop.run_in_executor(None, _query)
        except (OSError, AttributeError, ValueError, RuntimeError) as _e:
            print(f"⚠️ [Rescate de partes] fallo: {_e}")
            return _path, []

    _partes: dict[str, list[str]] = {}
    if _paths_partidos:
        for _path, _filas_p in await asyncio.gather(
                *[_fetch_partes(p) for p in _paths_partidos]):
            _partes[_path] = [x.get("text") or "" for x in _filas_p]

    _res: dict[str, dict] = {}
    _gastado = 0
    for _s, _chosen in _elegidos:
        _r = {"path": _chosen["path"], "text": _chosen["text"]}
        _ln, _txt = _split_chunk(_chosen["text"])
        _u = unir_partes(_r.get("text") or "", [])
        if _u["partido"]:
            _u = unir_partes(_r.get("text") or "",
                             _partes.get(_r.get("path") or "", []))
            if _u["text"]:
                if _u["line"] is not None:
                    _ln, _txt = _split_chunk(_u["text"])
                else:
                    _txt = _u["text"]
        if not _txt or (_gastado + len(_txt) > presupuesto
                        and not _u["complete"]):
            continue
        _gastado += len(_txt)
        _res[_s] = {"path": _r.get("path", ""), "line": _ln, "text": _txt,
                    "otros": _chosen["others"], "missing": _u["missing"],
                    "total": _u["total"], "complete": _u["complete"]}
    return _res


async def _rescue_marked_bodies(project: str, summary: str, query: str,
                                presupuesto: int = 6000,
                                rescue_budget: int = 12000,
                                hints: dict[str, list[str]] | None = None
                                ) -> tuple[list[dict], list[tuple[str, str, str]]]:
    """Rescue by exact name every body the summary marked as not indexed.

    `[CUERPO NO INDEXADO — Lanzar: ...]` means "not in the context of THIS
    query", not "missing from the index". `_rescue_bodies` already knows how
    to find a body by name — including split chunks — and the single-query
    path used to print the marker without ever calling it, so a symbol the
    index had was announced as absent and the agent went to the filesystem.

    Returns `(rescued, omitted)`:

    - `rescued`: dicts in the order the summary wrote the markers, each one
      the `_rescue_bodies` row plus its `"symbol"`.
    - `omitted`: `(symbol, path, line)` for rescued bodies that did not fit
      in `presupuesto`, so the caller can declare them with the query that
      retrieves them.

    A symbol the index does not know appears in neither list: its marker
    stays untouched. No code is ever fabricated to fill a body.
    """
    if not summary:
        return [], []
    _marker = (r"\[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge\("
               r"\"body of (\w+)")
    symbols = list(dict.fromkeys(re.findall(_marker, summary)))
    if not symbols:
        return [], []
    if hints is None:
        hints = {}
        for _symbol in symbols:
            _paths: list[str] = []
            # Path hint: the file the summary wrote next to the symbol. Without
            # it a homonym in another module can win the rescue and the
            # pointer leads to the wrong file.
            for _match in re.finditer(
                    r"`" + re.escape(_symbol) + r"`|" + re.escape(_symbol) + r"\s*\(",
                    summary):
                _window = summary[max(0, _match.start() - 200):_match.start() + 200]
                for _path in _RE_PATH_IN_TEXT.findall(_window):
                    _path = _path.strip("`,.()|")
                    if _path not in _paths:
                        _paths.append(_path)
                if len(_paths) >= 4:
                    break
            if _paths:
                hints[_symbol] = _paths
    rescued = await _rescue_bodies(project, symbols, presupuesto=rescue_budget,
                                   hints=hints, consulta=query)
    pieces: list[dict] = []
    omitted: list[tuple[str, str, str]] = []
    spent = 0
    for _symbol in symbols:
        row = rescued.get(_symbol)
        if not row:
            continue
        size = len(row.get("text") or "") + len(_symbol) + 40
        # The first body enters even if it alone exceeds the budget: an empty
        # literal block would leave every pointer promising code that is not
        # there. The rest is declared as omitted.
        if pieces and spent + size > presupuesto:
            omitted.append((_symbol, row.get("path", ""),
                            str(row.get("line", ""))))
            continue
        spent += size
        pieces.append({"symbol": _symbol, **row})
    return pieces, omitted


async def _literal_bodies(project: str, paths: list[str],
                             presupuesto: int = 6000) -> str:
    """Cuerpos de código LITERALES de los ficheros que la MATRIZ TÉCNICA
    nombra y SNIPPETS no cubrió.

    La matriz es la declaración del propio RAG de "aquí se toca". Cuando
    nombra TrashView.tsx y SNIPPETS solo trae cinco firmas de ese fichero, la
    única salida que le queda al agente es `sed -n 1,80p` — y lo hace. Una
    lectura del índice por cada hueco de la respuesta, medido.
    """
    if not paths:
        return ""
    loop = asyncio.get_running_loop()
    table = _get_table()
    _br = await _latest_branch(project)
    if not _br:
        return ""
    try:
        _in = ", ".join("'" + p.replace("'", "''") + "'" for p in paths[:6])

        def _fetch():
            return (table.search()
                    .where(f"project = '{project}' AND branch = '{_br}' AND "
                           f"type = 'code' AND path IN ({_in})")
                    .select(["path", "text"]).limit(0).to_arrow().to_pylist())

        rows = await loop.run_in_executor(None, _fetch)
    except Exception as _e:
        print(f"⚠️ [Cuerpos literales] fallo: {_e}")
        return ""
    if not rows:
        return ""
    _por_path: dict[str, list[dict]] = {}
    for r in rows:
        _por_path.setdefault(r.get("path", ""), []).append(r)
    _out, _gastado = [], 0
    # El recorte por presupuesto se DECLARA. Antes el `continue` se comía el
    # cuerpo sin dejar rastro, y un fichero de la matriz sin cuerpo y sin
    # aviso es indistinguible de un fichero que no hacía falta: el agente no
    # sabe que hay algo que pedir, y acaba en `sed -n 1,80p`.
    _fuera: list[str] = []
    for p in paths:
        _trozos = sorted((_split_chunk(r.get("text") or "") for r in _por_path.get(p, [])),
                         key=lambda t: t[0] if isinstance(t[0], int) else 10**9)
        for _ln, _txt in _trozos:
            if not _txt:
                continue
            if _gastado + len(_txt) > presupuesto:
                if p not in _fuera:
                    _fuera.append(p)
                continue
            _gastado += len(_txt)
            _out.append(f"`{p}:{_ln}`\n```\n{_txt}\n```")
        if _gastado >= presupuesto:
            _fuera += [_q for _q in paths[paths.index(p) + 1:]
                       if _q in _por_path and _q not in _fuera]
            break
    if not _out:
        return ""
    _cola = ""
    if _fuera:
        _cola = ("\n\n_Cuerpos de la matriz omitidos por presupuesto de tamaño "
                 "(están indexados): " + ", ".join(f"`{_p}`" for _p in _fuera[:8])
                 + ". Lanzar: search_novus_knowledge(\"code of <fichero>\", "
                   "type_filter=\"code\")._")
    return ("\n\n### 🧩 CUERPOS DE LOS FICHEROS DE LA MATRIZ (literal del índice)\n"
            "_Todo fichero que la MATRIZ TÉCNICA nombra tiene cuerpo aquí si "
            "SNIPPETS no lo trajo: la matriz dice dónde se toca, y para tocarlo "
            "hace falta el código, no la firma._\n"
            + "\n\n".join(_out) + _cola)


def _strip_subquery_envelope(text: str) -> str:
    """Quita el header de versión del MCP que cada subquery emite por su
    cuenta (`🚀 [NOVUS RAG V11.9.41 - ... ]`). En la macro queremos UN solo
    header global, no 5 repetidos.
    """
    if not text:
        return text
    lines = text.split("\n")
    # Saltar líneas de header del MCP (empiezan con 🚀, ✅, ⚡, ⚙️) hasta
    # la primera línea de contenido real.
    skip_prefixes = ("🚀 [", "✅ [", "⚡ [", "⚙️ ")
    i = 0
    while i < len(lines) and (lines[i].startswith(skip_prefixes) or lines[i].strip() == ""):
        i += 1
    return "\n".join(lines[i:]).strip()


_TOPE_SUBSECCION_IMPL = 4000
_TOPE_CONTEXTO_IMPL = 24000
_RE_CODIGO_MODELO = re.compile(
    r"(?m)^⚠️ \*\*\[CÓDIGO DEL MODELO[^\n]*\n(?:[^\n]*\n)??```[^\n]*\n.*?^```[^\n]*\n?", re.S)


def _compact_implementation_context(feature_context: str) -> str:
    """El contexto de feature, a medida de una guía de implementación:

    - sin los apéndices de cuerpos (el plan ya cita `ruta:línea`);
    - sin bloques de CÓDIGO DEL MODELO: la guía solo cita código del índice;
    - cada subsección con tope, y el total también, DECLARANDO lo recortado.
      Medido 26-nov (B6): FLUJO y MATRIZ TÉCNICA sumaban 76 KB y la guía
      llegaba a 102 KB, más del doble de lo que admite el cliente.
    """
    duplicate_sections = (
        "### 🧩 CUERPOS DE LOS FICHEROS DE LA MATRIZ",
        "### 📎 CUERPOS LITERALES",
    )
    # Solo como CABECERA de línea: el aviso de tamaño menciona "📎 CUERPOS
    # LITERALES" en su texto, y cortar ahí borraba el contexto entero (B5).
    positions = [
        m.start()
        for marker in duplicate_sections
        for m in [re.search(r"(?m)^" + re.escape(marker), feature_context)]
        if m
    ]
    if positions:
        feature_context = feature_context[:min(positions)].rstrip()
    n_modelo = len(_RE_CODIGO_MODELO.findall(feature_context))
    feature_context = _RE_CODIGO_MODELO.sub("", feature_context)
    partes = re.split(r"(?m)^(?=#{2,3} )", feature_context)
    salida = []
    for parte in partes:
        if len(parte) > _TOPE_SUBSECCION_IMPL:
            cab = parte.split("\n", 1)[0].strip()
            corte = parte.rfind("\n", 0, _TOPE_SUBSECCION_IMPL)
            parte = (parte[:corte if corte > 0 else _TOPE_SUBSECCION_IMPL].rstrip()
                     + f"\n_… sección `{cab}` recortada para la guía ({len(parte) // 1000} KB). "
                     "Entera con `analyze_feature` sobre la misma tarea._\n")
        salida.append(parte)
    out = "".join(salida)
    if len(out) > _TOPE_CONTEXTO_IMPL:
        corte = out.rfind("\n", 0, _TOPE_CONTEXTO_IMPL)
        out = (out[:corte].rstrip() + "\n\n_… resto del contexto de feature recortado para la guía; "
               "entero con `analyze_feature`._\n")
    if n_modelo:
        out += (f"\n_Se quitaron {n_modelo} bloque(s) de código escrito por el modelo: la guía "
                "solo cita código del índice (`ruta:línea`)._\n")
    return out


def _implementation_test_plan(feature_context: str) -> str:
    """Derive a small test checklist only from path-qualified literal snippets."""
    snippet_section = re.search(
        r"(?ms)^## 📦 SNIPPETS[^\n]*\n(.*?)(?=^## |\Z)",
        feature_context,
    )
    if not snippet_section:
        return (
            "No hay una sección SNIPPETS literal para derivar casos sin adivinar. "
            "Recuperar el método exacto y sus tests antes de editar."
        )
    literal_pattern = re.compile(
        r"(?m)^`([^`\n]+:\d+)`[^\n]*\n```[^\n]*\n(.*?)^```",
        re.DOTALL,
    )
    bodies = [
        match.group(2)
        for match in literal_pattern.finditer(snippet_section.group(1))
    ]
    exceptions: set[str] = set()
    branches: set[str] = set()
    writes: set[str] = set()

    for body in bodies:
        for line in body.splitlines():
            stripped = line.strip()
            thrown = re.search(r"\b(?:throw\s+new|raise)\s+([A-Za-z_$][\w$]*)", stripped)
            if thrown:
                exceptions.add(thrown.group(1))
            branch = (re.match(r"if\s*\((.+)\)\s*\{?\s*$", stripped)
                      or re.match(r"(?:el)?if\s+(.+):\s*$", stripped))
            if branch:
                branches.add(branch.group(1).strip())
            mutation = re.search(
                r"\.(save|create|insert|insertOne|update|updateOne|"
                r"findOneAndUpdate|delete|deleteOne|remove)\s*\(",
                stripped,
            )
            if mutation:
                writes.add(mutation.group(1))

    cases = [
        f"- Ejercitar el camino de error que lanza `{name}`."
        for name in sorted(exceptions)
    ]
    cases.extend(
        f"- Cubrir ambas ramas de la condición literal `{condition}`."
        for condition in sorted(branches)[:8]
    )
    if writes:
        operations = ", ".join(f"`{operation}`" for operation in sorted(writes))
        cases.append(
            f"- Verificar el efecto de persistencia de {operations} y la respuesta "
            "que lo acompaña."
        )
    if not cases:
        return (
            "No hay suficiente cuerpo literal path-qualified para derivar casos "
            "sin adivinar. Recuperar el método exacto y sus tests antes de editar."
        )
    return "\n".join(cases)


def _implementation_reuse_notes(feature_context: str) -> str:
    """List only collaborator/helper calls visible in the target literal snippet."""
    snippet_section = re.search(
        r"(?ms)^## 📦 SNIPPETS[^\n]*\n(.*?)(?=^## |\Z)",
        feature_context,
    )
    if not snippet_section:
        return "No se recuperó un snippet literal para sugerir reutilización."
    literal_pattern = re.compile(
        r"(?m)^`([^`\n]+:\d+)`[^\n]*\n```[^\n]*\n(.*?)^```",
        re.DOTALL,
    )
    bodies = [
        match.group(2)
        for match in literal_pattern.finditer(snippet_section.group(1))
    ]
    calls = sorted({
        f"this.{match.group(1)}"
        + (f".{match.group(2)}" if match.group(2) else "")
        + "()"
        for body in bodies
        for match in re.finditer(
            r"\bthis\.([A-Za-z_$]\w*)(?:\.([A-Za-z_$]\w*))?\s*\(",
            body,
        )
    })
    if not calls:
        return (
            "El snippet no muestra helpers o colaboradores `this.*` reutilizables; "
            "no se recomienda inventar una extracción."
        )
    return (
        "Llamadas existentes visibles en el método objetivo: "
        + ", ".join(f"`{call}`" for call in calls)
        + ". Preserva sus contratos y reutilízalas si la nueva lógica cubre el "
        "mismo comportamiento; confirma cada implementación antes de alterar su semántica."
    )


def _unindexed_upstream_names(
    cross_project_context: str,
    indexed_projects: set[str],
) -> list[str]:
    """Return service names called out as external to the indexed project set."""
    names: set[str] = set()
    for line in cross_project_context.splitlines():
        if "servicios fuera de esta consulta" not in line:
            continue
        names.update(re.findall(r"\b([A-Za-z0-9_.-]+)\s+\(\d+\)", line))
    return sorted(name for name in names if name not in indexed_projects)


def _implementation_project_role(project: str, impact: str) -> str:
    """Lo que el proyecto DECLARA de sí mismo en el índice (package.json, Swagger,
    main.ts), y si no hay, una inferencia por nombre marcada como tal."""
    try:
        import task_resolver as _trr
        _ident = (_trr.cargar(_get_table(), project) or {}).get("identidad") or []
    except Exception:
        _ident = []
    _decl = ("Se declara: " + " · ".join(f"«{x}»" for x in _ident[:3]) + " (literal del proyecto). ") if _ident else ""
    _inf = _rol_por_nombre(project, impact)
    return (_decl + _inf) if _decl else _inf


def _rol_por_nombre(project: str, impact: str) -> str:
    name = project.lower()
    if "frontend" in name:
        return "Frontend (inferido del nombre; las llamadas HTTP enlazadas se citan abajo)."
    if "gateway" in name:
        return "API gateway (inferido del nombre; las rutas públicas/configuración se citan abajo)."
    if "cache-api" in name or "ingest" in name:
        return "Capa de cache/ingesta (inferida del nombre; los endpoints enlazados son evidencia)."
    if "backend" in name:
        if "cache-api" in impact:
            return "Backend de negocio; el mapa muestra su relación con la capa cache/API."
        return "Backend (inferido del nombre; confirma la responsabilidad en la arquitectura citada)."
    return "Rol no clasificable con confianza a partir del nombre del proyecto."


def _compact_cross_project_section(
    section: str,
    max_confirmed_edges: int = 12,
    max_unmatched_edges: int = 3,
    max_chars: int = 6000,
) -> str:
    """Keep a bounded set of route evidence and destination summaries."""
    lines = section.splitlines()
    _n_rutas = sum(1 for l in lines if l.lstrip().startswith("•"))
    if len(section) <= max_chars and _n_rutas <= max_unmatched_edges:
        return section

    kept: list[str] = []
    project_header = ""
    confirmed = 0
    unmatched = 0
    omitted = 0
    i = 0

    # Preserve the title and evidence legend, but do not consume project/routes.
    while i < len(lines) and not (
        lines[i].startswith("📂 ") or lines[i].lstrip().startswith("•")
    ):
        kept.append(lines[i])
        i += 1

    while i < len(lines):
        line = lines[i]
        if line.startswith("📂 "):
            project_header = line
            i += 1
            continue
        if line.lstrip().startswith("•"):
            end = i + 1
            while end < len(lines) and not (
                lines[end].lstrip().startswith("•")
                or lines[end].startswith("📂 ")
                or "llamadas a " in lines[end]
            ):
                end += 1
            block = lines[i:end]
            has_edge = any(
                "➜ atiende " in item or "🔗 también la llama:" in item
                for item in block
            ) or " → " in line
            keep = (has_edge and confirmed < max_confirmed_edges) or (
                not has_edge and unmatched < max_unmatched_edges
            )
            if keep:
                if project_header and (not kept or kept[-1] != project_header):
                    kept.append(project_header)
                kept.extend(block)
                if has_edge:
                    confirmed += 1
                else:
                    unmatched += 1
            else:
                omitted += 1
            i = end
            continue
        if "llamadas a " in line or "omitidas por tamaño" in line:
            kept.append(line)
        i += 1

    if omitted:
        kept.append(
            f"\n_… {omitted} rutas ocultas por foco/presupuesto; "
            "pregunta por servicio o endpoint para profundizar._"
        )
    compacted = "\n".join(kept).strip()
    if len(compacted) > max_chars:
        compacted = compacted[:max_chars].rstrip() + (
            "\n\n_… sección compactada por presupuesto; pide un endpoint concreto._"
        )
    return compacted


async def _implementation_cross_project_context(
    project: str,
    task: str,
    requested_projects: list[str] | None = None,
) -> str:
    """Find direct indexed HTTP relationships for a project without guessing."""
    catalog = await list_indexed_projects()
    indexed_projects = set(re.findall(r"(?m)^\s*-\s+(.+?)\s+\[", catalog))
    if requested_projects:
        candidates = list(dict.fromkeys(requested_projects))
    else:
        candidates = sorted(indexed_projects)

    related: list[str] = []
    broad_relationship_query = re.search(
        r"\b(connect(?:ion|ions|ed)?|communicat(?:e|ion|ions)|flow|architecture|"
        r"microservices?|ecosystem|integrations?|proyectos|conectan|comunican|"
        r"flujo|integración|integracion)\b",
        task,
        re.IGNORECASE,
    )
    focus_query = None if broad_relationship_query else task
    direct_calls = await _build_cross_project_section(
        [project],
        focus_query=focus_query,
    )
    if direct_calls and f"📂 {project}:" in direct_calls:
        related.append(_compact_cross_project_section(direct_calls))

    for candidate in candidates:
        if candidate == project:
            continue
        owner_relations = _owner_project_relationships([project, candidate])
        if owner_relations:
            related.append(
                "Relación de producto/arquitectura proporcionada por el propietario "
                "(no implica llamada HTTP directa):\n- "
                + "\n- ".join(owner_relations)
            )
        section = await _build_cross_project_section(
            [project, candidate],
            focus_query=focus_query,
        )
        if not section:
            if len(related) >= 4:
                break
            continue
        has_edge = (
            f"➜ atiende {project}:" in section
            or f"➜ atiende {candidate}:" in section
            or f"→ {project}" in section
            or f"→ {candidate}" in section
        )
        if has_edge:
            related.append(_compact_cross_project_section(section))
        if len(related) >= 4 or sum(map(len, related)) >= 18000:
            break

    if related:
        result = "\n\n".join(related)
        missing_sources = _unindexed_upstream_names(result, indexed_projects)
        if missing_sources:
            result += (
                "\n\n⚠️ Servicios upstream nombrados por la configuración pero sin "
                "repositorio indexado: "
                + ", ".join(f"`{name}`" for name in missing_sources)
                + ". La ruta del gateway está confirmada; su lógica interna no."
            )
        return result
    return (
        "No se encontró una relación HTTP directa entre este proyecto y los "
        "demás proyectos indexados. Esto no demuestra que no existan relaciones "
        "por eventos, colas, gRPC, configuración no indexada o código dinámico."
    )




def _norm_ruta_ip(r: str) -> str:
    r = re.sub(r"\{[^}]*\}|:[A-Za-z_]\w*|\$\{[^}]*\}|\*", "{}", (r or "").split("?")[0])
    return "/" + "/".join(x for x in r.strip("/").split("/") if x)


def _rutas_coinciden(a: str, b: str) -> bool:
    a, b = _norm_ruta_ip(a), _norm_ruta_ip(b)
    return a == b or a.endswith(b) or b.endswith(a) if min(len(a), len(b)) > 3 else a == b


def _consumidores_remotos(primary: str, symbol: str) -> list[tuple[str, str, str]]:
    """(proyecto, `path:línea` o fichero, cómo) de quienes llaman por HTTP al
    endpoint que expone `symbol` en `primary`: directo, o a través de un
    gateway (frontend → ruta pública → gateway → `primary`). Sin LLM."""
    if not re.fullmatch(r"[A-Za-z_$][\w$]{2,80}", symbol or "") or not re.fullmatch(r"[\w.\-]{1,120}", primary or ""):
        return []
    t = _get_table()
    rutas = []  # (VERB, path interno)
    for f in t.search().where(f"project = '{primary}' AND type = 'contract' AND text LIKE 'ROUTES:%' "
                              f"AND text LIKE '%{symbol}%'").limit(50).select(["text"]).to_list():
        for m in re.finditer(r"(GET|POST|PUT|PATCH|DELETE)\s+(\S+)\s+en\s+\S+?:\d+\s+::[^;]*?\b" + re.escape(symbol) + r"\b", f["text"]):
            rutas.append((m.group(1), m.group(2)))
    if not rutas:
        return []
    out: list[tuple[str, str, str]] = []
    llamadas = (t.search().where(f"type = 'cross_call' AND project != '{primary}'").limit(200000)
                .select(["project", "text", "branch", "indexed_at"]).to_list())
    publicas = []  # (VERB, ruta pública, gateway)
    for c in llamadas:
        m = re.match(r"CROSS_CALL:\s+(\w+)\s+(\S+)\s+FROM\s+(\S+?)(?:\(\))?\s+(?:TO\s+([\w.\-]+)\s+)?\[([^\]]+)\]", c["text"] or "")
        if not m:
            continue
        verbo, ruta, desde, destino, fich = m.groups()
        for v, r in rutas:
            if verbo == v and _rutas_coinciden(ruta, r) and (destino in (None, primary)):
                if desde.startswith("gateway:"):
                    publicas.append((v, "/" + desde.split(":", 1)[1], c["project"]))
                    out.append((c["project"], fich, f"gateway: expone `{v} /{desde.split(':', 1)[1]}` → `{v} {r}`"))
                else:
                    out.append((c["project"], f"{fich} ({desde})", f"llama directo a `{v} {r}`"))
    for v, pub, gw in publicas:
        for c in llamadas:
            m = re.match(r"CROSS_CALL:\s+(\w+)\s+(\S+)\s+FROM\s+(\S+?)(?:\(\))?\s+(?:TO\s+\S+\s+)?\[([^\]]+)\]", c["text"] or "")
            if m and m.group(1) == v and c["project"] != gw and not m.group(3).startswith("gateway:") \
                    and _rutas_coinciden(m.group(2), pub):
                out.append((c["project"], f"{m.group(4)} ({m.group(3)})", f"llama `{v} {m.group(2)}` vía `{gw}`"))
    vistos, res = set(), []
    for x in out:
        if x not in vistos:
            vistos.add(x)
            res.append(x)
    return res[:20]



def _metodo_que_contiene(project: str, ref: str) -> str | None:
    """Nombre del método/función que contiene `path:línea`, por el chunk de
    código que la cubre (su primera firma). None si no se puede afirmar."""
    path, _, linea = ref.rpartition(":")
    if not linea.isdigit() or "'" in path:
        return None
    t = _get_table()
    mejor = None
    for f in (t.search().where(f"project = '{project}' AND type = 'code' AND path = '{path}'")
              .limit(400).select(["text"]).to_list()):
        m = re.match(r"FILE:[^()\n]+\(Line\s+(\d+)\)\n(.*)", f["text"] or "", re.S)
        if not m:
            continue
        ini, cuerpo = int(m.group(1)), m.group(2)
        fin = ini + cuerpo.count("\n")
        if ini <= int(linea) <= fin and (mejor is None or ini > mejor[0]):
            mf = re.search(r"^\s*(?:export\s+)?(?:(?:public|private|protected|static|async|function|def|const)\s+)*"
                           r"([A-Za-z_$][\w$]*)\s*(?:=\s*(?:async\s*)?\(|[(<])", cuerpo, re.M)
            if mf and mf.group(1) not in ("if", "for", "while", "switch", "return", "catch"):
                mejor = (ini, mf.group(1))
    return mejor[1] if mejor else None



def _contratos_compartidos(primary: str, symbol: str) -> list[str]:
    """Tipos de la firma de `symbol` (DTOs, interfaces) y en qué otros proyectos
    indexados aparece el MISMO nombre de tipo. Coincidencia de nombre: confianza
    inferida, no prueba que sea el mismo fichero."""
    if not re.fullmatch(r"[A-Za-z_$][\w$]{2,80}", symbol or ""):
        return []
    t = _get_table()
    firmas = (t.search().where(f"project = '{primary}' AND type = 'contract' AND text LIKE 'CONTRACT: Method {symbol}(%'")
              .limit(5).select(["text"]).to_list())
    tipos = []
    for f in firmas:
        for tp in re.findall(r"\b([A-Z][A-Za-z0-9]{3,}(?:Dto|DTO|Interface|Request|Response|Payload|Params|Data|Model|Entity|Schema))\b", f["text"]):
            if tp not in tipos:
                tipos.append(tp)
    out = []
    for tp in tipos[:6]:
        otros = sorted({r["project"] for r in t.search().where(
            f"project != '{primary}' AND type = 'contract' AND text LIKE '%{tp}%'").limit(50)
            .select(["project"]).to_list()})
        out.append(f"`{tp}`" + (f" — también aparece en: {', '.join(f'`{o}`' for o in otros)} "
                                "(confianza: inferida por nombre; revisar que siga compatible)"
                                if otros else " — solo en este proyecto"))
    return out



def _tests_registrados(project: str, src_path: str) -> tuple[str | None, bool]:
    """(línea TESTS del fichero, el índice del proyecto ya registra tests).
    Lo segundo distingue "no tiene tests" de "índice anterior a V11.9.124"."""
    if "'" in (src_path or "") or not re.fullmatch(r"[\w.\-]{1,120}", project or ""):
        return None, False
    t = _get_table()
    fila = (t.search().where(f"project = '{project}' AND type = 'contract' AND text LIKE 'TESTS: {src_path} %'")
            .limit(1).select(["text"]).to_list())
    if fila:
        return fila[0]["text"], True
    alguno = t.search().where(f"project = '{project}' AND type = 'contract' AND text LIKE 'TESTS: %'").limit(1).select(["path"]).to_list()
    return None, bool(alguno)



def _definiciones_literales(project: str, task: str) -> list[tuple[int, str, str]]:
    """(score, path:línea, símbolo) de los métodos que la tarea NOMBRA, leídos
    del índice: la firma del contrato da el fichero y el chunk de código, la
    línea. Para cuando los snippets del resumen no traen `ruta:línea`."""
    if not re.fullmatch(r"[\w.\-]{1,120}", project or ""):
        return []
    nombres = [n for n in dict.fromkeys(re.findall(r"\b([a-z_$][a-z0-9_$]*[A-Z][\w$]*|[a-z]+_[a-z_]+)\b", task or ""))][:6]
    t = _get_table()
    out = []
    for n in nombres:
        filas = (t.search().where(f"project = '{project}' AND type = 'code' AND text LIKE '%{n}(%'")
                 .limit(200).select(["path", "text", "branch", "indexed_at"]).to_list())
        if not filas:
            continue
        rama = max(filas, key=lambda r: r.get("indexed_at") or "")["branch"]
        for f in filas:
            if f["branch"] != rama:
                continue
            m = re.match(r"FILE:[^()\n]+\(Line\s+(\d+)\)\n(.*)", f["text"] or "", re.S)
            if not m:
                continue
            for i, l in enumerate(m.group(2).splitlines()):
                if re.match(r"\s*(?:export\s+)?(?:(?:public|private|protected|static|async|function|def|const)\s+)*"
                            + re.escape(n) + r"\s*(?:=\s*(?:async\s*)?\(|[(<])", l):
                    _capa = _ip_capa(f["path"])
                    _sc = 10 + (2 if _capa.startswith("dominio") else -2 if _capa.startswith("adapter-in") else 0)
                    out.append((_sc, f"{f['path']}:{int(m.group(1)) + i}", n))
                    break
    # El que escribe en BD (tiene DB_IMPACT) es la implementación real, no un
    # pasamanos: gana el empate entre servicios homónimos.
    escriben = {r["path"] for n in nombres for r in t.search().where(
        f"project = '{project}' AND type = 'db_impact' AND text LIKE 'DB_IMPACT: {n} %'")
        .limit(20).select(["path"]).to_list()}
    out = [(sc + (3 if ref.rsplit(":", 1)[0] in escriben else 0), ref, n) for sc, ref, n in out]
    out.sort(key=lambda x: -x[0])
    vistos, res = set(), []
    for x in out:
        if x[1] not in vistos:
            vistos.add(x[1]); res.append(x)
    return res


def _ip_capa(path: str) -> str:
    import implementation_plan
    return implementation_plan.capa_de_ruta(path)


def _escrituras_de(project: str, symbol: str) -> list[str]:
    """Líneas DB_IMPACT/DB_READ literales del símbolo: qué tablas toca."""
    if not re.fullmatch(r"[A-Za-z_$][\w$]{2,80}", symbol or ""):
        return []
    t = _get_table()
    return [r["text"][:300] for r in t.search().where(
        f"project = '{project}' AND type = 'db_impact' AND (text LIKE 'DB_IMPACT: {symbol} %' "
        f"OR text LIKE 'DB_READ: {symbol} %')").limit(10).select(["text"]).to_list()]


def _consumidores_literales(project: str, symbol: str, def_path: str) -> tuple[list[str], list[str]]:
    """(llamadores, tests) de `symbol` en la rama más reciente de `project`,
    leídos del índice sin LLM: chunks de código que contienen `symbol(`."""
    if not re.fullmatch(r"[A-Za-z_$][\w$]{2,80}", symbol or "") or not re.fullmatch(r"[\w.\-]{1,120}", project or ""):
        return [], []
    t = _get_table()
    filas = (t.search().where(f"project = '{project}' AND type = 'code' AND text LIKE '%{symbol}(%'")
             .limit(400).select(["path", "text", "branch", "indexed_at"]).to_list())
    if not filas:
        return [], []
    rama = max(filas, key=lambda r: r.get("indexed_at") or "")["branch"]
    # Nombre genérico o definido en varios ficheros: el llamador debe nombrar la clase
    # (ver task_resolver.llamadores). `validate` del validador de terminales no lo llaman
    # los 15 controladores que llaman al validate() del formulario.
    rx_def_l = re.compile(r"^\s*(?:(?:public|private|protected|static|async|function|def|export)\s+)*"
                          + re.escape(symbol) + r"\s*\(", re.M)
    _defs = {f["path"] for f in filas if f["branch"] == rama and rx_def_l.search(f["text"] or "")}
    ancla = None
    try:
        import task_resolver as _trm
        _gen = symbol in _trm._NOMBRES_GENERICOS
    except Exception:
        _gen = False
    if len(_defs) > 1 or _gen:
        stem = def_path.rsplit("/", 1)[-1].split(".")[0]
        base = re.sub(r"(Validator|Service|Repository|Controller|Handler|Helper)$", "", stem) or stem
        ancla = re.compile(r"\b(%s|%s|%s)\b" % (re.escape(stem), re.escape(stem[:1].lower() + stem[1:]), re.escape(base)))
    llam, tests = [], []
    for f in filas:
        if f["branch"] != rama:
            continue
        txt = f["text"] or ""
        if ancla is not None and f["path"] != def_path and not ancla.search(txt):
            continue
        m = re.match(r"FILE:[^()\n]+\(Line\s+(\d+)\)", txt)
        base = int(m.group(1)) if m else 1
        cuerpo = txt[txt.find("\n") + 1:] if txt.startswith("FILE:") else txt
        for i, l in enumerate(cuerpo.splitlines()):
            if re.search(r"(?:\.|\b)" + re.escape(symbol) + r"\s*\(", l) and not re.match(
                    r"\s*(?:export\s+)?(?:(?:public|private|protected|static|async|function|def)\s+)*"
                    + re.escape(symbol) + r"\s*[(<]", l):
                ref = f"{f['path']}:{base + i}"
                es_test = bool(re.search(r"\.(spec|test)\.|/tests?/|/test_", f["path"]))
                (tests if es_test else llam).append(ref)
    llam = [r for r in dict.fromkeys(llam) if not r.startswith(def_path + ":")] + \
           [r for r in dict.fromkeys(llam) if r.startswith(def_path + ":")]
    return list(dict.fromkeys(llam))[:15], list(dict.fromkeys(tests))[:10]


@mcp.tool()
@_with_directive
@_i18n.in_language
@_doc_language
async def analyze_implementation_task(
    task: str,
    projects: list[str] | str | None = None,
    role: str | None = None,
) -> str:
    """From a real task (ticket text, any language, no method names needed) to the change.

    Returns, literally from the index: where each concept of the task lives, which
    project to touch (by evidence), the propagation map (callers, exposed routes,
    who calls them from other projects or through a gateway, tables and who else
    writes and reads them, events and listeners, observers, policies, tests), the
    current schema, code vs config vs infra, the literal bodies to change, the
    project's rules measured by majority and a 9-point plan.

    Args:
        task: the task text as written (pass it verbatim: the same text returns the cached guide).
        role: "planner" or "executor". Without it, inferred from the text: a question or a request
            for a plan is a planner; a concrete task to implement, or one with a ticket (P7-B), is an
            executor. The guide is the same for both; the role only adds its orchestration rules.
        projects: optional list of indexed projects involved. With two projects and
            a comparison question, returns a per-project comparison instead of a plan.
    """
    if not task or not task.strip():
        return "⚠️ Indica la tarea concreta que quieres implementar."

    if isinstance(projects, str):
        projects = [project.strip() for project in projects.split(",") if project.strip()]
    valid_projects = list(dict.fromkeys(
        project.strip() for project in (projects or []) if project and project.strip()
    ))
    primary = valid_projects[0] if valid_projects else os.path.basename(os.getcwd())
    related_projects = valid_projects[1:] or None
    _record_telemetry("analyze_implementation_task", primary)
    _memoria_txt = await _memoria_de_tarea([primary] + (related_projects or []), task)
    _projects_guia = [primary] + (related_projects or [])
    _clave_guia = _guide_cache_key(task, _projects_guia)
    _hit = _read_guide_cache(_clave_guia)
    if _hit:
        # The planner already asked this exact question on this exact index: every agent that
        # repeats it (the sub-agents of the plan) gets the same guide at once, for free.
        try:
            import novus_memory as _mem
            _por_f = [x for p in _projects_guia for x in _mem.files_warning(p, _hit.get("rutas", []))]
        except Exception:
            _por_f = []
        _mem_txt = _memoria_txt + (("## 📌 Lo que decidiste sobre los ficheros de esta tarea\n\n"
                                    + "\n".join(dict.fromkeys(_por_f)) + "\n\n") if _por_f else "")
        return _aviso_rol(task, role) + _guide_freshness(primary) + _build_guide(
            _hit["cuerpo"], _hit["estado"], _mem_txt,
            "⚡ [Guía desde caché: la misma consulta y el mismo índice que la anterior; 0 llamadas al LLM]\n\n"
        ) + _politica_rol(task, role)
    # The same guide already being built (register_plan warms each subtask's guide while the
    # planner launches the sub-agents): wait for it instead of computing it twice. A sub-agent
    # started a second build of its own guide and waited 49 s for what was 10 s away.
    _en_curso = _GUIA_EN_CURSO.get(_clave_guia)
    if _en_curso is not None and not _en_curso.done():
        try:
            await asyncio.wait_for(asyncio.shield(_en_curso), 180)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            _mcp_log(f"guide build in progress did not finish in time; building it here ({_clave_guia[:8]})")
        if _read_guide_cache(_clave_guia):
            return await analyze_implementation_task(task, projects, role)
    _GUIA_EN_CURSO[_clave_guia] = asyncio.get_running_loop().create_future()
    _rutas_guia: list[str] = []

    # H1/H13: la tarea se resuelve contra el índice de TODOS los proyectos de la
    # consulta, sin LLM, y el principal sale por evidencia, no por el orden.
    _res = None
    _secciones = ""
    try:
        import task_resolver as _tr
        _res = await asyncio.get_running_loop().run_in_executor(
            None, _tr.resolver, _get_table(), valid_projects or [primary], task)
        if valid_projects and _res["orden"] and _res["por_project"][_res["orden"][0]]["evidencia"] > 0:
            primary = _res["orden"][0]
            related_projects = [p for p in valid_projects if p != primary] or None
        _secciones = await asyncio.get_running_loop().run_in_executor(
            None, _tr.secciones, _get_table(), _res, primary, valid_projects or [primary], task)
    except Exception as _e:
        _secciones = f"_⚠️ Resolución de la tarea contra el índice incompleta: {_e}_\n"

    # Pregunta de COMPARACIÓN ("cómo se hacía antes en X frente a cómo se hace ahora en Y"):
    # no es una tarea de implementación. Un "símbolo principal a editar" y un plan de 9
    # pasos eran ruido que además apuntaba a un decorador Swagger. Se devuelve la
    # comparación por proyecto y dónde vive cada concepto, sin plan.
    if "## ⚖️ Comparación entre proyectos" in (_secciones or ""):
        _corte = _secciones.find("## 🎯 Proyectos a tocar")
        _cuerpo = _secciones[:_corte] if _corte > 0 else _secciones
        _f = _GUIA_EN_CURSO.pop(_clave_guia, None)
        if _f is not None and not _f.done():
            _f.set_result(False)
        return (f"# Comparación — {', '.join(valid_projects or [primary])}\n\n**Pregunta:** {task}\n\n"
                + _cuerpo.rstrip()
                + "\n\n_Es una pregunta, no una tarea: no hay plan de implementación. Para el cuerpo completo "
                  "de un método, `search_novus_knowledge(\"show me the snippet of <método> in <fichero>\", "
                  "projects=[\"<proyecto>\"])`._\n")

    # `analyze_feature` is single-project by design; the explicit cross-project
    # map below adds related services without mixing their code snippets.
    feature_context = await analyze_feature(
        task,
        projects=[primary] if valid_projects else None,
    )
    feature_context = _compact_implementation_context(feature_context)
    if _secciones:
        # H2/H3/H6/H8: con las secciones literales arriba, de analyze_feature solo
        # quedan sus bloques LITERALES (tablas/DDL, rutas, superficie, puntos de
        # edición). Su prosa (catálogo muestreado, "dependencias" no confirmadas,
        # snippets comentados) metía ruido y se contradecía con lo literal.
        _bloques = re.split(r"(?m)^(?=#{2,3} )", feature_context)
        _keep = [b for b in _bloques if re.match(r"#{2,3} .*(literal del índice|Puntos de edición)", b)]
        # Los "puntos de edición" de analyze_feature salen de una búsqueda semántica
        # amplia: en un monolito Symfony trajo 16 `data()`/`mounted()` de Vue ajenos a la tarea.
        # Solo quedan los que caen en ficheros que el resolver ya señaló.
        try:
            _fich_res = {c["path"] for _pp in (_res.get("por_project") or {}).values() for c in _pp["cands"][:30]}
        except Exception:
            _fich_res = set()
        _filtrados = []
        for b in _keep:
            if b.lstrip("#").strip().startswith("Puntos de edición"):
                _lin = b.splitlines()
                _items = [l for l in _lin if l.startswith("- `")]
                _buenos = [l for l in _items if l[3:].split(":", 1)[0] in _fich_res]
                if not _buenos:
                    continue
                b = "\n".join([l for l in _lin if not l.startswith("- `") and not l.startswith("Mostrando ")]
                              + _buenos) + "\n\n"
            _filtrados.append(b)
        _keep = _filtrados
        feature_context = ("_De `analyze_feature` solo se conservan sus bloques literales; la prosa del "
                           "modelo se omite (lo verificado va arriba)._\n\n" + "".join(_keep)) if _keep else ""
    if _secciones and len(feature_context) > 12000:
        _c = feature_context.rfind("\n", 0, 12000)
        feature_context = (feature_context[:_c].rstrip() + "\n\n_… contexto de feature recortado: lo "
                           "esencial está arriba, literal; entero con `analyze_feature`._\n")

    # Los tests salen del índice, literales: cada fichero fuente registra sus
    # tests hermanos y sus casos en el sync (contrato TESTS:). Antes se lanzaba
    # una consulta "show me the snippet of tests" por el LLM: traía 340 líneas
    # de snippets, código escrito por el modelo y doblaba el tamaño (B1).
    test_paths: list[str] = []
    literal_tests = ("NO_DATA: el fichero principal no tiene tests registrados en el índice "
                     "(ver el punto 8 del plan).")
    test_plan = _implementation_test_plan(feature_context)
    reuse_notes = _implementation_reuse_notes(feature_context)
    project_impact = await _implementation_cross_project_context(
        primary,
        task,
        related_projects,
    )
    project_role = _implementation_project_role(primary, project_impact)

    # Acción 5: consumidores locales del símbolo principal.
    import implementation_plan as _ip
    # Lo que la tarea NOMBRA, del índice, va primero; luego lo de los snippets.
    _defs = await asyncio.get_running_loop().run_in_executor(
        None, _definiciones_literales, primary, task)
    _res_c = []
    if _res and primary in (_res.get("por_project") or {}):
        import task_resolver as _tr
        _dp = _tr.cargar(_get_table(), primary)
        for _c in _res["por_project"][primary]["cands"][:6]:
            _ln, _b = _tr.definicion(_dp, _c["name"], _c["path"])
            _res_c.append((int(_c["score"] * 10), f"{_c['path']}:{_ln or 1}", _c["name"]))
    # H20: si la tarea es de una pieza técnica (logs, redis, cognito, postgres…) los
    # puntos de cambio son sus ficheros de configuración, no un método cualquiera.
    _cfg = []
    try:
        import task_resolver as _tr
        _cfg = [(90, f"{f}:1", f.rsplit("/", 1)[-1]) for _p, f in
                _tr.ficheros_de_configuracion(_get_table(), [primary], task)][:4]
    except Exception:
        _cfg = []
    if _cfg:
        _res_c = _cfg + _res_c
    _vistos = {d[1] for d in _defs}
    _cands = _defs + [c for c in _res_c if c[1] not in _vistos]
    _vistos |= {c[1] for c in _cands}
    _cands += [c for c in _ip.candidatos_edicion(feature_context, task)
               if c[0] > 0 and c[1] not in _vistos]
    consumers = "NO_DATA: sin símbolo principal no se pueden listar consumidores."
    if _cands:
        _sym = _cands[0][2].split(".")[-1]
        _clase = re.sub(r"\.\w+$", "", os.path.basename(_cands[0][1].rsplit(":", 1)[0]))
        try:
            import implementation_plan as _ipm
            _llam, _tst = await asyncio.get_running_loop().run_in_executor(
                None, _consumidores_literales, primary, _sym, _cands[0][1].rsplit(":", 1)[0])
            if _tst:
                test_paths = list(dict.fromkeys(test_paths + [t.rsplit(":", 1)[0] for t in _tst]))
            consumers = (
                (f"Nivel 1 — llamadas literales a `{_sym}` en `{primary}` (confianza: literal del índice, sin LLM):\n"
                 + "\n".join(f"- `{r}` — {_ipm.capa_de_ruta(r.rsplit(':', 1)[0])}" for r in _llam))
                if _llam else
                f"Ningún otro chunk de código de `{primary}` llama a `{_sym}(`: si es un endpoint, su consumidor "
                "es externo (ver relaciones entre proyectos).")
            if _tst:
                consumers += "\nTests que lo ejercitan (actualizarlos): " + ", ".join(f"`{t}`" for t in _tst)
            # Nivel 2: quién llama a los llamantes (confianza: inferida, porque el
            # método que contiene la llamada se deduce del chunk que la cubre).
            _n2 = []
            for _ref in _llam[:6]:
                _padre = await asyncio.get_running_loop().run_in_executor(
                    None, _metodo_que_contiene, primary, _ref)
                if _padre and _padre != _sym:
                    _l2, _t2 = await asyncio.get_running_loop().run_in_executor(
                        None, _consumidores_literales, primary, _padre, _ref.rsplit(":", 1)[0])
                    _n2 += [(_padre, r) for r in _l2[:5]]
            if _n2:
                consumers += ("\nNivel 2 (confianza: inferida — llamantes de los llamantes):\n"
                              + "\n".join(f"- `{r}` llama a `{p}`" for p, r in _n2[:12]))
            _tl, _reg = await asyncio.get_running_loop().run_in_executor(
                None, _tests_registrados, primary, _cands[0][1].rsplit(":", 1)[0])
            if _tl:
                _rutas_t = re.findall(r"(?:cubierto por | ;; )(\S+) \(", _tl)
                test_paths = list(dict.fromkeys(test_paths + _rutas_t))
                literal_tests = _tl[:3000]
                consumers += "\nTests existentes del fichero (actualizarlos): " + _tl[:1500]
            elif _reg:
                consumers += ("\nEl fichero principal NO tiene tests hermanos (verificado en el sync): "
                              "créalos siguiendo la convención TESTS del proyecto.")
            _bd = await asyncio.get_running_loop().run_in_executor(None, _escrituras_de, primary, _sym)
            # Nombre genérico (`handle`, `__invoke`): solo las escrituras de SU fichero, no las
            # de los otros 20 `handle` del proyecto.
            _fich = _cands[0][1].rsplit(":", 1)[0]
            _bd = [x for x in (_bd or []) if f"[{_fich}]" in x] or [x for x in (_bd or []) if _fich in x]
            if _bd:
                consumers += "\nBase de datos (literal del índice):\n" + "\n".join(f"- `{x}`" for x in _bd)
            _cc = await asyncio.get_running_loop().run_in_executor(
                None, _contratos_compartidos, primary, _sym)
            if _cc:
                consumers += "\nContratos de la firma (DTOs/tipos):\n" + "\n".join(f"- {x}" for x in _cc)
            _rem = await asyncio.get_running_loop().run_in_executor(
                None, _consumidores_remotos, primary, _sym)
            if _rem:
                consumers += ("\nConsumidores en OTROS proyectos del endpoint de `" + _sym
                              + "` (literal del índice: llamadas HTTP y rutas de gateway):\n"
                              + "\n".join(f"- `{pr}`: `{fi}` — {como}" for pr, fi, como in _rem))
                for pr, _fi, _como in _rem:
                    if pr not in (related_projects or []) and pr != primary:
                        related_projects = (related_projects or []) + [pr]
                if project_impact.startswith("No se encontró una relación HTTP directa"):
                    project_impact = ""     # el índice sí tiene consumidores: el aviso los contradecía
                project_impact = (project_impact + "\n" + "\n".join(
                    f"📂 {pr}:\n      ➜ atiende {primary}: ({como})" for pr, _fi, como in _rem)).strip("\n")
        except Exception as _e:
            consumers = f"CONTEXTO PARCIAL: la búsqueda de consumidores falló ({_e}); no asumir que no hay."
    _evid = {}
    if _res:
        _top = max((v["evidencia"] for v in _res["por_project"].values()), default=0) or 1
        for _p, _v in _res["por_project"].items():
            if _p == primary:
                continue
            _evid[_p] = ("**afectado** por evidencia: se edita después del principal" if _v["evidencia"] >= 0.45 * _top
                         else "evidencia débil: solo verificar, probablemente no se toca" if _v["evidencia"] > 0
                         else "sin evidencia en el código: no se toca")
    # Puntos 6 y 8 con los cuerpos literales del resolvedor (no con la prosa del modelo)
    _m_cuerpos = re.search(r"(?ms)^## 📄 Cuerpos literales.*?(?=^## |\Z)", _secciones or "")
    if _m_cuerpos:
        _snip = "## 📦 SNIPPETS\n" + _m_cuerpos.group(0).split("\n", 1)[1]
        test_plan = _implementation_test_plan(_snip)
        reuse_notes = _implementation_reuse_notes(_snip)
    _reglas = None
    try:
        import task_resolver as _tr
        _reglas = _tr.conventions_por_mayoria(_tr.cargar(_get_table(), primary)) or None
    except Exception:
        _reglas = None
    plan = _ip.plantilla(task, primary, feature_context, consumers, test_paths,
                         reuse_notes, test_plan, project_impact,
                         related_projects, candidatos=_cands, reglas=_reglas, evidencia=_evid,
                         impact_tecnico="## ⚙️" in (_secciones or ""))

    status = "LISTO PARA EMPEZAR"
    if "TIMEOUT" in feature_context or "Error subquery" in feature_context:
        status = "CONTEXTO PARCIAL — hay secciones que fallaron; no asumir que están vacías"
    elif not test_paths:
        status += "; no hay tests indexados para esta tarea, añadirlos antes de cerrar"
    try:
        import novus_memory as _mem
        _rutas = list(dict.fromkeys(re.findall(r"`([\w./\-]+\.\w+)(?::\d+)?`", _secciones or "")))[:60]
        _rutas_guia = _rutas
        _por_fichero = [x for p in [primary] + (related_projects or []) for x in _mem.files_warning(p, _rutas)]
    except Exception:
        _por_fichero = []
    _historia_txt = ""
    try:
        _raiz = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                               check=False).stdout.strip() or os.getcwd()
        if os.path.basename(_raiz) == primary and _rutas:
            import history as _hist
            _lineas_h = await asyncio.get_running_loop().run_in_executor(
                None, _hist.por_que, _raiz, [r for r in _rutas if os.path.exists(os.path.join(_raiz, r))][:8])
            if _lineas_h:
                _historia_txt = ("## 🕰️ Por qué el código es así (historial de git de estos ficheros)\n\n"
                                 + "\n".join(_lineas_h)
                                 + "\n\n_Commits que explican algo (cuerpo o un porqué), no todos. Si un cambio "
                                   "contradice uno de estos motivos, pregunta antes._\n\n")
    except Exception:
        _historia_txt = ""
    if _por_fichero:
        _memoria_txt += ("## 📌 Lo que decidiste sobre los ficheros de esta tarea\n\n"
                         + "\n".join(dict.fromkeys(_por_fichero)) + "\n\n")
    _cuerpo = (
        f"# Guía de implementación — {primary}\n\n"
        f"**Tarea:** {task}\n\n"
        "<<NOVUS_MEMORIA>>"
        f"**Rol del proyecto:** {project_role}\n\n"
        "**Preparación:** <<NOVUS_ESTADO>>. Usa solo las referencias literales del "
        "reporte; los bloques de modelo no son código fuente.\n\n"
        f"{_secciones}\n"
        f"{_historia_txt}"
        f"{plan}\n"
        "## Contexto de feature\n\n"
        f"{feature_context}\n\n"
        "## Tests existentes localizados\n\n"
        f"{literal_tests}\n\n"
        "## Reutilización y colaboradores existentes\n\n"
        f"{reuse_notes}\n\n"
        "## Casos de prueba sugeridos desde el código literal\n\n"
        f"{test_plan}\n\n"
        "## Relaciones e impacto entre proyectos\n\n"
        f"{project_impact}\n\n"
        f"{_implementation_gap_queries(primary)}"
    )
    _save_guide_cache(_clave_guia, {"cuerpo": _cuerpo, "estado": status, "rutas": _rutas_guia})
    _fut = _GUIA_EN_CURSO.pop(_clave_guia, None)
    if _fut is not None and not _fut.done():
        _fut.set_result(True)
    return (_aviso_rol(task, role) + _guide_freshness(primary)
            + _build_guide(_cuerpo, status, _memoria_txt) + _politica_rol(task, role))


_GUIDE_CACHE_DIR = os.path.expanduser("~/.novus-rag/cache/guides")
_GUIA_EN_CURSO: dict[str, "asyncio.Future"] = {}   # guide key -> the build in progress


def _guide_cache_key(task: str, projects: list[str]) -> str:
    """Same text + same projects + same index state = the same guide. Any re-index (a merge
    picked up by the post-merge, an update) changes `_index_stamp` and with it the key."""
    import hashlib
    base = "\x1f".join([task.strip(), ",".join(projects), _index_stamp(projects), NOVUS_VER,
                         str(novus_config.output_language()), "operation-evidence-v1"])
    return hashlib.sha256(base.encode()).hexdigest()[:32]


def _read_guide_cache(clave: str) -> dict | None:
    try:
        with open(os.path.join(_GUIDE_CACHE_DIR, clave + ".json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save_guide_cache(clave: str, datos: dict) -> None:
    try:
        os.makedirs(_GUIDE_CACHE_DIR, exist_ok=True)
        tmp = os.path.join(_GUIDE_CACHE_DIR, clave + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False)
        os.replace(tmp, os.path.join(_GUIDE_CACHE_DIR, clave + ".json"))
        # A guide stops being valid at the next re-index anyway: keep a week, so the folder
        # does not grow forever (each guide is ~16 KB).
        limite = time.time() - 7 * 86400
        for f in os.listdir(_GUIDE_CACHE_DIR):
            ruta = os.path.join(_GUIDE_CACHE_DIR, f)
            if os.path.getmtime(ruta) < limite:
                os.remove(ruta)
    except OSError:
        pass  # without a cache the guide is just computed again


def _aviso_rol(task: str, role: str | None) -> str:
    """One line on top for a planner: the playbook is at the end and a model that starts implementing
    from the guide never reads it (one implemented and committed a whole feature before any approval)."""
    try:
        import orchestrator as _orq
        if _orq.rol(task, role) != "planner":
            return ""
    except Exception:
        return ""
    if _language_output() == "es":
        return ("> 🧭 **Rol planificador.** Propón el plan y espera la aprobación del usuario: hasta entonces no "
                "escribas nada (código, commits, `remember`, `register_plan`). Tus pasos están al final.\n\n")
    return ("> 🧭 **Planner role.** Propose the plan and wait for the user's approval: until then write nothing "
            "(code, commits, `remember`, `register_plan`). Your steps are at the end.\n\n")


def _politica_rol(task: str, role: str | None) -> str:
    """The orchestration rules for whoever asked; the guide above is the same for both roles."""
    try:
        import orchestrator as _orq
        return "\n---\n\n" + _orq.politica(_orq.rol(task, role), task)
    except Exception:
        return ""


def _guide_freshness(project: str) -> str:
    """Whether the index still describes the branch, checked on EVERY guide (cached or not).

    The guide is built from the index, never from the disk. Between a merge and the end of the
    background `novus-rag update` the index is behind: say so at the top instead of refusing, so
    agents are not blocked during those minutes."""
    try:
        root = _git_out(["rev-parse", "--show-toplevel"], os.getcwd())
        if not root or os.path.basename(root) != project:
            return ""   # another repo: it cannot be checked from here, and unverifiable is not stale
        safe = project.replace("'", "''")
        rows = (_get_table().search().where(f"project = '{safe}'")
                .select(["project", "branch", "commit_sha", "indexed_at"]).limit(400).to_list())
        if not rows:
            return ""
        rama = max(rows, key=lambda r: r.get("indexed_at") or "")["branch"]
        movio = _rama_se_movio(rows, root, rama, project)
    except Exception:
        return ""
    if not movio:
        return ""
    return (f"⚠️ [Índice por detrás: `{project}` está indexado en `{movio[0][:8]}` y la rama `{rama}` ya está "
            f"en `{movio[1][:8]}`. Si acaba de entrar un merge, se está reindexando en segundo plano. Relee "
            "los ficheros que vayas a tocar antes de editarlos, o espera a que termine `novus-rag update`.]\n\n")


def _implementation_gap_queries(project: str) -> str:
    return (
        "## Verificación antes de editar\n\n"
        "Si aparece **[CUERPO NO INDEXADO]**, ejecuta la consulta indicada y lee el rango "
        "`path:line` confirmado en el fichero antes de editar.\n\n"
        "Si faltan convenciones de pruebas, consulta "
        f'`search_novus_knowledge("project test conventions Jest integration", '
        f'type_filter="conventions", projects=[{json.dumps(project)}])`.'
    )


def _compact_mcp_answer(text: str) -> str:
    """Keep large reports below client limits and preserve the uncut output."""
    if len(text) <= 16_000:
        return text
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix="novus-rag-",
                                         suffix=".md", delete=False) as report:
            report.write(text)
    except OSError:
        return text
    cut = text.rfind("\n", 0, 14_000)
    if cut < 7_000:
        cut = 14_000
    return (f"⚠️ **Respuesta compacta** · Archivo completo: `{report.name}`\n\n"
            f"{text[:cut]}\n\n… Continúa en el archivo completo señalado arriba.")


def _build_guide(cuerpo: str, estado: str, memoria: str, cache: str = "") -> str:
    """The memory is always fresh: a task may have been postponed or closed since."""
    if "⛔" in memoria or "✅ **" in memoria or "🚫" in memoria:
        estado = "⛔ CONFIRMAR CON EL USUARIO ANTES DE EMPEZAR (ver la memoria del proyecto) — " + estado
    texto = cuerpo.replace("<<NOVUS_MEMORIA>>", memoria, 1).replace("<<NOVUS_ESTADO>>", estado, 1)
    return _compact_mcp_answer(cache + texto)


def _lineas_cambiadas(abs_path: str) -> set[int] | None:
    """Lines of a file that this change touched: uncommitted against HEAD, or, when it is already
    committed, in the last commit that touched it. None = new or untracked file (judge it all)."""
    d = os.path.dirname(abs_path)
    def g(*a):
        r = subprocess.run(["git", *a], cwd=d, capture_output=True, text=True, check=False)
        return r.stdout if r.returncode == 0 else None
    if g("ls-files", "--error-unmatch", abs_path) is None:
        return None
    diff = g("diff", "-U0", "--no-color", "HEAD", "--", abs_path) or ""
    if not diff.strip():
        diff = g("diff", "-U0", "--no-color", "HEAD~1", "HEAD", "--", abs_path) or ""
    if "new file mode" in diff:
        return None
    out: set[int] = set()
    for m in re.finditer(r"^@@ .*?\+(\d+)(?:,(\d+))? @@", diff, re.M):
        ini, n = int(m.group(1)), int(m.group(2) or 1)
        out.update(range(ini, ini + n))
    return out


async def _memoria_de_tarea(proyectos: list[str], texto: str) -> str:
    """What Engram remembers about this task in these projects ('' without Engram or matches).

    Word matching misses a task written in another language than the memory (measured: an agent
    rewrote "Compartir notas con enlace público" in English and implemented a postponed task).
    When words find nothing but the project has open tasks or decisions, the RAG's LLM decides
    by meaning which of them this task is about."""
    try:
        import novus_memory as _mem
    except Exception:
        return ""
    partes = []
    for p in dict.fromkeys(proyectos):
        try:
            aviso = _mem.task_warning(p, texto)
            if not aviso:
                cands = _mem.candidates(p)
                ids = await _memoria_por_significado(texto, cands) if cands else set()
                aviso = _mem.task_warning(p, texto, ids) if ids else ""
        except Exception:
            aviso = ""
        if aviso:
            partes.append(aviso)
    return ("\n".join(partes) + "\n") if partes else ""


async def _memoria_por_significado(texto: str, cands: list[dict]) -> set:
    lista = "\n".join(f"{i + 1}. {e['title']}" + (f" (plan: {e['plan']})" if e.get("plan") else "")
                      for i, e in enumerate(cands))
    prompt = ("Task (any language):\n" + texto[:1200] + "\n\nRemembered tasks and decisions of the project:\n"
              + lista + "\n\nWhich numbers are about THIS SAME piece of work (the same feature, even if worded "
              "or written in another language)? The same object with a different action is NOT the same work "
              "(\"print a note\" is not \"copy a note\"). When unsure, NONE. Answer only the numbers separated "
              "by commas, or NONE.")
    try:
        r = await asyncio.wait_for(llm.complete(prompt, max_tokens=600, timeout=20,
                                                openrouter=_triage_client, openrouter_model=TRIAGE_MODEL,
                                                openrouter_temperature=0.0), timeout=30)
    except Exception:
        return set()
    nums = {int(n) for n in re.findall(r"\d+", r.text or "") if 0 < int(n) <= len(cands)}
    return {cands[n - 1]["id"] for n in nums}


def _seed_file_in_index(project: str, branch: str | None, path: str) -> bool:
    """True when `path` is indexed for this project/branch (never raises)."""
    try:
        safe_project = project.replace("'", "''")
        where = f"project = '{safe_project}' AND path = '{path.replace(chr(39), chr(39) * 2)}'"
        if branch:
            where = (f"project = '{safe_project}' AND branch = "
                     f"'{branch.replace(chr(39), chr(39) * 2)}' AND path = "
                     f"'{path.replace(chr(39), chr(39) * 2)}'")
        return _get_table().count_rows(where) > 0
    except Exception:  # noqa: BLE001 - a missing index only means "not indexed"
        return False


async def _engram_seeds(project: str, feature: str,
                        branch: str | None) -> tuple[list[str], list[str]]:
    """(files, titles) of remembered tasks/decisions this feature is about.

    An entry qualifies when its title shares a meaningful term with the feature
    or when at least one of its linked files exists in the index. Titles keep
    their original language: the retrieval queries carry them as extra terms so
    a memory written in another language can reach the code. Empty on no
    memory, no match, or any failure: the caller then behaves exactly as before.
    """
    try:
        import novus_memory as _mem
    except Exception:  # noqa: BLE001 - no Engram installed means no seeds
        return [], []
    try:
        entries = _mem.read(project)
    except Exception:  # noqa: BLE001 - unreadable memory means no seeds
        return [], []
    tokens = _mem._tokens(feature) if hasattr(_mem, "_tokens") else set()
    paths: list[str] = []
    titles: list[str] = []
    checked: dict[str, bool] = {}
    for entry in entries:
        if entry.get("kind") not in ("task", "decision"):
            continue
        title = entry.get("title") or ""
        if not title:
            continue
        files = [f.strip() for f in re.split(r"[,\s]+", entry.get("files") or "")
                 if f.strip()]
        title_tokens = (_mem._tokens(title + " " + entry.get("plan", ""))
                        if hasattr(_mem, "_tokens") else set())
        # Only terms long enough to mean something: "all"/"new" would seed half
        # the memory. The same _tokens helper already drops the generic ones.
        by_title = bool(tokens & {t for t in title_tokens if len(t) >= 4})
        if by_title:
            # A title match uses every file the memory links.
            used = files
        else:
            # Otherwise the entry only qualifies through files that really exist
            # in this index (probed once per call; never assumed).
            used = []
            for f in files:
                if f not in checked:
                    checked[f] = (not any(c in f for c in "*?[]")) and _seed_file_in_index(
                        project, branch, f)
                if checked[f] and f not in used:
                    used.append(f)
            if not used:
                continue
        for f in used:
            if f not in paths:
                paths.append(f)
        if title not in titles:
            titles.append(title)
        if len(titles) >= 3:
            break
    return paths[:8], titles


def _expand_with_seeds(intent_name: str, query: str,
                       paths: list[str], titles: list[str]) -> str:
    """Append Engram hints to a retrieval query; never changes it without seeds."""
    if not paths and not titles:
        return query
    terms: list[str] = []
    if intent_name in _ENGRAM_SEED_INTENTS:
        terms.extend(paths)
    terms.extend(titles)
    if not terms:
        return query
    return query + _ENGRAM_SEED_MARK + " " + " ".join(terms)


@mcp.tool()
@_i18n.in_language
@_doc_language
async def remember(kind: str, title: str, project: str | None = None, detail: str = "",
                   status: str | None = None, plan: str | None = None, until: str | None = None,
                   why: str | None = None, rule: str | None = None, role: str | None = None,
                   with_project: str | None = None, replace: bool = False,
                   files: list[str] | str | None = None) -> str:
    """Saves what the USER decided into the project's memory (Engram), so every new chat knows it.

    Call it WITHOUT being asked whenever the user states something the code cannot show:
      kind="task"       a task/phase and its state. status: pending | in_progress | done |
                        postponed | cancelled. Same project + title = same entry, so calling
                        it again with status="done" closes it. Use plan= for the plan/phase,
                        until= (YYYY-MM-DD) and why= for a postponement.
      kind="decision"   a decision and its reason (detail=), optional until=.
      kind="convention" a convention the user dictates; it WINS over the measured pattern.
                        rule= makes it enforceable by review_change: lang=en | order=first |
                        case=camelCase | verb.delete=remove | table_lang=es | table_case=snake_case |
                        table_plural=plural | col_lang=en | col_case=snake_case | fk=<entidad>_id |
                        route_case=kebab-case | file_case=kebab-case (several: "lang=en; case=camelCase").
      kind="relation"   how projects relate: role= back | front | gateway | worker | ...,
                        with_project= the other project.
    files= links the entry to files, folders or globs (`src/orders/`, `**/*.dto.ts`): whoever
    touches them later sees it in review_change and analyze_implementation_task.
    `project` defaults to the current folder's project. Mark tasks done as soon as they are done.
    If it contradicts the memory (a rule with another value, or an entry with almost the same
    title) nothing is saved and the answer says what clashes: ask the user which one holds, then
    call again with replace=True (the old rule is dropped) or reuse the existing title."""
    import novus_memory as _mem
    proj = project or os.path.basename(os.getcwd())
    if re.match(r"^\s*P\d+(?:-[A-Z]+)?\s*:", title or ""):
        # Plan tickets belong to register_plan/update_subtask: two planners wrote "P6: ..." with
        # remember before the user had approved anything, and the next planner read it as a plan.
        return ("⚠️ No se guardó: los títulos `P<n>:` y `P<n>-X:` son de los planes. Un plan aprobado se "
                "registra con `register_plan` y avanza con `update_subtask`; uno sin aprobar no se guarda.")
    try:
        ref = await asyncio.get_running_loop().run_in_executor(
            None, lambda: _mem.save(proj, kind, title, detail, status=status or "", plan=plan or "",
                                       until=until or "", why=why or "", rule=rule or "", role=role or "",
                                       files=", ".join(files) if isinstance(files, list) else (files or ""),
                                       replace=replace, **{"with": with_project or ""}))
    except _mem.Contradiccion as e:
        return (f"⚠️ No se guardó: contradice la memoria de `{proj}`. {e}. Pregunta al usuario cuál vale; "
                "si es la nueva, vuelve a llamar con replace=True.")
    except (ValueError, RuntimeError) as e:
        return f"⚠️ No se guardó: {e}"
    return f"🧠 Guardado en la memoria de `{proj}` ({kind}: {title}) {ref}."


@mcp.tool()
@_i18n.in_language
@_doc_language
async def forget(kind: str, title: str, project: str | None = None) -> str:
    """Removes an entry from the project's memory when the user says it no longer applies
    ("forget that", "we are not doing that any more", a convention they take back). The memory
    belongs to the RAG: keep it true. A task that was simply dropped is better kept with
    status="cancelled" (the history matters); forget is for what should never have been saved
    or the user explicitly wants gone."""
    import novus_memory as _mem
    proj = project or os.path.basename(os.getcwd())
    try:
        n = await asyncio.get_running_loop().run_in_executor(None, _mem.forget, proj, kind, title)
    except Exception as e:
        return f"⚠️ No se pudo forget: {e}"
    return (f"🧠 Olvidado de la memoria de `{proj}` ({kind}: {title})." if n
            else f"⚠️ No hay nada en la memoria de `{proj}` que se parezca a ({kind}: {title}).")


@mcp.tool()
@_i18n.in_language
@_doc_language
async def register_plan(title: str, task: str, subtasks: list[dict], project: str | None = None) -> str:
    """Planner only, once the user approved the plan: saves it in the project memory and returns,
    per subtask, its ticket (P7-A, P7-B…) and its ready **brief**. `subtasks`: [{"title": ...,
    "detail": ..., "files": [...], "workdir": "<its worktree>", "branch": "feat/…",
    "depends_on": ["P7-A"], "queries": ["<RAG queries you already ran that serve it>"]}]. Each
    subtask's guide is prepared in the cache meanwhile; its `queries` go in the brief, so the
    sub-agent repeats them from the cache instead of asking new ones. Hand each
    brief to its sub-agent as it comes: it carries the guide call, the review with its ticket,
    the project's commit style and what to return."""
    import orchestrator as _orq
    proj = project or os.path.basename(os.getcwd())
    try:
        r = await asyncio.get_running_loop().run_in_executor(
            None, _orq.register_plan, proj, title, task, subtasks)
    except (ValueError, RuntimeError, KeyError) as e:
        return f"⚠️ No se registró el plan: {e}"
    _warm_subtask_guides(proj, [t["query"] for t in r["tickets"]])
    solo = _orq.modo(task)[0] == "solo"
    partes = [f"🧭 Plan **{r['plan']}** registrado en la memoria de `{proj}`. La guía de cada subtarea "
              "se está preparando en caché. "
              + ("Sin subagentes: ejecuta tú cada subtarea en orden, siguiendo su encargo como lista de pasos "
                 "(sin `workdir`, en tu rama).\n" if solo else "Pasa a cada subagente su encargo tal cual:\n")]
    for t in r["tickets"]:
        partes.append(f"## {t['ticket']}: {t['title']}\n\n```text\n{t['brief']}\n```\n")
    return "\n".join(partes)


_WARMING: set[asyncio.Task] = set()


def _warm_subtask_guides(project: str, queries: list[str]) -> None:
    """One guide per subtask, prepared together, so a sub-agent's first call is a cache hit with
    the guide of its own part (or waits for the build already running, never starts a second)."""
    async def _una(q: str) -> None:
        try:
            await analyze_implementation_task(q, [project], "executor")
        except Exception as e:  # a cold guide is slower, never wrong
            print(f"[register_plan] guide not prepared for {q[:40]!r}: {e}", file=sys.stderr)

    async def _run() -> None:
        # All at once: the server answers several calls together, and a sub-agent launched right
        # after register_plan should not wait behind the guides of the subtasks before it.
        await asyncio.gather(*(_una(q) for q in queries))
    task = asyncio.get_running_loop().create_task(_run())
    _WARMING.add(task)
    task.add_done_callback(_WARMING.discard)


@mcp.tool()
@_i18n.in_language
@_doc_language
async def update_subtask(ticket: str, status: str | None = None, thread: str | None = None,
                         model: str | None = None, commit: str | None = None,
                         project: str | None = None, reason: str | None = None) -> str:
    """Updates one subtask of a plan: status (pending | in_progress | done | blocked | cancelled),
    the thread that runs it, the model that answered and the commit. The planner sets in_progress,
    thread and model when it launches a sub-agent; the executor sets done with its commit, or with
    `reason` when nothing had to change (it already existed)."""
    import orchestrator as _orq
    proj = project or os.path.basename(os.getcwd())
    try:
        await asyncio.get_running_loop().run_in_executor(
            None, lambda: _orq.actualizar(proj, ticket, status=status, thread=thread or "",
                                          model=model or "", commit=commit or "",
                                          reason=reason or ""))
    except (ValueError, RuntimeError) as e:
        return f"⚠️ No se actualizó: {e}"
    return f"🧭 `{ticket}` actualizada" + (f" ({status})" if status else "") + "."


@mcp.tool()
@_i18n.in_language
@_doc_language
async def plan_status(plan: str, project: str | None = None) -> str:
    """The plan's summary from the memory: each subtask with its state, model, thread and commit,
    and what is left. The planner closes a plan with it; a new chat resumes from it."""
    import orchestrator as _orq
    proj = project or os.path.basename(os.getcwd())
    return await asyncio.get_running_loop().run_in_executor(None, _orq.estado_plan, proj, plan)


@mcp.tool()
@_i18n.in_language
@_doc_language
async def project_memory(project: str | None = None, query: str | None = None) -> str:
    """Where we left it: the project's memory in Engram (tasks by state, decisions, the user's
    conventions and the relations between projects). With `query`, only what matches it
    (e.g. "first part of the export plan"). Call it at the start of a new chat, and whenever the
    user asks whether something was done, decided or postponed. What the user decided wins
    over what the code suggests."""
    import novus_memory as _mem
    proj = project or os.path.basename(os.getcwd())
    if not _mem.available():
        return ("⚠️ Engram no está instalado: no hay memoria entre chats. "
                "https://github.com/Gentleman-Programming/engram")
    proposito = await asyncio.get_running_loop().run_in_executor(None, _proposito_project, proj)
    cuerpo = await asyncio.get_running_loop().run_in_executor(None, _mem.estado, proj, query)
    if proposito:
        cuerpo = cuerpo.replace("\n", f"\n🎯 {proposito}\n", 1)   # tras el título: el para qué, primero
    return cuerpo


def _proposito_project(project: str) -> str:
    """La línea PROPOSITO del chunk de conventions del proyecto (lo que el indexador dedujo al
    indexarlo: qué es y para quién). '' si el proyecto no está indexado o no la trae."""
    try:
        filas = (_get_table().search()
                 .where(f"project = '{project.replace(chr(39), '')}' AND type = 'conventions'")
                 .select(["text"]).limit(1).to_list())
        m = re.search(r"PROPOSITO:\s*(.+)", filas[0]["text"] or "") if filas else None
        return m.group(1).strip() if m else ""
    except Exception:
        return ""


def _bloque_nombres(project: str) -> str:
    """The project's naming pattern, measured on its own methods, as instructions."""
    try:
        import task_resolver as _tr
        lineas = _tr._nombres(_tr.cargar(_get_table(), project))
    except Exception:
        return ""
    if not lineas:
        return ""
    return ("\n\n### ✍️ Cómo nombrar lo que crees (patrón medido en su propio código)\n"
            + "\n".join(lineas)
            + "\n- Cada método nuevo sigue este patrón; `review_change` lo comprueba y señala el que no.\n")


@mcp.tool()
@_with_directive
@_i18n.in_language
@_doc_language
async def review_change(paths: list[str] | str, project: str | None = None,
                        ticket: str | None = None) -> str:
    """Reviews edited files in ONE call. MANDATORY after every Edit/Write and before
    declaring a task done. Per file it runs:
      1. The project's compiler/linter (tsc, eslint, phpstan, ruff):
         [VERIFY_OK] | [VERIFY_FAILED] with the raw errors | [VERIFY_SKIP] reason=...
      2. The project's naming pattern, measured on its own indexed methods: language
         of the verbs, verb first or last (`editUser` vs `userEdit`), the verb the
         project uses for each action (`delete` vs `remove`) and the case style.
         Each new name that breaks it comes with the name to use instead.
      3. Majority rules (no `any`, logger, layers, validated DTOs), callers of the
         changed code outside the edit and tests that were not touched.
      4. Hygiene, security and operations on the changed lines: keys in the code, a real
         `.env`, env vars missing from `.env.example`, branch prefix, SQL with pasted values,
         TLS off, eval, raw HTML, shell commands from variables, prompt injection, debug
         leftovers, schema changes outside the migrations, hard-coded localhost, dropped
         databases, swallowed errors; and per route handler: another user's id in the URL,
         role from the body, unguarded /admin, price from the client, unsigned webhooks,
         read-then-write races, logins without attempt limits, unchecked uploads.
      5. Non-blocking documentation consistency: subcommands of novus_cli.py missing from
         docs/COMMANDS.md or docs-es/COMMANDS.md, docs/X.md changed without its docs-es/X.md
         counterpart (or vice versa), and subcommands not covered by novus_help.py. Warnings
         only, never VERIFY_FAILED; skipped silently when the doc does not exist.
    Loop Edit + review_change until there is no ❌ and no VERIFY_FAILED, at most 3 times:
    with `ticket` (a plan's subtask) the third failure blocks the subtask and hands it back to
    the planner; without one, ask the user.
    `paths` are relative to the project root (or absolute)."""
    import task_resolver as _tr
    if isinstance(paths, str):
        paths = [x.strip() for x in paths.split(",") if x.strip()]
    root = os.getcwd()
    proj = project or os.path.basename(root)
    _record_telemetry("review_change", proj)
    if ticket:
        # A sub-agent works in its own copy: relative paths are relative to IT, not to this
        # server's directory (measured: all three sub-agents of a plan hit this).
        try:
            import orchestrator as _orq_w
            _e = _orq_w._entrada(proj, ticket)
            if _e and _e.get("workdir") and os.path.isdir(_e["workdir"]):
                root = _e["workdir"]
        except Exception:
            pass
    archivos: dict[str, str] = {}
    faltan = []
    for pth in paths or []:
        abs_p = pth if os.path.isabs(pth) else os.path.join(root, pth)
        rel = os.path.relpath(abs_p, root) if abs_p.startswith(root) else pth
        try:
            with open(abs_p, encoding="utf-8", errors="ignore") as fh:
                archivos[rel] = fh.read()
        except OSError:
            faltan.append(pth)
    if not archivos:
        return "⚠️ No se pudo leer ninguno de los ficheros indicados: " + ", ".join(faltan)
    hallazgos = await asyncio.get_running_loop().run_in_executor(
        None, _tr.revisar, _get_table(), proj, archivos)
    try:
        import qa_review as _qa
        _qa_h = await asyncio.get_running_loop().run_in_executor(None, _qa.revisar, root, archivos)
        hallazgos = [h for h in hallazgos if not h.startswith("- ✅")] + _qa_h or hallazgos
    except Exception as _e:  # the measured rules still stand without these checks
        _mcp_log(f"qa_review failed: {_e}")
    # Only what changed is judged, like the pre-commit: old code nobody touched is not noise
    # for the agent to "fix" (measured: old columns of db.ts flagged in a review).
    cambiadas = {rel: _lineas_cambiadas(rel if os.path.isabs(rel) else os.path.join(root, rel)) for rel in archivos}

    import naming as _nm
    # Where each method starts, per file: a callers warning belongs to a method whose span changed.
    inicios = {rel: sorted(ln for _n, ln in _nm.definidos(txt, rel)) for rel, txt in archivos.items()}

    def _en_cambio(h: str) -> bool:
        m = re.search(r"`([^`]+?):(\d+)`", h)
        if not m or m.group(1) not in cambiadas or cambiadas[m.group(1)] is None:
            return True
        ln, toc = int(m.group(2)), cambiadas[m.group(1)]
        tramo = re.search(r"\(líneas (\d+)-(\d+)\)", h)
        if tramo:   # a finding about a whole route handler: any changed line inside it counts
            return any(int(tramo.group(1)) <= c <= int(tramo.group(2)) for c in toc)
        if h.startswith("- 🔎"):
            sig = next((x for x in inicios.get(m.group(1), []) if x > ln), 10 ** 9)
            return any(ln <= c < sig for c in toc)
        return ln in toc
    hallazgos = [h for h in hallazgos if _en_cambio(h)] or ["- ✅ Sin hallazgos contra las reglas del proyecto ni llamadores pendientes."]
    _ticket = ticket
    cab = (f"# Revisión del cambio — {proj}\n\n_{len(archivos)} fichero(s) contra las reglas del proyecto "
           "(medidas sobre todo el índice) y su mapa de impacto._\n\n")
    if faltan:
        cab += "⚠️ No leídos: " + ", ".join(f"`{f}`" for f in faltan) + "\n\n"
    # The compiler/linter runs here too: one tool to call after editing, not two.
    verif = []
    for rel in archivos:
        abs_p = rel if os.path.isabs(rel) else os.path.join(root, rel)
        verif.append(await verify_file(abs_p))
    texto = (cab + "## Compilación / linter\n\n" + "\n".join(v.strip() for v in verif)
             + "\n\n## Patrón y reglas del proyecto\n\n" + "\n".join(hallazgos) + "\n")
    # A limit, so a model that cannot fix something does not loop forever spending quota.
    try:
        import hashlib

        import orchestrator as _orq
        fallo = any(h.startswith("- ❌") for h in hallazgos) or any("VERIFY_FAILED" in v for v in verif)
        clave = _ticket or hashlib.sha256("|".join(sorted(archivos)).encode()).hexdigest()[:16]
        n = _orq.contar_intento(f"{proj}:{clave}", fallo)
        if fallo and n >= _orq.MAX_INTENTOS:
            if _ticket:
                try:
                    _orq.actualizar(proj, _ticket, status="blocked",
                                    why=f"review sin pasar tras {n} intentos")
                except Exception:
                    pass
            texto += (f"\n⛔ **Límite de intentos ({n}/{_orq.MAX_INTENTOS})**: deja de editar. "
                      + ("Devuelve estos hallazgos al planificador: la subtarea queda bloqueada en la memoria."
                         if _ticket else "Pregunta al usuario cómo seguir con estos hallazgos.") + "\n")
        elif fallo:
            texto += f"\n_Intento {n} de {_orq.MAX_INTENTOS}._\n"
    except Exception:
        pass
    return texto


_ANALYZE_FEATURE_CACHE: dict[str, str] = {}
_ANALYZE_FEATURE_CACHE_MAX = 64


def _analyze_cache_dataset_version(project: str) -> str:
    """Dataset version of the index, or the index stamp when it is not exposed.

    The version is the exact detector: if the index was rewritten, cached text
    describes another index and must not be served.
    """
    try:
        _v = _dataset_version(_get_table())
    except Exception:  # noqa: BLE001 - no index or version is not an error here
        _v = None
    if _v is None:
        return f"stamp:{_index_stamp([project])}"
    return f"v:{_v}"


def _analyze_cache_key(feature_name: str, project: str,
                       branch: str | None, dataset_version: str) -> str:
    """Same feature + same project + same branch + same index = same report."""
    base = "\x1f".join([
        re.sub(r"\s+", " ", feature_name or "").strip().lower(),
        project,
        branch or "",
        dataset_version,
        NOVUS_VER,
        str(_language_output()),
    ])
    return hashlib.sha256(base.encode()).hexdigest()[:32]


def _analyze_cache_get(key: str) -> str | None:
    return _ANALYZE_FEATURE_CACHE.get(key)


def _analyze_cache_put(key: str, text: str) -> None:
    _ANALYZE_FEATURE_CACHE[key] = text
    while len(_ANALYZE_FEATURE_CACHE) > _ANALYZE_FEATURE_CACHE_MAX:
        _ANALYZE_FEATURE_CACHE.pop(next(iter(_ANALYZE_FEATURE_CACHE)))


@mcp.tool()
@_with_directive
@_i18n.in_language
@_doc_language
async def analyze_feature(feature_name: str,
                          projects: list[str] | str | None = None) -> str:
    """
    Analyzes a whole feature in ONE call: business rules + conventions +
    architecture + dependencies + snippets + tables + files and routes.

    DEFAULT for any feature task: call it BEFORE reading a single file.
    Internally runs the subqueries in parallel and returns one report.

    When to use it:
    - You will implement/modify a feature and need the full context
      (business + architecture + code) in one move.

    When NOT to use it:
    - You need ONE section only (e.g. one method's snippet): use
      search_novus_knowledge, faster and cheaper.
    - A trivial task with no architectural component (typo, rename).

    Args:
        feature_name: the feature in natural language: a domain ("inventory",
            "payments"), a main class ("InventoryService") or a flow
            ("password reset flow").
        projects: optional; omitted → current directory; 1 name → that project.

    Returns:
        A markdown report with one section per angle. Sections with NO_DATA are
        omitted. If a keyword of the feature has zero matches in the index, the
        header says so once: what follows is the closest context, not the
        feature. The header also carries the branch and date of the index.
    """
    # Misma coercion que en search_novus_knowledge: un string suelto es un
    # error esperado del cliente, no un fallo del toolset.
    if isinstance(projects, str):
        projects = [p.strip() for p in projects.split(",")] if projects else None
    _q_short = feature_name[:60].replace("\n", " ")
    _t0 = time.perf_counter()

    _valid = [p for p in (projects or []) if p and p.strip()]
    _record_telemetry("analyze_feature", _valid[0] if _valid else os.path.basename(os.getcwd()))
    if len(_valid) >= 2:
        return (
            "⚠️ analyze_feature no soporta multi-proyecto (todavía).\n"
            f"Recibiste projects={_valid} ({len(_valid)} proyectos).\n"
            "Llamá la macro UNA vez por proyecto, o usá search_novus_knowledge "
            "con projects=[...] para un MAPA arquitectónico cross-project."
        )

    _project_hint = _valid[0] if _valid else os.path.basename(os.getcwd())
    _projects_arg = _valid if _valid else None

    # A task may contain an explicit symbol plus many generic constraints.
    # Resolve that identity from the index before expanding it into seven queries.
    _feature_scope = feature_name
    _scope_branch = await _latest_branch(_project_hint)
    # Same feature + same project + same branch + same index = same report.
    # The build takes minutes (D6: 88.6 s and 119.4 s for the same query);
    # a repeated call inside the same MCP process costs a dict lookup.
    _cache_version = _analyze_cache_dataset_version(_project_hint)
    _cache_key = _analyze_cache_key(
        feature_name, _project_hint, _scope_branch, _cache_version)
    _cached = _analyze_cache_get(_cache_key)
    if _cached is not None:
        _mcp_log(
            f"ANALYZE_FEATURE_CACHE hit feature='{_q_short}' "
            f"project={_project_hint} dt={time.perf_counter() - _t0:.2f}s"
        )
        return _cached
    if _scope_branch:
        from rag_evidence import resolve_feature_scope
        _scope_where = (f"project = '{_project_hint.replace(chr(39), chr(39)*2)}' "
                        f"AND branch = '{_scope_branch.replace(chr(39), chr(39)*2)}' AND type = 'contract'")
        _scope_rows = await asyncio.get_running_loop().run_in_executor(
            None, lambda: _get_table().search().where(_scope_where).select(['path', 'text']).limit(None).to_list())
        _feature_scope = resolve_feature_scope(feature_name, _scope_rows) or feature_name

    # D5 — what Engram remembers about this feature biases the retrieval before
    # any subquery is launched. The hint is only an extra term in the query;
    # memory text never becomes part of the answer as if it were code.
    _seed_paths, _seed_titles = await _engram_seeds(
        _project_hint, feature_name, _scope_branch)
    if _seed_paths or _seed_titles:
        _mcp_log(f"ENGRAM_SEEDS files={len(_seed_paths)} terms={len(_seed_titles)}")

    # Idioma: si la consulta viene en otro idioma que el código y NINGUNA de
    # sus palabras está en el índice, no se gastan 7 subqueries en material
    # genérico. Se dice y se piden las queries en el idioma del código.
    _idioma_q = _idioma_consulta(feature_name)
    _lang_state = (await _code_language_state(_project_hint, _scope_branch)
                   if _idioma_q else None)
    _idioma_c = _lang_state[0] if _lang_state else None
    _code_mixed = _lang_state[1] if _lang_state else False
    if _idioma_q and _idioma_c and _idioma_c != _idioma_q:
        _falta_id, _hay_id = await _kw_sin_match(
            _project_hint, _feature_scope, _scope_branch)
        if _falta_id and not _hay_id:
            _corto = await _respuesta_corta_idioma(
                _project_hint, feature_name, feature_name, _scope_branch,
                _idioma_c, _idioma_q, _falta_id, _hay_id,
                time.perf_counter() - _t0, _code_mixed)
            _mcp_log(
                f"DONE  analyze_feature feature='{_q_short}' "
                f"dt={time.perf_counter() - _t0:.1f}s reason=idioma "
                f"code={_idioma_c} query={_idioma_q} subqueries=0"
            )
            return _corto

    async with _RAG_GLOBAL_SEM:
        _mcp_log(
            f"RECV  analyze_feature feature='{_q_short}' project={_project_hint} "
            f"subqueries={len(_ANALYZE_FEATURE_SUBQUERIES)}"
        )

        # Lanzar las 7 subqueries en paralelo. Cada una pasa por el flujo
        # single normal (con su intent estricto, cache, fast-paths, etc.).
        # No usamos _run_single porque queremos el resultado directo sin
        # el wrap (project, result) — acá ya sabemos el proyecto.
        async def _one(intent_name: str, query_template: str):
            q = _expand_with_seeds(intent_name, query_template.format(f=_feature_scope),
                                   _seed_paths, _seed_titles)
            # D6 — one compact trace entry per subquery.
            trace: dict = {
                "intent": intent_name,
                "top_k": LIMIT,
                "hits": 0,
                "finish_reason": "-",
                "tokens": "-",
                "triage": {},
            }
            try:
                result = await asyncio.wait_for(
                    _search_novus_knowledge_inner(
                        q, "auto", projects=_projects_arg,
                        map_only=False, intent=intent_name,
                        # Fix #2: la macro YA trae business en su propia
                        # subquery (la primera). Suprimir el auto-inject en
                        # architecture/deps/etc. evita duplicar ~280 líneas
                        # de reglas de negocio por cada subquery exploratoria.
                        suppress_auto_inject_business=True,
                        # Keep the indexed conventions catalogue. A partial
                        # generated selection must not erase project-wide rules.
                        suppress_conventions_fastpath=False,
                        trace=trace,
                    ),
                    timeout=int(os.getenv("NOVUS_RAG_QUERY_TIMEOUT", "90")),
                )
                return (intent_name, result, trace)
            except asyncio.TimeoutError as _te:
                trace["finish_reason"] = "timeout"
                return (intent_name, f"⚠️ [TIMEOUT {int(os.getenv('NOVUS_RAG_QUERY_TIMEOUT', '90'))}s] subquery intent={intent_name}", trace)
            except Exception as e:
                trace["finish_reason"] = "error"
                return (intent_name, f"⚠️ Error subquery intent={intent_name}: {e}", trace)

        results = await asyncio.gather(*[
            _one(intent_name, query_template)
            for intent_name, query_template in _ANALYZE_FEATURE_SUBQUERIES
        ])

        # D6 — compact trace, one line per subquery. Built once and appended
        # before the size budget, so it can never push the report past 40 KB.
        _traza = _render_analyze_trace([t for _, _, t in results])

        # Si el indice no sostiene la respuesta, la macro se niega UNA vez. El
        # rechazo de frescura lo emite cada subquery por su cuenta, y sin esto
        # se renderizaba como si fuera el contenido de la seccion: el reporte
        # salia con "ARCHITECTURE: ⛔ no puedo responder" entre secciones que si
        # traian datos (conventions, que va por fast-path). Un reporte mitad
        # negativa mitad contenido es peor que una negativa limpia, porque el
        # agente se queda con la parte que si leyo.
        for _intent_name, _raw, _trace in results:
            if (_raw or "").lstrip().startswith(_REFUSAL_MARK):
                return _raw

        # Construir el reporte unificado en el orden lógico del pipeline:
        # business → conventions → architecture → deps → snippets.
        # Omitir secciones que devolvieron NO_DATA o error.
        sections_rendered = []
        sections_skipped = []
        # Las que NO respondieron (timeout o error), aparte de las que
        # respondieron "no hay nada": son dos cosas distintas y se dicen
        # distinto.
        sections_fallidas: list[tuple[str, str]] = []
        # Los bloques literales (rutas, superficie) los emite CADA subquery
        # que los tenga, asi que en la macro salian repetidos — la superficie
        # llego a aparecer 3 veces. Se extraen, se guarda el mas completo de
        # cada tipo y se emiten UNA vez al final: misma señal, menos contexto.
        _bloques_unicos: dict[str, str] = {}
        # V11.9.86 — estos titulos TIENEN que venir de la misma constante que
        # los emite. Al renombrar el bloque a "ESQUEMA, ESCRITURAS Y LECTURAS"
        # (V11.9.85) esta tupla se quedo con el nombre viejo, el deduplicador
        # dejo de reconocerlo, y el bloque salio 3 veces —uno por subquery—
        # inflando la respuesta de 49 KB a 68 KB hasta rebotar en el limite de
        # tool del cliente. Un titulo escrito dos veces es un bug esperando.
        _MARCAS = (f"\n{_CAB_ESQUEMA}",
                   f"\n{_CAB_RUTAS}",
                   f"\n{_CAB_SUPERFICIE}")
        _por_intent: dict[str, str] = {}
        _conv_indexadas = await _has_conventions(
            _project_hint, await _latest_branch(_project_hint))
        for intent_name, raw, _trace in results:
            cleaned = _strip_subquery_envelope(raw or "")
            # V11.9.61 — era `"NO_DATA" in cleaned[:200]`, y tiraba la seccion
            # ENTERA si esa cadena aparecia en cualquier parte de los primeros
            # 200 chars. Haiku 5.5 declara los huecos campo por campo ("Tablas
            # escritas por bulkTrashAction: NO_DATA"), asi que una seccion
            # `tables` con 4.646 chars de tablas reales se descartaba por una
            # linea honesta de dentro. Cuanto mejor declara huecos el modelo,
            # mas contenido bueno se perdia.
            # Ahora solo cuenta un NO_DATA que ABRE la seccion — que es lo que
            # significa "esta subquery no trajo nada".
            # Se descarta todo lo que no sea una letra por delante (markup,
            # emojis, espacios) y se mira la primera palabra real. Con lstrip()
            # de cadena multi-caracter esto era un conjunto de caracteres, no
            # un prefijo, y con emojis multi-byte era fragil (ruff B005).
            _cabeza = re.sub(r"^[^A-Za-z]+", "", cleaned)[:40]
            # V11.9.91 — UN TIMEOUT NO ES UN "SIN DATOS". Iban al mismo saco,
            # y la respuesta los presentaba como "_Secciones sin datos
            # (omitidas): ['business', 'conventions', …]_". Medido: las 7
            # subqueries se fueron en timeout de 90 s por lentitud del
            # proveedor, y lo que llego al agente fue un informe de 3,6 KB
            # que se lee como "el indice no tiene nada de esta feature"
            # —cuando el indice lo tiene todo y lo que fallo fue la llamada.
            # Es el mismo pecado de todo este trabajo: silencio donde tenia
            # que haber una declaracion.
            if cleaned.startswith(("⚠️ [TIMEOUT", "⚠️ Error subquery")):
                sections_fallidas.append(
                    (intent_name, "timeout 90s"
                     if "TIMEOUT" in cleaned[:20] else cleaned[:120]))
                continue
            if not cleaned or _cabeza.startswith("NO_DATA"):
                sections_skipped.append(intent_name)
                continue
            for _marca in _MARCAS:
                while _marca in cleaned:
                    _i = cleaned.index(_marca)
                    # V11.9.73 — DONDE TERMINA EL BLOQUE. Esto era
                    # `_j = len(cleaned)`, es decir: se asumia que un bloque
                    # literal siempre cierra la seccion. Cuando no la cierra,
                    # la prosa que venia DETRAS se extraia junto con el bloque
                    # y desaparecia de la seccion. Eso es el recorte "a mitad
                    # de frase" que se veia en CONVENTIONS: la seccion acababa
                    # exactamente donde empezaba el bloque, y si el bloque caia
                    # pronto, se quedaba en el primer bullet.
                    # El bloque termina en el siguiente limite estructural:
                    # otra marca, un encabezado, o un separador.
                    _j = len(cleaned)
                    for _otra in _MARCAS:
                        _k = cleaned.find(_otra, _i + 1)
                        if _k != -1:
                            _j = min(_j, _k)
                    for _m_fin in _RE_FIN_BLOQUE.finditer(cleaned, _i + 1):
                        # Un `### ` que sea otra marca ya lo cubre el bucle de
                        # arriba; cualquier otro encabezado es prosa nueva.
                        if not any(cleaned.startswith(_o.lstrip("\n"),
                                                      _m_fin.start() + 1)
                                   for _o in _MARCAS):
                            _j = min(_j, _m_fin.start())
                            break
                    _bloque = cleaned[_i:_j].rstrip()
                    # Se FUSIONAN, no se elige el mayor: cada subquery ve
                    # ficheros distintos, y quedarse con el bloque mas largo
                    # tiraba justo el que traia NoteList.tsx (venia del de
                    # arquitectura, que era el mas corto).
                    _prev = _bloques_unicos.get(_marca, "")
                    if not _prev:
                        _bloques_unicos[_marca] = _bloque
                    else:
                        # V11.9.90 — solo ENTRADAS del bloque, no cualquier
                        # linea nueva. Todo literal que estos bloques emiten
                        # va sangrado con dos espacios; lo demas es prosa de
                        # la subquery que caia dentro del tramo extraido.
                        # Medido por el usuario: una tabla markdown de tres
                        # filas aparecio EN MEDIO de 🛣️ RUTAS EN ORDEN, entre
                        # dos ficheros. El valor del bloque es ser la lista
                        # tal cual —el orden de las rutas es el dato—, y
                        # prosa ahi dentro rompe su contrato.
                        _vistas = set(_prev.split("\n"))
                        _extra = [l for l in _bloque.split("\n")
                                  if l not in _vistas and l.strip()
                                  and l.startswith("  ") and not l.lstrip().startswith("|")]
                        if _extra:
                            _bloques_unicos[_marca] = _prev + "\n" + "\n".join(_extra)
                    cleaned = (cleaned[:_i] + cleaned[_j:]).rstrip()
            header = _ANALYZE_FEATURE_HEADERS.get(intent_name, f"## {intent_name.upper()}")
            if intent_name == "conventions" and not _conv_indexadas:
                # Sin el documento de Pillar 5 esta seccion no tiene nada
                # autoritativo sobre lo que apoyarse, asi que el modelo lo
                # DEDUCE del codigo del contexto — y lo escribe con el mismo
                # formato que el artefacto real (`IDIOMA_VARIABLES: ...`), que
                # es lo que lo hace indistinguible. Medido: `un proyecto React de prueba` tiene 0
                # chunks `conventions` y el resto de proyectos 1-4, y por eso
                # su seccion iba alternando entre rica, truncada y NO_DATA
                # segun que codigo cayera en el contexto. Si no esta, se dice.
                cleaned = (
                    "⚠️ **Este proyecto NO tiene documento de conventions "
                    "indexado** (Pillar 5, chunk `conventions`): lo que sigue "
                    "lo ha deducido el modelo del código del contexto, no es "
                    "el artefacto de conventions y puede variar entre "
                    "llamadas. Para tenerlo de verdad: `novus-rag sync`.\n\n"
                    + cleaned)
            _por_intent[intent_name] = cleaned
            sections_rendered.append(f"{header}\n\n{cleaned}")
        if _bloques_unicos:
            # Los bloques literales se filtran por los ficheros y tablas que
            # la PROSA nombra. Sin esto son la mayor parte del peso de la
            # respuesta y casi nada de ello toca la feature preguntada: 40
            # ficheros de superficie y el DDL de 7 tablas para una feature
            # que toca dos. Las RUTAS no se filtran — su valor ES el orden
            # completo (una ruta literal tras una paramétrica no se alcanza).
            _prosa = "\n".join(_por_intent.values())
            _foco_paths = {_p.strip("`,.()|")
                           for _p in _RE_PATH_IN_TEXT.findall(_prosa)}
            _b_sup = _bloques_unicos.get(f"\n{_CAB_SUPERFICIE}")
            if _b_sup:
                _bloques_unicos[f"\n{_CAB_SUPERFICIE}"] = _filtrar_superficie(
                    _b_sup, _foco_paths)
            _b_sch = _bloques_unicos.get(f"\n{_CAB_ESQUEMA}")
            if _b_sch:
                _bloques_unicos[f"\n{_CAB_ESQUEMA}"] = _filtrar_esquema(
                    _b_sch, _prosa)
            # Los terminos de la consulta, para que el foco llegue tambien a
            # las rutas: `reminder` tiene que poner `/:id/reminder` delante.
            _terminos_q = [_w for _w in re.findall(r"[A-Za-z_]\w{3,}", feature_name)
                           if _w.lower() not in _KW_GENERICAS]
            _b_rut = _bloques_unicos.get(f"\n{_CAB_RUTAS}")
            if _b_rut:
                _bloques_unicos[f"\n{_CAB_RUTAS}"] = _filtrar_rutas(
                    _b_rut, _foco_paths, _terminos_q)
            # Y despues del foco, el tope. Las RUTAS entran aqui tambien: su
            # valor es el orden completo, pero 3,7 KB de rutas que la feature
            # no toca echaban fuera los cuerpos de codigo que si toca — y el
            # recorte dice cuantas faltan, que es lo que permite pedirlas.
            # V11.9.114 — los topes de bloque se ESCALAN a lo que deja la prosa.
            # Eran fijos (esquema 4,5 KB, rutas 6 KB, superficie 4,5 KB), y con
            # siete subqueries la prosa sola son ~26 KB: medido en un proyecto Python,
            # `football grading of predictions and star levels` salio a 50 KB
            # sobre un tope de 40, el cliente la volco a un fichero y el tope
            # solo se AVISABA en la primera linea. Lo que queda tras la prosa
            # y la reserva de cuerpos se reparte entre los bloques en
            # proporcion a su tope, con un suelo para que ninguno desaparezca
            # (un bloque ausente se lee como inexistente). Lo recortado se
            # declara con su query, como siempre.
            _prosa_len = sum(len(_s) for _s in sections_rendered)
            _vivos_b = [_k for _k, _c in (("esquema", _CAB_ESQUEMA), ("rutas", _CAB_RUTAS),
                                          ("superficie", _CAB_SUPERFICIE))
                        if _bloques_unicos.get(f"\n{_c}")]
            _suma_topes = sum(_TOPES_BLOQUE[_k][0] for _k in _vivos_b) or 1
            _disp_b = _TOPE_ANALYZE - _prosa_len - _MIN_CUERPOS - 3_000
            _factor_b = max(0.0, min(1.0, _disp_b / _suma_topes))
            for _clave, _cab in (("esquema", _CAB_ESQUEMA),
                                 ("rutas", _CAB_RUTAS),
                                 ("superficie", _CAB_SUPERFICIE)):
                _b = _bloques_unicos.get(f"\n{_cab}")
                if _b:
                    _tope_b, _pedir_b = _TOPES_BLOQUE[_clave]
                    _tope_b = max(1_200, int(_tope_b * _factor_b))
                    _rec = _recortar_bloque(_b, _tope_b, _pedir_b)
                    if _clave == "rutas" and _rec != _b:
                        # Si el tope cortó, las rutas de la consulta se
                        # repescan: su ausencia se lee como inexistencia.
                        _rec += _rutas_de_la_feature(_b, _rec, _terminos_q)
                    _bloques_unicos[f"\n{_cab}"] = _rec
            # V11.9.91 — el catalogo de Pillar 5 dice `RUTAS: No se puede
            # determinar` y dos bloques mas abajo van 20 rutas literales del
            # servidor. Las dos cosas son ciertas —el catalogo mira el
            # CLIENTE, y un proyecto React de prueba no tiene router de cliente— pero puestas una
            # al lado de la otra se leen como una contradiccion, y el lector
            # no sabe cual creer. Se dice en la linea misma, que es donde
            # esta el lector.
            if f"\n{_CAB_RUTAS}" in _bloques_unicos:
                _n_rutas = sum(1 for _l in _bloques_unicos[f"\n{_CAB_RUTAS}"].split("\n")
                               if _l.startswith("  ") and " en " in _l)
                sections_rendered = [_aclarar_rutas_de_cliente(_s, _n_rutas)
                                     for _s in sections_rendered]
            sections_rendered.append("\n".join(
                _bloques_unicos[_m] for _m in _MARCAS if _m in _bloques_unicos))

        # Fix #1 — la matriz nombra el fichero a cambiar y SNIPPETS no da su
        # cuerpo. Se cierra el hueco con código literal del índice: cada
        # lectura de fichero que hizo el agente cliente correspondía uno a
        # uno con un fichero de la matriz sin cuerpo en la respuesta.
        _arq = _por_intent.get("architecture", "")
        if _arq:
            _snip = _por_intent.get("snippets", "")
            _faltan, _vistos_p = [], set()
            for _p in _RE_PATH_IN_TEXT.findall(_arq):
                _p = _p.strip("`,.()|")
                if _p in _vistos_p or "/" not in _p:
                    continue
                _vistos_p.add(_p)
                # Presente en SNIPPETS cuenta solo si trae código, no la ruta
                # sola: el nombre del fichero en una tabla no es un cuerpo.
                if _p in _snip and "```" in _snip:
                    _i = _snip.find(_p)
                    if "```" in _snip[_i:_i + 400]:
                        continue
                _faltan.append(_p)
            # El presupuesto es lo que queda del tope tras la prosa y los
            # bloques, menos la reserva de los CUERPOS LITERALES — que van
            # antes en prioridad: estos son ficheros de la matriz, aquellos
            # son los simbolos de la consulta.
            _resto_tope = (_TOPE_ANALYZE - _MIN_CUERPOS
                           - sum(len(_s) for _s in sections_rendered))
            _bloque_cuerpos = await _literal_bodies(
                _project_hint, _faltan,
                presupuesto=max(1_500, min(6_000, _resto_tope)))
            if _bloque_cuerpos:
                sections_rendered.append(_bloque_cuerpos)

        # TODO cuerpo que la respuesta renderice tiene que venir del
        # indice, no del summarizer. Dos clases de hueco:
        #   a) el marcador [CUERPO NO INDEXADO] — se reintenta por nombre;
        #   b) el cuerpo que el LLM SI redacto — se reintenta igual y, si el
        #      literal existe, su cuerpo se sustituye por un puntero.
        # (b) es el caso grave: medido en un proyecto React de prueba, tres llamadas devolvieron
        # tres cuerpos distintos de `bulkTrashAction`, los tres firmados con
        # su linea real, uno con los campos de `BulkTagResult` y otro con un
        # `{success, processed, failed}` inexistente en el proyecto. El
        # reintento es una query de proyeccion sobre el mismo indice y no
        # mueve el dt de la macro, que ya espera 7 subqueries en paralelo.
        # V11.9.86 — `sections=8/7` confundia: las 7 son las subqueries, y la
        # octava es el bloque de literales fusionados, que no es una subquery.
        # Se cuenta lo que de verdad respondio y los bloques aparte.
        _n_secciones = len(_por_intent)
        _n_bloques = len(sections_rendered) - _n_secciones
        _texto = "\n\n---\n\n".join(sections_rendered)

        # El bloque 📎 que ya trae la subquery de snippets (ruta single) se
        # descarta: la macro rescata por nombre TODO simbolo que la respuesta
        # renderice, asi que lo suyo es un subconjunto, y dejarlo daba dos
        # secciones con el mismo titulo. Va antes de poner punteros — si no,
        # el literal se apuntaba a si mismo. El corte respeta los h2: con
        # "\n### " a secas se tragaba la cabecera de TABLAS DB.
        _MARCA_LIT = "\n### 📎 CUERPOS LITERALES"
        while _MARCA_LIT in _texto:
            _i = _texto.index(_MARCA_LIT)
            _j = len(_texto)
            for _corte in ("\n## ", "\n### ", "\n---"):
                _k = _texto.find(_corte, _i + len(_MARCA_LIT))
                if _k != -1:
                    _j = min(_j, _k)
            _texto = (_texto[:_i] + _texto[_j:]).rstrip()

        _simb_huecos = list(dict.fromkeys(
            re.findall(r"\[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge\(\"body of (\w+)",
                       _texto)))
        # Simbolos con cuerpo redactado: la declaracion dentro de un fence.
        _simb_render = []
        for _m in _RE_DECL.finditer(_texto):
            _sy = _m.group("sym")
            if _sy not in _simb_render and _sy not in _simb_huecos:
                _simb_render.append(_sy)
        # V11.9.73 — simbolos que alguna seccion declara AUSENTES. Hasta aqui
        # solo se rescataban los que llevaban el marcador [CUERPO NO INDEXADO];
        # una frase en prosa ("setReminder no aparece en el contexto",
        # "NO_DATA") no lo lleva, asi que nunca se reintentaba. Medido en
        # un proyecto React de prueba: ARCHITECTURE escribio "Sin evidencia de su existencia en el
        # RAG actual" de `setReminder` y `hasReminder`, que estan en 8 y 3
        # chunks del mismo indice y la misma rama. Se les da el MISMO trato que
        # a un hueco: reintento por nombre, y si aparece, su cuerpo literal.
        _simb_negados = _simbolos_negados(_texto)
        # V11.9.81 — los simbolos de la PROPIA consulta entran siempre. Lo
        # dijo el usuario con razon: "hasReminder es la palabra de la
        # consulta". Si el agente pregunta por algo y la respuesta lo declara
        # ausente, eso hay que probarlo o desmentirlo si, no segun que el
        # modelo haya acertado a escribirlo entre backticks en esa linea.
        _simb_query = [_w for _w in re.findall(r"[A-Za-z_]\w{3,}", feature_name)
                       if (re.search(r"[a-z][A-Z]", _w) or "_" in _w)
                       and _w.lower() not in _KW_GENERICAS][:6]
        _simb_negados = list(dict.fromkeys(_simb_negados + _simb_query))
        # EL ORDEN ES PRESUPUESTO. `_rescue_bodies` gasta un tope de
        # caracteres recorriendo esta lista, y lo que no cabe se cae sin
        # ruido. Poner los negados DELANTE (como hizo la primera version de
        # V11.9.73) tiro el cuerpo de `findAll` —largo, y el que traia el
        # filtro `remind_at IS NOT NULL` que el plan necesita— para meter
        # simbolos que solo habia que desmentir. Prioridad:
        #   1. huecos: la prosa los apunta y promete el literal.
        #   2. render: la prosa YA muestra un cuerpo, y el literal lo
        #      sustituye. Sin el, lo que se lee es codigo escrito por el LLM.
        #   3. negados: tenerlos es mejor, pero si no caben les queda la
        #      prueba barata (existe en el indice, aqui estan sus paths).
        # Los apuntados van con los renderizados: la respuesta ya PROMETE su
        # cuerpo, asi que o se cumple la promesa o el puntero se descarta.
        _simb_apuntados = _simbolos_apuntados(_texto)
        # V11.9.92 — LOS SIMBOLOS DE LOS TITULARES. `update` se quedo sin
        # cuerpo literal: su fence era un FRAGMENTO ("if (input.remindAt !==
        # undefined) {…}"), y de un fragmento `_declared_symbol` no saca
        # nombre, asi que no entraba en `_simb_render` ni en ninguna otra
        # lista y nadie lo rescataba. La respuesta lo anunciaba en su propio
        # titular —"**4. Validación de `remindAt` en `update`**"— y encima le
        # pegaba el aviso "pide el cuerpo entero del método que lo contiene",
        # mandando al agente a un apendice donde no estaba. `update` es la
        # escritura de `remind_at` en el PUT: media feature. Lo que la
        # respuesta destaca en negrita, se rescata.
        # TODOS los de cada titular, no el primero: "**4. Validación de
        # `remindAt` en `update`**" nombra dos y el que hacia falta era el
        # segundo — con un solo grupo por titular se volvia a quedar fuera.
        _simb_titular = [_s for _m in re.finditer(r"\*\*([^*\n]{1,120})\*\*", _texto)
                         for _s in re.findall(r"`([A-Za-z_]\w{2,})(?:\(\))?`",
                                              _m.group(1))
                         if _s.lower() not in _KW_GENERICAS]
        _todos_simb = list(dict.fromkeys(
            _simb_huecos + _simb_render + _simb_apuntados
            + _simb_titular + _simb_negados))[:20]
        # Pista de path por simbolo: el fichero que la propia respuesta
        # escribio junto a el (`@ src/server/notes.repo.ts`, `// path`). Sin
        # ella, un homonimo como `emptyTrash` —que vive en el repo del
        # servidor y en el wrapper fetch del cliente— resolvia al fichero
        # equivocado y el puntero quedaba apuntando a otra cosa.
        # TODAS las pistas, no la primera: para `emptyTrash` la primera era
        # notes.routes.ts (donde se LLAMA) y no casaba con ningun candidato,
        # asi que el filtro quedaba vacio y volvia a ganar el wrapper del
        # cliente. Con la lista completa entra tambien notes.repo.ts.
        _hints: dict[str, list[str]] = {}
        for _sy in _todos_simb:
            _ps_todas: list[str] = []
            # V11.9.82 — tambien `simbolo` entre backticks, no solo
            # `simbolo(`. Medido: la prosa decia "src/server/notes.repo.ts:
            # contiene `update`, `setReminder` y `findById`" —sin parentesis—
            # asi que `update` se quedaba sin pista y el rescate elegia el
            # homonimo de templates.repo.ts. Un path:line correcto en
            # apariencia que lleva a OTRO fichero es el peor fallo de este
            # sistema, y el motivo de que exista la pista.
            for _m2 in re.finditer(
                    r"`" + re.escape(_sy) + r"`|" + re.escape(_sy) + r"\s*\(",
                    _texto):
                _ventana = _texto[max(0, _m2.start() - 200):_m2.start() + 200]
                for _pp in _RE_PATH_IN_TEXT.findall(_ventana):
                    _pp = _pp.strip("`,.()|")
                    if _pp not in _ps_todas:
                        _ps_todas.append(_pp)
                if len(_ps_todas) >= 4:
                    break
            if _ps_todas:
                _hints[_sy] = _ps_todas
        # El presupuesto sube con la demanda: los simbolos negados son
        # peticion nueva de V11.9.73 y el tope seguia dimensionado para la
        # vieja, asi que el ultimo en entrar echaba al anterior.
        _rescatados = (await _rescue_bodies(_project_hint, _todos_simb,
                                            presupuesto=12000, hints=_hints,
                                            consulta=feature_name)
                       if _todos_simb else {})
        # V11.9.96 — SEGUNDA PASADA SOLO PARA LOS NEGADOS. El blindaje de
        # V11.9.93 protege el cuerpo que desmiente a la prosa, pero se
        # anclaba a tener YA ese cuerpo: si el rescate general se quedo sin
        # presupuesto antes de llegar al simbolo, no habia nada que blindar.
        # Medido: `findAll` otra vez fuera y SNIPPETS diciendo "su cuerpo
        # tampoco está indexado" — el cuerpo que prueba que esa frase es
        # falsa es el unico que no puede faltar, asi que tiene su propia
        # pasada con su propio presupuesto, no las sobras de la anterior.
        _neg_sin_cuerpo = [_s for _s in _simb_negados if _s not in _rescatados]
        if _neg_sin_cuerpo:
            _rescatados.update(await _rescue_bodies(
                _project_hint, _neg_sin_cuerpo[:8], presupuesto=6000,
                hints=_hints, consulta=feature_name))

        _usados: dict[str, dict] = {}
        # Los negados que SI estaban en el indice: su cuerpo se adjunta aunque
        # la prosa no los apunte, porque la prosa dice que no existen.
        _pruebas: dict[str, str] = {}
        for _s in _simb_negados:
            _r = _rescatados.get(_s)
            if _r:
                _usados[_s] = _r
                _pruebas[_s] = ("SÍ está indexado — su cuerpo literal va al "
                                "final de esta misma respuesta, en "
                                "📎 CUERPOS LITERALES")
        # Los que el rescate no encuentra no son necesariamente huecos: solo
        # busca DECLARACIONES de funcion. Un parametro (`hasReminder`) o una
        # columna (`remind_at`) existen en el indice sin ser una. Para
        # desmentir un "no existe" basta con senalar donde estan.
        _sin_cuerpo = [_s for _s in _simb_negados if _s not in _pruebas]
        _rama_lit = await _latest_branch(_project_hint)
        for _s, _donde in (await _probar_en_indice(
                _project_hint, _rama_lit, _sin_cuerpo)).items():
            _pruebas[_s] = f"SÍ está en el índice: {_donde}"

        # Un simbolo sin cuerpo propio (un parametro, una columna) tiene su
        # logica DENTRO de otra funcion, y es ahi donde esta el dato: el SQL
        # del filtro de recordatorios vive en el cuerpo de `findAll`, no en
        # nada llamado `hasReminder`. Se trae ese cuerpo y se dice de quien
        # es. Sin esto dependia de que el modelo nombrase `findAll` en su
        # prosa, o sea de la suerte.
        # V11.9.91 — HUERFANO ES EL QUE NO ESTA, no el que no cupo. `NoteCard`
        # tiene su propio fichero y su propia firma —el bloque de superficie
        # de esta misma respuesta lo lista— y aun asi salio "no es una función
        # suelta: su lógica vive en `NoteList` @ NoteList.tsx:19", dos veces.
        # Habia quedado fuera del rescate por presupuesto, no por ausencia, y
        # el salto de un hop cogio el fichero vecino. Un agente que lea eso
        # busca el recordatorio en NoteList. Si `_probar_en_indice` ya lo
        # situo, no es huerfano y su prueba manda.
        _huerfanos = [_s for _s in dict.fromkeys(_simb_negados + _simb_apuntados)
                      if _s not in _rescatados and _s not in _pruebas]
        if _huerfanos:
            _duenos = await _duenos_de(_project_hint, _rama_lit, _huerfanos)
            _pedir = [_d for _ds in _duenos.values() for _d in _ds[:2]
                      if _d not in _rescatados and _d not in _usados]
            # V11.9.92 — ESTE RESCATE ES EL ULTIMO DE LA COLA, y se le nota
            # en lo que trajo: `getTrashStats`, `purgeExpiredTrash` (los dos
            # homonimos), `startTrashPurgeScheduler` e `isNoteColor`, ~45
            # lineas de purga de papelera que la propia MATRIZ describe como
            # "sin lógica de recordatorio en el contexto". Y para que
            # entraran se cayo el cuerpo de `update` —la escritura de
            # `remind_at` en el PUT, media feature— que la ronda anterior si
            # estaba. Su unico trabajo es respaldar un desmentido, asi que
            # con dos duenos y un presupuesto corto basta: lo que sobra se
            # queda para los simbolos que alguien pidio.
            if _pedir:
                _cuerpos_d = await _rescue_bodies(
                    _project_hint, list(dict.fromkeys(_pedir))[:2],
                    presupuesto=2000)
                for _d, _r in _cuerpos_d.items():
                    # Marcados: estos cuerpos no los pidio la consulta ni los
                    # promete la prosa — los arrastra un desmentido, y por
                    # eso van ULTIMOS en el presupuesto. Sin la marca, cuatro
                    # cuerpos de toasts entraban delante de `fetchNotes`.
                    _usados.setdefault(_d, dict(_r, _por_desmentido=True))
                for _s, _ds in _duenos.items():
                    _tiene = [_d for _d in _ds if _d in _cuerpos_d]
                    if _tiene:
                        _pruebas[_s] = (
                            "no es una función suelta: su lógica vive en "
                            + ", ".join(
                                f"`{_d}` @ {_cuerpos_d[_d]['path']}:"
                                f"{_cuerpos_d[_d]['line']}" for _d in _tiene[:2])
                            + " — cuerpo literal al final de esta respuesta")
        _desmentidos = _pruebas
        for _s in _simb_huecos:
            _r = _rescatados.get(_s)
            if _r:
                _usados[_s] = _r
                _texto = re.sub(
                    r"\[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge\(\"body of "
                    # hasta el `)]` FINAL: el propio Lanzar lleva un "]"
                    # dentro (projects=["x"]) y cortar en el primero dejaba
                    # un `)]` huerfano en la respuesta.
                    + re.escape(_s) + r"[^\n]*?\)\]",
                    lambda _m, _r=_r: (
                        f"[CUERPO LITERAL → {_r['path']}:{_r['line']}, "
                        f"código en 📎 CUERPOS LITERALES]"),
                    _texto)
            else:
                # No estaba en el contexto NI lo encuentra una query por
                # nombre: ahora si es un hueco del indice, y se dice asi.
                _texto = _texto.replace(
                    f"[CUERPO NO INDEXADO — Lanzar: search_novus_knowledge(\"body of {_s}",
                    f"[CUERPO NO RECUPERADO (reintento por nombre fallido) — "
                    f"Lanzar: search_novus_knowledge(\"body of {_s}")

        for _s in _simb_apuntados:
            if _s in _rescatados and _s not in _usados:
                _usados[_s] = _rescatados[_s]
        _lit_render = {_s: _rescatados[_s] for _s in _simb_render if _s in _rescatados}
        if _lit_render:
            _antes = _texto
            _texto = _body_to_pointer(_texto, _lit_render, "📎 CUERPOS LITERALES",
                                      contexto=_regiones_literales(_texto))
            # Solo adjuntamos el literal de los que de verdad se sustituyeron:
            # si el puntero no se pudo colocar, el cuerpo del LLM sigue ahi y
            # adjuntar otro al lado vuelve a dejar dos versiones.
            for _s, _r in _lit_render.items():
                if f"{_r['path']}:{_r['line']}, código en" in _texto:
                    _usados[_s] = _r

        if _usados:
            # V11.9.73 — reconciliar las secciones ANTES de pegar los literales.
            # Cada subquery informa honestamente de SU contexto ("setReminder no
            # aparece en el contexto"), pero la macro las pega en un solo
            # informe: al lado de una sección que sí lo trae entero, eso se lee
            # como "no existe". Medido por el usuario en un proyecto React de prueba — ARCHITECTURE
            # decía "sin evidencia de su existencia en el RAG" de `setReminder`
            # mientras CONVENTIONS describía su firma y los CUERPOS LITERALES
            # traían el método completo. Se desmiente en la línea misma, que es
            # donde está el lector, no en una nota al pie.
            _texto = _desmentir_ausencias(_texto, _desmentidos)
            # La superficie la publica el chunk `contract` y el cuerpo el
            # chunk `code`: si discrepan, manda el cuerpo. Las firmas reales
            # se piden al indice, no solo a los cuerpos rescatados: el rescate
            # tiene presupuesto, y `fetchNotes` se quedo sin cotejar por eso
            # mientras `findAll`, con el mismo recorte, si se corrigio.
            _rutas_sup = re.findall(r"^ {2}(\S+\.\w+)\s*$", _texto, re.MULTILINE)
            _reales = await _firmas_reales(
                _project_hint,
                _rama_lit or await _latest_branch(_project_hint),
                list(dict.fromkeys(_rutas_sup))) if _rutas_sup else {}
            _texto = _reconcile_surface(_texto, _usados, _reales)
            # El aviso de "codigo del modelo" lo pone cada subquery con SU
            # mapa de literales, pero el rescate de la macro llega despues:
            # `findAll` y `validateRemindAt` salian marcados y a la vez con su
            # cuerpo literal al final. Lo que la macro SI respalda, se limpia.
            _texto = _quitar_avisos_respaldados(_texto, _usados)
            _texto = _limpiar_no_recuperado(_texto, _usados)
            # Un salto: lo que llaman los cuerpos ya traidos, del mismo
            # fichero. Sin esto, tener el cuerpo delante no basta para saber
            # que hace (ver `_cuerpos_de_llamadas`).
            _vecinos = await _cuerpos_de_llamadas(_project_hint, _usados)
            for _s, _r in _vecinos.items():
                _prev = _usados.get(_s)
                if _prev is None:
                    _usados[_s] = dict(_r, _por_llamada=True)
                elif (_prev.get("path") or "") != (_r.get("path") or ""):
                    # Homonimo de OTRO fichero: `_usados` esta indexado por
                    # nombre, asi que el segundo entra con el fichero en la
                    # clave. Sin esto, el cuerpo que de verdad hace falta se
                    # perdia porque ya habia uno con ese nombre.
                    _usados[f"{_s} ({(_r.get('path') or '').split('/')[-1]})"] = (
                        dict(_r, _por_llamada=True))
            # PRESUPUESTO CON RECORTE DECLARADO. Lo que se gasta primero es
            # lo más cercano a la consulta; lo que no cabe se NOMBRA, con su
            # path:line y la query que lo trae. La alternativa era lo que
            # pasaba: el cliente truncaba la respuesta por el final —aquí
            # mismo— y el agente no tenía forma de saber que le faltaba la
            # cola, así que planificaba con huecos sin declararlos.
            #
            # El presupuesto se aplica a la PROSA ANTES de añadir cuerpos: si
            # la prosa sola ya pasa del tope (49 KB medidos con tope de 40 KB)
            # no queda sitio para los cuerpos y el aviso llegaba tarde. Aquí
            # se recorta prosa y superficie, nunca un cuerpo literal.
            _texto = _ajustar_analyze_a_tope(
                _texto, _TOPE_ANALYZE - _MIN_CUERPOS - 1_500, avisar=False)
            _presupuesto_c = max(_MIN_CUERPOS, _TOPE_ANALYZE - len(_texto))
            # RESERVA DEL SALTO. Los vecinos por llamada van ultimos en
            # prioridad, y con el presupuesto justo se caian todos: medido,
            # `findById` —el cuerpo que `_cuerpos_de_llamadas` trae
            # justamente porque lo llama un cuerpo de esta respuesta— quedo
            # fuera. Si el salto existe para eso, merece sitio propio: se le
            # guarda un trozo del presupuesto que los demas no pueden gastar.
            _RESERVA_SALTO = 1_800
            _hay_salto = any(_r.get("_por_llamada") for _r in _usados.values())
            _tope_normal = (_presupuesto_c - _RESERVA_SALTO if _hay_salto
                            else _presupuesto_c)
            _trozos, _omitidos, _gastado_c = [], [], 0
            # Los simbolos que la PROSA nombra entre backticks: cuentan como
            # pedidos, aunque no fueran ni hueco ni cuerpo redactado.
            _nombrados_prosa = set(re.findall(r"`([A-Za-z_]\w{2,})`", _texto))
            # Los que DESMIENTEN una negacion de la prosa: su cuerpo es la
            # prueba de que una frase de arriba es falsa, asi que ni se
            # ordenan detras ni se pueden recortar.
            _desmienten = {_s for _s, _p in _desmentidos.items()
                           if "cuerpo literal" in _p}
            for _s in _orden_de_cuerpos(_usados, _simb_query,
                                        _simb_huecos, _simb_render,
                                        _nombrados_prosa, _desmienten):
                _r = _usados[_s]
                # Un vecino gasta del presupuesto entero; los demas, del que
                # queda tras la reserva.
                _tope_aqui = (_presupuesto_c if _r.get("_por_llamada")
                              else _tope_normal)
                _nota_hom = (f" _(mismo nombre también en: "
                             f"{', '.join(_r['otros'])})_" if _r.get("otros") else "")
                _nota_salto = (" _(traído porque lo llama otro cuerpo de esta "
                               "respuesta)_" if _r.get("_por_llamada") else "")
                _trozo = (f"`{_s}` @ `{_r['path']}:{_r['line']}`{_nota_hom}"
                          f"{_nota_salto}\n```\n{_r['text']}\n```")
                # El primero entra siempre: un bloque de literales vacío por
                # presupuesto es peor que uno que se pasa por un cuerpo.
                # Un cuerpo que desmiente a la prosa NO se recorta: sin el
                # queda la negacion sola, que es peor que pasarse de tope.
                if (_trozos and _gastado_c + len(_trozo) > _tope_aqui
                        and _s.split(" (")[0] not in _desmienten):
                    _omitidos.append((_s.split(" (")[0], _r.get("path", ""),
                                      str(_r.get("line", ""))))
                    continue
                _gastado_c += len(_trozo)
                _trozos.append(_trozo)
            # INVARIANTE: cero punteros a cuerpos que no estan. Si un
            # cuerpo se recorta, TODO puntero que lo prometia se degrada a
            # la forma que si se puede seguir. Medido: `validateRemindAt` y
            # `setReminder` —el validador y la escritura, o sea el nucleo de
            # la feature— salieron del apendice por presupuesto mientras
            # SNIPPETS y la matriz seguian diciendo "código en 📎 CUERPOS
            # LITERALES", y el pie de la respuesta remataba con "no pide
            # nada: ese código va al final". Se le dice al agente que no lo
            # pida y no se le da. Esta regla hace el invariante verificable
            # de una pasada —ningun `→ 📎 CUERPOS LITERALES` sin cuerpo
            # detras— y no depende de que priorice cada corrida.
            _texto = _degradar_punteros_omitidos(_texto, _omitidos)
            _cola = ""
            if _omitidos:
                _cola = ("\n\n_**" + str(len(_omitidos)) + " cuerpos omitidos "
                         "por presupuesto** (la respuesta completa no cabe en un "
                         "resultado de tool; se priorizó por cercanía a la "
                         "consulta). Están indexados y su path:line es real — "
                         "pedirlos con search_novus_knowledge(\"body of "
                         "<símbolo>\", type_filter=\"code\"):_\n"
                         + "\n".join(f"  `{_s}` @ `{_p}:{_l}`"
                                     for _s, _p, _l in _omitidos))
            _texto += ("\n\n---\n\n### 📎 CUERPOS LITERALES (literal del índice)\n"
                       "_Byte a byte como están en el fichero. Donde la respuesta "
                       "muestra `[CUERPO LITERAL → path:line]`, el código es el de "
                       "aquí: lo escribe el índice, no el LLM._\n\n"
                       + "\n\n".join(_trozos) + _cola)
        # FUERA del `if _usados`: un puntero inventado puede aparecer tambien
        # cuando no se adjunto ningun literal, y entonces no hay NADA que lo
        # respalde. Es justo el caso en que mas engaña.
        # Quien de los que la respuesta nombra con un puntero NO existe en
        # el indice: ni cuerpo rescatado, ni chunk que lo mencione. Esos son
        # invencion del modelo y se declaran como tal — no se les emite una
        # query que no puede devolver nada.
        _apuntados_vivos = [_s for _s in _simbolos_apuntados(_texto)
                            if _s not in _usados and _s not in _rescatados]
        _fantasmas: set[str] = set()
        if _apuntados_vivos:
            _estan = await _probar_en_indice(
                _project_hint, _rama_lit or await _latest_branch(_project_hint),
                _apuntados_vivos[:8])
            _fantasmas = {_s for _s in _apuntados_vivos[:8] if _s not in _estan}
        _texto = _validar_punteros(_texto, _usados, _fantasmas)
        # El ultimo paso, cuando ya esta decidido todo lo que entra: ninguna
        # promesa de "ya lo tienes" sin el cuerpo detras.
        _texto = _sanear_promesas(_texto)
        # Si aun con los bloques filtrados y los cuerpos a presupuesto la
        # respuesta pasa del tope, se aplica el presupuesto DURO aquí: prosa y
        # secciones secundarias primero, superficie después, y los cuerpos
        # literales ENTEROS (o se omiten y se listan con su query). El aviso
        # va en la PRIMERA linea y cuenta dentro del tope; nunca se parte un
        # cuerpo a la mitad.
        _texto = _ajustar_analyze_a_tope(_texto, _TOPE_ANALYZE)
        sections_rendered = [_texto]

        _dt = time.perf_counter() - _t0
        _mcp_log(
            f"DONE  analyze_feature feature='{_q_short}' dt={_dt:.1f}s "
            f"sections={_n_secciones}/{len(results)}"
            f"{f'+{_n_bloques}bloq' if _n_bloques else ''} "
            f"kb={len(_texto) / 1000:.1f} "
            f"skipped={sections_skipped}"
            f"{f' FALLIDAS={[i for i, _ in sections_fallidas]}' if sections_fallidas else ''}"
        )

        if not sections_rendered:
            vecinos = await _nearest_indexed(_project_hint, feature_name)
            _s0 = await _index_header_stamp(_project_hint)
            _r0 = (f" | rama={_s0['branch']} | indexed={_s0.get('indexed_at', '?')}"
                   if _s0.get("branch") else "")
            return (
                f"⚠️ [ANALYZE_FEATURE {NOVUS_VER} | project={_project_hint}{_r0}]\n"
                f"Ninguna de las {len(_ANALYZE_FEATURE_SUBQUERIES)} subqueries devolvió datos para feature='{feature_name}'.\n"
                f"Subqueries lanzadas: {[s[0] for s in _ANALYZE_FEATURE_SUBQUERIES]}\n"
                f"Posibles causas: (1) feature_name no matchea nada indexado, "
                f"(2) proyecto sin indexar, (3) índice escaso. "
                f"Probá list_indexed_projects() o una query single específica."
                f"{vecinos}"
            )

        skipped_note = (
            f"\n_Secciones sin datos (omitidas): {sections_skipped}_"
            if sections_skipped else ""
        )
        # El fallo va ARRIBA y con su causa. "Sin datos" y "no respondió" no
        # se pueden leer igual: lo primero es una propiedad del índice y lo
        # segundo, del proveedor. Y si no respondió NINGUNA, lo que hay
        # debajo no es un informe — se dice antes de que nadie planifique
        # con él.
        if sections_fallidas:
            _n_f = len(sections_fallidas)
            _todas = _n_f == len(_ANALYZE_FEATURE_SUBQUERIES)
            skipped_note = (
                "\n⛔ **"
                + (f"NINGUNA de las {_n_f} subqueries respondió"
                   if _todas else
                   f"{_n_f} de {len(_ANALYZE_FEATURE_SUBQUERIES)} subqueries "
                   "NO respondieron")
                + "** — "
                + "; ".join(f"`{_i}`: {_c}" for _i, _c in sections_fallidas)
                + ".\nESTO NO ES UN GAP DEL ÍNDICE: la llamada al proveedor "
                  "falló o tardó más de 90 s. El dato puede estar indexado. "
                + ("Reintentá la macro, o pedí lo que necesites suelto con "
                   "search_novus_knowledge(...) — es una llamada más corta y "
                   "no la mata el mismo timeout."
                   if _todas else
                   "Para las secciones que faltan: "
                   "search_novus_knowledge(\"<intent> of <símbolo>\").")
                + skipped_note)

        # Rama + fecha en la cabecera, y el aviso de cero coincidencias ARRIBA
        # y una vez: enterrado al fondo de una de siete secciones no se lee, y
        # el informe entero sobre material parecido pasa por respuesta.
        _sello = await _index_header_stamp(_project_hint)
        _rama = _sello.get("branch")
        _cab_idx = (f" | rama={_rama} | indexed={_sello.get('indexed_at', '?')}"
                    if _rama else "")
        _aviso = ""
        _faltantes, _encontradas = await _kw_sin_match(
            _project_hint, _feature_scope, _rama)
        if _faltantes:
            _kws = ", ".join(f"'{_w}'" for _w in _faltantes)
            _donde = (f"{_project_hint}::{_rama}, {_sello.get('chunks', '?')} chunks"
                      if _rama else _project_hint)
            # When the code language differs from the query language, the cause
            # of the absence is not "not indexed" but "it has another name".
            # This notice goes at the very top, even if other keywords did
            # match: the report is about the closest context, not the idea.
            _idq = _idioma_q
            _lang_state = (await _code_language_state(
                _project_hint, _rama or _scope_branch) if _idq else None)
            _idc = _lang_state[0] if _lang_state else None
            _is_mixed = _lang_state[1] if _lang_state else False
            _nota_idioma = ""
            if _idq and _idc and _idc != _idq:
                _nota_idioma = "\n" + _texto_aviso_idioma(
                    _project_hint, _faltantes, _encontradas, _idc, _idq,
                    _is_mixed) + "\n"
                _mcp_log(
                    f"IDIOMA_AVISO analyze_feature feature='{_q_short}' "
                    f"code={_idc} mixed={_is_mixed} query={_idq} "
                    f"missing={_faltantes}"
                )
            if _encontradas:
                # V11.9.73 — que falte UNA keyword no convierte la respuesta en
                # un sustituto. Medido por el usuario: una query con
                # `persistence` dentro sacaba "lo que sigue NO es la feature
                # pedida" sobre un informe que SI traia la feature entera. Un
                # desmentido falso en la cabecera desacredita una respuesta
                # buena, que es peor que no avisar: la siguiente vez el aviso
                # de verdad tampoco se lee.
                _ok = ", ".join(f"'{_w}'" for _w in _encontradas)
                _aviso = (
                    f"{_nota_idioma}\nℹ️ {_kws} no aparece en el índice ({_donde}); "
                    f"{_ok} sí. Lo que sigue se construyó sobre eso: si "
                    f"esperabas algo específico de {_kws}, no está indexado."
                )
            else:
                _aviso = (
                    f"{_nota_idioma}\n⚠️ Sin coincidencias para {_kws} en el índice ({_donde}): "
                    f"ni fichero, ni símbolo, ni tabla.\n"
                    f"   Lo que sigue es el contexto más cercano, NO la feature "
                    f"pedida. Antes de planificar sobre esto: comprobá que el "
                    f"código exista en la rama indexada (git branch / "
                    f"list_indexed_projects) y re-indexá si vive en otra."
                )

        _mem_af = (await _memoria_de_tarea([_project_hint], feature_name)
                   if _i18n._PROFUNDIDAD.get() <= 1 else "")
        _respuesta_final = (
            f"🎯 [ANALYZE_FEATURE {NOVUS_VER} | project={_project_hint}"
            f"{_cab_idx} | "
            f"feature='{feature_name}' | sections={_n_secciones}/{len(results)}"
            f"{f' (+{_n_bloques} bloque literal)' if _n_bloques else ''} | "
            f"dt={_dt:.1f}s]{_aviso}\n"
            f"⚙️ {len(_ANALYZE_FEATURE_SUBQUERIES)} subqueries en paralelo (business + conventions + architecture + deps + snippets + tables + urls).{skipped_note}\n"
            # Engram's memory only when called directly: inside analyze_implementation_task the
            # guide already puts it at the top.
            + (f"\n{_mem_af}" if _mem_af else "")
            + "\n---\n\n"
            + "\n\n---\n\n".join(sections_rendered)
            + _traza
        )
        # La cabecera, el aviso de frescura y la memoria también cuentan: el
        # tope es de la RESPUESTA, no solo de las secciones. Además el wrapper
        # de la tool añade TOOL_DIRECTIVE después; se reserva su espacio aquí
        # para que el texto entregado al cliente quepa de verdad.
        _final = _ajustar_analyze_a_tope(
            _respuesta_final, _TOPE_ANALYZE - len(TOOL_DIRECTIVE))
        # A degraded report (subqueries that never answered) is not cached:
        # the next call must be able to rebuild it.
        if not sections_fallidas:
            _analyze_cache_put(_cache_key, _final)
        return _final


_VERIFY_TIMEOUT_SECONDS = 60
_VERIFY_OUTPUT_MAX_CHARS = 8000
_VERIFY_PROJECT_MARKERS = ("package.json", "composer.json", "pyproject.toml", "requirements.txt")
_VERIFY_ESLINT_CONFIGS = (
    "eslint.config.js", "eslint.config.mjs",
    ".eslintrc", ".eslintrc.js", ".eslintrc.json", ".eslintrc.yml",
)
_VERIFY_INSTALL_HINTS: dict[str, str] = {
    ".ts": "npm install --save-dev typescript",
    ".tsx": "npm install --save-dev typescript",
    ".js": "agregar eslint.config.js + npm install --save-dev eslint",
    ".jsx": "agregar eslint.config.js + npm install --save-dev eslint",
    ".mjs": "agregar eslint.config.js + npm install --save-dev eslint",
    ".cjs": "agregar eslint.config.js + npm install --save-dev eslint",
    ".php": "composer require --dev phpstan/phpstan (o larastan en Laravel)",
    ".py": "brew install ruff (macOS) o pipx install ruff (Linux) — GLOBAL, no en el venv",
}


class _VerifierSpec(TypedDict, total=False):
    cmd: list[str]
    tool: str
    stack: str
    # Fichero temporal que el runner borra tras ejecutar (el tsconfig puente).
    cleanup: str


def _detect_project_root(file_path: str) -> str | None:
    abs_path = os.path.abspath(file_path)
    current = os.path.dirname(abs_path) if os.path.isfile(abs_path) else abs_path
    for _ in range(10):
        for marker in _VERIFY_PROJECT_MARKERS:
            if os.path.exists(os.path.join(current, marker)):
                return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent
    return None


# Opciones del tsconfig que SI se pueden pasar por CLI a una comprobacion de un
# solo fichero, y que cambian si el fichero compila o no. Se dejan fuera a
# proposito `paths`/`baseUrl` (tsc no acepta `paths` por CLI), `outDir` y
# compania: no afectan a `--noEmit`.
_TSCONFIG_FLAGS_STR = ("target", "module", "moduleResolution", "jsx",
                       "verbatimModuleSyntax")
_TSCONFIG_FLAGS_BOOL = ("strict", "esModuleInterop", "skipLibCheck",
                        "allowSyntheticDefaultImports", "resolveJsonModule",
                        "experimentalDecorators", "emitDecoratorMetadata",
                        "allowJs", "useDefineForClassFields",
                        "forceConsistentCasingInFileNames")


def _load_jsonc(path: str) -> dict | None:
    """Un tsconfig es JSONC: admite comentarios y comas finales."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
    except OSError:
        return None
    # Los comentarios se quitan respetando las cadenas, que es donde esto se
    # rompe en silencio: un "https://..." lleva un // dentro.
    fuera, i, n = [], 0, len(raw)
    while i < n:
        c = raw[i]
        if c == '"':
            j = i + 1
            while j < n:
                if raw[j] == "\\":
                    j += 2
                    continue
                if raw[j] == '"':
                    break
                j += 1
            fuera.append(raw[i:j + 1])
            i = j + 1
            continue
        if raw.startswith("//", i):
            i = raw.find("\n", i)
            if i == -1:
                break
            continue
        if raw.startswith("/*", i):
            fin = raw.find("*/", i + 2)
            i = n if fin == -1 else fin + 2
            continue
        fuera.append(c)
        i += 1
    limpio = re.sub(r",(\s*[}\]])", r"\1", "".join(fuera))
    try:
        datos = json.loads(limpio)
    except (json.JSONDecodeError, ValueError):
        return None
    return datos if isinstance(datos, dict) else None


def _tsconfig_options(path: str, _saltos: int = 0) -> dict:
    """compilerOptions de un tsconfig, con su cadena de `extends` resuelta.

    El `extends` importa de verdad: en un monorepo o con @tsconfig/node20 el
    `module` vive en la base, no en el fichero del proyecto.
    """
    datos = _load_jsonc(path)
    if datos is None:
        return {}
    opciones: dict = {}
    base = datos.get("extends")
    if base and _saltos < 5:
        bases = base if isinstance(base, list) else [base]
        for b in bases:
            if not isinstance(b, str):
                continue
            if b.startswith("."):
                ruta = os.path.normpath(os.path.join(os.path.dirname(path), b))
                if not ruta.endswith(".json"):
                    ruta += ".json"
            else:
                ruta = os.path.join(os.path.dirname(path), "node_modules", b)
                if not os.path.isfile(ruta):
                    ruta = os.path.join(ruta, "tsconfig.json")
            if os.path.isfile(ruta):
                opciones.update(_tsconfig_options(ruta, _saltos + 1))
    propias = datos.get("compilerOptions")
    if isinstance(propias, dict):
        opciones.update(propias)
    return opciones


def _ts_glob_a_regex(patron: str) -> str:
    """Un glob de `include`/`exclude` de TypeScript a regex.

    No vale `fnmatch`: su `*` cruza las barras, asi que "src/client/**/*"
    casaria con src/server/x.ts. Y un patron sin comodines es un directorio:
    "src/server" incluye todo lo que hay debajo.
    """
    if not re.search(r"[*?]", patron):
        patron = patron.rstrip("/") + "/**/*"
    salida, i, n = [], 0, len(patron)
    while i < n:
        if patron.startswith("**/", i):
            salida.append(r"(?:[^/]+/)*")
            i += 3
        elif patron.startswith("**", i):
            salida.append(r".*")
            i += 2
        elif patron[i] == "*":
            salida.append(r"[^/]*")
            i += 1
        elif patron[i] == "?":
            salida.append(r"[^/]")
            i += 1
        else:
            salida.append(re.escape(patron[i]))
            i += 1
    return "^" + "".join(salida) + "$"


def _tsconfig_para(file_path: str, project_root: str) -> str | None:
    """El tsconfig que gobierna ESTE fichero, o None si no hay ninguno.

    No se puede asumir `tsconfig.json`: el reparto cliente/servidor en un
    repo con un solo package.json se hace con varios tsconfig y un `include`
    por ruta (un proyecto React de prueba: tsconfig.client.json + tsconfig.server.json, sin
    tsconfig.json). Coger el flags por defecto ahi daba un TS1343 de
    `import.meta` en un fichero que compila perfectamente.
    """
    try:
        rel = os.path.relpath(os.path.abspath(file_path), project_root)
    except ValueError:
        return None
    rel = rel.replace(os.sep, "/")
    if rel.startswith(".."):
        return None
    try:
        candidatos = sorted(f for f in os.listdir(project_root)
                            if f.startswith("tsconfig") and f.endswith(".json"))
    except OSError:
        return None

    generico = None
    for nombre in candidatos:
        ruta = os.path.join(project_root, nombre)
        datos = _load_jsonc(ruta)
        if datos is None:
            continue
        incluye = datos.get("include")
        excluye = datos.get("exclude") or []
        if isinstance(excluye, list) and any(
                isinstance(p, str) and re.match(_ts_glob_a_regex(p), rel)
                for p in excluye):
            continue
        if isinstance(incluye, list) and incluye:
            if any(isinstance(p, str) and re.match(_ts_glob_a_regex(p), rel)
                   for p in incluye):
                return ruta
            continue
        # Sin `include` gobierna todo el proyecto: sirve de red, pero solo si
        # ningun tsconfig reclama el fichero por ruta.
        if generico is None or nombre == "tsconfig.json":
            generico = ruta
    return generico


def _flags_desde_tsconfig(file_path: str, project_root: str,
                          por_defecto: dict) -> list[str]:
    """Los flags de tsc para este fichero: los del proyecto si los declara.

    Pasar un fichero suelto como argumento hace que tsc DESCARTE el tsconfig
    —incluido con `--project`—, asi que las opciones se reinyectan por CLI.
    Lo que el proyecto no declare se queda con nuestros defaults.
    """
    ruta = _tsconfig_para(file_path, project_root)
    del_project = _tsconfig_options(ruta) if ruta else {}
    efectivas = {**por_defecto, **del_project}
    flags = ["--noEmit", "--pretty", "false"]
    for clave in _TSCONFIG_FLAGS_STR:
        valor = efectivas.get(clave)
        if isinstance(valor, str) and valor:
            flags += [f"--{clave}", valor]
    for clave in _TSCONFIG_FLAGS_BOOL:
        if efectivas.get(clave) is True:
            flags.append(f"--{clave}")
    lib = efectivas.get("lib")
    if isinstance(lib, list) and all(isinstance(x, str) for x in lib) and lib:
        flags += ["--lib", ",".join(lib)]
    tipos = efectivas.get("types")
    if isinstance(tipos, list) and all(isinstance(x, str) for x in tipos):
        # `types: []` es una decision explicita (no cargar @types/*), y por eso
        # se respeta la lista vacia: omitirla reintroduce globales que el
        # proyecto apago a proposito.
        flags += ["--types", ",".join(tipos)]
    return flags


_TSC_GLOBAL_OK: dict[str, bool] = {}


def _tsc_global_es_typescript(cwd: str | None = None) -> bool:
    """¿El `tsc` que resuelve npx DESDE ESE DIRECTORIO es TypeScript de verdad?

    Existe un paquete `tsc` en npm que no es el compilador y solo imprime un
    chiste. Se distingue por `--version`: TypeScript responde "Version 5.x".
    Se mira desde la raiz del proyecto y se recuerda por raiz: mirarlo desde el
    directorio del MCP daba "si" (alli hay TypeScript) y luego, en una copia sin
    dependencias, npx caia en el chiste y salia un VERIFY_FAILED inventado.
    """
    clave = cwd or ""
    if clave not in _TSC_GLOBAL_OK:
        try:
            r = subprocess.run(["npx", "--no-install", "tsc", "--version"],
                               capture_output=True, text=True, timeout=20,
                               check=False, cwd=cwd or None)
            _TSC_GLOBAL_OK[clave] = bool(re.match(r"^Version \d", (r.stdout or "").strip()))
        except (OSError, subprocess.SubprocessError):
            _TSC_GLOBAL_OK[clave] = False
    return _TSC_GLOBAL_OK[clave]


_DEPS_DIR = {".ts": "node_modules", ".tsx": "node_modules", ".js": "node_modules",
             ".jsx": "node_modules", ".mjs": "node_modules", ".cjs": "node_modules",
             ".php": "vendor"}


def _copia_sin_dependencias(ext: str, project_root: str) -> str | None:
    """La copia principal del repo cuando ESTA es otra copia (worktree) sin dependencias.

    Una copia nueva del repo trae el codigo, no `node_modules` ni `vendor`: sin
    ellos no hay compilador que correr. Devuelve la ruta de la copia principal
    si alli si estan, para decirle al agente donde estan en vez de dejarle
    buscando un compilador por el disco.
    """
    deps = _DEPS_DIR.get(ext)
    if not deps or os.path.isdir(os.path.join(project_root, deps)):
        return None
    try:
        r = subprocess.run(["git", "-C", project_root, "rev-parse", "--path-format=absolute",
                            "--git-common-dir", "--show-toplevel"],
                           capture_output=True, text=True, timeout=10, check=False)
        comun, top = (r.stdout or "").split("\n")[:2]
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    principal = os.path.dirname(comun.rstrip("/"))
    if not principal or os.path.realpath(principal) == os.path.realpath(top):
        return None
    sub = os.path.relpath(project_root, top)
    raiz = os.path.normpath(os.path.join(principal, sub))
    return raiz if os.path.isdir(os.path.join(raiz, deps)) else None


def _tsconfig_puente(file_path: str, project_root: str) -> str | None:
    """Un tsconfig temporal que EXTIENDE el del proyecto y apunta a un fichero.

    Traducir opciones a flags tiene un techo: `paths` no se puede pasar por
    CLI, asi que en cualquier proyecto con alias (`@core/*`, tipico de Nest)
    cada import daba un TS2307 "Cannot find module" que no existe. Con
    `extends` se hereda la configuracion ENTERA —paths, baseUrl, lib, types,
    plugins— y con `files` se acota a un solo fichero, que es lo que hace que
    la verificacion siga siendo barata.

    `extends` apunta al tsconfig por ruta absoluta; las rutas relativas de ESE
    fichero (baseUrl, paths) las resuelve TypeScript contra el fichero que las
    declara, no contra el puente, asi que el temporal puede vivir fuera del
    repo. Devuelve None si el proyecto no tiene tsconfig: ahi se sigue con los
    flags sueltos.
    """
    base = _tsconfig_para(file_path, project_root)
    if not base:
        return None
    config = {
        "extends": os.path.abspath(base),
        "compilerOptions": {
            "noEmit": True,
            # Un proyecto `composite`/`declaration` rechaza --noEmit (TS6304),
            # y el incremental escribiria un .tsbuildinfo en el repo.
            "composite": False,
            "declaration": False,
            "declarationMap": False,
            "emitDeclarationOnly": False,
            "incremental": False,
        },
        "files": [os.path.abspath(file_path)],
        "include": [],
    }
    # El puente tiene que vivir DENTRO del proyecto. El descubrimiento
    # automatico de `@types` parte del directorio del fichero de configuracion
    # y sube buscando `node_modules/@types`: desde /var/folders no encuentra
    # nada, y un fichero que compila perfectamente perdia el namespace
    # `NodeJS` (TS2503). Se prefiere `node_modules/`, que ya esta fuera de git,
    # para no ensuciar el repo ni un segundo.
    nm = os.path.join(project_root, "node_modules")
    destino = nm if os.path.isdir(nm) else project_root
    try:
        fd, ruta = tempfile.mkstemp(prefix=".novus-verify-", suffix=".json",
                                    dir=destino)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(config, f)
        return ruta
    except OSError:
        return None


def _verifier_for_typescript(file_path: str, project_root: str) -> _VerifierSpec | None:
    # Al pasar un archivo suelto como argumento, tsc DESCARTA el tsconfig del
    # proyecto y usa defaults — sin skipLibCheck, sin esModuleInterop, sin
    # target moderno. Eso revienta con cualquier dependencia que use private
    # identifiers (#field) o CJS default imports (zod, lancedb,
    # google-auth-library, gaxios…), asi que las opciones se reinyectan inline.
    #
    # Pero estos defaults eran FIJOS, y eso convertia a verify_file en una
    # fuente de falsos positivos en todo proyecto que no fuera CJS:
    # `--module commonjs` hace que `import.meta` sea un error (TS1343) en un
    # fichero ESM que compila perfectamente. Ahora son solo el respaldo: lo que
    # el tsconfig que gobierna ESE fichero declare, manda.
    _DEFAULTS_TS = {
        "skipLibCheck": True,
        "esModuleInterop": True,
        "target": "ES2022",
        "module": "commonjs",
        "moduleResolution": "node",
        "experimentalDecorators": True,
        "emitDecoratorMetadata": True,
    }
    puente = _tsconfig_puente(file_path, project_root)
    base_flags = ([] if puente
                  else _flags_desde_tsconfig(file_path, project_root, _DEFAULTS_TS))
    args_finales = ["-p", puente] if puente else [file_path]
    local_bin = os.path.join(project_root, "node_modules", ".bin", "tsc")
    if os.path.isfile(local_bin):
        return _VerifierSpec(
            cmd=[local_bin, *base_flags, *args_finales],
            tool="tsc",
            stack="typescript",
            cleanup=puente or "",
        )
    if not _tsc_global_es_typescript(project_root):
        # Sin TypeScript local, `npx --no-install tsc` cae en el paquete broma
        # `tsc` de npm, que imprime "This is not the tsc command you are
        # looking for" y sale con 1. Eso se reportaba como VERIFY_FAILED: un
        # fallo de compilacion inventado, que es el peor de los dos errores
        # posibles —el agente se pone a arreglar codigo que esta bien—. Sin
        # verificador de verdad la respuesta correcta es VERIFY_SKIP.
        if puente:
            try:
                os.unlink(puente)
            except OSError:
                pass
        return None
    return _VerifierSpec(
        cmd=["npx", "--no-install", "tsc", *base_flags, *args_finales],
        tool="tsc",
        stack="typescript",
        cleanup=puente or "",
    )


def _verifier_for_javascript(file_path: str, project_root: str) -> _VerifierSpec | None:
    has_config = any(
        os.path.exists(os.path.join(project_root, c)) for c in _VERIFY_ESLINT_CONFIGS
    )
    if not has_config:
        return None
    local_bin = os.path.join(project_root, "node_modules", ".bin", "eslint")
    if os.path.isfile(local_bin):
        return _VerifierSpec(
            cmd=[local_bin, "--no-fix", file_path],
            tool="eslint",
            stack="javascript",
        )
    return _VerifierSpec(
        cmd=["npx", "--no-install", "eslint", "--no-fix", file_path],
        tool="eslint",
        stack="javascript",
    )


def _verifier_for_php(file_path: str, project_root: str) -> _VerifierSpec | None:
    phpstan_bin = os.path.join(project_root, "vendor", "bin", "phpstan")
    if not os.path.isfile(phpstan_bin):
        return None
    return _VerifierSpec(
        cmd=[
            phpstan_bin, "analyse",
            "--no-progress", "--error-format=raw", "--memory-limit=512M",
            file_path,
        ],
        tool="phpstan",
        stack="php",
    )


def _verifier_for_python(file_path: str) -> _VerifierSpec | None:
    if shutil.which("ruff"):
        return _VerifierSpec(
            cmd=["ruff", "check", file_path],
            tool="ruff",
            stack="python",
        )
    if shutil.which("mypy"):
        return _VerifierSpec(
            cmd=["mypy", "--no-color-output", "--no-error-summary", file_path],
            tool="mypy",
            stack="python",
        )
    return None


def _detect_verifier(file_path: str, project_root: str) -> _VerifierSpec | None:
    ext = os.path.splitext(file_path)[1].lower()
    if ext in (".ts", ".tsx"):
        return _verifier_for_typescript(file_path, project_root)
    if ext in (".js", ".jsx", ".mjs", ".cjs"):
        return _verifier_for_javascript(file_path, project_root)
    if ext == ".php":
        return _verifier_for_php(file_path, project_root)
    if ext == ".py":
        return _verifier_for_python(file_path)
    return None


def _verifier_install_hint(ext: str) -> str:
    return _VERIFY_INSTALL_HINTS.get(ext, "instalar verificador apropiado para esta extensión")


def _verify_skip_diagnosis(ext: str, project_root: str) -> tuple[str, str]:
    """Explica POR QUÉ no hubo verificador. Devuelve (reason_code, detalle).

    Un skip por extensión no soportada (.md, .go, .rs) es esperado y no hay
    nada que hacer. Un skip por herramienta ausente en una extensión que SÍ
    soportamos es un falso verde accionable: el archivo pasó sin analizarse
    porque falta instalar algo. El agente debe poder distinguirlos sin leer
    el código, así que el reason_code lo dice.
    """
    principal = _copia_sin_dependencias(ext, project_root) if ext in _VERIFY_INSTALL_HINTS else None
    if principal:
        deps = _DEPS_DIR[ext]
        return (
            "copy_without_dependencies",
            (
                f"Esta copia ({project_root}) no tiene `{deps}`: una copia nueva del repo trae el "
                f"código, no las dependencias. La copia principal sí las tiene: "
                f"{os.path.join(principal, deps)}. Haz que esta copia las tenga (enlazándolas o "
                f"instalándolas, como trabaje el proyecto) y repite review_change. Este SKIP no "
                f"cuenta como intento."
            ),
        )
    if ext not in _VERIFY_INSTALL_HINTS:
        return (
            "unsupported_extension",
            (
                f"La extensión '{ext}' no tiene verificador soportado. "
                f"Soportadas: {', '.join(sorted(_VERIFY_INSTALL_HINTS))}."
            ),
        )

    if ext == ".py":
        return (
            "verifier_not_installed",
            (
                "Ni 'ruff' ni 'mypy' están en el PATH del proceso MCP. "
                "Se resuelven con shutil.which, así que instalarlos en el venv del "
                "proyecto NO basta: hacen falta globales (brew/pipx install ruff)."
            ),
        )

    if ext in (".js", ".jsx", ".mjs", ".cjs"):
        return (
            "missing_eslint_config",
            (
                f"No se encontró config de eslint en {project_root}. "
                f"Buscadas: {', '.join(_VERIFY_ESLINT_CONFIGS)}."
            ),
        )

    if ext == ".php":
        return (
            "verifier_not_installed",
            f"No existe {os.path.join(project_root, 'vendor', 'bin', 'phpstan')}.",
        )

    if ext in (".ts", ".tsx"):
        return (
            "verifier_not_installed",
            (
                f"No existe {os.path.join(project_root, 'node_modules', '.bin', 'tsc')} "
                f"y el `tsc` global no es TypeScript (hay un paquete npm llamado "
                f"`tsc` que no es el compilador). Instala TypeScript en el proyecto."
            ),
        )

    return ("verifier_not_installed", f"Sin verificador available para '{ext}' en {project_root}.")


def _run_verifier_sync(cmd: list[str], cwd: str,
                       cleanup: str | None = None,
                       ) -> subprocess.CompletedProcess[str] | str:
    try:
        return subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=_VERIFY_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "TIMEOUT"
    except FileNotFoundError as exc:
        return f"NOTFOUND: {exc}"
    finally:
        # El tsconfig puente se borra SIEMPRE, tambien si hubo timeout: un
        # temporal huerfano por cada verificacion fallida se acumula solo.
        if cleanup:
            try:
                os.unlink(cleanup)
            except OSError:
                pass


# Not a tool any more: review_change runs it for every file it reviews.
async def verify_file(path: str, project_root: str | None = None) -> str:
    """Runs the static compiler/linter on one file and returns OK or the raw errors.

    Replaces the agent's promise ("I ran tsc") with deterministic infrastructure.
    It only emits [VERIFY_OK] when the checker exits with returncode=0. The agent
    must iterate Edit + verify_file until VERIFY_OK before declaring a task done.

    Args:
        path: file path (absolute or relative to the MCP's working directory).
        project_root: project root. If omitted, it is found by walking up to
            package.json / composer.json / pyproject.toml.

    Returns:
        [VERIFY_OK]      returncode=0.
        [VERIFY_FAILED]  the checker reported errors.
        [VERIFY_SKIP]    no checker ran. reason= tells why:
            reason=unsupported_extension  → expected, nothing to do.
            reason=verifier_not_installed → false green, something must be installed.
            reason=copy_without_dependencies → a copy of the repo without its dependencies; says where they are.
            reason=missing_eslint_config  → false green, config missing at the root.
        [VERIFY_TIMEOUT] the checker took more than 60s.
        [VERIFY_ERROR]   the file does not exist or the binary failed.

    Supported:
        .ts/.tsx → tsc --noEmit (the project's tsconfig)
        .js/.jsx → eslint --no-fix (needs config at the root)
        .php     → vendor/bin/phpstan analyse
        .py      → ruff check (fallback mypy)"""
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        return f"⚠️ [VERIFY_ERROR | file={path}] Archivo no existe."

    root = project_root or _detect_project_root(abs_path) or os.path.dirname(abs_path)
    ext = os.path.splitext(abs_path)[1].lower()
    verifier = _detect_verifier(abs_path, root)
    if verifier is None:
        reason, detail = _verify_skip_diagnosis(ext, root)
        _mcp_log(f"VERIFY skip file={path} reason={reason}")
        msg = f"⚠️ [VERIFY_SKIP | file={path} | reason={reason}]\n{detail}\n"
        if reason not in ("unsupported_extension", "copy_without_dependencies"):
            msg += (
                f"Hint: {_verifier_install_hint(ext)}\n"
                f"⛔ ESTO ES UN FALSO VERDE: la extensión SÍ es verificable, pero "
                f"la herramienta no está. NO sustituir por py_compile / tests / "
                f"lectura manual — no detectan lo mismo. Instalar y reintentar.\n"
            )
        return msg + "El cambio NO fue verificado. Declarar este SKIP al usuario."

    cmd = verifier["cmd"]
    tool_name = verifier["tool"]
    stack = verifier["stack"]
    _mcp_log(f"VERIFY start file={path} tool={tool_name} stack={stack}")

    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(None, _run_verifier_sync, cmd, root,
                                        verifier.get("cleanup"))

    if result == "TIMEOUT":
        _mcp_log(f"VERIFY timeout file={path} tool={tool_name}")
        return (
            f"⏱️ [VERIFY_TIMEOUT | file={path} | tool={tool_name} | "
            f"limit={_VERIFY_TIMEOUT_SECONDS}s]\n"
            f"El verificador no terminó. El cambio NO fue verificado."
        )

    if isinstance(result, str) and result.startswith("NOTFOUND"):
        return (
            f"⚠️ [VERIFY_ERROR | file={path} | tool={tool_name}]\n"
            f"{result}\nHint: {_verifier_install_hint(ext)}"
        )

    stdout = (result.stdout or "").strip()
    stderr = (result.stderr or "").strip()
    rc = result.returncode

    if rc == 0:
        _mcp_log(f"VERIFY ok file={path} tool={tool_name}")
        return (
            f"✅ [VERIFY_OK | stack={stack} | file={path} | tool={tool_name}]\n"
            f"Sin errores. Safe to proceed."
        )

    combined = (stdout + ("\n" + stderr if stderr else "")).strip()
    if "not the tsc command you are looking for" in combined:
        # npx found npm's joke `tsc` package: no compiler ran, so it is a skip, not a failure.
        _TSC_GLOBAL_OK[root] = False
        reason, detail = _verify_skip_diagnosis(ext, root)
        return (f"⚠️ [VERIFY_SKIP | file={path} | reason={reason}]\n{detail}\n"
                "El cambio NO fue verificado. Declarar este SKIP al usuario.")
    if not combined:
        combined = f"(verificador retornó código {rc} sin output)"
    if len(combined) > _VERIFY_OUTPUT_MAX_CHARS:
        combined = combined[:_VERIFY_OUTPUT_MAX_CHARS] + "\n\n... (output truncado)"

    _mcp_log(f"VERIFY failed file={path} tool={tool_name} rc={rc} len_out={len(combined)}")
    return (
        f"🔴 [VERIFY_FAILED | stack={stack} | file={path} | tool={tool_name} | rc={rc}]\n\n"
        f"{combined}\n\n"
        f"⚠️ Corregir las causas raíz. PROHIBIDO suprimir con "
        f"`@ts-ignore` / `any` / `eslint-disable` / `@phpstan-ignore-line` / "
        f"`# type: ignore`. Tras editar, llamar review_change otra vez."
    )


if __name__ == "__main__":
    # NO hay singleton. Un servidor MCP stdio pertenece al cliente que lo
    # lanza y muere con el: su ciclo de vida lo gestiona el cliente, no el
    # servidor. Aqui habia un pid-lock que mandaba SIGTERM a la "instancia
    # anterior" — con varios agentes a la vez (flotas de agentes, o dos
    # ventanas de Claude Code) el segundo en arrancar mataba el servidor del
    # primero, que veia la conexion caerse sin motivo.
    #
    # Aquel bloque ademas imprimia por STDOUT, que en un servidor stdio es el
    # canal del protocolo: la linea se colaba entre los mensajes y el cliente
    # fallaba con "Failed to parse JSONRPC message". Nada que no sea JSON-RPC
    # puede escribirse en stdout; para diagnostico esta _mcp_log (~/.novus_mcp.log)
    # y, si hiciera falta algo inmediato, stderr.
    _mcp_log(f"START PID={os.getpid()} ppid={os.getppid()}")
    try:
        mcp.run()
    finally:
        _mcp_log(f"STOP  PID={os.getpid()}")
