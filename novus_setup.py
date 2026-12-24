"""Interactive configuration of NOVUS RAG: `novus-rag init` and `novus-rag config`.

`init` asks in the terminal (language, LLM provider, keys, embeddings, workspace) and writes
~/.novus-rag/config.toml (values) and ~/.novus-rag/.env (keys, mode 600). Without an interactive
terminal (CI, scripts) it writes the default values without asking. `config` reads or changes a
single value. The questions go through injectable functions (`preguntar`, `secreto`) so they can be
tested.

NOTE: `assistant`, `extras`, `config_set`, `config_get`, `T` and the `preguntar`/`secreto`
parameters keep their Spanish names because novus_cli.py and test/test_novus_setup.py call them.
"""
from __future__ import annotations

import getpass
import os
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import novus_config as cfg
import novus_embeddings

if TYPE_CHECKING:   # importlib.resources.abc (3.11+); only for the annotations
    from importlib.resources.abc import Traversable

T = {
    "es": {
        "hola": ("🧠 NOVUS RAG — configuración inicial (Enter = valor entre corchetes).\n"
                 "NOVUS RAG usa su propio LLM (summarizer) y embeddings; el cliente MCP "
                 "(OpenCode, Claude, Cursor, Antigravity…) solo lo llama. OpenCode es la opción "
                 "recomendada porque cubre los dos con una cuenta."),
        "existe": "Ya existe {f}. ¿Reconfigurar? Se guarda una copia .bak (s/N)",
        "llm": "¿Qué usas para los modelos?\n  1) OpenCode (cadena de pago por defecto)\n  2) OpenRouter (clave API)\n  3) Claude (suscripción vía Clauxy/FCC, o clave API)\n  4) OpenAI / Codex (suscripción vía Clauxy/FCC, o clave API)\n  5) Otro endpoint (URL)\nElige",
        "via": "¿Cómo te conectas?\n  1) Suscripción a través de un endpoint local (Clauxy, FCC…)\n  2) Clave API\nElige",
        "url": "URL del endpoint",
        "url_api": "¿Qué formato habla ese endpoint?\n  1) Anthropic (Messages)\n  2) OpenAI (Chat Completions)\nElige",
        "model": "Modelo para indexar",
        "ant_key": "Clave de Anthropic NOVUS_LLM_API_KEY (no se muestra)",
        "oai_key": "Clave de OpenAI NOVUS_LLM_API_KEY (no se muestra; también sirve para los embeddings)",
        "url_key": "Clave del endpoint, si la pide (Enter = ninguna; no se muestra)",
        "oc_keys": "¿Cuántas cuentas de OpenCode tienes? (el orden es el orden de respaldo)",
        "oc_key": "Clave OPENCODE_API_KEY_{n} — se crea en OpenCode: Settings → Account → Personal API keys (no se muestra)",
        "oc_key_keep": " (Enter = conservar)",
        "or_key": "Clave de OpenRouter NOVUS_OPENROUTER_KEY (no se muestra)",
        "proxy_url": "URL del proxy",
        "proxy_model": "Modelo del proxy",
        "emb": "Embeddings:\n  1) OpenCode Gemini 3072d (recomendado; usa tu cuenta de OpenCode)\n  2) Local con Ollama (nomic-embed-text, gratis; requiere Ollama)\n  3) En la nube: text-embedding-3-small{via}\nElige",
        "mode": "Tareas grandes:\n  1) Con subagentes: el agente principal planifica y reparte el trabajo entre modelos más baratos\n  2) Sin subagentes: el mismo agente planifica y ejecuta\nElige",
        "max_parallel": "Subagentes a la vez (más de 3-4 con 2 cuentas provoca 429 y esperas)",
        "max_parallel_invalid": "Número entre 1 y 20; dejo",
        "review": ("Revisión de cada cambio: todas las comprobaciones van activas ({n}; la lista, con "
                   "`novus-rag review-checks`).\nQuitar alguna: escribe sus nombres separados por comas, o Enter para "
                   "dejarlas todas"),
        "workspace": "Nombre del workspace (empresa o grupo de proyectos)",
        "ok": "✅ Configuración guardada en {c}",
        "ok_env": "🔐 Claves guardadas en {e} (permisos 600)",
        "next": "Siguiente: `novus-rag mcp-config opencode` (o codex / claude) y `novus-rag sync` en un proyecto.",
        "nothing": "Sin cambios.",
        "no_tty": "Sin terminal interactiva: se escriben los valores por defecto en {c}.",
        "keep": "Se parte de tu configuración actual: Enter conserva cada valor y lo que no se pregunta no se toca.",
        "hooks": "¿Instalar los hooks de git? (recomendado)\n  · pre-commit: revisa compilador y patrones del proyecto antes de cada commit\n  · post-merge: reindexa al mergear y cierra las tareas hechas\n  Solo actúan en proyectos indexados; en el resto no hacen nada. (S/n)",
        "engram": "¿Activar la memoria entre chats con Engram? Guarda tareas, decisiones y tus conventions. (s/N)",
        "engram_ok": "✅ Engram instalado: la memoria del proyecto queda activa.",
        "engram_manual": "ℹ️  Instala Engram a mano y vuelve a lanzar `novus-rag init`: https://github.com/Gentleman-Programming/engram",
        "engram_already": "✅ Engram ya está instalado: memoria del proyecto activa.",
        "emb_change": "⚠️ Cambias de embeddings ({a} → {b}): se usará OTRA base vectorial ({db}). Tus proyectos indexados con {a} no se verán hasta reindexarlos (la base anterior no se borra).",
        "workflow_mode": "Workflow de Novus:\n  1) Completo (planes, revisiones, sondas, memoria y hooks)\n  2) Elegir qué partes activar\n  3) Solo evidencia (desactiva todo lo anterior)\nElige",
        "workflow_plans": ("¿Activar planes y subtareas de Novus? (register_plan, update_subtask, "
                           "plan_status): guarda el plan en la memoria y sigue el estado de cada "
                           "tarea. Si ya tienes planificador, desactívalo. (S/n)"),
        "workflow_reviews": ("¿Activar review_change después de editar? Una llamada revisa "
                             "compilador, patrón de nombres, reglas por mayoría, llamadores y "
                             "tests sin tocarlos. Si ya tienes revisor, desactívalo. (S/n)"),
        "workflow_probes": ("¿Activar sondas verify_task? Exigen una prueba que falla antes de "
                            "editar y pasa antes de cerrar la tarea; sin sonda no se marca done. "
                            "Si ya tienes gates, desactívalo. (S/n)"),
        "workflow_memory": ("¿Activar escritura de memoria de Novus? (remember, forget): guarda "
                            "tareas, decisiones y convenciones entre chats. Si usas otra memoria, "
                            "desactívalo. (S/n)"),
        "workflow_off": "ℹ️  Esa parte del workflow queda desactivada; puedes cambiarla con `novus-rag config set workflow.<parte> true`.",
        "workflow_summary": "Workflow activo: {parts}. Se cambia con `novus-rag config set workflow.<parte> false|true`.",
        "workflow_tools": ("Partes: planes (register_plan, update_subtask, plan_status), revisiones "
                           "(review_change), sondas (verify_task), memoria (remember, forget) y "
                           "hooks de git. Con `mode=evidence` todas quedan fuera."),
    },
    "en": {
        "hola": ("🧠 NOVUS RAG — initial setup (Enter = value in brackets).\n"
                 "NOVUS RAG uses its own LLM (summarizer) and embeddings; the MCP client "
                 "(OpenCode, Claude, Cursor, Antigravity…) only calls it. OpenCode is the "
                 "recommended option because it covers both with one account."),
        "existe": "{f} already exists. Reconfigure? A .bak copy is kept (y/N)",
        "llm": "What do you use for models?\n  1) OpenCode (paid-only default chain)\n  2) OpenRouter (API key)\n  3) Claude (subscription via Clauxy/FCC, or API key)\n  4) OpenAI / Codex (subscription via Clauxy/FCC, or API key)\n  5) Another endpoint (URL)\nChoose",
        "via": "How do you connect?\n  1) Subscription through a local endpoint (Clauxy, FCC…)\n  2) API key\nChoose",
        "url": "Endpoint URL",
        "url_api": "Which format does that endpoint speak?\n  1) Anthropic (Messages)\n  2) OpenAI (Chat Completions)\nChoose",
        "model": "Model for indexing",
        "ant_key": "Anthropic key NOVUS_LLM_API_KEY (hidden)",
        "oai_key": "OpenAI key NOVUS_LLM_API_KEY (hidden; also used for embeddings)",
        "url_key": "Endpoint key, if it needs one (Enter = none; hidden)",
        "oc_keys": "How many OpenCode accounts do you have? (order = fallback order)",
        "oc_key": "OPENCODE_API_KEY_{n} key — create it in OpenCode: Settings → Account → Personal API keys (hidden)",
        "oc_key_keep": " (Enter = keep)",
        "or_key": "OpenRouter key NOVUS_OPENROUTER_KEY (hidden)",
        "proxy_url": "Proxy URL",
        "proxy_model": "Proxy model",
        "emb": "Embeddings:\n  1) OpenCode Gemini 3072d (recommended; uses your OpenCode account)\n  2) Local with Ollama (nomic-embed-text, free; requires Ollama)\n  3) Cloud: text-embedding-3-small{via}\nChoose",
        "mode": "Big tasks:\n  1) With sub-agents: the main agent plans and spreads the work across cheaper models\n  2) Without sub-agents: the same agent plans and executes\nChoose",
        "max_parallel": "Sub-agents at once (beyond 3-4 with 2 accounts you get 429s and waits)",
        "max_parallel_invalid": "Number between 1 and 20; keeping",
        "review": ("Review of every change: every check is on ({n}; the list, with `novus-rag review-checks`)."
                   "\nTurn some off: type their names separated by commas, or Enter to keep them all"),
        "workspace": "Workspace name (company or group of projects)",
        "ok": "✅ Configuration saved to {c}",
        "ok_env": "🔐 Keys saved to {e} (mode 600)",
        "next": "Next: `novus-rag mcp-config opencode` (or codex / claude) and `novus-rag sync` in a project.",
        "nothing": "No changes.",
        "no_tty": "No interactive terminal: writing defaults to {c}.",
        "keep": "Starting from your current configuration: Enter keeps each value and anything not asked is left untouched.",
        "hooks": "Install the git hooks? (recommended)\n  · pre-commit: checks the compiler and the project's patterns before each commit\n  · post-merge: re-indexes on merge and closes finished tasks\n  They only act in indexed projects; anywhere else they do nothing. (Y/n)",
        "engram": "Turn on memory across chats with Engram? It keeps tasks, decisions and your conventions. (y/N)",
        "engram_ok": "✅ Engram installed: the project memory is on.",
        "engram_manual": "ℹ️  Install Engram by hand and run `novus-rag init` again: https://github.com/Gentleman-Programming/engram",
        "engram_already": "✅ Engram is already installed: project memory on.",
        "emb_change": "⚠️ Changing embeddings ({a} → {b}): ANOTHER vector base will be used ({db}). Projects indexed with {a} won't show until reindexed (the old base is not deleted).",
        "workflow_mode": "Novus workflow:\n  1) Full (plans, reviews, probes, memory and hooks)\n  2) Choose which parts to enable\n  3) Evidence only (all of the above disabled)\nChoose",
        "workflow_plans": ("Enable Novus plans and subtasks? (register_plan, update_subtask, "
                           "plan_status): stores the plan in memory and tracks each task's "
                           "state. Turn it off if you already have a planner. (Y/n)"),
        "workflow_reviews": ("Enable review_change after edits? One call checks the compiler, "
                             "naming pattern, majority rules, callers and tests without "
                             "touching them. Turn it off if you already have a reviewer. (Y/n)"),
        "workflow_probes": ("Enable verify_task probes? They require a check that fails before "
                            "editing and passes before closing the task; no probe, no `done`. "
                            "Turn it off if you already have gates. (Y/n)"),
        "workflow_memory": ("Enable Novus memory writes? (remember, forget): keeps tasks, "
                            "decisions and user conventions across chats. Turn it off if you "
                            "use another memory. (Y/n)"),
        "workflow_off": "ℹ️  That workflow part is disabled; change it with `novus-rag config set workflow.<part> true`.",
        "workflow_summary": "Active workflow: {parts}. Change it with `novus-rag config set workflow.<part> false|true`.",
        "workflow_tools": ("Parts: plans (register_plan, update_subtask, plan_status), reviews "
                           "(review_change), probes (verify_task), memory (remember, forget) and "
                           "git hooks. `mode=evidence` turns all of them off."),
    },
}


