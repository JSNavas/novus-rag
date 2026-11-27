"""Asistente `novus-rag init` y `novus-rag config` (sin terminal real: respuestas inyectadas)."""
import importlib
import os


def _entorno(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    import novus_config
    importlib.reload(novus_config).cargar.cache_clear()
    import novus_setup
    return importlib.reload(novus_setup), novus_config


def test_asistente_opencode_con_dos_cuentas_y_ollama(monkeypatch, tmp_path):
    setup, cfg = _entorno(monkeypatch, tmp_path)
    respuestas = iter(["en", "1", "2", "1", "acme"])      # idioma, proveedor, nº cuentas, embeddings, ws
    claves = iter(["K1", "K2"])
    setup.asistente(preguntar=lambda t, d="": next(respuestas), secreto=lambda t: next(claves),
                    salida=lambda *a: None, interactivo=True)
    c = cfg._leer_toml(cfg.USER_CONFIG)
    assert c["output"]["language"] == "en" and c["llm"]["provider"] == "opencode"
    assert c["embeddings"]["model"] == "nomic-embed-text" and c["workspace"]["name"] == "acme"
    env = cfg.leer_env(cfg.ENV_FILE)
    assert env["OPENCODE_API_KEY_1"] == "K1" and env["OPENCODE_API_KEY_2"] == "K2"
    assert oct(os.stat(cfg.ENV_FILE).st_mode)[-3:] == "600"
    assert "K1" not in open(cfg.USER_CONFIG).read()                 # las claves nunca en config.toml


def test_config_set_y_get(monkeypatch, tmp_path):
    setup, cfg = _entorno(monkeypatch, tmp_path)
    setup.config_set("output.language", "en")
    setup.config_set("pack.ignore_extra", "[**/legacy/**, **/old/**]")
    assert setup.config_get("output.language") == "en"
    assert cfg._leer_toml(cfg.USER_CONFIG)["pack"]["ignore_extra"] == ["**/legacy/**", "**/old/**"]


def test_reconfigurar_con_enter_conserva_todo(monkeypatch, tmp_path):
    setup, cfg = _entorno(monkeypatch, tmp_path)
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    open(cfg.USER_CONFIG, "w").write(
        '[output]\nlanguage = "es"\n[llm]\nprovider = "opencode"\nmodel = "opencode_go/beam-free"\nprimary_timeout = 60\n'
        '[embeddings]\nmodel = "nomic-embed-text"\nbase_url = "http://localhost:11434/v1"\ndim = 768\n'
        '[mcp]\nquery_timeout = 150\n[pack]\nignore_extra = ["**/mio.tsx"]\n[workspace]\nname = "acme"\n')
    open(cfg.ENV_FILE, "w").write("OPENCODE_API_KEY_1=K1\nOPENCODE_API_KEY_2=K2\n")
    antes = cfg._leer_toml(cfg.USER_CONFIG)
    respuestas = {"Idioma": "es", "Ya existe": "s"}

    def preguntar(texto, defecto=""):
        return next((v for k, v in respuestas.items() if texto.startswith(k)), defecto)   # Enter = defecto
    salidas = []
    setup.asistente(preguntar=preguntar, secreto=lambda t: "", salida=salidas.append, interactivo=True)
    despues = cfg._leer_toml(cfg.USER_CONFIG)
    assert despues["pack"]["ignore_extra"] == ["**/mio.tsx"]
    assert despues["llm"]["primary_timeout"] == 60 and despues["mcp"]["query_timeout"] == 150
    assert {k: despues[k] for k in antes} == antes                       # mismos valores
    assert cfg.leer_env(cfg.ENV_FILE) == {"OPENCODE_API_KEY_1": "K1", "OPENCODE_API_KEY_2": "K2"}
    assert os.path.exists(cfg.USER_CONFIG + ".bak")
    assert not any("OTRA base" in s for s in salidas)


def test_avisa_al_cambiar_de_embeddings(monkeypatch, tmp_path):
    setup, cfg = _entorno(monkeypatch, tmp_path)
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    open(cfg.USER_CONFIG, "w").write('[embeddings]\nmodel = "nomic-embed-text"\n')
    respuestas = iter(["es", "s", "2", "2", "default"])     # idioma, reconfigurar, OpenRouter, nube, ws
    salidas = []
    setup.asistente(preguntar=lambda t, d="": next(respuestas), secreto=lambda t: "sk-x",
                    salida=salidas.append, interactivo=True)
    assert any("OTRA base" in s for s in salidas)
