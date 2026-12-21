"""Explicit [embeddings] model/dim must beat the provider preset and drive the DB path."""
import importlib
import os

import novus_config
import novus_embeddings as emb


def _configure(monkeypatch, tmp_path, toml_text):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.toml").write_text(toml_text)
    for name in list(os.environ):
        if name.startswith(("OPENCODE_API_KEY", "NOVUS_EMBED_")):
            monkeypatch.delenv(name, raising=False)
    for name in ("NOVUS_RAG_DB", "NOVUS_RAG_HASHES", "NOVUS_ACCOUNT",
                 "NOVUS_ACCOUNT_MODE", "NOVUS_WORKSPACE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NOVUS_HOME", str(home))
    cfg = importlib.reload(novus_config)
    cfg.load_state.cache_clear()
    monkeypatch.setattr(cfg, "secrets", dict)
    return cfg


def test_configured_model_and_dim_beat_nomic_preset_and_name_the_db(monkeypatch, tmp_path):
    cfg = _configure(monkeypatch, tmp_path,
                     '[embeddings]\nprovider = "nomic-local"\n'
                     'model = "bge-m3"\ndim = 1024\n')
    resolved = emb.resolve()
    assert (resolved.provider, resolved.model, resolved.dim) == ("nomic-local", "bge-m3", 1024)
    assert cfg.embed_model() == "bge-m3"
    assert cfg.db_path().endswith(".novus_rag_db_bge-m3")
    assert cfg.hashes_path().endswith(".novus_rag_hashes_bge-m3.json")


def test_without_explicit_model_nomic_preset_and_path_are_kept(monkeypatch, tmp_path):
    cfg = _configure(monkeypatch, tmp_path,
                     '[embeddings]\nprovider = "nomic-local"\n')
    resolved = emb.resolve()
    assert (resolved.provider, resolved.model, resolved.dim) == (
        "nomic-local", "nomic-embed-text", 768)
    assert cfg.embed_model() == "nomic-embed-text"
    assert cfg.db_path().endswith(".novus_rag_db_nomic-embed-text")


def test_opencode_preset_keeps_gemini_3072(monkeypatch, tmp_path):
    cfg = _configure(monkeypatch, tmp_path,
                     '[embeddings]\nprovider = "opencode"\n')
    resolved = emb.resolve()
    assert (resolved.provider, resolved.model, resolved.dim) == (
        "opencode", "opencode-go/gemini-embedding-2", 3072)
    assert cfg.embed_model() == "opencode-go/gemini-embedding-2"
    assert cfg.db_path().endswith(".novus_rag_db_gemini-embedding-2")


def test_override_wins_over_config_and_db_path_follows_it(monkeypatch, tmp_path):
    cfg = _configure(monkeypatch, tmp_path,
                     '[embeddings]\nprovider = "nomic-local"\n'
                     'model = "bge-m3"\ndim = 1024\n')
    monkeypatch.setenv("NOVUS_EMBED_MODEL_OVERRIDE", "nomic-embed-text")
    monkeypatch.setenv("NOVUS_EMBED_DIM_OVERRIDE", "768")
    resolved = emb.resolve()
    assert (resolved.model, resolved.dim) == ("nomic-embed-text", 768)
    assert cfg.embed_model() == "nomic-embed-text"
    assert cfg.db_path().endswith(".novus_rag_db_nomic-embed-text")
