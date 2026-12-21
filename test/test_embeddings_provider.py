"""Selectable embedding providers: presets and dimension rules."""
import novus_embeddings as emb


def _clear(monkeypatch):
    import os
    for name in list(os.environ):
        if name.startswith("OPENCODE_API_KEY"):
            monkeypatch.delenv(name, raising=False)
    for name in ("NOVUS_EMBED_PROVIDER", "NOVUS_EMBED_BASE_URL", "NOVUS_EMBED_MODEL",
                 "NOVUS_EMBED_DIM", "NOVUS_EMBED_API_KEY", "OPENCODE_API_KEY_3",
                 "OPENCODE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    import novus_config
    monkeypatch.setattr(novus_config, "secrets", dict)
    monkeypatch.setattr(novus_config, "load_state", lambda *a, **k: {})


def test_default_without_key_is_local_nomic(monkeypatch):
    _clear(monkeypatch)
    cfg = emb.resolve()
    assert cfg.provider == "nomic-local"
    assert cfg.model == "nomic-embed-text"
    assert cfg.dim == 768
    assert cfg.base_url.startswith("http://localhost")


def test_default_with_opencode_key_is_gemini(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("OPENCODE_API_KEY_3", "test-key")
    cfg = emb.resolve()
    assert cfg.provider == "opencode"
    assert cfg.model == "opencode-go/gemini-embedding-2"
    assert cfg.dim == 3072


def test_opencode_preset_and_session_header(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "opencode")
    monkeypatch.setenv("NOVUS_EMBED_API_KEY", "test-key")
    cfg = emb.resolve()
    assert cfg.provider == "opencode"
    assert cfg.base_url == "https://opencode.ai/zen/v1"
    assert cfg.model == "opencode-go/gemini-embedding-2"
    assert cfg.dim == 3072
    assert "x-opencode-session" in cfg.headers


def test_openrouter_preset(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "openrouter")
    cfg = emb.resolve()
    assert cfg.provider == "openrouter"
    assert cfg.base_url == "https://openrouter.ai/api/v1"
    assert cfg.dim == 1536


def test_env_overrides_preset(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "opencode")
    monkeypatch.setenv("NOVUS_EMBED_MODEL_OVERRIDE", "opencode-go/text-embedding-3-small")
    monkeypatch.setenv("NOVUS_EMBED_DIM_OVERRIDE", "1536")
    cfg = emb.resolve()
    assert cfg.model == "opencode-go/text-embedding-3-small"
    assert cfg.dim == 1536


def test_explicit_model_beats_preset_but_base_url_stays_preset(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "opencode")
    monkeypatch.setenv("NOVUS_EMBED_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("NOVUS_EMBED_MODEL", "nomic-embed-text")
    monkeypatch.setenv("NOVUS_EMBED_DIM", "768")
    cfg = emb.resolve()
    assert cfg.base_url == "https://opencode.ai/zen/v1"
    assert cfg.model == "nomic-embed-text"
    assert cfg.dim == 768


def test_provider_explicit_overrides(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "opencode")
    monkeypatch.setenv("NOVUS_EMBED_MODEL_OVERRIDE", "opencode-go/text-embedding-3-small")
    monkeypatch.setenv("NOVUS_EMBED_DIM_OVERRIDE", "1536")
    cfg = emb.resolve()
    assert cfg.model == "opencode-go/text-embedding-3-small"
    assert cfg.dim == 1536


def test_override_beats_explicit_config_model(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "nomic-local")
    monkeypatch.setenv("NOVUS_EMBED_MODEL", "bge-m3")
    monkeypatch.setenv("NOVUS_EMBED_DIM", "1024")
    monkeypatch.setenv("NOVUS_EMBED_MODEL_OVERRIDE", "nomic-embed-text")
    monkeypatch.setenv("NOVUS_EMBED_DIM_OVERRIDE", "768")
    cfg = emb.resolve()
    assert cfg.model == "nomic-embed-text"
    assert cfg.dim == 768


def test_preflight_accepts_opencode_preset(monkeypatch):
    import novus_cli
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    monkeypatch.setenv("OPENCODE_API_KEY_3", "test-key")
    monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "opencode")
    monkeypatch.setenv("NOVUS_EMBED_API_KEY", "test-key")
    assert novus_cli._proveedores_listos() is None


def test_preflight_accepts_nomic_preset(monkeypatch):
    import novus_cli
    monkeypatch.setenv("NOVUS_LLM_PROVIDER", "opencode")
    monkeypatch.setenv("OPENCODE_API_KEY_3", "test-key")
    monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "nomic-local")
    monkeypatch.delenv("NOVUS_EMBED_API_KEY", raising=False)
    assert novus_cli._proveedores_listos() is None


def test_dimension_guard_rejects_mixed_vectors():
    from types import SimpleNamespace

    import pytest
    fake = SimpleNamespace(schema=SimpleNamespace(
        field=lambda name: SimpleNamespace(type=SimpleNamespace(list_size=768))))
    with pytest.raises(RuntimeError, match="dimension mismatch"):
        emb.ensure_dimension(fake, 3072)


def test_auto_starts_with_the_first_account_and_explicit_override(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("NOVUS_ACCOUNT_MODE", "auto")
    monkeypatch.setenv("OPENCODE_API_KEY_3", "three")
    monkeypatch.setenv("OPENCODE_API_KEY_4", "four")
    assert emb.opencode_keys() == ["three", "four"]
    assert emb.resolve().api_key == "three"
    monkeypatch.setenv("NOVUS_EMBED_API_KEY", "explicit")
    assert emb.resolve().api_key == "explicit"
