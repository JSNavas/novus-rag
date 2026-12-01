"""Configuración interactiva de NOVUS RAG: `novus-rag init` y `novus-rag config`.

`init` pregunta en la terminal (idioma, proveedor de LLM, claves, embeddings, workspace) y escribe
~/.novus-rag/config.toml (valores) y ~/.novus-rag/.env (claves, permisos 600). Sin terminal interactiva
(CI, scripts) escribe los valores por defecto sin preguntar. `config` lee o cambia un valor suelto.
Las preguntas se hacen a través de funciones inyectables (`preguntar`, `secreto`) para poder probarlas.
"""
from __future__ import annotations

import getpass
import os
import sys

import novus_config as cfg

T = {
    "es": {
        "hola": "🧠 NOVUS RAG — configuración inicial (Enter = valor entre corchetes)",
        "existe": "Ya existe {f}. ¿Reconfigurar? Se guarda una copia .bak (s/N)",
        "llm": "¿Qué usas para los modelos?\n  1) OpenCode Go (por defecto)\n  2) OpenRouter (clave API)\n  3) Claude (suscripción vía Clauxy/FCC, o clave API)\n  4) OpenAI / Codex (suscripción vía Clauxy/FCC, o clave API)\n  5) Otro endpoint (URL)\nElige",
        "via": "¿Cómo te conectas?\n  1) Suscripción a través de un endpoint local (Clauxy, FCC…)\n  2) Clave API\nElige",
        "url": "URL del endpoint",
        "url_api": "¿Qué formato habla ese endpoint?\n  1) Anthropic (Messages)\n  2) OpenAI (Chat Completions)\nElige",
        "modelo": "Modelo para indexar",
        "ant_key": "Clave de Anthropic NOVUS_LLM_API_KEY (no se muestra)",
        "oai_key": "Clave de OpenAI NOVUS_LLM_API_KEY (no se muestra; también sirve para los embeddings)",
        "url_key": "Clave del endpoint, si la pide (Enter = ninguna; no se muestra)",
        "oc_keys": "¿Cuántas cuentas de OpenCode Go tienes? (el orden es el orden de respaldo)",
        "oc_key": "Clave OPENCODE_API_KEY_{n} — se crea en OpenCode: Settings → Account → Personal API keys (no se muestra)",
        "or_key": "Clave de OpenRouter NOVUS_OPENROUTER_KEY (no se muestra)",
        "proxy_url": "URL del proxy",
        "proxy_model": "Modelo del proxy",
        "emb": "Embeddings:\n  1) Locales con Ollama (nomic-embed-text, gratis; requiere Ollama)\n  2) En la nube: text-embedding-3-small{via}\nElige",
        "modo": "Tareas grandes:\n  1) Con subagentes: el agente principal planifica y reparte el trabajo entre modelos más baratos\n  2) Sin subagentes: el mismo agente planifica y ejecuta\nElige",
        "maxpar": "Subagentes a la vez (los modelos free limitan el ritmo: más de 3-4 con 2 cuentas provoca 429 y esperas)",
        "maxpar_mal": "Número entre 1 y 20; dejo",
        "review": ("Revisión de cada cambio: todas las comprobaciones van activas ({n}; la lista, con "
                   "`novus-rag review-checks`).\nQuitar alguna: escribe sus nombres separados por comas, o Enter para "
                   "dejarlas todas"),
        "ws": "Nombre del workspace (empresa o grupo de proyectos)",
        "ok": "✅ Configuración guardada en {c}" ,
        "ok_env": "🔐 Claves guardadas en {e} (permisos 600)",
        "sig": "Siguiente: `novus-rag mcp-config claude` (o codex / opencode) y `novus-rag sync` en un proyecto.",
        "nada": "Sin cambios.",
        "noint": "Sin terminal interactiva: se escriben los valores por defecto en {c}.",
        "conserva": "Se parte de tu configuración actual: Enter conserva cada valor y lo que no se pregunta no se toca.",
        "hooks": "¿Instalar los hooks de git? (recomendado)\n  · pre-commit: revisa compilador y patrones del proyecto antes de cada commit\n  · post-merge: reindexa al mergear y cierra las tareas hechas\n  Solo actúan en proyectos indexados; en el resto no hacen nada. (S/n)",
        "engram": "¿Activar la memoria entre chats con Engram? Guarda tareas, decisiones y tus conventions. (S/n)",
        "engram_ok": "✅ Engram instalado: la memoria del proyecto queda activa.",
        "engram_manual": "ℹ️  Instala Engram a mano y vuelve a lanzar `novus-rag init`: https://github.com/Gentleman-Programming/engram",
        "engram_ya": "✅ Engram ya está instalado: memoria del proyecto activa.",
        "emb_cambio": "⚠️ Cambias de embeddings ({a} → {b}): se usará OTRA base vectorial ({db}). Tus proyectos indexados con {a} no se verán hasta reindexarlos (la base anterior no se borra).",
    },
    "en": {
        "hola": "🧠 NOVUS RAG — initial setup (Enter = value in brackets)",
        "existe": "{f} already exists. Reconfigure? A .bak copy is kept (y/N)",
        "llm": "What do you use for models?\n  1) OpenCode Go (default)\n  2) OpenRouter (API key)\n  3) Claude (subscription via Clauxy/FCC, or API key)\n  4) OpenAI / Codex (subscription via Clauxy/FCC, or API key)\n  5) Another endpoint (URL)\nChoose",
        "via": "How do you connect?\n  1) Subscription through a local endpoint (Clauxy, FCC…)\n  2) API key\nChoose",
        "url": "Endpoint URL",
        "url_api": "Which format does that endpoint speak?\n  1) Anthropic (Messages)\n  2) OpenAI (Chat Completions)\nChoose",
        "modelo": "Model for indexing",
        "ant_key": "Anthropic key NOVUS_LLM_API_KEY (hidden)",
        "oai_key": "OpenAI key NOVUS_LLM_API_KEY (hidden; also used for embeddings)",
        "url_key": "Endpoint key, if it needs one (Enter = none; hidden)",
        "oc_keys": "How many OpenCode Go accounts do you have? (order = fallback order)",
        "oc_key": "OPENCODE_API_KEY_{n} key — create it in OpenCode: Settings → Account → Personal API keys (hidden)",
        "or_key": "OpenRouter key NOVUS_OPENROUTER_KEY (hidden)",
        "proxy_url": "Proxy URL",
        "proxy_model": "Proxy model",
        "emb": "Embeddings:\n  1) Local with Ollama (nomic-embed-text, free; requires Ollama)\n  2) Cloud: text-embedding-3-small{via}\nChoose",
        "modo": "Big tasks:\n  1) With sub-agents: the main agent plans and spreads the work across cheaper models\n  2) Without sub-agents: the same agent plans and executes\nChoose",
        "maxpar": "Sub-agents at once (free models throttle the rate: beyond 3-4 with 2 accounts you get 429s and waits)",
        "maxpar_mal": "Number between 1 and 20; keeping",
        "review": ("Review of every change: every check is on ({n}; the list, with `novus-rag review-checks`)."
                   "\nTurn some off: type their names separated by commas, or Enter to keep them all"),
        "ws": "Workspace name (company or group of projects)",
        "ok": "✅ Configuration saved to {c}",
        "ok_env": "🔐 Keys saved to {e} (mode 600)",
        "sig": "Next: `novus-rag mcp-config claude` (or codex / opencode) and `novus-rag sync` in a project.",
        "nada": "No changes.",
        "noint": "No interactive terminal: writing defaults to {c}.",
        "conserva": "Starting from your current configuration: Enter keeps each value and anything not asked is left untouched.",
        "hooks": "Install the git hooks? (recommended)\n  · pre-commit: checks the compiler and the project's patterns before each commit\n  · post-merge: re-indexes on merge and closes finished tasks\n  They only act in indexed projects; anywhere else they do nothing. (Y/n)",
        "engram": "Turn on memory across chats with Engram? It keeps tasks, decisions and your conventions. (Y/n)",
        "engram_ok": "✅ Engram installed: the project memory is on.",
        "engram_manual": "ℹ️  Install Engram by hand and run `novus-rag init` again: https://github.com/Gentleman-Programming/engram",
        "engram_ya": "✅ Engram is already installed: project memory on.",
        "emb_cambio": "⚠️ Changing embeddings ({a} → {b}): ANOTHER vector base will be used ({db}). Projects indexed with {a} won't show until reindexed (the old base is not deleted).",
    },
}


