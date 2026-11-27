"""Qué entra al pack de cada proyecto .

Detecta el stack por su manifiesto (package.json, composer.json, krakend.*), compone los
includes de esa plantilla, recoge los directorios de código que la plantilla no nombra
(autodetección por contenido), añade la documentación y aplica las exclusiones. Es Python para
que corra igual en la máquina de cualquiera y en un pipeline de CI.

Escalar a un stack nuevo = una entrada más en `_plantilla()`: la detección y la autodetección
siguen funcionando para el resto.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from i18n import print_i18n as print  # noqa: E402,A001 — mensajes en el idioma configurado

# Exclusiones por defecto (genéricas: valen para cualquier proyecto). Cada usuario, empresa
# (workspace) o proyecto las ajusta en su config: `[pack] ignore_extra / ignore_remove / ignore`.
DEFAULT_IGNORE = [
    "repomix-output.xml", "**/lang/vendor/**", "**/database/factories/**", "**/.gitignore",
    "CHANGELOG*", "**/CHANGELOG*", "**/pull_request_template.md", "**/DataFixtures/**", "**/PHPUnit/**",
    "**/fonts/**", "**/*.svg", "**/*.scss", "**/*.css", "**/*.woff", "**/*.woff2", "**/*.ttf", "**/*.eot",
    "**/*.otf", "graph.json", ".graphify_analysis.json", "var/**", "vendor/**", "node_modules/**",
    "public/build/**", "public/bundles/**", "storage/**", "bootstrap/cache/**", "**/dist/**", "**/build/**",
    "**/.turbo/**", "**/graphify-out/**", "**/logs/**", "**/uploads/**", "**/test/**", "**/tests/**",
    "**/__tests__/**", "**/__mocks__/**", "**/storybook/**", "**/*.stories.tsx", "**/*.stories.ts",
    "**/*.stories.jsx", "**/*.stories.js", "**/public/**", "**/*.generated.ts", "**/*.generated.js",
    "**/*.generated.json", "**/*.d.ts", "**/migrations/meta/**", "**/generated/**", "**/plans/**",
    "**/plan/**", "**/archive/**", "**/archivo/**", "**/historico/**", "**/deprecated/**",
    "**/release-notes/**", "**/temp/**", "**/tmp/**", "**/*.log", "**/*.map", "**/*.lock", "**/*.sqlite",
    "**/*.test.ts", "**/*.spec.ts", "**/backups/**", "**/backup/**", "CLAUDE.md", "AGENTS.md", ".git/**",
]

CODE_DIR_MIN = int(os.environ.get("NOVUS_CODE_DIR_MIN") or 5)
_CODE_EXT = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".py", ".php", ".go", ".rs", ".vue", ".svelte",
             ".java", ".kt")
_ARTEFACTOS = {
    "node_modules", "vendor", "dist", "build", "out", "target", "coverage", "var", "storage", "public", "logs",
    "tmp", "temp", "cache", "venv", ".venv", "env", "__pycache__", ".git", ".next", ".nuxt", ".turbo", ".idea",
    ".vscode", "graphify-out", "releases", "skills-releases", "patches", "screenshots", "maps", "report",
    "announcements", "docs", "doc", "images", "static", "test", "tests", "__tests__", "e2e", "fixtures", "lang",
    "locales", "i18n", "node", "bower_components", "site-packages", "backups", "backup",
}


def ignore_list(proyecto_dir: str | None = None) -> list[str]:
    """Exclusiones efectivas. Fuente ÚNICA para el pack y para el indexador (sync, update, auto-parche).

    Por defecto `DEFAULT_IGNORE`. Cada capa (usuario < workspace/empresa < proyecto) puede, en `[pack]`:
      ignore        = [...]   reemplaza la lista entera desde esa capa
      ignore_extra  = [...]   añade patrones
      ignore_remove = [...]   quita patrones (p. ej. una empresa que sí quiere indexar sus tests)
    `NOVUS_MASTER_IA_IGNORE` en el entorno, si existe, manda entera (compatibilidad)."""
    env = os.environ.get("NOVUS_MASTER_IA_IGNORE")
    if env:
        return [p.strip() for p in env.split(",") if p.strip()]
    lista = list(DEFAULT_IGNORE)
    try:
        import novus_config
        for _nombre, capa in novus_config.capas(proyecto_dir if proyecto_dir is not None else os.getcwd()):
            pk = capa.get("pack") or {}
            if isinstance(pk.get("ignore"), list):
                lista = [str(x) for x in pk["ignore"]]
            lista += [str(x) for x in pk.get("ignore_extra") or [] if str(x) not in lista]
            quitar = {str(x) for x in pk.get("ignore_remove") or []}
            lista = [x for x in lista if x not in quitar]
    except Exception:
        pass
    return list(dict.fromkeys(lista))


def _deps(raiz: str) -> set[str]:
    try:
        pk = json.load(open(os.path.join(raiz, "package.json")))
    except Exception:
        return set()
    out = set()
    for k in ("dependencies", "devDependencies", "peerDependencies"):
        out.update((pk.get(k) or {}).keys())
    return out


def detectar_stack(raiz: str = ".") -> tuple[str, str]:
    """(stack, etiqueta). Marcadores más específicos primero (Next también trae react)."""
    d = _deps(raiz)
    if not d:
        return "", ""
    orden = [
        ("nestjs", "🟢 Estructura: NestJS Detectado", lambda: "@nestjs/core" in d),
        ("nextjs", "▲ Estructura: Next.js Detectado", lambda: "next" in d),
        ("remix", "💿 Estructura: Remix Detectado", lambda: bool(d & {"@remix-run/dev", "@remix-run/node", "@remix-run/react", "@remix-run/serve"})),
        ("react-router", "⚛️ Estructura: React Router 7 Detectado", lambda: bool(d & {"@react-router/dev", "@react-router/node", "@react-router/serve"})),
        ("nuxt", "💚 Estructura: Nuxt Detectado", lambda: "nuxt" in d),
        ("sveltekit", "🧡 Estructura: SvelteKit Detectado", lambda: "@sveltejs/kit" in d),
        ("angular", "🔴 Estructura: Angular Detectado", lambda: "@angular/core" in d),
        ("vue", "💚 Estructura: Vue Detectado", lambda: "vue" in d),
        ("svelte", "🧡 Estructura: Svelte Detectado", lambda: "svelte" in d),
        ("react", "⚛️ Estructura: React (Vite/CRA) Detectado", lambda: bool(d & {"react", "react-dom"})),
        ("express", "🚂 Estructura: Express Detectado", lambda: "express" in d),
        ("fastify", "⚡ Estructura: Fastify Detectado", lambda: "fastify" in d),
    ]
    for st, et, f in orden:
        if f():
            return st, et
    return "node", "🟢 Estructura: Node.js (genérico) Detectado"


def _existe(raiz, *p):
    return os.path.exists(os.path.join(raiz, *p))


def _plantilla(raiz: str, stack: str, etiqueta: str) -> tuple[list[str], str]:
    """Includes de la plantilla del stack y su etiqueta. Mismo orden de decisión que `mix`."""
    inc: list[str] = []
    E = lambda *p: _existe(raiz, *p)  # noqa: E731
    hay_json = any(f.endswith(".json") for f in os.listdir(raiz))
    if any(E(f) for f in ("krakend-flexible-config.tmpl", "krakend.tmpl", "krakend.json", "krakend.yaml")):
        if E("config"): inc.append("config/**/*")
        inc.append("*.tmpl")
        if hay_json: inc.append("*.json")
        if E("Makefile"): inc.append("Makefile")
        if E("docs"): inc.append("docs/**/*")
        return inc, "🕸️ Estructura: API Gateway (KrakenD) Detectado"
    if E("backend") or E("frontend") or E("api"):
        for d_ in ("backend/src", "frontend/src", "api/src", "scripts"):
            if E(d_): inc.append(f"{d_}/**/*")
        return inc, "💎 Estructura: Monorepo Detectado"
    if any(E(f) for f in ("pnpm-workspace.yaml", "turbo.json", "nx.json", "lerna.json")) or (E("apps") and E("packages")):
        for d_ in ("apps", "packages", "libs", "services", "supabase", "scripts"):
            if E(d_): inc.append(f"{d_}/**/*")
        inc.append("package.json")
        return inc, "💎 Estructura: Monorepo (apps/packages) Detectado"
    if E("composer.json") and E("app") and E("routes"):
        inc += ["app/**/*", "routes/**/*", "config/**/*", "database/migrations/**/*"]
        if E("bootstrap"): inc.append("bootstrap/**/*")
        return inc, "🐘 Estructura: Laravel/PHP Detectado"
    if stack == "nestjs":
        inc.append("src/**/*")
        if E("scripts"): inc.append("scripts/**/*")
        if E("nest-cli.json"): inc.append("nest-cli.json")
        inc.append("package.json")
    elif stack in ("remix", "react-router"):
        inc.append("app/**/*")
        for f in ("react-router.config.ts", "remix.config.js", "vite.config.ts"):
            if E(f): inc.append(f)
        inc.append("package.json")
    elif stack == "nextjs":
        for d_ in ("app", "pages", "src", "components", "lib"):
            if E(d_): inc.append(f"{d_}/**/*")
        for f in ("next.config.js", "next.config.mjs"):
            if E(f): inc.append(f)
        inc.append("package.json")
    elif stack == "nuxt":
        for d_ in ("pages", "components", "composables", "server"):
            if E(d_): inc.append(f"{d_}/**/*")
        if E("nuxt.config.ts"): inc.append("nuxt.config.ts")
        inc.append("package.json")
    elif stack == "sveltekit":
        if E("src"): inc.append("src/**/*")
        if E("svelte.config.js"): inc.append("svelte.config.js")
        inc.append("package.json")
    elif stack == "angular":
        if E("src"): inc.append("src/**/*")
        if E("angular.json"): inc.append("angular.json")
        inc.append("package.json")
    elif stack in ("react", "vue", "svelte"):
        for d_ in ("src", "app"):
            if E(d_): inc.append(f"{d_}/**/*")
        for f in ("vite.config.ts", "vite.config.js"):
            if E(f): inc.append(f)
        inc.append("package.json")
    elif stack in ("express", "fastify", "node"):
        for d_ in ("src", "lib", "routes", "scripts"):
            if E(d_): inc.append(f"{d_}/**/*")
        inc.append("package.json")
    elif E("src"):
        inc.append("src/**/*")
        if E("scripts"): inc.append("scripts/**/*")
        return inc, "🟢 Estructura: Node/Generic (src) — sin package.json identificable"
    elif E("config") and E("package.json"):
        inc.append("config/**/*")
        for ext in (".json", ".yaml", ".yml"):
            if any(f.endswith(ext) for f in os.listdir(raiz)): inc.append(f"*{ext}")
        if E("Makefile"): inc.append("Makefile")
        return inc, "🕸️ Estructura: API Gateway/Config-Heavy Detectado"
    return inc, etiqueta


def _contar_codigo(ruta: str, tope: int = 2000) -> int:
    n = 0
    salta = ("node_modules", "dist", "build", "vendor", ".next", "coverage")
    for base, dirs, files in os.walk(ruta):
        dirs[:] = [x for x in dirs if x not in salta]
        for f in files:
            if f.endswith(_CODE_EXT) and ".test." not in f and ".spec." not in f and not f.endswith(".d.ts"):
                n += 1
                if n >= tope:
                    return n
    return n


def _dependencias_vendidas(raiz: str) -> set[str]:
    """Directorios que el propio manifiesto declara dependencia instalada en sitio."""
    norm = lambda u: (u or "").removeprefix("file:").removeprefix("./").strip("/")  # noqa: E731
    out = set()
    try:
        c = json.load(open(os.path.join(raiz, "composer.json")))
        repos = c.get("repositories") or []
        repos = list(repos.values()) if isinstance(repos, dict) else repos
        out |= {norm(r.get("url")) for r in repos if isinstance(r, dict) and r.get("type") == "path"}
    except Exception:
        pass
    try:
        pk = json.load(open(os.path.join(raiz, "package.json")))
        for k in ("dependencies", "devDependencies", "optionalDependencies"):
            out |= {norm(v) for v in (pk.get(k) or {}).values() if isinstance(v, str) and v.startswith("file:")}
    except Exception:
        pass
    return {x for x in out if x}


def _autodetectar(raiz: str, ya: list[str], log) -> list[str]:
    ya_txt = "," + ",".join(ya) + ","
    vendidas = _dependencias_vendidas(raiz)
    out = []
    for name in sorted(os.listdir(raiz)):
        # Las carpetas ocultas (.github, .react-router, .agents) no son código del proyecto.
        if name.startswith(".") or not os.path.isdir(os.path.join(raiz, name)) or name in _ARTEFACTOS:
            continue
        if name in vendidas:
            log(f"   - {name}/ omitido: el manifiesto de la raiz lo declara dependencia")
            continue
        if f",{name}/**/*," in ya_txt:
            continue
        if f",{name}/" in ya_txt:
            for sub in sorted(os.listdir(os.path.join(raiz, name))):
                subp = f"{name}/{sub}"
                if sub.startswith(".") or not os.path.isdir(os.path.join(raiz, subp)) or sub in _ARTEFACTOS \
                        or f",{subp}/" in ya_txt:
                    continue
                n = _contar_codigo(os.path.join(raiz, subp))
                if n >= CODE_DIR_MIN:
                    out.append(f"{subp}/**/*")
                    log(f"   + {subp}/ ({n} ficheros de codigo, hermano de uno ya incluido)")
            continue
        n = _contar_codigo(os.path.join(raiz, name))
        if n >= CODE_DIR_MIN:
            out.append(f"{name}/**/*")
            log(f"   + {name}/ ({n} ficheros de codigo)")
    return out


def _hay_markdown(raiz: str) -> bool:
    for base, dirs, files in os.walk(raiz):
        if base.count(os.sep) - raiz.count(os.sep) > 2:
            dirs[:] = []
            continue
        dirs[:] = [x for x in dirs if x != "node_modules"]
        if any(f.endswith(".md") for f in files):
            return True
    return False


def includes(raiz: str = ".", log=None) -> tuple[list[str], str]:
    """(includes, etiqueta). Lista vacía = el pack entero menos las exclusiones (fallback total)."""
    log = log or print
    stack, etiqueta = detectar_stack(raiz)
    inc, etiqueta = _plantilla(raiz, stack, etiqueta)
    if inc:
        auto = _autodetectar(raiz, inc, log)
        if auto:
            log("🔍 Autodetectados directorios de codigo fuera de la plantilla del stack:")
            inc += auto
        if _hay_markdown(raiz):
            log("📚 Documentacion del proyecto (se indexa como type=documentation):")
            log("   + **/*.md (menos plans/, logs/ y demas descartes)")
            inc += ["**/*.md", "**/*.mdx"]
    return inc, etiqueta


def empaquetar(raiz: str = ".", log=None) -> int:
    """Genera repomix-output.xml. Devuelve el código de salida de repomix (0 = bien)."""
    log = log or print
    log("🔍 Detectando firma tecnológica del proyecto...")
    inc, etiqueta = includes(raiz, log)
    if etiqueta:
        log(etiqueta)
    esperado = os.environ.get("NOVUS_REPOMIX_EXPECTED")
    try:
        ver = subprocess.run(["repomix", "--version"], capture_output=True, text=True).stdout.strip()
    except FileNotFoundError:
        log("❌ repomix no está instalado (npm install -g repomix).")
        return 127
    if esperado and ver != esperado:
        log(f"⚠️  repomix {ver} != esperado {esperado}: verifica con test/test_repomix_contract.py")
    budget = os.environ.get("NOVUS_REPOMIX_TOKEN_BUDGET")
    cmd = ["repomix"] + (["--include", ",".join(inc)] if inc else ["."]) + \
        ["--style", "xml", "--output", "repomix-output.xml", "--ignore", ",".join(ignore_list())] + \
        (["--token-budget", budget] if budget else [])
    log(("📦 Empaquetando lógica vital (Inclusión Forzada): " + ",".join(inc)) if inc else
        "⚠️ Firma desconocida o proyecto vacío. Aplicando Fallback total...")
    p = subprocess.run(cmd, cwd=raiz, capture_output=True, text=True)
    salida = _colapsar_binarios(p.stdout + p.stderr)
    log(salida.rstrip())
    if p.returncode != 0:
        log(f"❌ repomix fallo (rc={p.returncode}). No se indexa un pack a medias.")
        return p.returncode
    if os.path.exists(os.path.join(raiz, "repomix-output.xml")):
        with open(os.path.join(raiz, "repomix-output.xml"), encoding="utf-8", errors="ignore") as f:
            log(f"✅ Pack listo: {sum(1 for _ in f)} líneas.")
    return 0


def _colapsar_binarios(txt: str) -> str:
    out, dentro, n, mostrado = [], False, 0, False
    for l in txt.splitlines():
        if "files detected as binary" in l:
            out.append(l); dentro, n, mostrado = True, 0, False; continue
        if dentro and l.startswith("These files have been excluded"):
            out.append(f"   ... ({n} ficheros binarios en total, excluidos)\n"); dentro = False
        if dentro:
            if re.match(r"^ *\d+\.", l):
                n += 1
                if not mostrado:
                    out.append(l); mostrado = True
            continue
        out.append(l)
    return "\n".join(out)