def _ask_question(prompt: str, defecto: str = "") -> str:
    """Ask one question with an optional default.

    NOTE: the name and its arguments are kept because they are injectable from novus_cli.py/tests.
    """
    r = input(f"{prompt} [{defecto}]: " if defecto else f"{prompt}: ").strip()
    return r or defecto


def _secreto(prompt: str) -> str:
    """Read a secret without echoing it.

    NOTE: the name is kept because it is injectable from novus_cli.py/tests.
    """
    return getpass.getpass(f"{prompt}: ").strip()


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


_HEADER = {
    "es": ["# NOVUS RAG — configuración del usuario (novus-rag init / novus-rag config).",
           "# Precedencia: entorno > .novus-rag.toml del proyecto > workspace > este fichero > defaults.",
           "# Las CLAVES no van aquí: ~/.novus-rag/.env."],
    "en": ["# NOVUS RAG — user configuration (novus-rag init / novus-rag config).",
           "# Precedence: environment > project .novus-rag.toml > workspace > this file > defaults.",
           "# KEYS do not go here: ~/.novus-rag/.env."],
}


def write_toml(path: str, data: dict) -> None:
    lang = ((data.get("output") or {}).get("language") or "en")
    lines = _HEADER.get(lang, _HEADER["en"]) + [""]
    for section, keys in data.items():
        if not isinstance(keys, dict) or not keys:
            continue
        lines.append(f"[{section}]")
        lines += [f"{k} = {_toml_value(v)}" for k, v in keys.items()]
        lines.append("")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def save_secrets(new: dict[str, str]) -> None:
    """Adds or updates keys in ~/.novus-rag/.env without touching the others; mode 600."""
    if not new:
        return
    current = cfg.read_env(cfg.ENV_FILE)
    current.update({k: v for k, v in new.items() if v})
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    with open(cfg.ENV_FILE, "w", encoding="utf-8") as f:
        f.write("# NOVUS RAG — keys (do not share). Written by novus-rag init.\n")
        f.writelines(f"{k}={v}\n" for k, v in current.items())
    os.chmod(cfg.ENV_FILE, 0o600)