def _preguntar(texto: str, defecto: str = "") -> str:
    r = input(f"{texto} [{defecto}]: " if defecto else f"{texto}: ").strip()
    return r or defecto


def _secreto(texto: str) -> str:
    return getpass.getpass(f"{texto}: ").strip()


def _toml(valor) -> str:
    if isinstance(valor, bool):
        return "true" if valor else "false"
    if isinstance(valor, (int, float)):
        return str(valor)
    if isinstance(valor, (list, tuple)):
        return "[" + ", ".join(_toml(v) for v in valor) + "]"
    return '"' + str(valor).replace("\\", "\\\\").replace('"', '\\"') + '"'


_CABECERA = {
    "es": ["# NOVUS RAG — configuración del usuario (novus-rag init / novus-rag config).",
           "# Precedencia: entorno > .novus-rag.toml del proyecto > workspace > este fichero > defaults.",
           "# Las CLAVES no van aquí: ~/.novus-rag/.env."],
    "en": ["# NOVUS RAG — user configuration (novus-rag init / novus-rag config).",
           "# Precedence: environment > project .novus-rag.toml > workspace > this file > defaults.",
           "# KEYS do not go here: ~/.novus-rag/.env."],
}


def escribir_toml(ruta: str, datos: dict) -> None:
    idioma = ((datos.get("output") or {}).get("language") or "en")
    lineas = _CABECERA.get(idioma, _CABECERA["en"]) + [""]
    for seccion, claves in datos.items():
        if not isinstance(claves, dict) or not claves:
            continue
        lineas.append(f"[{seccion}]")
        lineas += [f"{k} = {_toml(v)}" for k, v in claves.items()]
        lineas.append("")
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        f.write("\n".join(lineas))


