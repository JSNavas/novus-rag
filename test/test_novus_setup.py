"""Asistente `novus-rag init` y `novus-rag config` (sin terminal real: respuestas inyectadas)."""
import importlib
import os


def _entorno(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    import novus_config
    importlib.reload(novus_config).cargar.cache_clear()
    import novus_setup
    return importlib.reload(novus_setup), novus_config


def test_assistant_opencode_con_dos_cuentas_y_ollama(monkeypatch, tmp_path):
    setup, cfg = _entorno(monkeypatch, tmp_path)
    respuestas = iter(["en", "1", "2", "1", "1", "", "", "acme"])  # idioma, proveedor, nº cuentas, embeddings, modo, subagentes, ws
    claves = iter(["K1", "K2"])
    setup.assistant(preguntar=lambda t, d="": next(respuestas), secreto=lambda t: next(claves),
                    salida=lambda *a: None, interactivo=True)
    c = cfg._leer_toml(cfg.USER_CONFIG)
    assert c["output"]["language"] == "en" and c["llm"]["provider"] == "opencode"
    assert c["embeddings"]["model"] == "nomic-embed-text" and c["workspace"]["name"] == "acme"
    env = cfg.read_env(cfg.ENV_FILE)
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
    setup.assistant(preguntar=preguntar, secreto=lambda t: "", salida=salidas.append, interactivo=True)
    despues = cfg._leer_toml(cfg.USER_CONFIG)
    assert despues["pack"]["ignore_extra"] == ["**/mio.tsx"]
    assert despues["llm"]["primary_timeout"] == 60 and despues["mcp"]["query_timeout"] == 150
    assert {k: despues[k] for k in antes} == antes                       # mismos valores
    assert cfg.read_env(cfg.ENV_FILE) == {"OPENCODE_API_KEY_1": "K1", "OPENCODE_API_KEY_2": "K2"}
    assert os.path.exists(cfg.USER_CONFIG + ".bak")
    assert not any("OTRA base" in s for s in salidas)


def test_avisa_al_cambiar_de_embeddings(monkeypatch, tmp_path):
    setup, cfg = _entorno(monkeypatch, tmp_path)
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    open(cfg.USER_CONFIG, "w").write('[embeddings]\nmodel = "nomic-embed-text"\n')
    respuestas = iter(["es", "s", "2", "2", "2", "", "", "default"])  # idioma, reconfigurar, OpenRouter, nube, modo, subagentes, ws
    salidas = []
    setup.assistant(preguntar=lambda t, d="": next(respuestas), secreto=lambda t: "sk-x",
                    salida=salidas.append, interactivo=True)
    assert any("OTRA base" in s for s in salidas)


def test_extras_offers_hooks_and_engram(monkeypatch):
    import shutil

    import novus_setup
    monkeypatch.setattr(shutil, "which", lambda x: None)
    hechos, dichos = [], []
    novus_setup.extras(lambda txt, d="": "s", dichos.append, novus_setup.T["es"],
                       instalar_hooks=lambda: hechos.append("hooks"), instalar_engram=lambda: hechos.append("engram") or True)
    assert hechos == ["hooks", "engram"]
    hechos.clear()
    novus_setup.extras(lambda txt, d="": "n", dichos.append, novus_setup.T["es"],
                       instalar_hooks=lambda: hechos.append("hooks"), instalar_engram=lambda: hechos.append("engram"))
    assert hechos == []


def test_codex_with_api_key_uses_openai_for_llm_and_embeddings(monkeypatch, tmp_path):
    setup, cfg = _entorno(monkeypatch, tmp_path)
    # language, profile 4 (OpenAI/Codex), via 2 (API key), model (Enter), embeddings 2 (cloud), mode, sub-agents, ws
    respuestas = iter(["es", "4", "2", "", "2", "", "", "", "default"])
    claves = iter(["sk-test"])
    setup.assistant(preguntar=lambda t, d="": next(respuestas) or d, secreto=lambda t: next(claves),
                    salida=lambda *a: None, interactivo=True)
    c = cfg._leer_toml(cfg.USER_CONFIG)
    assert c["llm"] == {"provider": "endpoint", "base_url": "https://api.openai.com/v1", "api": "openai", "model": "gpt-6-luna"}
    assert c["embeddings"] == {"model": "text-embedding-3-small", "dim": 1536,
                               "base_url": "https://api.openai.com/v1"}
    env = cfg.read_env(cfg.ENV_FILE)
    assert env["NOVUS_LLM_API_KEY"] == "sk-test" and env["NOVUS_EMBED_API_KEY"] == "sk-test"
    assert c["executors"]["primary"] == ["openai/gpt-6-luna"]


def test_claude_subscription_through_local_endpoint_and_local_embeddings(monkeypatch, tmp_path):
    setup, cfg = _entorno(monkeypatch, tmp_path)
    # language, profile 3 (Claude), via 1 (local endpoint), URL (Enter), model (Enter), embeddings 1, mode, sub-agents, ws
    respuestas = iter(["en", "3", "1", "", "", "1", "", "", "", "default"])
    claves = iter([""])
    setup.assistant(preguntar=lambda t, d="": next(respuestas) or d, secreto=lambda t: next(claves),
                    salida=lambda *a: None, interactivo=True)
    c = cfg._leer_toml(cfg.USER_CONFIG)
    assert c["llm"] == {"provider": "endpoint", "base_url": "http://127.0.0.1:4000", "api": "anthropic", "model": "claude-haiku-5-5"}
    assert c["embeddings"]["model"] == "nomic-embed-text"
    assert "NOVUS_LLM_API_KEY" not in cfg.read_env(cfg.ENV_FILE)
    assert c["executors"]["max_parallel"] == 3


def test_any_endpoint_speaking_openai(monkeypatch, tmp_path):
    setup, cfg = _entorno(monkeypatch, tmp_path)
    # language, profile 5, URL, format 2 (OpenAI), model, embeddings 1, mode, sub-agents, ws
    respuestas = iter(["en", "5", "http://127.0.0.1:8082/v1", "2", "deepseek-v4-flash", "1", "", "", "", "default"])
    claves = iter([""])
    setup.assistant(preguntar=lambda t, d="": next(respuestas) or d, secreto=lambda t: next(claves),
                    salida=lambda *a: None, interactivo=True)
    c = cfg._leer_toml(cfg.USER_CONFIG)
    assert c["llm"] == {"provider": "endpoint", "base_url": "http://127.0.0.1:8082/v1", "api": "openai", "model": "deepseek-v4-flash"}


def test_llm_routes_an_openai_endpoint(monkeypatch):
    import asyncio

    import llm
    monkeypatch.setenv("NOVUS_LLM_API", "openai")
    llamadas = []

    async def fake(base_url, prompt, system, max_tokens, timeout, model=None):
        llamadas.append((base_url, model))
        return llm.Completion("ok", "stop", 1)
    monkeypatch.setattr(llm, "_complete_openai_endpoint", fake)
    r = asyncio.run(llm._complete_endpoint("http://127.0.0.1:4000/v1", "hola", None, 10, 5, "m"))
    assert r.text == "ok" and llamadas == [("http://127.0.0.1:4000/v1", "m")]


def test_mode_without_sub_agents(monkeypatch, tmp_path):
    setup, cfg = _entorno(monkeypatch, tmp_path)
    respuestas = iter(["en", "1", "1", "1", "2", "", "", "default"])   # ... embeddings, mode 2 (solo), sub-agents, ws
    claves = iter(["K1"])
    setup.assistant(preguntar=lambda t, d="": next(respuestas) or d, secreto=lambda t: next(claves),
                    salida=lambda *a: None, interactivo=True)
    ex = cfg._leer_toml(cfg.USER_CONFIG)["executors"]
    assert ex["mode"] == "solo" and ex["primary"]          # the chain stays, ready to switch back


def test_the_wizard_asks_how_many_sub_agents(monkeypatch, tmp_path):
    setup, cfg = _entorno(monkeypatch, tmp_path)
    respuestas = iter(["en", "1", "1", "1", "1", "10", "", "default"])   # modo, 10 subagentes, review, ws
    setup.assistant(preguntar=lambda t, d="": next(respuestas) or d, secreto=lambda t: "K1",
                    salida=lambda *a: None, interactivo=True)
    assert cfg._leer_toml(cfg.USER_CONFIG)["executors"]["max_parallel"] == 10


def test_wizard_keeps_a_sane_max_parallel(monkeypatch, tmp_path):
    setup, cfg = _entorno(monkeypatch, tmp_path)
    salidas = []
    respuestas = iter(["en", "1", "1", "1", "1", "99", "", "default"])   # 99 no: queda en el default
    setup.assistant(preguntar=lambda t, d="": next(respuestas) or d, secreto=lambda t: "K1",
                    salida=salidas.append, interactivo=True)
    assert cfg._leer_toml(cfg.USER_CONFIG)["executors"]["max_parallel"] == 3
    assert any("99" in s for s in salidas)


def test_the_wizard_turns_review_checks_off(monkeypatch, tmp_path):
    setup, cfg = _entorno(monkeypatch, tmp_path)
    respuestas = iter(["en", "1", "1", "1", "1", "", "idor, nonsense, debug-leftovers", "default"])
    setup.assistant(preguntar=lambda t, d="": next(respuestas), secreto=lambda t: "K1",
                    salida=lambda *a: None, interactivo=True)
    assert cfg._leer_toml(cfg.USER_CONFIG)["review"]["disable"] == ["idor", "debug-leftovers"]
