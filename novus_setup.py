"""Configuración interactiva de NOVUS RAG: `novus-rag init` y `novus-rag config`.

`init` pregunta en la terminal (idioma, proveedor de LLM, claves, embeddings, workspace) y escribe
~/.novus/config.toml (valores) y ~/.novus/.env (claves, permisos 600). Sin terminal interactiva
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
        "llm": "Proveedor de LLM para indexar:\n  1) OpenCode Go (claves propias, gratis con tu plan)\n  2) OpenRouter (pago por uso)\n  3) Proxy compatible con la API de Anthropic\nElige",
        "oc_keys": "¿Cuántas cuentas de OpenCode Go tienes? (el orden es el orden de respaldo)",
        "oc_key": "Clave OPENCODE_API_KEY_{n} (no se muestra)",
        "or_key": "Clave de OpenRouter NOVUS_OPENROUTER_KEY (no se muestra)",
        "proxy_url": "URL del proxy",
        "proxy_model": "Modelo del proxy",
        "emb": "Embeddings:\n  1) Locales con Ollama (nomic-embed-text, gratis; requiere Ollama)\n  2) En la nube por OpenRouter (text-embedding-3-small)\nElige",
        "ws": "Nombre del workspace (empresa o grupo de proyectos)",
        "ok": "✅ Configuración guardada en {c}" ,
        "ok_env": "🔐 Claves guardadas en {e} (permisos 600)",
        "sig": "Siguiente: `novus-rag mcp-config claude` (o codex / opencode) y `novus-rag sync` en un proyecto.",
        "nada": "Sin cambios.",
        "noint": "Sin terminal interactiva: se escriben los valores por defecto en {c}.",
        "conserva": "Se parte de tu configuración actual: Enter conserva cada valor y lo que no se pregunta no se toca.",
        "emb_cambio": "⚠️ Cambias de embeddings ({a} → {b}): se usará OTRA base vectorial ({db}). Tus proyectos indexados con {a} no se verán hasta reindexarlos (la base anterior no se borra).",
    },
    "en": {
        "hola": "🧠 NOVUS RAG — initial setup (Enter = value in brackets)",
        "existe": "{f} already exists. Reconfigure? A .bak copy is kept (y/N)",
        "llm": "LLM provider for indexing:\n  1) OpenCode Go (your own keys, free with your plan)\n  2) OpenRouter (pay per use)\n  3) Proxy compatible with the Anthropic API\nChoose",
        "oc_keys": "How many OpenCode Go accounts do you have? (order = fallback order)",
        "oc_key": "OPENCODE_API_KEY_{n} key (hidden)",
        "or_key": "OpenRouter key NOVUS_OPENROUTER_KEY (hidden)",
        "proxy_url": "Proxy URL",
        "proxy_model": "Proxy model",
        "emb": "Embeddings:\n  1) Local with Ollama (nomic-embed-text, free; requires Ollama)\n  2) Cloud via OpenRouter (text-embedding-3-small)\nChoose",
        "ws": "Workspace name (company or group of projects)",
        "ok": "✅ Configuration saved to {c}",
        "ok_env": "🔐 Keys saved to {e} (mode 600)",
        "sig": "Next: `novus-rag mcp-config claude` (or codex / opencode) and `novus-rag sync` in a project.",
        "nada": "No changes.",
        "noint": "No interactive terminal: writing defaults to {c}.",
        "conserva": "Starting from your current configuration: Enter keeps each value and anything not asked is left untouched.",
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
           "# Precedencia: entorno > .novus.toml del proyecto > workspace > este fichero > defaults.",
           "# Las CLAVES no van aquí: ~/.novus/.env."],
    "en": ["# NOVUS RAG — user configuration (novus-rag init / novus-rag config).",
           "# Precedence: environment > project .novus.toml > workspace > this file > defaults.",
           "# KEYS do not go here: ~/.novus/.env."],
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


def guardar_secretos(nuevos: dict[str, str]) -> None:
    """Añade o actualiza claves en ~/.novus/.env sin tocar las demás; permisos 600."""
    if not nuevos:
        return
    actuales = cfg.leer_env(cfg.ENV_FILE)
    actuales.update({k: v for k, v in nuevos.items() if v})
    os.makedirs(cfg.USER_DIR, exist_ok=True)
    with open(cfg.ENV_FILE, "w", encoding="utf-8") as f:
        f.write("# NOVUS RAG — claves (no compartir). Escrito por novus-rag init.\n")
        f.writelines(f"{k}={v}\n" for k, v in actuales.items())
    os.chmod(cfg.ENV_FILE, 0o600)


def asistente(preguntar=_preguntar, secreto=_secreto, salida=print, interactivo: bool | None = None) -> dict:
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
            return {}
        salida(t["conserva"])
        import shutil
        shutil.copy2(cfg.USER_CONFIG, cfg.USER_CONFIG + ".bak")

    # Se parte de lo que ya hay: lo que el asistente no pregunta (exclusiones, timeouts,
    # summarizer, storage...) se conserva tal cual.
    datos: dict = {k: dict(v) for k, v in previo.items() if isinstance(v, dict)}
    datos.setdefault("storage", {}).setdefault("uri", "file://~/.novus_rag_db")
    datos.setdefault("output", {})["language"] = idioma
    secretos: dict[str, str] = {}
    actual_llm = "1" if p_llm.get("provider") == "opencode" else ("3" if p_llm.get("base_url") else ("2" if previo else "1"))
    llm = preguntar(t["llm"], actual_llm)
    ya = cfg.leer_env(cfg.ENV_FILE)
    if llm == "1":
        datos["llm"] = {**p_llm, "provider": "opencode"}
        datos["llm"].pop("base_url", None)
        if p_llm.get("provider") != "opencode":       # solo al ELEGIR OpenCode, no al conservarlo
            datos["llm"].setdefault("model", "opencode_go/beam-free")
            datos["llm"].setdefault("fallback_models", ["opencode_go/deepseek-v4.1-flash"])
        tiene = len([k for k in ya if k.startswith("OPENCODE_API_KEY")])
        n = int(preguntar(t["oc_keys"], str(tiene or 1)) or 1)
        for i in range(1, max(1, n) + 1):
            v = secreto(t["oc_key"].format(n=i) + (" (Enter = conservar)" if f"OPENCODE_API_KEY_{i}" in ya else ""))
            if v:
                secretos[f"OPENCODE_API_KEY_{i}"] = v
    elif llm == "3":
        datos["llm"] = {**{k: v for k, v in p_llm.items() if k != "provider"},
                        "base_url": preguntar(t["proxy_url"], p_llm.get("base_url", "http://127.0.0.1:4000")),
                        "model": preguntar(t["proxy_model"], p_llm.get("model", "claude-haiku-5-5"))}
    else:
        datos["llm"] = {k: v for k, v in p_llm.items() if k not in ("provider", "base_url")}
        v = secreto(t["or_key"] + (" (Enter = conservar)" if "NOVUS_OPENROUTER_KEY" in ya else ""))
        if v:
            secretos["NOVUS_OPENROUTER_KEY"] = v

    antes = p_emb.get("model") or cfg.DEFAULTS["embeddings"]["model"]
    actual_emb = "1" if "nomic" in str(antes) else ("2" if previo else "1")
    if preguntar(t["emb"], actual_emb) == "1":
        datos["embeddings"] = {**p_emb, "model": "nomic-embed-text",
                               "base_url": p_emb.get("base_url", "http://localhost:11434/v1"), "dim": p_emb.get("dim", 768)}
        if "NOVUS_EMBED_API_KEY" not in ya and "nomic" not in str(antes if previo else ""):
            secretos["NOVUS_EMBED_API_KEY"] = "ollama"     # solo al ELEGIR Ollama
    else:
        datos["embeddings"] = {"model": "openai/text-embedding-3-small"}
        if "NOVUS_OPENROUTER_KEY" not in secretos and "NOVUS_OPENROUTER_KEY" not in ya:
            v = secreto(t["or_key"])
            if v:
                secretos["NOVUS_OPENROUTER_KEY"] = v
    despues = datos["embeddings"]["model"]
    if previo and despues != antes:
        slug = despues.split("/")[-1]
        db = "~/.novus_rag_db" + ("" if slug == "text-embedding-3-small" else f"_{slug}")
        salida(t["emb_cambio"].format(a=antes, b=despues, db=db))

    datos.setdefault("workspace", {})["name"] = preguntar(t["ws"], (previo.get("workspace") or {}).get("name", "default"))
    if not previo:
        datos.setdefault("mcp", {}).setdefault("transport", "stdio")
    escribir_toml(cfg.USER_CONFIG, datos)
    guardar_secretos(secretos)
    cfg.cargar.cache_clear()
    salida(t["ok"].format(c=cfg.USER_CONFIG))
    if secretos:
        salida(t["ok_env"].format(e=cfg.ENV_FILE))
    salida(t["sig"])
    return datos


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
    """`seccion.clave valor` → ~/.novus/config.toml (sin tocar el resto)."""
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