# Generic model names (provider/model), never an account or instance of a client: the planner
# resolves them to whatever accounts the user has when it launches the sub-agents.
_EXECUTORS = {
    "1": {"max_parallel": 3,
          "primary": ["opencode-go/hy4-flash"],
          "fallback": ["opencode-go/deepseek-v4.1-flash"]},
    "3": {"max_parallel": 3, "primary": ["claude/sonnet", "claude/haiku"], "fallback": []},
    "4": {"max_parallel": 3, "primary": ["openai/gpt-6-luna"], "fallback": []},
}


def _current_profile(p_llm: dict) -> str:
    """The profile an existing configuration corresponds to (Enter keeps it)."""
    if p_llm.get("provider") == "opencode" or not p_llm:
        return "1"
    url = p_llm.get("base_url", "")
    if not url:
        return "2"
    if "anthropic" in url or p_llm.get("api", "anthropic") == "anthropic" and "claude" in p_llm.get("model", ""):
        return "3"
    if "openai.com" in url or p_llm.get("model", "").startswith(("gpt", "o")):
        return "4"
    return "5"


def _say_workflow_summary(salida, t, workflow) -> None:
    parts = [name for name in ("plans", "reviews", "probes", "memory", "hooks")
             if workflow.get(name, True)] if workflow.get("mode") != "evidence" else []
    salida(t["workflow_tools"])
    salida(t["workflow_summary"].format(parts=", ".join(parts) or "-"))