def save_secrets(nuevos: dict[str, str]) -> None:
    """Añade o actualiza claves en ~/.novus-rag/.env sin tocar las demás; permisos 600."""
    if not nuevos:
        return
    actuales = cfg.read_env(cfg.ENV_FILE)
    actuales.update({k: v for k, v in nuevos.items() if v})
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    with open(cfg.ENV_FILE, "w", encoding="utf-8") as f:
        f.write("# NOVUS RAG — claves (no compartir). Escrito por novus-rag init.\n")
        f.writelines(f"{k}={v}\n" for k, v in actuales.items())
    os.chmod(cfg.ENV_FILE, 0o600)


# Generic model names (provider/model), never an account or instance of a client: the planner
# resolves them to whatever accounts the user has when it launches the sub-agents.
_EJECUTORES = {
    "1": {"max_parallel": 3,
          "primary": ["opencode-go/hy4-flash"],
          "fallback": ["opencode-go/deepseek-v4.1-flash", "opencode-go/glm-5.3-flash", "opencode-go/gpt-6-luna"]},
    "3": {"max_parallel": 3, "primary": ["claude/sonnet", "claude/haiku"], "fallback": []},
    "4": {"max_parallel": 3, "primary": ["openai/gpt-6-luna"], "fallback": []},
}


def _perfil_actual(p_llm: dict) -> str:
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


