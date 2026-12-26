"""`novus-rag init` and `novus-rag config` wizard (no real terminal: answers injected)."""
import importlib
import os
from pathlib import Path


def _environment(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    import novus_config
    importlib.reload(novus_config).load_state.cache_clear()
    import novus_setup
    return importlib.reload(novus_setup), novus_config


def test_assistant_opencode_with_two_accounts_and_gemini(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    answers = iter(["en", "1", "2", "1", "", "n", "acme", "n"])  # language, provider, #accounts, embeddings=Gemini, review, engram, ws, hooks
    keys = iter(["K1", "K2"])
    setup.assistant(preguntar=lambda t, d="": next(answers), secreto=lambda t: next(keys),
                    salida=lambda *a: None, interactivo=True)
    c = cfg._load_toml(cfg.USER_CONFIG)
    assert c["output"]["language"] == "en" and c["llm"]["provider"] == "opencode"
    assert c["embeddings"]["provider"] == "opencode"
    assert c["embeddings"]["model"] == "opencode-go/gemini-embedding-2"
    assert c["embeddings"]["dim"] == 3072 and c["workspace"]["name"] == "acme"
    env = cfg.read_env(cfg.ENV_FILE)
    assert env["OPENCODE_API_KEY_1"] == "K1" and env["OPENCODE_API_KEY_2"] == "K2"
    assert oct(os.stat(cfg.ENV_FILE).st_mode)[-3:] == "600"
    assert "K1" not in Path(cfg.USER_CONFIG).read_text()                 # keys never in config.toml


def test_non_interactive_without_key_uses_nomic(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    for name in ("OPENCODE_API_KEY_3", "OPENCODE_API_KEY_2",
                 "OPENCODE_API_KEY_1", "OPENCODE_API_KEY", "NOVUS_EMBED_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    data = setup.assistant(interactivo=False)
    assert data["embeddings"]["provider"] == "nomic-local"
    assert cfg._load_toml(cfg.USER_CONFIG)["embeddings"]["provider"] == "nomic-local"


def test_non_interactive_with_key_uses_opencode_gemini(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    monkeypatch.setenv("OPENCODE_API_KEY_3", "test-key")
    data = setup.assistant(interactivo=False)
    assert data["embeddings"]["provider"] == "opencode"
    assert cfg._load_toml(cfg.USER_CONFIG)["embeddings"]["provider"] == "opencode"


def test_cmd_init_defaults_without_key_writes_nomic(monkeypatch, tmp_path):
    """`init --defaults` without an OpenCode key must write the free local
    profile, which is the behaviour SECURITY.md and the install docs describe."""
    import argparse

    import novus_cli

    _setup, cfg = _environment(monkeypatch, tmp_path)
    for name in ("OPENCODE_API_KEY_3", "OPENCODE_API_KEY_2", "OPENCODE_API_KEY_1",
                 "OPENCODE_API_KEY", "NOVUS_EMBED_API_KEY", "NOVUS_EMBED_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(novus_cli, "cfg", cfg)

    rc = novus_cli.cmd_init(argparse.Namespace(defaults=True))

    assert rc == 0
    assert cfg._load_toml(cfg.USER_CONFIG)["embeddings"]["provider"] == "nomic-local"


def test_cmd_init_defaults_writes_paid_only_llm(monkeypatch, tmp_path):
    """`init --defaults` follows the paid-only chain: hy4-flash -> deepseek-v4.1-flash."""
    import argparse

    import novus_cli

    _setup, cfg = _environment(monkeypatch, tmp_path)
    monkeypatch.setattr(novus_cli, "cfg", cfg)

    assert novus_cli.cmd_init(argparse.Namespace(defaults=True)) == 0
    llm = cfg._load_toml(cfg.USER_CONFIG)["llm"]
    assert llm["model"] == "opencode-go/hy4-flash"
    assert llm["fallback_models"] == ["opencode-go/deepseek-v4.1-flash"]
    assert not any("free" in m for m in [llm["model"], *llm["fallback_models"]])


def test_config_set_and_get(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    setup.config_set("output.language", "en")
    setup.config_set("pack.ignore_extra", "[**/legacy/**, **/old/**]")
    assert setup.config_get("output.language") == "en"
    assert cfg._load_toml(cfg.USER_CONFIG)["pack"]["ignore_extra"] == ["**/legacy/**", "**/old/**"]


def test_reconfiguring_with_enter_keeps_everything(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    Path(cfg.USER_CONFIG).write_text(
        '[output]\nlanguage = "es"\n[llm]\nprovider = "opencode"\nmodel = "opencode_go/beam-free"\nprimary_timeout = 60\n'
        '[embeddings]\nmodel = "nomic-embed-text"\nbase_url = "http://localhost:11434/v1"\ndim = 768\n'
        '[mcp]\nquery_timeout = 150\n[pack]\nignore_extra = ["**/mio.tsx"]\n[workspace]\nname = "acme"\n')
    Path(cfg.ENV_FILE).write_text("OPENCODE_API_KEY_1=K1\nOPENCODE_API_KEY_2=K2\n")
    before = cfg._load_toml(cfg.USER_CONFIG)
    answers = {"Idioma": "es", "Ya existe": "s"}

    def preguntar(text, default=""):
        return next((v for k, v in answers.items() if text.startswith(k)), default)   # Enter = default
    outputs = []
    setup.assistant(preguntar=preguntar, secreto=lambda t: "", salida=outputs.append, interactivo=True)
    after = cfg._load_toml(cfg.USER_CONFIG)
    assert after["pack"]["ignore_extra"] == ["**/mio.tsx"]
    assert after["llm"]["primary_timeout"] == 60 and after["mcp"]["query_timeout"] == 150
    assert {k: after[k] for k in before if k != "embeddings"} == {
        k: before[k] for k in before if k != "embeddings"}                 # same values
    assert after["embeddings"]["model"] == "nomic-embed-text"
    assert after["embeddings"]["dim"] == 768
    assert after["embeddings"]["provider"] == "nomic-local"
    assert cfg.read_env(cfg.ENV_FILE) == {"OPENCODE_API_KEY_1": "K1", "OPENCODE_API_KEY_2": "K2"}
    assert os.path.exists(cfg.USER_CONFIG + ".bak")
    assert not any("OTRA base" in s for s in outputs)


def test_opencode_profile_is_paid_only_and_has_no_executors():
    import novus_setup as setup

    assert not hasattr(setup, "_EXECUTORS")
    assert setup.cfg.DEFAULTS["llm"]["model"] == "opencode-go/hy4-flash"
    assert setup.cfg.DEFAULTS["llm"]["fallback_models"] == ["opencode-go/deepseek-v4.1-flash"]


def test_warns_when_embeddings_change(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    Path(cfg.USER_CONFIG).write_text('[embeddings]\nmodel = "nomic-embed-text"\n')
    answers = iter(["es", "s", "2", "", "3", "", "", "default", "n"])  # language, reconfigure, OpenRouter, model (Enter), cloud, review, engram, ws, hooks
    outputs = []
    setup.assistant(preguntar=lambda t, d="": next(answers), secreto=lambda t: "sk-x",
                    salida=outputs.append, interactivo=True)
    assert any("OTRA base" in s for s in outputs)


def test_existing_key_keep_prompt_is_localized(monkeypatch, tmp_path):
    """The wizard's 'keep the stored key' hint follows the chosen language."""
    setup, cfg = _environment(monkeypatch, tmp_path)
    monkeypatch.setenv("NOVUS_NO_EXTRAS", "1")
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    Path(cfg.USER_CONFIG).write_text(
        '[output]\nlanguage = "en"\n[llm]\nprovider = "opencode"\n'
        'model = "opencode/hy4-flash-free"\n[embeddings]\nmodel = "nomic-embed-text"\n')
    Path(cfg.ENV_FILE).write_text("OPENCODE_API_KEY_1=K1\n")
    answers = iter(["en", "y", "1"])  # language, reconfigure, one account; everything else is Enter/default

    def preguntar(text, default=""):
        return next(answers, default)

    secrets = []
    setup.assistant(preguntar=preguntar, secreto=lambda t: secrets.append(t) or "",
                   salida=lambda *a: None, interactivo=True)
    assert secrets and "(Enter = keep)" in secrets[0]
    assert not any("conservar" in s for s in secrets)
    assert setup.T["es"]["oc_key_keep"] == " (Enter = conservar)"
    assert setup.T["en"]["oc_key_keep"] == " (Enter = keep)"


def test_extras_offers_hooks_and_engram(monkeypatch, tmp_path):
    import shutil

    setup, cfg = _environment(monkeypatch, tmp_path)
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    Path(cfg.USER_CONFIG).write_text("[memory]\nenabled = true\n")
    cfg.load_state.cache_clear()
    monkeypatch.setattr(shutil, "which", lambda x: None)
    done, said = [], []
    setup.extras(lambda txt, d="": "s", said.append, setup.T["es"],
                 instalar_hooks=lambda: done.append("hooks"), instalar_engram=lambda: done.append("engram") or True)
    assert done == ["hooks", "engram"]
    done.clear()
    setup.extras(lambda txt, d="": "n", said.append, setup.T["es"],
                 instalar_hooks=lambda: done.append("hooks"), instalar_engram=lambda: done.append("engram"))
    assert done == []


def test_extras_does_not_offer_engram_without_optin(monkeypatch, tmp_path):
    import shutil

    setup, cfg = _environment(monkeypatch, tmp_path)
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    # Legacy workflow.memory = true does not opt in to the new [memory] section.
    Path(cfg.USER_CONFIG).write_text("[workflow]\nmemory = true\n")
    cfg.load_state.cache_clear()
    monkeypatch.setattr(shutil, "which", lambda x: None)
    asked, done = [], []

    def preguntar(txt, d=""):
        asked.append(txt)
        return "s"

    setup.extras(preguntar, lambda *a: None, setup.T["es"],
                 instalar_hooks=lambda: done.append("hooks"), instalar_engram=lambda: done.append("engram"))
    assert done == ["hooks"]
    assert not any("Engram" in q for q in asked)


def test_non_interactive_wizard_never_enables_memory(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    data = setup.assistant(interactivo=False)
    assert data.get("memory", {}).get("enabled") is not True
    assert cfg._load_toml(cfg.USER_CONFIG).get("memory", {}).get("enabled") is not True


def test_non_interactive_existing_file_is_not_rewritten_and_returns_its_data(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    original = (
        "# keep this comment\n"
        "[output]\n"
        'language = "es" # inline comment\n'
        "[workflow]\n"
        "memory = true\n"
        "[llm]\n"
        'provider = "opencode"\n'
        'model = "opencode-go/hy4-flash"\n'
        "[llm.rules]\n"
        'nested = "keep"\n'
        "[pack]\n"
        'ignore_extra = ["**/legacy/**"]\n'
    )
    Path(cfg.USER_CONFIG).write_text(original)
    before = Path(cfg.USER_CONFIG).read_bytes()
    data = setup.assistant(interactivo=False)
    assert Path(cfg.USER_CONFIG).read_bytes() == before
    assert Path(cfg.USER_CONFIG).read_text() == original
    assert data == cfg._load_toml(cfg.USER_CONFIG)
    assert data["workflow"]["memory"] is True
    assert data["output"]["language"] == "es"
    assert data["llm"]["rules"]["nested"] == "keep"


def test_new_interactive_install_memory_disabled_by_default(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    monkeypatch.setenv("NOVUS_NO_EXTRAS", "1")
    prompts = []

    def preguntar(text, default=""):
        prompts.append((text, default))
        return default

    setup.assistant(preguntar=preguntar, secreto=lambda t: "K1",
                    salida=lambda *a: None, interactivo=True)
    c = cfg._load_toml(cfg.USER_CONFIG)
    assert c["memory"]["enabled"] is False
    engram_qs = [(text, default) for text, default in prompts if "Engram" in text]
    assert engram_qs == [(setup.T["en"]["engram"], "n")]
    import qa_review

    texts = [text for text, _ in prompts]
    review_prompt = setup.T["en"]["review"].format(n=len(qa_review.CHECKS))
    assert texts.index(review_prompt) < texts.index(setup.T["en"]["engram"]) \
        < texts.index(setup.T["en"]["workspace"])


def test_new_interactive_install_accepts_engram_memory(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    monkeypatch.setenv("NOVUS_NO_EXTRAS", "1")

    def preguntar(text, default=""):
        return "s" if text == setup.T["en"]["engram"] else default

    setup.assistant(preguntar=preguntar, secreto=lambda t: "K1",
                    salida=lambda *a: None, interactivo=True)
    c = cfg._load_toml(cfg.USER_CONFIG)
    assert c["memory"]["enabled"] is True
    assert "[memory]\nenabled = true" in Path(cfg.USER_CONFIG).read_text()


def _seed_memory_config(cfg):
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    Path(cfg.USER_CONFIG).write_text(
        '[output]\nlanguage = "en"\n[llm]\nprovider = "opencode"\n'
        '[embeddings]\nmodel = "nomic-embed-text"\n[memory]\nenabled = true\n')


def test_reconfiguring_keeps_memory_enabled_with_default(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    monkeypatch.setenv("NOVUS_NO_EXTRAS", "1")
    _seed_memory_config(cfg)
    seen = []

    def preguntar(text, default=""):
        if "already exists" in text:
            return "s"
        if text == setup.T["en"]["engram"]:
            seen.append(default)
            return default
        return default

    setup.assistant(preguntar=preguntar, secreto=lambda t: "",
                    salida=lambda *a: None, interactivo=True)
    assert seen == ["s"]
    assert cfg._load_toml(cfg.USER_CONFIG)["memory"]["enabled"] is True


def test_reconfiguring_can_turn_memory_off(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    monkeypatch.setenv("NOVUS_NO_EXTRAS", "1")
    _seed_memory_config(cfg)

    def preguntar(text, default=""):
        if "already exists" in text:
            return "s"
        if text == setup.T["en"]["engram"]:
            return "n"
        return default

    setup.assistant(preguntar=preguntar, secreto=lambda t: "",
                    salida=lambda *a: None, interactivo=True)
    assert cfg._load_toml(cfg.USER_CONFIG)["memory"]["enabled"] is False


def test_non_interactive_does_not_ask_and_writes_memory_false(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    asked = []
    data = setup.assistant(preguntar=lambda *a: asked.append(a), secreto=lambda t: "",
                           salida=lambda *a: None, interactivo=False)
    assert asked == []
    assert data["memory"]["enabled"] is False
    assert cfg._load_toml(cfg.USER_CONFIG)["memory"]["enabled"] is False


def test_extras_never_asks_engram_when_memory_disabled(monkeypatch, tmp_path):
    import shutil

    setup, cfg = _environment(monkeypatch, tmp_path)
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    Path(cfg.USER_CONFIG).write_text("[memory]\nenabled = false\n")
    cfg.load_state.cache_clear()
    monkeypatch.setattr(shutil, "which", lambda x: None)
    asked, done = [], []

    def preguntar(txt, d=""):
        asked.append((txt, d))
        return "n"

    setup.extras(preguntar, lambda *a: None, setup.T["en"],
                 instalar_hooks=lambda: done.append("hooks"),
                 instalar_engram=lambda: done.append("engram"))
    assert done == []
    assert asked == [(setup.T["en"]["hooks"], "s")]


def test_extras_missing_engram_uses_install_question_default_n(monkeypatch, tmp_path):
    import shutil

    setup, cfg = _environment(monkeypatch, tmp_path)
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    Path(cfg.USER_CONFIG).write_text("[memory]\nenabled = true\n")
    cfg.load_state.cache_clear()
    monkeypatch.setattr(shutil, "which", lambda x: None)
    asked, done, said = [], [], []

    def decline(txt, d=""):
        asked.append((txt, d))
        return "n"

    setup.extras(decline, said.append, setup.T["es"],
                 instalar_hooks=lambda: done.append("hooks"),
                 instalar_engram=lambda: done.append("engram") or True)
    assert done == []
    assert (setup.T["es"]["engram_install"], "n") in asked
    assert not any(txt == setup.T["es"]["engram"] for txt, _ in asked)

    asked.clear()
    said.clear()

    def accept(txt, d=""):
        asked.append((txt, d))
        if txt == setup.T["es"]["engram_install"]:
            return "s"
        return "n"

    setup.extras(accept, said.append, setup.T["es"],
                 instalar_hooks=lambda: done.append("hooks"),
                 instalar_engram=lambda: done.append("engram") or True)
    assert done == ["engram"]
    assert setup.T["es"]["engram_manual"] in said


def test_extras_with_engram_present_does_not_ask_install(monkeypatch, tmp_path):
    import shutil

    setup, cfg = _environment(monkeypatch, tmp_path)
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    Path(cfg.USER_CONFIG).write_text("[memory]\nenabled = true\n")
    cfg.load_state.cache_clear()
    monkeypatch.setattr(shutil, "which",
                        lambda x: "/usr/bin/engram" if x == "engram" else None)
    asked, done, said = [], [], []

    def preguntar(txt, d=""):
        asked.append(txt)
        return "n"

    setup.extras(preguntar, said.append, setup.T["en"],
                 instalar_hooks=lambda: done.append("hooks"),
                 instalar_engram=lambda: done.append("engram") or True)
    assert done == []
    assert setup.T["en"]["engram_already"] in said
    assert not any("Engram" in q or "engram" in q for q in asked)


def test_codex_with_api_key_uses_openai_for_llm_and_embeddings(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    # language, profile 4 (OpenAI/Codex), via 2 (API key), model (Enter), embeddings 3 (cloud), review, engram, ws, hooks
    answers = iter(["es", "4", "2", "", "3", "", "n", "default", "n"])
    keys = iter(["sk-test"])
    setup.assistant(preguntar=lambda t, d="": next(answers) or d, secreto=lambda t: next(keys),
                    salida=lambda *a: None, interactivo=True)
    c = cfg._load_toml(cfg.USER_CONFIG)
    assert c["llm"] == {"provider": "endpoint", "base_url": "https://api.openai.com/v1", "api": "openai", "model": "gpt-6-luna"}
    assert c["embeddings"] == {"model": "text-embedding-3-small", "dim": 1536,
                               "base_url": "https://api.openai.com/v1"}
    env = cfg.read_env(cfg.ENV_FILE)
    assert env["NOVUS_LLM_API_KEY"] == "sk-test" and env["NOVUS_EMBED_API_KEY"] == "sk-test"
    assert "executors" not in c and "workflow" not in c


def test_claude_subscription_through_local_endpoint_and_local_embeddings(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    # language, profile 3 (Claude), via 1 (local endpoint), URL (Enter), model (Enter), embeddings 2 (nomic), review, engram, ws, hooks
    answers = iter(["en", "3", "1", "", "", "2", "", "n", "default", "n"])
    keys = iter([""])
    setup.assistant(preguntar=lambda t, d="": next(answers) or d, secreto=lambda t: next(keys),
                    salida=lambda *a: None, interactivo=True)
    c = cfg._load_toml(cfg.USER_CONFIG)
    assert c["llm"] == {"provider": "endpoint", "base_url": "http://127.0.0.1:4000", "api": "anthropic", "model": "claude-haiku-5-5"}
    assert c["embeddings"]["model"] == "nomic-embed-text"
    assert "NOVUS_LLM_API_KEY" not in cfg.read_env(cfg.ENV_FILE)
    assert "executors" not in c and "workflow" not in c


def test_any_endpoint_speaking_openai(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    # language, profile 5, URL, format 2 (OpenAI), model, embeddings 2 (nomic), review, engram, ws, hooks
    answers = iter(["en", "5", "http://127.0.0.1:8082/v1", "2", "deepseek-v4-flash", "2", "", "n", "default", "n"])
    keys = iter([""])
    setup.assistant(preguntar=lambda t, d="": next(answers) or d, secreto=lambda t: next(keys),
                    salida=lambda *a: None, interactivo=True)
    c = cfg._load_toml(cfg.USER_CONFIG)
    assert c["llm"] == {"provider": "endpoint", "base_url": "http://127.0.0.1:8082/v1", "api": "openai", "model": "deepseek-v4-flash"}


def test_llm_routes_an_openai_endpoint(monkeypatch):
    import asyncio

    import llm
    monkeypatch.setenv("NOVUS_LLM_API", "openai")
    calls = []

    async def fake(base_url, prompt, system, max_tokens, timeout, model=None):
        calls.append((base_url, model))
        return llm.Completion("ok", "stop", 1)
    monkeypatch.setattr(llm, "_complete_openai_endpoint", fake)
    r = asyncio.run(llm._complete_endpoint("http://127.0.0.1:4000/v1", "hola", None, 10, 5, "m"))
    assert r.text == "ok" and calls == [("http://127.0.0.1:4000/v1", "m")]


def test_wizard_has_no_workflow_or_executor_steps(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    prompts = []
    answers = iter(["en", "1", "1", "1", "", "n", "default", "n"])
    setup.assistant(preguntar=lambda t, d="": prompts.append(t) or next(answers) or d,
                    secreto=lambda t: "K1", salida=lambda *a: None, interactivo=True)
    c = cfg._load_toml(cfg.USER_CONFIG)
    assert "workflow" not in c and "executors" not in c
    assert not any(s in " ".join(prompts).lower()
                   for s in ("workflow", "executor", "ejecutor", "sub-agent", "subagente",
                             "max_parallel", "solo/multi", "evidence"))


def test_the_wizard_turns_review_checks_off(monkeypatch, tmp_path):
    setup, cfg = _environment(monkeypatch, tmp_path)
    answers = iter(["en", "1", "1", "1", "idor, nonsense, debug-leftovers", "n", "default", "n"])
    setup.assistant(preguntar=lambda t, d="": next(answers), secreto=lambda t: "K1",
                    salida=lambda *a: None, interactivo=True)
    assert cfg._load_toml(cfg.USER_CONFIG)["review"]["disable"] == ["idor", "debug-leftovers"]
