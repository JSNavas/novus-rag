"""Single configuration: precedence and layers."""
import importlib
import os


def _cfg(monkeypatch, tmp_path, user_toml="", project_toml=None):
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "home" / "config.toml").write_text(user_toml)
    for v in ("NOVUS_RAG_DB", "NOVUS_EMBED_PROVIDER", "NOVUS_EMBED_BASE_URL",
              "NOVUS_EMBED_MODEL", "NOVUS_EMBED_DIM", "NOVUS_EMBED_API_KEY",
              "NOVUS_WORKSPACE", "NOVUS_MCP_TRANSPORT", "NOVUS_OUTPUT_LANGUAGE",
              "NOVUS_STALE_POLICY"):
        monkeypatch.delenv(v, raising=False)
    import novus_config
    c = importlib.reload(novus_config)
    c.load_state.cache_clear()
    proj = None
    if project_toml is not None:
        proj = tmp_path / "proj"; proj.mkdir(exist_ok=True)
        (proj / ".novus.toml").write_text(project_toml)
    return c, (str(proj) if proj else None)


def test_defaults_without_files(monkeypatch, tmp_path):
    c, _ = _cfg(monkeypatch, tmp_path)
    assert c.embed_model() == "nomic-embed-text"                      # the docs' free default
    assert c.db_path() == os.path.join(c.account_home(), ".novus_rag_db_nomic-embed-text")
    assert c.workspace() == "default" and c.mcp_transport() == "stdio" and c.output_language() == "en"
    assert c.DEFAULTS["llm"]["model"] == "opencode-go/hy4-flash"
    assert c.DEFAULTS["llm"]["fallback_models"] == ["opencode-go/deepseek-v4.1-flash"]
    assert c.autorizar(None, "cualquier-proyecto") is True


def test_env_over_user_over_defaults_precedence(monkeypatch, tmp_path):
    c, proj = _cfg(monkeypatch, tmp_path, '[workspace]\nname = "acme"\n[output]\nlanguage = "en"\n',
                   project_toml='[output]\nlanguage = "es"\n')
    assert c.workspace() == "acme"
    assert c.field_value("output", "language", proyecto_dir=proj) == "es"   # the project overrides the user
    monkeypatch.setenv("NOVUS_WORKSPACE", "env-gana")
    assert c.workspace() == "env-gana"


def test_remote_storage_uri_for_phase_2(monkeypatch, tmp_path):
    c, _ = _cfg(monkeypatch, tmp_path, '[storage]\nuri = "s3://bucket/novus"\n')
    assert c.storage_uri() == "s3://bucket/novus" and c.db_path() == "s3://bucket/novus"


def test_data_separated_by_embedding_model(monkeypatch, tmp_path):
    c, _ = _cfg(monkeypatch, tmp_path)
    monkeypatch.setenv("NOVUS_EMBED_MODEL", "nomic-embed-text")
    assert c.db_path().endswith(".novus_rag_db_nomic-embed-text")


def test_llm_and_embeddings_from_the_file_without_overriding_the_environment(monkeypatch, tmp_path):
    c, _ = _cfg(monkeypatch, tmp_path, '[llm]\nprovider = "opencode"\nfallback_models = ["a", "b"]\n'
                                       '[embeddings]\nmodel = "nomic-embed-text"\n')
    for v in ("NOVUS_LLM_PROVIDER", "NOVUS_LLM_FALLBACK_MODELS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("NOVUS_EMBED_MODEL", "desde-env")
    c.load_state.cache_clear()
    c.apply_environment()
    assert os.environ["NOVUS_LLM_PROVIDER"] == "opencode"
    assert os.environ["NOVUS_LLM_FALLBACK_MODELS"] == "a,b"
    assert os.environ["NOVUS_EMBED_MODEL"] == "desde-env"          # the environment always wins


def test_everything_in_english_by_default(monkeypatch, tmp_path):
    c, _ = _cfg(monkeypatch, tmp_path)
    import i18n
    assert c.output_language() == "en"
    assert i18n.cli("🧹 [Novus-Clean] Iniciando purga de artefactos locales...") == "🧹 [Novus-Clean] Purging local artifacts..."


def test_stale_policy_default_env_and_invalid(monkeypatch, tmp_path):
    c, _ = _cfg(monkeypatch, tmp_path)
    assert c.stale_policy() == "warn"
    monkeypatch.setenv("NOVUS_STALE_POLICY", "refuse")
    assert c.stale_policy() == "refuse"
    monkeypatch.setenv("NOVUS_STALE_POLICY", " REFUSE ")
    assert c.stale_policy() == "refuse"
    monkeypatch.setenv("NOVUS_STALE_POLICY", "not-a-policy")
    assert c.stale_policy() == "warn"


def test_stale_policy_from_config_file(monkeypatch, tmp_path):
    c, _ = _cfg(monkeypatch, tmp_path, '[mcp]\nstale_policy = "refuse"\n')
    assert c.stale_policy() == "refuse"
    c, _ = _cfg(monkeypatch, tmp_path, '[mcp]\nstale_policy = "bogus"\n')
    assert c.stale_policy() == "warn"


def test_private_client_home_does_not_fork_storage_or_memory(monkeypatch, tmp_path):
    import pwd

    import novus_config as cfg
    import novus_memory

    shared = tmp_path / "real"
    client = tmp_path / "client"
    monkeypatch.setattr(pwd, "getpwuid", lambda _uid: type("User", (), {"pw_dir": str(shared)})())
    monkeypatch.setenv("HOME", str(client))
    for name in ("NOVUS_HOME", "NOVUS_RAG_DB", "NOVUS_RAG_HASHES", "NOVUS_ENGRAM_DB",
                 "ENGRAM_DATA_DIR", "NOVUS_EMBED_PROVIDER", "NOVUS_EMBED_BASE_URL",
                 "NOVUS_EMBED_MODEL", "NOVUS_EMBED_DIM", "NOVUS_EMBED_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(cfg, "field_value", lambda section, key, *_: cfg.DEFAULTS[section].get(key))
    monkeypatch.setattr(cfg, "secrets", dict)   # no real .env keys in this test
    assert cfg._user_dir() == str(shared / ".novus-rag")
    assert cfg.db_path() == str(shared / ".novus_rag_db_nomic-embed-text")
    assert cfg.hashes_path() == str(shared / ".novus_rag_hashes_nomic-embed-text.json")
    assert novus_memory._db_path() == str(shared / ".engram" / "engram.db")
    assert not client.exists()
