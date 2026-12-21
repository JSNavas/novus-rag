"""Selectable embedding providers for one index identity.

The user can choose OpenCode Go, OpenRouter or local Ollama without code
changes. Environment variables keep their historical precedence; the provider
preset only fills the values that are not set explicitly.

    NOVUS_EMBED_PROVIDER=opencode|nomic-local|openrouter

Presets:
  opencode     OpenCode Go /zen/v1 + opencode-go/gemini-embedding-2 (3072d)
               Default when an OpenCode key is configured: best measured quality.
  nomic-local  Ollama + nomic-embed-text (768d, $0, no network)
               Free/offline profile, used when no OpenCode key is present.
  openrouter   OpenRouter /api/v1 + text-embedding-3-small (balance)
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field


class EmbeddingDimensionError(RuntimeError):
    """The index and the selected provider do not share a vector dimension."""


@dataclass(frozen=True)
class EmbeddingConfig:
    provider: str
    base_url: str
    model: str
    dim: int
    api_key: str | None = None
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def is_opencode(self) -> bool:
        return "opencode.ai" in self.base_url


PRESETS: dict[str, EmbeddingConfig] = {
    "nomic-local": EmbeddingConfig(
        provider="nomic-local",
        base_url=os.getenv("NOVUS_EMBED_NOMIC_URL", "http://localhost:11434/v1"),
        model="nomic-embed-text",
        dim=768,
        api_key="ollama",
    ),
    "opencode": EmbeddingConfig(
        provider="opencode",
        base_url="https://opencode.ai/zen/v1",
        model="opencode-go/gemini-embedding-2",
        dim=3072,
    ),
    "openrouter": EmbeddingConfig(
        provider="openrouter",
        base_url="https://openrouter.ai/api/v1",
        model="text-embedding-3-small",
        dim=1536,
    ),
}


def _infer_provider(base_url: str) -> str:
    base = (base_url or "").lower()
    if "opencode.ai" in base:
        return "opencode"
    if "openrouter.ai" in base:
        return "openrouter"
    if "localhost" in base or "127.0.0.1" in base or "ollama" in base:
        return "nomic-local"
    return "custom"


def opencode_keys() -> list[str]:
    """OpenCode keys in the order the chosen account policy requires.

    ``pinned`` wins over an explicit ``NOVUS_EMBED_API_KEY``: when the user
    fixes one account, EVERY provider call (LLM and embeddings) uses it.
    ``auto`` returns all accounts in numeric order so a quota failure can move
    to the next one; an explicit embed key in auto keeps its historical
    single-key meaning.

    ``novus_config.apply_environment`` deliberately does not copy
    ``OPENCODE_API_KEY_*`` into the process environment (llm.py reads the file
    on every call), so the embedding resolver has to read it itself.
    """
    explicit = os.getenv("NOVUS_EMBED_API_KEY")
    saved: dict[str, str] = {}
    mode, account = "auto", None
    try:
        import novus_config
        saved = novus_config.secrets()
        mode, account = novus_config.account_selection()
    except (ImportError, AttributeError, OSError, ValueError):
        pass
    if mode == "pinned" and account is not None:
        names = (f"OPENCODE_API_KEY_{account}", "OPENCODE_API_KEY")
        for source in (saved, os.environ):
            for name in names:
                if source.get(name):
                    return [source[name]]
        return [explicit] if explicit else []
    if explicit:
        return [explicit]
    found: dict[int, str] = {}
    for source in (saved, os.environ):
        for name, value in source.items():
            match = re.fullmatch(r"OPENCODE_API_KEY(?:_(\d+))?", name)
            if match and value:
                found.setdefault(int(match.group(1) or 1), value)
    return [found[n] for n in sorted(found)]


def _opencode_key() -> str | None:
    """First key of the selected account policy (backwards-compatible helper)."""
    keys = opencode_keys()
    return keys[0] if keys else None


def key_candidates(config: EmbeddingConfig) -> list[str]:
    """Keys to try for one embedding call, under the same account policy."""
    if config.is_opencode:
        keys = opencode_keys()
        return keys or ([config.api_key] if config.api_key else [])
    return [config.api_key] if config.api_key else []


def _first_explicit(*values):
    """Pure precedence helper: first non-empty value, else None."""
    for value in values:
        if value is not None and str(value).strip() != "":
            return value
    return None


def resolve(provider: str | None = None) -> EmbeddingConfig:
    """Resolve the effective embedding configuration.

    Precedence: NOVUS_EMBED_*_OVERRIDE > explicit config/env model/dim >
    provider preset. Importing novus_config applies config.toml to the
    environment on first import, so a direct ``resolve()`` sees the configured
    provider/model/dim without duplicating the file loader here.
    """
    try:
        import novus_config  # noqa: F401  (applies config.toml to env on import)
    except (ImportError, AttributeError, OSError, ValueError):
        pass
    env_base = os.getenv("NOVUS_EMBED_BASE_URL", "").strip()
    explicit = (provider or os.getenv("NOVUS_EMBED_PROVIDER", "").strip())
    if explicit:
        name = explicit
    elif env_base:
        name = _infer_provider(env_base)
    else:
        # OpenCode/Gemini is the measured quality default. Without a key the
        # only working profile is the free local one; choosing it here keeps a
        # fresh install usable instead of failing on the first embedding call.
        name = "opencode" if _opencode_key() else "nomic-local"
    preset = PRESETS.get(name)
    if preset is None:
        preset = EmbeddingConfig(provider=name, base_url=env_base,
                                 model=os.getenv("NOVUS_EMBED_MODEL", "nomic-embed-text"),
                                 dim=int(os.getenv("NOVUS_EMBED_DIM", "768")))
    configured_model = os.getenv("NOVUS_EMBED_MODEL", "").strip()
    configured_dim = os.getenv("NOVUS_EMBED_DIM", "").strip()
    model = _first_explicit(
        os.getenv("NOVUS_EMBED_MODEL_OVERRIDE", "").strip(),
        configured_model,
        preset.model,
    )
    dim = int(_first_explicit(
        os.getenv("NOVUS_EMBED_DIM_OVERRIDE", "").strip(),
        configured_dim,
        preset.dim,
    ))
    if explicit and explicit in PRESETS:
        # A named provider owns the base URL; model/dim can still be explicit.
        base_url = os.getenv("NOVUS_EMBED_BASE_URL_OVERRIDE") or preset.base_url
    else:
        base_url = env_base or preset.base_url
    api_key = os.getenv("NOVUS_EMBED_API_KEY")
    if name == "opencode":
        # A pinned account wins over the explicit env key; key_candidates()/clients()
        # use the same order for every call.
        api_key = _opencode_key() or api_key
    if not api_key:
        api_key = preset.api_key
    headers = {}
    if "opencode.ai" in base_url:
        headers["x-opencode-session"] = os.getenv(
            "NOVUS_EMBED_SESSION", f"novus-rag-{os.getpid()}")
    return EmbeddingConfig(provider=name, base_url=base_url, model=model,
                           dim=dim, api_key=api_key, headers=headers)


def client(config: EmbeddingConfig | None = None):
    """AsyncOpenAI client for the selected provider (lazy import)."""
    from openai import AsyncOpenAI

    cfg = config or resolve()
    return AsyncOpenAI(
        base_url=cfg.base_url,
        api_key=(key_candidates(cfg) or [cfg.api_key or "no-key"])[0],
        default_headers=cfg.headers or None,
        max_retries=0,
        timeout=float(os.getenv("NOVUS_EMBED_TIMEOUT", "60")),
    )


# A quota failure must switch on the first 429 and must NOT be retried on the
# next call. The cooldown is keyed by a fingerprint, never by the secret itself.
_dead_until: dict[str, float] = {}


def _fingerprint(key: str) -> str:
    import hashlib
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def mark_exhausted(key: str | None, error=None) -> None:
    """Pause one account after quota/auth; no sleep here, just a circuit break."""
    if not key:
        return
    try:
        from provider_errors import failure_kind, retry_after_seconds
        kind = failure_kind(error) if error is not None else "quota"
        delay = (max(0.1, retry_after_seconds(error)) if kind == "rate"
                 else max(3600, retry_after_seconds(error, 3600)))
    except (ImportError, AttributeError, TypeError, ValueError):
        delay = 3600
    _dead_until[_fingerprint(key)] = time.monotonic() + delay


def mark_alive(key: str | None) -> None:
    if key:
        _dead_until.pop(_fingerprint(key), None)


def clients(config: EmbeddingConfig | None = None) -> list:
    """One client per live account key, in the order set by the account policy.

    Accounts paused by a quota failure are skipped, so the next call starts at
    the first live one instead of paying another 429 round-trip. Keep the ledger
    call at the call site so it can tag each attempt.
    """
    from openai import AsyncOpenAI

    cfg = config or resolve()
    keys = key_candidates(cfg) or [cfg.api_key or "no-key"]
    now = time.monotonic()
    live = [key for key in keys if _dead_until.get(_fingerprint(key), 0) <= now]
    ordered = live or keys  # if everything is paused, surface the provider error
    result = []
    for key in ordered:
        client = AsyncOpenAI(
            base_url=cfg.base_url,
            api_key=key,
            default_headers=cfg.headers or None,
            max_retries=0,
            timeout=float(os.getenv("NOVUS_EMBED_TIMEOUT", "60")),
        )
        client._novus_account_key = key
        result.append(client)
    return result

def ensure_dimension(table, expected: int | None = None) -> None:
    """Fail loudly instead of mixing an index with vectors from another model.

    LanceDB silently filters mismatched vectors in ``usable_vector``; that can
    turn a dimension mix into "no results".
    """
    expected = int(expected if expected is not None else resolve().dim)
    try:
        actual = int(table.schema.field("vector").type.list_size)
    except (AttributeError, KeyError, TypeError, ValueError):
        return
    if actual != expected:
        raise EmbeddingDimensionError(
            f"Embedding dimension mismatch: index stores {actual}d but the "
            f"selected provider embeds {expected}d. Select the provider/DB that "
            f"matches the index (for example NOVUS_EMBED_PROVIDER=opencode for a "
            f"3072d Gemini index, or nomic-local for a 768d index)."
        )
