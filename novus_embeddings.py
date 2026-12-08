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


def _opencode_key() -> str | None:
    """The OpenCode key, from the environment or from ~/.novus-rag/.env.

    ``novus_config.apply_environment`` deliberately does not copy
    ``OPENCODE_API_KEY_*`` into the process environment (llm.py reads the file
    on every call), so the embedding resolver has to read it itself.
    """
    explicit = os.getenv("NOVUS_EMBED_API_KEY")
    if explicit:
        return explicit
    try:
        import novus_config
        saved = novus_config.secrets()
        mode, account = novus_config.account_selection()
        if mode == "pinned" and account is not None:
            names = (f"OPENCODE_API_KEY_{account}", "OPENCODE_API_KEY")
            pinned = next((value for source in (os.environ, saved)
                           for name, value in source.items()
                           if value and name in names), None)
            if pinned:
                return pinned
    except (ImportError, AttributeError, OSError, ValueError):
        saved = {}
    for source in (os.environ, saved):
        names = [name for name, value in source.items()
                 if value and re.fullmatch(r"OPENCODE_API_KEY(?:_\d+)?", name)]
        # Keep explicit process settings first and prefer newly configured accounts.
        names.sort(key=lambda name: int(name.rsplit("_", 1)[-1])
                   if name.rsplit("_", 1)[-1].isdigit() else 0, reverse=True)
        if names:
            return source[names[0]]
    return None


def resolve(provider: str | None = None) -> EmbeddingConfig:
    """Resolve the effective embedding configuration (env wins over preset)."""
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
    if explicit and explicit in PRESETS:
        # A named provider owns base/model/dim. Advanced users can still
        # override each field explicitly without mixing a stale config value.
        base_url = os.getenv("NOVUS_EMBED_BASE_URL_OVERRIDE") or preset.base_url
        model = os.getenv("NOVUS_EMBED_MODEL_OVERRIDE") or preset.model
        dim = int(os.getenv("NOVUS_EMBED_DIM_OVERRIDE") or preset.dim)
    else:
        base_url = env_base or preset.base_url
        model = os.getenv("NOVUS_EMBED_MODEL") or preset.model
        dim = int(os.getenv("NOVUS_EMBED_DIM") or preset.dim)
    api_key = os.getenv("NOVUS_EMBED_API_KEY")
    if not api_key and name == "opencode":
        api_key = _opencode_key()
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
        api_key=cfg.api_key or "no-key",
        default_headers=cfg.headers or None,
        max_retries=0,
        timeout=float(os.getenv("NOVUS_EMBED_TIMEOUT", "60")),
    )

def ensure_dimension(table, expected: int | None = None) -> None:
    """Fail loudly instead of mixing an index with vectors from another model.

    LanceDB silently filters mismatched vectors in ``usable_vector``; that can
    turn a dimension mix into "no results" (the 6/12 core220 false alarm).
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