def _workflow_choice(preguntar, salida, t, previous, data) -> None:
    """Choose which parts of the Novus workflow are active.

    An existing explicit choice is kept. With no choice yet, a repo that already
    has AGENTS.md/CLAUDE.md/.cursorrules defaults to "choose parts"; an empty
    repo defaults to the full Novus workflow. Nothing here changes behaviour for
    installs that already have a config.
    """
    old = dict(previous.get("workflow") or {})
    if old:
        data["workflow"] = old
        _say_workflow_summary(salida, t, old)
        return
    if previous:
        # An existing install keeps its behaviour: no new question during a
        # reconfiguration. New users are the ones who choose the workflow.
        data["workflow"] = cfg.DEFAULTS["workflow"]
        _say_workflow_summary(salida, t, data["workflow"])
        return
    own_workflow = any((Path.cwd() / name).exists()
                       for name in ("AGENTS.md", "CLAUDE.md", ".cursorrules"))
    mode = preguntar(t["workflow_mode"], "2" if own_workflow else "1").strip()
    if mode not in ("1", "2", "3"):
        mode = "1"
    if mode == "1":
        data["workflow"] = cfg.DEFAULTS["workflow"]
    elif mode == "3":
        data["workflow"] = {"mode": "evidence", "plans": False, "reviews": False,
                            "probes": False, "memory": False, "hooks": False}
    else:
        data["workflow"] = {
            "mode": "custom",
            "plans": _yes(preguntar(t["workflow_plans"], "s")),
            "reviews": _yes(preguntar(t["workflow_reviews"], "s")),
            "probes": _yes(preguntar(t["workflow_probes"], "s")),
            "memory": _yes(preguntar(t["workflow_memory"], "s")),
            "hooks": _yes(preguntar(t["hooks"], "s")),
        }
        salida(t["workflow_off"])
    _say_workflow_summary(salida, t, data["workflow"])


