"""Single source of configuration for NOVUS RAG.

One source for paths and options, so that nothing in the code depends on anyone's machine and so
that a shared base, another transport or several workspaces are a matter of changing configuration
values, not refactoring the engine.

Precedence (from strongest to weakest):
    environment variables  >  project .novus-rag.toml  >  ~/.novus-rag/workspaces/<ws>.toml  >
    ~/.novus-rag/config.toml  >  defaults

The historical `NOVUS_*` variables keep working the same way (NOVUS_RAG_DB, NOVUS_RAG_HASHES,
NOVUS_EMBED_MODEL...): the configuration file is optional.

Example of ~/.novus-rag/config.toml:

    [storage]
    uri = "file://~/.novus_rag_db"
    [mcp]
    transport = "stdio"
    [workspace]
    name = "default"                      # one workspace per company/product
    [output]
    language = "en"                       # "es" | "en"
"""
from __future__ import annotations

import os
from functools import lru_cache

try:  # Python 3.11+
    import tomllib as _toml
except ModuleNotFoundError:  # pragma: no cover
    _toml = None

def account_home() -> str:
    """Home registered for this OS account, independent of the client launch environment."""
    try:
        import pwd

        return pwd.getpwuid(os.getuid()).pw_dir
    except (ImportError, KeyError, OSError):
        return os.path.expanduser("~")


def expand_data_path(path: str) -> str:
    """Resolve NOVUS data paths without inheriting a client's private HOME."""
    if path == "~":
        return account_home()
    if path.startswith("~/"):
        return os.path.join(account_home(), path[2:])
    return os.path.expanduser(path)


def _user_dir() -> str:
    """The user's directory: ~/.novus-rag (the product name). It inherits, migrated, the previous
    installation in ~/.novus: same content, same mode, a single rename."""
    if os.environ.get("NOVUS_HOME"):
        return expand_data_path(os.environ["NOVUS_HOME"])
    new, old = expand_data_path("~/.novus-rag"), expand_data_path("~/.novus")
    if not os.path.isdir(old):
        return new
    if os.path.isdir(new) and (os.path.exists(os.path.join(new, "config.toml"))
                               or os.path.exists(os.path.join(new, ".env"))):
        return new             # already migrated and with content of its own
    try:
        if os.path.isdir(new):
            import shutil
            for item in os.listdir(old):            # the new one exists but is empty (leftover):
                shutil.move(os.path.join(old, item), os.path.join(new, item))
            os.rmdir(old)
        else:
            os.rename(old, new)                     # atomic: keeps keys, mode 600 and everything
        return new
    except OSError:
        return new if os.path.isdir(new) else old


REPO_DIR = os.path.dirname(os.path.abspath(__file__))
USER_DIR = _user_dir()
USER_CONFIG = os.path.join(USER_DIR, "config.toml")
PROJECT_CONFIG_NAME = ".novus-rag.toml"
PROJECT_CONFIG_LEGACY = ".novus.toml"   # previous name in projects: still read

DEFAULTS = {
    "storage": {"uri": "file://~/.novus_rag_db"},
    # A model response has NO deadline by default. query_timeout is an opt-in:
    # only a value the user explicitly wrote in the environment or a TOML file
    # becomes a finite deadline (novus_deadlines is the single reader). Keeping
    # the default empty means absence of configuration is not a hidden limit.
    "mcp": {"transport": "stdio", "host": "127.0.0.1", "port": 8765,
            "query_timeout": None,
            # Days after which the answer recommends `novus-rag sync` even when
            # the branch did not move. Env NOVUS_RAG_AGE_WARN_DAYS wins.
            "age_warn_days": 3,
            # Server-side cap on search_novus_knowledge calls per MCP process.
            # 0 disables it. Env NOVUS_EXPLORATION_BUDGET wins.
            "exploration_budget": 12,
            # What to do when the indexed branch tip moved: "warn" answers with
            # the indexed data and a short warning naming both commits;
            # "refuse" keeps the old rejection. Env NOVUS_STALE_POLICY wins.
            "stale_policy": "warn"},
    "workspace": {"name": "default"},
    "output": {"language": "en"},
    # Which parts of the Novus workflow are active. Missing keys mean enabled:
    # an existing install keeps its behaviour. `mode=evidence` is the opt-in
    # read-only pilot: only evidence tools, no plans, reviews, probes or memory
    # writes. Users with their own agent workflow can disable only what they
    # do not want instead of adopting the whole flow.
    "workflow": {"mode": "full", "plans": True, "reviews": True,
                 "probes": True, "memory": True, "hooks": True},
    # Default profile (docs/README/INSTALL): OpenCode Go paid-only. The RAG's own
    # model calls (triage, summaries, subqueries) are latency-sensitive, so the
    # chain is exactly hy4-flash -> deepseek-v4.1-flash, with no free model.
    # No provider is hard-coded here: novus_embeddings.resolve() picks OpenCode
    # when an OpenCode key exists and nomic-local otherwise, so a fresh install
    # never starts with an unusable provider.
    "embeddings": {},
    "llm": {"provider": "opencode", "model": "opencode-go/hy4-flash",
            "fallback_models": ["opencode-go/deepseek-v4.1-flash"],
            # Per-attempt deadline for an endpoint chain. Opt-in: None means the
            # configured model may take as long as it needs.
            "primary_timeout": None},
}


