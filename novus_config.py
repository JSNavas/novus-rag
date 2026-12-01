"""Configuración única de NOVUS RAG.

Una sola fuente para rutas y opciones, para que nada del código dependa de la máquina de nadie y
para que una base compartida, otro transporte o varios workspaces sean cambiar valores de
configuración, no refactorizar el motor.

Precedencia (de más a menos fuerte):
    variables de entorno  >  .novus-rag.toml del proyecto  >  ~/.novus-rag/workspaces/<ws>.toml  >
    ~/.novus-rag/config.toml  >  valores por defecto

Las variables `NOVUS_*` históricas siguen funcionando igual (NOVUS_RAG_DB, NOVUS_RAG_HASHES,
NOVUS_EMBED_MODEL...): el fichero de configuración es opcional.

Ejemplo de ~/.novus-rag/config.toml:

    [storage]
    uri = "file://~/.novus_rag_db"
    [mcp]
    transport = "stdio"
    [workspace]
    name = "default"                      # un workspace por empresa/producto
    [output]
    language = "es"                       # "es" | "en"
"""
from __future__ import annotations

import os
from functools import lru_cache

try:  # Python 3.11+
    import tomllib as _toml
except ModuleNotFoundError:  # pragma: no cover
    _toml = None

def _user_dir() -> str:
    """El directorio del usuario: ~/.novus-rag (el nombre del producto). Hereda, migrada,
    la instalación anterior en ~/.novus: mismo contenido, mismo modo, un solo rename."""
    if os.environ.get("NOVUS_HOME"):
        return os.path.expanduser(os.environ["NOVUS_HOME"])
    nuevo, viejo = os.path.expanduser("~/.novus-rag"), os.path.expanduser("~/.novus")
    if not os.path.isdir(viejo):
        return nuevo
    if os.path.isdir(nuevo) and (os.path.exists(os.path.join(nuevo, "config.toml"))
                                 or os.path.exists(os.path.join(nuevo, ".env"))):
        return nuevo           # ya migrado y con contenido propio
    try:
        if os.path.isdir(nuevo):
            import shutil
            for item in os.listdir(viejo):          # el nuevo existe pero está vacío (relicario):
                shutil.move(os.path.join(viejo, item), os.path.join(nuevo, item))
            os.rmdir(viejo)
        else:
            os.rename(viejo, nuevo)                 # atómico: conserva claves, modo 600 y todo
        return nuevo
    except OSError:
        return viejo                # otro proceso ganó la carrera o no se pudo: se lee el viejo


REPO_DIR = os.path.dirname(os.path.abspath(__file__))
USER_DIR = _user_dir()
USER_CONFIG = os.path.join(USER_DIR, "config.toml")
PROJECT_CONFIG_NAME = ".novus-rag.toml"
PROJECT_CONFIG_LEGACY = ".novus.toml"   # nombre anterior en los proyectos: se sigue leyendo

DEFAULTS = {
    "storage": {"uri": "file://~/.novus_rag_db"},
    # P10-B — timeout de búsqueda: 90s era la calibración original; la ruta
    # más lenta del summarizer necesita más margen. Env/config siguen mandando.
    "mcp": {"transport": "stdio", "host": "127.0.0.1", "port": 8765,
            "query_timeout": 180},
    "workspace": {"name": "default"},
    "output": {"language": "en"},
    # Perfil por defecto (docs/README/INSTALL): OpenCode con hy4-flash —beam-free
    # fue deprecado por el proveedor— y nomic local en Ollama. OpenRouter/base_url sigue
    # siendo opción del wizard.
    "embeddings": {"model": "nomic-embed-text",
                   "base_url": "http://localhost:11434/v1", "dim": 768},
    "llm": {"provider": "opencode", "model": "opencode_go/hy4-flash",
            "fallback_models": ["opencode_go/deepseek-v4.1-flash", "opencode_go/glm-5.3-flash",
                                "opencode_go/gpt-6-luna"]},
}


def _leer_toml(ruta: str) -> dict:
    if not _toml or not os.path.isfile(ruta):
        return {}
    try:
        with open(ruta, "rb") as f:
            return _toml.load(f)
    except (OSError, ValueError, TypeError):
        return {}