def assistant(preguntar=_ask_question, secreto=_secreto, salida=print, interactivo: bool | None = None) -> dict:
    """Returns the chosen configuration and writes it. Without interaction: default values.

    NOTE: the name and its `preguntar`/`secreto`/`interactivo` arguments are kept because
    novus_cli.py and test/test_novus_setup.py call them that way.
    """
    if interactivo is None:
        interactivo = sys.stdin.isatty()
    if not interactivo:
        data = {k: dict(v) for k, v in cfg.DEFAULTS.items() if isinstance(v, dict) and v}
        # Explicit provider in the generated file: OpenCode when a key exists,
        # free local otherwise. Never a config that fails on the first call.
        has_key = (any(k.startswith("OPENCODE_API_KEY") for k in cfg.secrets())
                   or any(os.getenv(k) for k in (
                       "OPENCODE_API_KEY_3", "OPENCODE_API_KEY",
                       "OPENCODE_API_KEY_2", "OPENCODE_API_KEY_1",
                       "NOVUS_EMBED_API_KEY")))
        data["embeddings"] = {"provider": "opencode" if has_key else "nomic-local"}
        write_toml(cfg.USER_CONFIG, data)
        salida(T["en"]["no_tty"].format(c=cfg.USER_CONFIG))
        return data

    previous = cfg._load_toml(cfg.USER_CONFIG)
    p_llm, p_emb = previous.get("llm") or {}, previous.get("embeddings") or {}
    lang = preguntar("Language / Idioma (en/es)", (previous.get("output") or {}).get("language", "en")).lower()
    lang = lang if lang in ("es", "en") else "en"
    t = T[lang]
    salida(t["hola"])
    if previous:
        r = preguntar(t["existe"].format(f=cfg.USER_CONFIG), "n").lower()
        if r not in ("s", "si", "sí", "y", "yes"):
            salida(t["nothing"])
            extras(preguntar, salida, t)   # hooks and memory are offered even without reconfiguring
            return {}
        salida(t["keep"])
        import shutil
        shutil.copy2(cfg.USER_CONFIG, cfg.USER_CONFIG + ".bak")

    # Start from what is there: what the assistant does not ask (exclusions, timeouts,
    # summarizer, storage...) is kept as is.
    data: dict = {k: dict(v) for k, v in previous.items() if isinstance(v, dict)}
    data.setdefault("storage", {}).setdefault("uri", "file://~/.novus_rag_db")
    data.setdefault("output", {})["language"] = lang
    secrets_to_save: dict[str, str] = {}
    existing = cfg.read_env(cfg.ENV_FILE)
    profile = _current_profile(p_llm)
    llm = preguntar(t["llm"], profile)
    cloud_emb: dict = {}          # where text-embedding-3-small comes from in this profile
    if llm == "1":                                    # OpenCode (default)
        data["llm"] = {**{k: v for k, v in p_llm.items() if k not in ("base_url", "api")}, "provider": "opencode"}
        if profile != "1":
            data["llm"]["model"] = "opencode-go/hy4-flash"
            data["llm"]["fallback_models"] = ["opencode-go/deepseek-v4.1-flash"]
        have = len([k for k in existing if k.startswith("OPENCODE_API_KEY")])
        n = int(preguntar(t["oc_keys"], str(have or 1)) or 1)
        for i in range(1, max(1, n) + 1):
            v = secreto(t["oc_key"].format(n=i) + (t["oc_key_keep"] if f"OPENCODE_API_KEY_{i}" in existing else ""))
            if v:
                secrets_to_save[f"OPENCODE_API_KEY_{i}"] = v
        cloud_emb = {"via": " (OpenRouter)", "model": "openai/text-embedding-3-small",
                     "base_url": "https://openrouter.ai/api/v1", "dim": 1536,
                     "key": "NOVUS_OPENROUTER_KEY"}
    elif llm in ("3", "4", "5"):                      # Claude, OpenAI/Codex or any endpoint
        default = {"3": ("anthropic", "claude-haiku-5-5"), "4": ("openai", "gpt-6-luna"),
                   "5": (p_llm.get("api", "openai"), p_llm.get("model", ""))}[llm]
        via = "1" if llm == "5" else preguntar(t["via"], "1" if p_llm.get("base_url", "").startswith("http://127.") else "2")
        if via == "1":
            url = preguntar(t["url"], p_llm.get("base_url", "http://127.0.0.1:4000"))
            api = default[0] if llm != "5" else ("openai" if preguntar(t["url_api"], "2" if default[0] == "openai" else "1") == "2" else "anthropic")
            key = secreto(t["url_key"])
        else:
            url = "https://api.anthropic.com" if llm == "3" else "https://api.openai.com/v1"
            api = default[0]
            key = secreto(t["ant_key"] if llm == "3" else t["oai_key"])
        data["llm"] = {k: v for k, v in p_llm.items() if k not in ("provider", "fallback_models")}
        data["llm"].update({"provider": "endpoint", "base_url": url, "api": api,
                            "model": preguntar(t["model"], default[1] or "default")})
        if key:
            secrets_to_save["NOVUS_LLM_API_KEY"] = key
        if llm == "4" and via == "2":       # an OpenAI key also serves text-embedding-3-small
            cloud_emb = {"via": " (OpenAI)", "model": "text-embedding-3-small",
                         "base_url": "https://api.openai.com/v1", "key": "NOVUS_EMBED_API_KEY", "value": key}
        else:
            cloud_emb = {"via": " (OpenRouter)", "model": "openai/text-embedding-3-small", "key": "NOVUS_OPENROUTER_KEY"}
    else:                                             # OpenRouter
        data["llm"] = {"provider": "openrouter", **{k: v for k, v in p_llm.items() if k not in ("provider", "base_url", "api")}}
        # Same summarizer model we use through OpenCode; the user can type any
        # other OpenRouter ID. This is independent of the MCP client.
        data["llm"]["model"] = preguntar(
            t["model"], p_llm.get("model") or "z-ai/glm-5.3-flash")
        v = secreto(t["or_key"] + (t["oc_key_keep"] if "NOVUS_OPENROUTER_KEY" in existing else ""))
        if v:
            secrets_to_save["NOVUS_OPENROUTER_KEY"] = v
        cloud_emb = {"via": " (OpenRouter)", "model": "openai/text-embedding-3-small",
                     "base_url": "https://openrouter.ai/api/v1", "dim": 1536,
                     "key": "NOVUS_OPENROUTER_KEY"}

    # Embeddings: OpenCode Gemini (measured best), local nomic (free/offline) or
    # text-embedding-3-small from the cloud profile. The named provider owns
    # base_url/model/dim; the explicit values are kept for readability.
    gemini_emb = {"provider": "opencode",
                  "model": "opencode-go/gemini-embedding-2",
                  "base_url": "https://opencode.ai/zen/v1", "dim": 3072}
    nomic_emb = {"provider": "nomic-local", "model": "nomic-embed-text",
                 "base_url": novus_embeddings.PRESETS["nomic-local"].base_url,
                 "dim": 768}
    before = p_emb.get("model") or (
        "opencode-go/gemini-embedding-2" if p_emb.get("provider") == "opencode"
        else "nomic-embed-text")
    if "gemini" in str(before):
        current_emb = "1"
    elif "nomic" in str(before):
        current_emb = "2"
    else:
        current_emb = "3" if previous else ("1" if llm == "1" else "2")
    choice = preguntar(t["emb"].format(via=cloud_emb["via"]), current_emb)
    if choice == "1":
        if llm != "1" and not any(
                k.startswith("OPENCODE_API_KEY") for k in {**existing, **secrets_to_save}):
            v = secreto(t["oc_key"].format(n=3))
            if v:
                secrets_to_save["OPENCODE_API_KEY_3"] = v
        data["embeddings"] = dict(gemini_emb)
    elif choice == "2":
        data["embeddings"] = dict(nomic_emb)
    else:
        data["embeddings"] = {"model": cloud_emb["model"],
                              "dim": cloud_emb.get("dim", 1536),
                              **({"base_url": cloud_emb["base_url"]} if cloud_emb.get("base_url") else {})}
        if cloud_emb.get("value"):
            secrets_to_save[cloud_emb["key"]] = cloud_emb["value"]
        elif cloud_emb["key"] not in secrets_to_save and cloud_emb["key"] not in existing:
            v = secreto(t["or_key"])
            if v:
                secrets_to_save[cloud_emb["key"]] = v
    after = data["embeddings"].get("model") or ""
    if previous and after.split("/")[-1] != str(before).split("/")[-1]:
        slug = after.split("/")[-1]
        db = "~/.novus_rag_db" + ("" if slug == "text-embedding-3-small" else f"_{slug}")
        salida(t["emb_change"].format(a=before, b=after, db=db))

    # Executors for sub-agents: the chain measured for each profile (docs/BENCHMARK.md). Only
    # written when there is none yet: a chain the user tuned is never overwritten.
    if "executors" not in previous:
        data["executors"] = dict(_EXECUTORS.get(llm, {"max_parallel": 3, "primary": [], "fallback": []}))
    # Multi-agent or not is the user's call; Enter keeps what they had.
    ex = data.setdefault("executors", dict(previous.get("executors") or {}))
    previous_mode = "2" if str(ex.get("mode", "")).lower() == "solo" else "1"
    ex["mode"] = "solo" if preguntar(t["mode"], previous_mode) == "2" else "multi"
    _mp_previous = int(ex.get("max_parallel") or 3)
    _mp = preguntar(t["max_parallel"], str(_mp_previous))
    try:
        _mp = int(_mp or _mp_previous)
    except ValueError:
        _mp = _mp_previous
    if not 1 <= _mp <= 20:
        salida(f"⚠️ {t['max_parallel_invalid']} {_mp_previous}. (received: {_mp})")
        _mp = _mp_previous
    ex["max_parallel"] = _mp

    # Review checks: all on; the user turns off the ones that do not fit (Enter keeps the previous choice).
    import qa_review
    rv = data.setdefault("review", dict(previous.get("review") or {}))
    before = ", ".join(rv.get("disable") or [])
    resp = preguntar(t["review"].format(n=len(qa_review.CHECKS)), before)
    off = [x.strip() for x in (resp or "").split(",") if x.strip() in qa_review.CHECKS]
    if off:
        rv["disable"] = off
    else:
        rv.pop("disable", None)
    if not rv:
        data.pop("review", None)

    data.setdefault("workspace", {})["name"] = preguntar(t["workspace"], (previous.get("workspace") or {}).get("name", "default"))
    _workflow_choice(preguntar, salida, t, previous, data)
    if not previous:
        data.setdefault("mcp", {}).setdefault("transport", "stdio")
    write_toml(cfg.USER_CONFIG, data)
    save_secrets(secrets_to_save)
    cfg.load_state.cache_clear()
    salida(t["ok"].format(c=cfg.USER_CONFIG))
    if secrets_to_save:
        salida(t["ok_env"].format(e=cfg.ENV_FILE))
    extras(preguntar, salida, t)
    salida(t["next"])
    return data