def _load_toml(path: str) -> dict:
    """Read a TOML file ({} when it is missing or unreadable).

    NOTE: the name is kept in Spanish because test/test_novus_setup.py calls it.
    """
    if not _toml or not os.path.isfile(path):
        return {}
    try:
        with open(path, "rb") as f:
            return _toml.load(f)
    except (OSError, ValueError, TypeError):
        return {}


def _merge(base: dict, on_top: dict) -> dict:
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in base.items()}
    for k, v in (on_top or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


WORKSPACES_DIR = os.path.join(USER_DIR, "workspaces")


def layers(project_dir: str | None = None) -> list[tuple[str, dict]]:
    """The configuration layers in order from weakest to strongest:
    user (~/.novus-rag/config.toml) < workspace/company (~/.novus-rag/workspaces/<name>.toml)
    < project (.novus.toml)."""
    user = _load_toml(USER_CONFIG)
    name = os.environ.get("NOVUS_WORKSPACE") or (user.get("workspace") or {}).get("name") or "default"
    out = [("user", user),
           ("workspace", _load_toml(os.path.join(WORKSPACES_DIR, f"{name}.toml")))]
    if project_dir:
        _pc = PROJECT_CONFIG_NAME if os.path.isfile(os.path.join(project_dir, PROJECT_CONFIG_NAME)) else PROJECT_CONFIG_LEGACY
        out.append(("project", _load_toml(os.path.join(project_dir, _pc))))
    return out


@lru_cache(maxsize=8)
def load_state(project_dir: str | None = None) -> dict:
    """Effective configuration: defaults < user < workspace < project (env, in each getter).

    NOTE: the name is kept in Spanish because many modules and the tests call it.
    """
    cfg = DEFAULTS
    for _name, layer in layers(project_dir):
        cfg = _merge(cfg, layer)
    return cfg


def account_selection() -> tuple[str, int | None]:
    """Whole-account selection for embeddings *and* LLM.

    ``("pinned", N)`` when ``NOVUS_ACCOUNT=N`` or ``[accounts] account=N`` with
    ``mode = "pinned"``; ``("auto", None)`` otherwise. Pinning means every
    provider call uses that single account — there is no rotation into another
    one. Auto keeps the existing model x account chain.
    """
    accounts = load_state().get("accounts") or {}
    mode = str(os.getenv("NOVUS_ACCOUNT_MODE") or accounts.get("mode") or "auto").strip().lower()
    raw = os.getenv("NOVUS_ACCOUNT")
    if raw is None:
        if mode != "pinned":
            return "auto", None
        raw = accounts.get("account")
    value = str(raw or "").strip()
    if value.isdigit():
        return "pinned", int(value)
    return "auto", None


def workflow_enabled(feature: str, proyecto_dir: str | None = None) -> bool:
    """Whether one part of the Novus workflow is active.

    Missing keys are enabled so an existing configuration keeps its behaviour.
    `mode = "evidence"` disables every workflow part at once.
    """
    workflow = load_state(proyecto_dir).get("workflow") or {}
    if workflow.get("mode") == "evidence":
        return False
    return bool(workflow.get(feature, True))


def field_value(section: str, key: str, env: str | None = None, proyecto_dir: str | None = None):
    """One configuration value, with the environment winning when present.

    NOTE: the name and the `proyecto_dir` argument are kept in Spanish because novus_cli.py and
    the tests call them.
    """
    if env and os.environ.get(env):
        return os.environ[env]
    return load_state(proyecto_dir).get(section, {}).get(key)


def explicit_value(section: str, key: str, env: str | None = None,
                   proyecto_dir: str | None = None):
    """A value the USER explicitly set, or None. Unlike field_value, DEFAULTS
    are not consulted: a default is not an explicit opt-in deadline.

    Environment wins, then the real TOML layers strongest-first.
    """
    if env and os.environ.get(env):
        return os.environ[env]
    for _name, layer in reversed(layers(proyecto_dir)):
        value = (layer.get(section) or {}).get(key)
        if value is not None and value != "":
            return value
    return None


# ── Embeddings and storage ───────────────────────────────────────────────────
def embed_model() -> str:
    """Effective embedding model, always via the resolver.

    The DB path must follow the model that will actually produce vectors
    (override > explicit config/env > provider preset), never a raw config
    value that the provider preset could ignore.
    """
    provider = str(field_value("embeddings", "provider", "NOVUS_EMBED_PROVIDER") or "")
    try:
        import novus_embeddings
        return novus_embeddings.resolve(provider or None).model
    except (ImportError, AttributeError, OSError, ValueError):
        explicit = field_value("embeddings", "model", "NOVUS_EMBED_MODEL")
        return str(explicit) if explicit else "nomic-embed-text"


def embed_slug() -> str:
    return embed_model().split("/")[-1]


def _by_embed(stem: str, ext: str = "") -> str:
    """Every embeddings model has its own data: switching never overwrites another model's.
    The historical model (text-embedding-3-small) keeps the paths with no suffix."""
    if embed_slug() == "text-embedding-3-small":
        return stem + ext
    return f"{stem}_{embed_slug()}{ext}"


def storage_uri() -> str:
    """URI of the vector base. `file://...` by default."""
    if os.environ.get("NOVUS_RAG_DB"):
        return "file://" + expand_data_path(os.environ["NOVUS_RAG_DB"])
    uri = str(field_value("storage", "uri") or DEFAULTS["storage"]["uri"])
    if uri.startswith("file://"):
        return "file://" + expand_data_path(_by_embed(uri[len("file://"):]))
    return uri


def db_path() -> str:
    """Local path of the base (what LanceDB receives). For remote URIs it returns the URI as is:
    `lancedb.connect` accepts `s3://...`."""
    uri = storage_uri()
    return uri.removeprefix("file://")


def hashes_path() -> str:
    if os.environ.get("NOVUS_RAG_HASHES"):
        return expand_data_path(os.environ["NOVUS_RAG_HASHES"])
    return expand_data_path(_by_embed("~/.novus_rag_hashes", ".json"))


# ── Execution ────────────────────────────────────────────────────────────────
def python_exe() -> str:
    """The interpreter NOVUS runs with (the user's venv one, with no fixed paths)."""
    import sys
    return os.environ.get("NOVUS_PYTHON") or sys.executable


def indexer_path() -> str:
    return os.path.join(REPO_DIR, "index_project.py")


# ── LLM and embeddings providers from the file ─────────────────────────────
# The engine keeps reading its usual NOVUS_* variables; this only fills them from
# config.toml when they are NOT in the environment (the environment always wins). That way choosing a
# provider is configuration, not code, and a new provider is an adapter in llm.py.
_ENV_MAP = {
    ("llm", "provider"): "NOVUS_LLM_PROVIDER",          # "opencode" (default, free) | "openrouter" | "endpoint" (base_url)
    ("llm", "model"): "NOVUS_LLM_MODEL",
    ("llm", "fallback_models"): "NOVUS_LLM_FALLBACK_MODELS",
    ("llm", "base_url"): "NOVUS_LLM_BASE_URL",           # Anthropic-compatible proxy (path B)
    ("llm", "api"): "NOVUS_LLM_API",                     # "anthropic" (default) | "openai": what base_url speaks
    ("llm", "primary_timeout"): "NOVUS_LLM_PRIMARY_TIMEOUT",
    ("llm", "max_parallel"): "NOVUS_OPENCODE_MAX_PARALLEL",
    ("embeddings", "provider"): "NOVUS_EMBED_PROVIDER",
    ("embeddings", "model"): "NOVUS_EMBED_MODEL",
    ("embeddings", "base_url"): "NOVUS_EMBED_BASE_URL",  # e.g. Ollama http://localhost:11434/v1
    ("embeddings", "dim"): "NOVUS_EMBED_DIM",
    ("mcp", "query_timeout"): "NOVUS_RAG_QUERY_TIMEOUT",
    ("mcp", "exploration_budget"): "NOVUS_EXPLORATION_BUDGET",
    ("mcp", "stale_policy"): "NOVUS_STALE_POLICY",
    ("llm", "summarizer_model"): "NOVUS_SUMMARIZER_MODEL",   # OpenRouter path only
}
# KEYS never go in config.toml: they live in the environment or in ~/.novus-rag/.env.


ENV_FILE = os.path.join(USER_DIR, ".env")
REPO_ENV_FILE = os.path.join(REPO_DIR, ".env")   # previous location: still read as a fallback


def read_env(path: str) -> dict[str, str]:
    """`KEY=value` per line (accepts `export` and quotes; ignores comments)."""
    out: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip().removeprefix("export ").strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def secrets() -> dict[str, str]:
    """The user's keys: ~/.novus-rag/.env wins over the repo's old .env. Outside the repo so that
    a pip install (repo = site-packages) and a public repo do not carry them inside."""
    return {**read_env(REPO_ENV_FILE), **read_env(ENV_FILE)}


def apply_environment() -> None:
    """Fills the missing variables: first ~/.novus-rag/.env, then config.toml. The environment wins."""
    for k, v in secrets().items():
        # OPENCODE_API_KEY_* are read by llm.py from the file on every call (dynamic fallback
        # order); they are not copied into the process environment.
        if v and not k.startswith("OPENCODE_API_KEY") and not os.environ.get(k):
            os.environ[k] = v
    cfg = load_state(os.getcwd())
    for (sec, key), var in _ENV_MAP.items():
        if os.environ.get(var):
            continue
        v = cfg.get(sec, {}).get(key)
        if v is None or v == "":
            continue
        if isinstance(v, (list, tuple)):
            v = ",".join(str(x) for x in v)
        os.environ[var] = str(v)


# ── Transport, workspace and language ────────────────────────────────────────
def mcp_transport() -> str:
    return str(field_value("mcp", "transport", "NOVUS_MCP_TRANSPORT") or "stdio")


def exploration_budget() -> int:
    """Maximum search_novus_knowledge calls per MCP process; 0 = unlimited.

    Environment NOVUS_EXPLORATION_BUDGET wins over [mcp] exploration_budget.
    Invalid values fall back to the default instead of disabling the cap.
    """
    default = int(DEFAULTS["mcp"]["exploration_budget"])
    raw = field_value("mcp", "exploration_budget", "NOVUS_EXPLORATION_BUDGET")
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value >= 0 else default


def stale_policy() -> str:
    """How to answer when the indexed branch tip moved: "warn" or "refuse".

    Environment NOVUS_STALE_POLICY wins over [mcp] stale_policy. Any value other
    than "warn" or "refuse" falls back to "warn".
    """
    raw = field_value("mcp", "stale_policy", "NOVUS_STALE_POLICY")
    value = str(raw or "").strip().lower()
    return value if value in ("warn", "refuse") else "warn"


def query_timeout() -> float | None:
    """Explicit whole-query deadline in seconds; None = no Novus deadline.

    Kept as a thin delegate so every caller (CLI display, analyze subqueries,
    the MCP search wrapper) agrees with novus_deadlines on what "explicit"
    means.
    """
    import novus_deadlines
    return novus_deadlines.query_timeout()


def workspace() -> str:
    return str(field_value("workspace", "name", "NOVUS_WORKSPACE") or "default")


def output_language() -> str:
    lang = str(field_value("output", "language", "NOVUS_OUTPUT_LANGUAGE") or "en").lower()
    return lang if lang in ("es", "en") else "en"


def autorizar(usuario: str | None, proyecto: str) -> bool:
    """Single authorization point for index reads. Locally it always allows.
    Every read of the index goes through here.

    NOTE: the name and its arguments are kept because test/test_novus_config.py calls it.
    """
    return True


# Applied on import: any module that imports novus_config already sees the full NOVUS_* set.
apply_environment()