def assistant(preguntar=_preguntar, secreto=_secreto, salida=print, interactivo: bool | None = None) -> dict:
    """Devuelve la configuración elegida y la escribe. Sin interacción: valores por defecto."""
    if interactivo is None:
        interactivo = sys.stdin.isatty()
    if not interactivo:
        datos = {k: dict(v) for k, v in cfg.DEFAULTS.items() if isinstance(v, dict) and v}
        escribir_toml(cfg.USER_CONFIG, datos)
        salida(T["en"]["noint"].format(c=cfg.USER_CONFIG))
        return datos

    previo = cfg._leer_toml(cfg.USER_CONFIG)
    p_llm, p_emb = previo.get("llm") or {}, previo.get("embeddings") or {}
    idioma = preguntar("Language / Idioma (en/es)", (previo.get("output") or {}).get("language", "en")).lower()
    idioma = idioma if idioma in ("es", "en") else "en"
    t = T[idioma]
    salida(t["hola"])
    if previo:
        r = preguntar(t["existe"].format(f=cfg.USER_CONFIG), "n").lower()
        if r not in ("s", "si", "sí", "y", "yes"):
            salida(t["nada"])
            extras(preguntar, salida, t)   # hooks and memory are offered even without reconfiguring
            return {}
        salida(t["conserva"])
        import shutil
        shutil.copy2(cfg.USER_CONFIG, cfg.USER_CONFIG + ".bak")

    # Se parte de lo que ya hay: lo que el assistant no pregunta (exclusiones, timeouts,
    # summarizer, storage...) se conserva tal cual.
    datos: dict = {k: dict(v) for k, v in previo.items() if isinstance(v, dict)}
    datos.setdefault("storage", {}).setdefault("uri", "file://~/.novus_rag_db")
    datos.setdefault("output", {})["language"] = idioma
    secretos: dict[str, str] = {}
    ya = cfg.read_env(cfg.ENV_FILE)
    perfil = _perfil_actual(p_llm)
    llm = preguntar(t["llm"], perfil)
    emb_nube: dict = {}          # where text-embedding-3-small comes from in this profile
    if llm == "1":                                    # OpenCode Go (default, free)
        datos["llm"] = {**{k: v for k, v in p_llm.items() if k not in ("base_url", "api")}, "provider": "opencode"}
        if perfil != "1":
            datos["llm"]["model"] = "opencode_go/hy4-flash"
            datos["llm"]["fallback_models"] = ["opencode_go/deepseek-v4.1-flash",
                                               "opencode_go/glm-5.3-flash",
                                               "opencode_go/gpt-6-luna"]
        tiene = len([k for k in ya if k.startswith("OPENCODE_API_KEY")])
        n = int(preguntar(t["oc_keys"], str(tiene or 1)) or 1)
        for i in range(1, max(1, n) + 1):
            v = secreto(t["oc_key"].format(n=i) + (" (Enter = conservar)" if f"OPENCODE_API_KEY_{i}" in ya else ""))
            if v:
                secretos[f"OPENCODE_API_KEY_{i}"] = v
        emb_nube = {"via": " (OpenRouter)", "model": "openai/text-embedding-3-small", "key": "NOVUS_OPENROUTER_KEY"}
    elif llm in ("3", "4", "5"):                      # Claude, OpenAI/Codex or any endpoint
        defecto = {"3": ("anthropic", "claude-haiku-5-5"), "4": ("openai", "gpt-6-luna"),
                   "5": (p_llm.get("api", "openai"), p_llm.get("model", ""))}[llm]
        via = "1" if llm == "5" else preguntar(t["via"], "1" if p_llm.get("base_url", "").startswith("http://127.") else "2")
        if via == "1":
            url = preguntar(t["url"], p_llm.get("base_url", "http://127.0.0.1:4000"))
            api = defecto[0] if llm != "5" else ("openai" if preguntar(t["url_api"], "2" if defecto[0] == "openai" else "1") == "2" else "anthropic")
            clave = secreto(t["url_key"])
        else:
            url = "https://api.anthropic.com" if llm == "3" else "https://api.openai.com/v1"
            api = defecto[0]
            clave = secreto(t["ant_key"] if llm == "3" else t["oai_key"])
        datos["llm"] = {k: v for k, v in p_llm.items() if k not in ("provider", "fallback_models")}
        datos["llm"].update({"provider": "endpoint", "base_url": url, "api": api,
                             "model": preguntar(t["modelo"], defecto[1] or "default")})
        if clave:
            secretos["NOVUS_LLM_API_KEY"] = clave
        if llm == "4" and via == "2":       # an OpenAI key also serves text-embedding-3-small
            emb_nube = {"via": " (OpenAI)", "model": "text-embedding-3-small",
                        "base_url": "https://api.openai.com/v1", "key": "NOVUS_EMBED_API_KEY", "value": clave}
        else:
            emb_nube = {"via": " (OpenRouter)", "model": "openai/text-embedding-3-small", "key": "NOVUS_OPENROUTER_KEY"}
    else:                                             # OpenRouter
        datos["llm"] = {"provider": "openrouter", **{k: v for k, v in p_llm.items() if k not in ("provider", "base_url", "api")}}
        v = secreto(t["or_key"] + (" (Enter = conservar)" if "NOVUS_OPENROUTER_KEY" in ya else ""))
        if v:
            secretos["NOVUS_OPENROUTER_KEY"] = v
        emb_nube = {"via": " (OpenRouter)", "model": "openai/text-embedding-3-small", "key": "NOVUS_OPENROUTER_KEY"}

    # Embeddings: always the two measured options, local nomic or text-embedding-3-small
    # from the provider this profile already has.
    antes = p_emb.get("model") or cfg.DEFAULTS["embeddings"]["model"]
    actual_emb = "1" if "nomic" in str(antes) else ("2" if previo else "1")
    if preguntar(t["emb"].format(via=emb_nube["via"]), actual_emb) == "1":
        datos["embeddings"] = {**p_emb, "model": "nomic-embed-text",
                               "base_url": p_emb.get("base_url", "http://localhost:11434/v1"), "dim": p_emb.get("dim", 768)}
        if "NOVUS_EMBED_API_KEY" not in ya and "nomic" not in str(antes if previo else ""):
            secretos["NOVUS_EMBED_API_KEY"] = "ollama"     # solo al ELEGIR Ollama
    else:
        datos["embeddings"] = {"model": emb_nube["model"], "dim": 1536,
                               **({"base_url": emb_nube["base_url"]} if emb_nube.get("base_url") else {})}
        if emb_nube.get("value"):
            secretos[emb_nube["key"]] = emb_nube["value"]
        elif emb_nube["key"] not in secretos and emb_nube["key"] not in ya:
            v = secreto(t["or_key"])
            if v:
                secretos[emb_nube["key"]] = v
    despues = datos["embeddings"]["model"]
    if previo and despues.split("/")[-1] != str(antes).split("/")[-1]:
        slug = despues.split("/")[-1]
        db = "~/.novus_rag_db" + ("" if slug == "text-embedding-3-small" else f"_{slug}")
        salida(t["emb_cambio"].format(a=antes, b=despues, db=db))

    # Executors for sub-agents: the chain measured for each profile (docs/BENCHMARK.md). Only
    # written when there is none yet: a chain the user tuned is never overwritten.
    if "executors" not in previo:
        datos["executors"] = dict(_EJECUTORES.get(llm, {"max_parallel": 3, "primary": [], "fallback": []}))
    # Multi-agent or not is the user's call; Enter keeps what they had.
    ej = datos.setdefault("executors", dict(previo.get("executors") or {}))
    modo_previo = "2" if str(ej.get("mode", "")).lower() == "solo" else "1"
    ej["mode"] = "solo" if preguntar(t["modo"], modo_previo) == "2" else "multi"
    _mp_previo = int(ej.get("max_parallel") or 3)
    _mp = preguntar(t["maxpar"], str(_mp_previo))
    try:
        _mp = int(_mp or _mp_previo)
    except ValueError:
        _mp = _mp_previo
    if not 1 <= _mp <= 20:
        salida(f"⚠️ {t['maxpar_mal']} {_mp_previo}. (recibido: {_mp})")
        _mp = _mp_previo
    ej["max_parallel"] = _mp

    # Review checks: all on; the user turns off the ones that do not fit (Enter keeps the previous choice).
    import qa_review
    rv = datos.setdefault("review", dict(previo.get("review") or {}))
    antes = ", ".join(rv.get("disable") or [])
    resp = preguntar(t["review"].format(n=len(qa_review.CHECKS)), antes)
    fuera = [x.strip() for x in (resp or "").split(",") if x.strip() in qa_review.CHECKS]
    if fuera:
        rv["disable"] = fuera
    else:
        rv.pop("disable", None)
    if not rv:
        datos.pop("review", None)

    datos.setdefault("workspace", {})["name"] = preguntar(t["ws"], (previo.get("workspace") or {}).get("name", "default"))
    if not previo:
        datos.setdefault("mcp", {}).setdefault("transport", "stdio")
    escribir_toml(cfg.USER_CONFIG, datos)
    save_secrets(secretos)
    cfg.cargar.cache_clear()
    salida(t["ok"].format(c=cfg.USER_CONFIG))
    if secretos:
        salida(t["ok_env"].format(e=cfg.ENV_FILE))
    extras(preguntar, salida, t)
    salida(t["sig"])
    return datos