def _yes(r: str) -> bool:
    return (r or "s").strip().lower() in ("s", "si", "sí", "y", "yes")


def extras(preguntar, salida, t, instalar_hooks=None, instalar_engram=None) -> None:
    """Everything the RAG can do, offered at install time: git hooks and Engram memory.

    NOTE: the name and the `instalar_hooks`/`instalar_engram` arguments are kept because
    test/test_novus_setup.py calls them.
    """
    import shutil
    import subprocess
    if os.environ.get("NOVUS_NO_EXTRAS") and not (instalar_hooks or instalar_engram):
        return
    if not cfg.workflow_enabled("hooks"):
        salida(t["workflow_off"])
    elif _yes(preguntar(t["hooks"], "s")):
        if instalar_hooks:
            instalar_hooks()
        else:
            import novus_hooks
            novus_hooks.instalar(salida)
    # Engram is opt-in: [memory] enabled = true is the explicit switch. The
    # legacy [workflow] memory toggle does not activate it, and the installer
    # never enables it or touches an Engram database on its own.
    if not cfg.memory_enabled():
        return
    if not cfg.workflow_enabled("memory"):
        salida(t["workflow_off"])
        return
    if shutil.which("engram"):
        salida(t["engram_already"])
        return
    if not _yes(preguntar(t["engram"], "n")):
        return
    if instalar_engram:
        ok = instalar_engram()
    elif shutil.which("brew"):
        ok = subprocess.call(["brew", "install", "gentleman-programming/tap/engram"]) == 0
    elif shutil.which("go"):
        ok = subprocess.call(["go", "install", "github.com/Gentleman-Programming/engram/cmd/engram@latest"]) == 0
    else:
        ok = False
    salida(t["engram_ok"] if ok and shutil.which("engram") else t["engram_manual"])


# ── novus-rag config get|set|show ─────────────────────────────────────────────
def _parse_value(value: str):
    v = value.strip()
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    if v.lstrip("-").isdigit():
        return int(v)
    if v.startswith("[") and v.endswith("]"):
        return [x.strip().strip('"').strip("'") for x in v[1:-1].split(",") if x.strip()]
    return v


def config_set(key: str, value: str) -> None:
    """`section.key value` → ~/.novus-rag/config.toml (without touching the rest).

    NOTE: the name and its arguments are kept because novus_cli.py and the tests call them.
    """
    if "." not in key:
        raise ValueError("use section.key, e.g. output.language")
    section, k = key.split(".", 1)
    data = cfg._load_toml(cfg.USER_CONFIG)
    data.setdefault(section, {})[k] = _parse_value(value)
    write_toml(cfg.USER_CONFIG, data)
    cfg.load_state.cache_clear()