def _mezclar(base: dict, encima: dict) -> dict:
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in base.items()}
    for k, v in (encima or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _mezclar(out[k], v)
        else:
            out[k] = v
    return out


WORKSPACES_DIR = os.path.join(USER_DIR, "workspaces")


def capas(proyecto_dir: str | None = None) -> list[tuple[str, dict]]:
    """Las capas de configuración en orden de menos a más fuerte:
    usuario (~/.novus-rag/config.toml) < workspace/empresa (~/.novus-rag/workspaces/<nombre>.toml)
    < proyecto (.novus.toml)."""
    usuario = _leer_toml(USER_CONFIG)
    nombre = os.environ.get("NOVUS_WORKSPACE") or (usuario.get("workspace") or {}).get("name") or "default"
    out = [("usuario", usuario),
           ("workspace", _leer_toml(os.path.join(WORKSPACES_DIR, f"{nombre}.toml")))]
    if proyecto_dir:
        _pc = PROJECT_CONFIG_NAME if os.path.isfile(os.path.join(proyecto_dir, PROJECT_CONFIG_NAME)) else PROJECT_CONFIG_LEGACY
        out.append(("proyecto", _leer_toml(os.path.join(proyecto_dir, _pc))))
    return out


@lru_cache(maxsize=8)
def cargar(proyecto_dir: str | None = None) -> dict:
    """Configuración efectiva: defaults < usuario < workspace < proyecto (el env, en cada getter)."""
    cfg = DEFAULTS
    for _nombre, capa in capas(proyecto_dir):
        cfg = _mezclar(cfg, capa)
    return cfg


def valor(seccion: str, clave: str, env: str | None = None, proyecto_dir: str | None = None):
    if env and os.environ.get(env):
        return os.environ[env]
    return cargar(proyecto_dir).get(seccion, {}).get(clave)


# ── Embeddings y almacenamiento ───────────────────────────────────────────────
def embed_model() -> str:
    return str(valor("embeddings", "model", "NOVUS_EMBED_MODEL") or "nomic-embed-text")


def embed_slug() -> str:
    return embed_model().split("/")[-1]


def _by_embed(stem: str, ext: str = "") -> str:
    """Cada modelo de embeddings tiene sus propios datos: cambiar de ruta nunca pisa los de otra.
    El modelo histórico (text-embedding-3-small) conserva las rutas sin sufijo."""
    if embed_slug() == "text-embedding-3-small":
        return stem + ext
    return f"{stem}_{embed_slug()}{ext}"


def storage_uri() -> str:
    """URI de la base vectorial. Por defecto `file://...`."""
    if os.environ.get("NOVUS_RAG_DB"):
        return "file://" + os.path.expanduser(os.environ["NOVUS_RAG_DB"])
    uri = str(valor("storage", "uri") or DEFAULTS["storage"]["uri"])
    if uri.startswith("file://"):
        return "file://" + os.path.expanduser(_by_embed(uri[len("file://"):]))
    return uri


def db_path() -> str:
    """Ruta local de la base (lo que LanceDB recibe). Para URIs remotas devuelve la URI tal cual:
    `lancedb.connect` acepta `s3://...`."""
    uri = storage_uri()
    return uri.removeprefix("file://")


def hashes_path() -> str:
    if os.environ.get("NOVUS_RAG_HASHES"):
        return os.path.expanduser(os.environ["NOVUS_RAG_HASHES"])
    return os.path.expanduser(_by_embed("~/.novus_rag_hashes", ".json"))


# ── Ejecución ────────────────────────────────────────────────────────────────
def python_exe() -> str:
    """El intérprete con el que corre NOVUS (el del venv del usuario, sin rutas fijas)."""
    import sys
    return os.environ.get("NOVUS_PYTHON") or sys.executable


def indexer_path() -> str:
    return os.path.join(REPO_DIR, "index_project.py")


# ── Proveedores de LLM y embeddings desde el fichero ────
# El motor sigue leyendo sus variables NOVUS_* de siempre; esto solo las rellena desde
# config.toml cuando NO están en el entorno (el entorno siempre gana). Así elegir proveedor
# es configuración, no código, y un proveedor nuevo es un adaptador en llm.py.
_MAPA_ENTORNO = {
    ("llm", "provider"): "NOVUS_LLM_PROVIDER",          # "opencode" (default, free) | "openrouter" | "endpoint" (base_url)
    ("llm", "model"): "NOVUS_LLM_MODEL",
    ("llm", "fallback_models"): "NOVUS_LLM_FALLBACK_MODELS",
    ("llm", "base_url"): "NOVUS_LLM_BASE_URL",           # proxy Anthropic-compatible (ruta B)
    ("llm", "api"): "NOVUS_LLM_API",                     # "anthropic" (default) | "openai": what base_url speaks
    ("llm", "primary_timeout"): "NOVUS_LLM_PRIMARY_TIMEOUT",
    ("llm", "max_parallel"): "NOVUS_OPENCODE_MAX_PARALLEL",
    ("embeddings", "model"): "NOVUS_EMBED_MODEL",
    ("embeddings", "base_url"): "NOVUS_EMBED_BASE_URL",  # p. ej. Ollama http://localhost:11434/v1
    ("embeddings", "dim"): "NOVUS_EMBED_DIM",
    ("mcp", "query_timeout"): "NOVUS_RAG_QUERY_TIMEOUT",
    ("llm", "summarizer_model"): "NOVUS_SUMMARIZER_MODEL",   # solo ruta OpenRouter
}
# Las CLAVES nunca van en config.toml: viven en el entorno o en ~/.novus-rag/.env.


ENV_FILE = os.path.join(USER_DIR, ".env")
REPO_ENV_FILE = os.path.join(REPO_DIR, ".env")   # ubicación anterior: se sigue leyendo como respaldo


def read_env(ruta: str) -> dict[str, str]:
    """`CLAVE=valor` por línea (admite `export` y comillas; ignora comentarios)."""
    out: dict[str, str] = {}
    try:
        with open(ruta, encoding="utf-8") as f:
            for linea in f:
                linea = linea.strip()
                if linea and not linea.startswith("#") and "=" in linea:
                    k, v = linea.split("=", 1)
                    out[k.strip().removeprefix("export ").strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def secrets() -> dict[str, str]:
    """Claves del usuario: ~/.novus-rag/.env manda sobre el .env antiguo del repo. Fuera del repo para
    que una instalación con pip (repo = site-packages) y un repo público no las lleven dentro."""
    return {**read_env(REPO_ENV_FILE), **read_env(ENV_FILE)}


def apply_environment() -> None:
    """Rellena las variables que falten: primero ~/.novus-rag/.env, luego config.toml. El entorno gana."""
    for k, v in secrets().items():
        # Las OPENCODE_API_KEY_* las lee llm.py del fichero en cada llamada (orden de respaldo
        # dinámico); no se copian al entorno del proceso.
        if v and not k.startswith("OPENCODE_API_KEY") and not os.environ.get(k):
            os.environ[k] = v
    cfg = cargar(os.getcwd())
    for (sec, clave), var in _MAPA_ENTORNO.items():
        if os.environ.get(var):
            continue
        v = cfg.get(sec, {}).get(clave)
        if v is None or v == "":
            continue
        if isinstance(v, (list, tuple)):
            v = ",".join(str(x) for x in v)
        os.environ[var] = str(v)


# ── Transporte, workspace e idioma ─────────────────────────────────────────────
def mcp_transport() -> str:
    return str(valor("mcp", "transport", "NOVUS_MCP_TRANSPORT") or "stdio")


def query_timeout() -> int:
    """Search timeout in seconds: config/env override wins, 180s by default."""
    raw = valor("mcp", "query_timeout", "NOVUS_RAG_QUERY_TIMEOUT")
    try:
        return int(raw) if raw is not None and str(raw).strip() else 180
    except (TypeError, ValueError):
        return 180


def workspace() -> str:
    return str(valor("workspace", "name", "NOVUS_WORKSPACE") or "default")


def output_language() -> str:
    lang = str(valor("output", "language", "NOVUS_OUTPUT_LANGUAGE") or "en").lower()
    return lang if lang in ("es", "en") else "en"


def autorizar(usuario: str | None, proyecto: str) -> bool:
    """Punto único de autorización de lecturas del índice. En local siempre permite.
    Todas las lecturas del índice pasan por aquí."""
    return True


# Se aplica al importar: cualquier módulo que importe novus_config ve ya las NOVUS_* completas.
apply_environment()