def _si(r: str) -> bool:
    return (r or "s").strip().lower() in ("s", "si", "sí", "y", "yes")


def extras(preguntar, salida, t, instalar_hooks=None, instalar_engram=None) -> None:
    """Everything the RAG can do, offered at install time: git hooks and Engram memory."""
    import shutil
    import subprocess
    if os.environ.get("NOVUS_NO_EXTRAS") and not (instalar_hooks or instalar_engram):
        return
    if _si(preguntar(t["hooks"], "s")):
        if instalar_hooks:
            instalar_hooks()
        else:
            import novus_hooks
            novus_hooks.instalar(salida)
    if shutil.which("engram"):
        salida(t["engram_ya"])
        return
    if not _si(preguntar(t["engram"], "s")):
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
def _parsear(valor: str):
    v = valor.strip()
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    if v.lstrip("-").isdigit():
        return int(v)
    if v.startswith("[") and v.endswith("]"):
        return [x.strip().strip('"').strip("'") for x in v[1:-1].split(",") if x.strip()]
    return v


def config_set(clave: str, valor: str) -> None:
    """`seccion.clave valor` → ~/.novus-rag/config.toml (sin tocar el resto)."""
    if "." not in clave:
        raise ValueError("usa seccion.clave, p. ej. output.language")
    seccion, k = clave.split(".", 1)
    datos = cfg._leer_toml(cfg.USER_CONFIG)
    datos.setdefault(seccion, {})[k] = _parsear(valor)
    escribir_toml(cfg.USER_CONFIG, datos)
    cfg.cargar.cache_clear()


def config_get(clave: str):
    seccion, _, k = clave.partition(".")
    return cfg.cargar(os.getcwd()).get(seccion, {}).get(k)