def config_get(key: str):
    """Reads one `section.key` value (NOTE: Spanish name kept: novus_cli.py and tests)."""
    section, _, k = key.partition(".")
    return cfg.load_state(os.getcwd()).get(section, {}).get(k)


# ── novus-rag skill: inspect and install the packaged skill ────────────────────
#
# The skill travels as package data (`skills/novus-rag`) and the client setup
# copies it into ONE explicit destination directory. Both functions keep the
# same rules: inspection only reads; the eleven required files are all read
# from the source before the first write; nothing is written outside the
# destination; a destination that is a symlink, holds one, or is reached
# through a symlinked parent (or `..`) is never followed; an existing file is
# never overwritten, even in a race; and a failure cleans up only what that
# call created. A destination that is not an
# exact copy is reported `custom` and left intact, so a personal skill or an
# edited file is never altered. Neither function raises on a permission
# problem: the configuration continues without the skill and gets the reason.

_SKILL_REFERENCES = (
    "queries", "literal", "gaps", "freshness", "evidence", "review",
    "multi", "memory", "packaging", "installation",
)
_SKILL_FILES = ("SKILL.md",) + tuple(f"references/{n}.md" for n in _SKILL_REFERENCES)

# The macOS system aliases a temp destination legitimately sits under: they
# are symlinks, but they resolve to their canonical location, so a parent
# equal to one of them is not a traversal.
_SYSTEM_SYMLINK_ALIASES = {Path("/tmp"): Path("/private/tmp"),
                           Path("/var"): Path("/private/var")}


def _skill_path_guard(dest: Path) -> str | None:
    """Reason to refuse `dest` before touching any content, or None if safe.

    A `..` component or any ancestor that is a symlink (other than the
    canonical system aliases) would let reads and writes leave the explicit
    destination, so both are refused up front.
    """
    if any(part == ".." for part in dest.parts):
        return "the destination path traverses with '..'; left untouched"
    probe = dest.parent
    while True:
        if probe.is_symlink():
            alias = _SYSTEM_SYMLINK_ALIASES.get(probe)
            if alias is None or probe.resolve() != alias:
                return f"the destination path traverses the symlink {probe}; left untouched"
        if probe.parent == probe:
            break
        probe = probe.parent
    return None


def _skill_read_source(source: Traversable) -> tuple[dict, str | None]:
    """Reads the eleven required files from `source`: all of them or none.

    Returns ({relative path: bytes}, None) for a complete skill, otherwise
    ({}, reason) naming the files the package does not provide.
    """
    data: dict[str, bytes] = {}
    missing: list[str] = []
    for rel in _SKILL_FILES:
        try:
            child = source.joinpath(*rel.split("/"))
            if not child.is_file():
                missing.append(rel)
            else:
                data[rel] = child.read_bytes()
        except OSError:
            missing.append(rel)
    if missing:
        return {}, "the packaged skill is incomplete: missing " + ", ".join(missing)
    return data, None


def _skill_version(text: str) -> str | None:
    """The `metadata.version` of a SKILL.md front matter (None when absent)."""
    m = re.match(r"\A---\r?\n([\s\S]*?)\r?\n---", text)
    if not m:
        return None
    in_metadata = False
    for line in m.group(1).splitlines():
        if re.fullmatch(r"[ \t]*metadata:[ \t]*", line):
            in_metadata = True
            continue
        if in_metadata and not line.startswith((" ", "\t")):
            break
        if in_metadata:
            v = re.match(r"[ \t]+version:[ \t]*['\"]?([^'\"\s#]+)", line)
            if v:
                return v.group(1)
    return None


def _skill_installed_version(dest: Path) -> str | None:
    """The version installed at `dest` (metadata.version), or None."""
    try:
        if _skill_path_guard(dest) is not None:
            return None
        if dest.is_symlink() or not dest.is_dir():
            return None
        skill_md = dest / "SKILL.md"
        if skill_md.is_symlink() or not skill_md.is_file():
            return None
        return _skill_version(skill_md.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None


def _skill_destination_state(dest: Path, data: dict) -> tuple[str, str]:
    """Read-only comparison of `dest` with the packaged skill (status, reason).

    A destination with a symlink anywhere, or with anything that is not an
    exact copy of the eleven files, is `custom`: it is reported and never
    touched. Nothing here writes.
    """
    try:
        if dest.is_symlink():
            return "custom", "the destination is a symlink; left untouched"
        if not dest.exists():
            return "missing", "no skill at the destination"
        if not dest.is_dir():
            return "custom", "the destination is not a directory; left untouched"
        entries = sorted(dest.iterdir())
    except OSError as e:
        return "custom", f"the destination cannot be read ({e.strerror}); left untouched"
    if not entries:
        return "missing", "the destination is empty"
    found: dict[str, bytes] = {}
    try:
        for entry in entries:
            if entry.is_symlink():
                return "custom", f"{entry.name} is a symlink; left untouched"
            if entry.is_file():
                rels = [(entry.name, entry)]
            elif entry.is_dir() and entry.name == "references":
                rels = [(f"references/{sub.name}", sub) for sub in sorted(entry.iterdir())]
            else:
                return "custom", f"unexpected entry {entry.name}; left untouched"
            for rel, sub in rels:
                if sub.is_symlink():
                    return "custom", f"{rel} is a symlink; left untouched"
                if not sub.is_file():
                    return "custom", f"unexpected entry {rel}; left untouched"
                found[rel] = sub.read_bytes()
    except OSError as e:
        return "custom", f"the destination cannot be read ({e.strerror}); left untouched"
    extra = sorted(set(found) - set(_SKILL_FILES))
    if extra:
        return "custom", f"unexpected files: {', '.join(extra)}; left untouched"
    absent = sorted(set(_SKILL_FILES) - set(found))
    if absent:
        return "custom", f"missing files: {', '.join(absent)}; left untouched"
    changed = sorted(rel for rel in _SKILL_FILES if found[rel] != data[rel])
    if changed:
        return "custom", f"differs from the packaged skill: {', '.join(changed)}; left untouched"
    return "unchanged", "the destination already holds this exact skill"


def _skill_result(status: str, dest: Path, reason: str) -> dict:
    return {"status": status, "path": str(dest),
            "version": _skill_installed_version(dest), "reason": reason}


def _skill_mkdir(dest: Path, own: list[Path]) -> None:
    """Creates the destination and any missing parent, tracking each as ours."""
    missing: list[Path] = []
    probe = dest
    while not probe.exists() and not probe.is_symlink():
        missing.append(probe)
        if probe.parent == probe:
            break
        probe = probe.parent
    for path in reversed(missing):
        path.mkdir()
        own.append(path)


def new_skill_write(path: Path, data: bytes) -> None:
    """Creates `path` from scratch: a file that already exists (a race) never is overwritten.

    A real failure on write, flush or close removes the partial file again —
    only while it is still the very file this call created, so a concurrent
    writer's file is kept — and never leaves the descriptor open.
    """
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    created = os.fstat(fd)
    handle = os.fdopen(fd, "wb")
    try:
        handle.write(data)
        handle.flush()
        handle.close()
    except BaseException:
        try:
            handle.close()
        except OSError:
            pass
        try:
            here = os.stat(path, follow_symlinks=False)
            if (here.st_dev, here.st_ino) == (created.st_dev, created.st_ino):
                os.unlink(path)
        except OSError:
            pass
        raise


def _skill_cleanup(own: list[Path]) -> list[str]:
    """Removes only what this call created: files first, then their empty dirs.

    Returns the paths it could not remove, so a failure is never silent.
    """
    left: list[str] = []
    for path in reversed(own):
        try:
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            else:
                path.unlink()
        except OSError as e:
            left.append(f"{path} ({e.strerror or e})")
    return left


def _skill_abort(own: list[Path], status: str, dest: Path, reason: str) -> dict:
    """Cleans up this call's creations and reports whatever it could not remove."""
    left = _skill_cleanup(own)
    if left:
        reason += "; could not remove: " + ", ".join(left)
    return _skill_result(status, dest, reason)


def _skill_install(dest: Path, data: dict) -> dict:
    own: list[Path] = []
    try:
        _skill_mkdir(dest, own)
        if dest.is_symlink() or not dest.is_dir():
            return _skill_abort(own, "custom", dest,
                                "the destination changed while installing; left untouched")
        refs = dest / "references"
        refs.mkdir()
        own.append(refs)
        for rel in _SKILL_FILES:
            new_skill_write(dest / rel, data[rel])
            own.append(dest / rel)
    except FileExistsError:
        return _skill_abort(own, "custom", dest,
                            "the destination changed while installing (concurrent write); left untouched")
    except OSError as e:
        return _skill_abort(own, "unavailable", dest,
                            f"cannot write the skill ({e.strerror or e})")
    return _skill_result("installed", dest,
                         f"copied SKILL.md and {len(_SKILL_FILES) - 1} reference files")


def inspect_skill(destination: str | Path, source: Traversable) -> dict:
    """Read-only state of `destination` against the skill packaged in `source`.

    `destination` is the exact final directory of the skill; `source` holds it
    (an importlib.resources Traversable, also a pathlib.Path). Returns status
    (missing / installed / unchanged / custom / unavailable), path, the
    installed version read from metadata.version (or None) and a reason.
    Inspection never writes anything, not even a directory.
    """
    dest = Path(destination)
    refused = _skill_path_guard(dest)
    if refused:
        return {"status": "custom", "path": str(dest),
                "version": None, "reason": refused}
    data, error = _skill_read_source(source)
    if error:
        return _skill_result("unavailable", dest, error)
    status, reason = _skill_destination_state(dest, data)
    return _skill_result(status, dest, reason)


def install_skill(destination: str | Path, source: Traversable) -> dict:
    """Copies the packaged skill into `destination` (the explicit final directory).

    Only SKILL.md and the ten `references/*.md` files are copied, and all of
    them are read from `source` before the first byte is written. An existing
    destination that is not an exact copy stays intact (`custom`), an exact one
    is `unchanged`, an incomplete source is `unavailable`, and a write failure
    cleans up only what this call created. It never raises: the configuration
    must continue without the skill and get the reason.
    """
    dest = Path(destination)
    refused = _skill_path_guard(dest)
    if refused:
        return {"status": "custom", "path": str(dest),
                "version": None, "reason": refused}
    data, error = _skill_read_source(source)
    if error:
        return _skill_result("unavailable", dest, error)
    status, reason = _skill_destination_state(dest, data)
    if status != "missing":
        return _skill_result(status, dest, reason)
    return _skill_install(dest, data)
