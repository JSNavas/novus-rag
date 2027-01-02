"""What goes into each project's pack.

It detects the stack from its manifest (package.json, composer.json, krakend.*), composes the
includes of that template, collects the code directories the template does not name
(content-based autodetection), adds the documentation and applies the exclusions. It is Python so
that it runs the same on anyone's machine and in a CI pipeline.

Scaling to a new stack = one more entry in `_template()`: detection and autodetection keep
working for the rest.

NOTE: every string printed here is deliberately left in Spanish: i18n.py translates it by exact
replacement at print time (this module imports `print_i18n as print`), so changing it would break
the English output.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

from extractors import nextjs_app
from i18n import (
    print_i18n as print,
)

# Default exclusions (generic: they work for any project). Each user, company
# (workspace) or project tunes them in its config: `[pack] ignore_extra / ignore_remove / ignore`.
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
    # Research notes are not business code: they inflated the index (and the
    # embedding bill) of monorepos with notebooks and scratch scripts. A project
    # that DOES want them removes the pattern in `[pack] ignore_remove`.
    "**/research/**",
    # Backtests measure the product; they are not product code. Same rule as
    # research: included only when the project removes the pattern.
    "**/backtest/**", "**/backtests/**",
    # Measured on the already-indexed projects: generated reports, translation
    # catalogues, test snapshots and fixture data were still reaching the pack
    # (28, 94, 15 and 1 files respectively). None is product logic; a project
    # that needs them removes the pattern in `[pack] ignore_remove`.
    "**/reports/**", "**/locales/**", "**/__snapshots__/**", "**/*.snap",
    "**/fixtures/**", "**/fixture/**", "**/datasets/**", "**/dataset/**",
    "**/notebooks/**", "**/coverage/**", "**/.nyc_output/**", "**/seed/**",
    # Example apps and integration fixture suites are not product logic. Measured
    # on the pinned public benchmark repos: nestjs packed 706 sample/ + 518
    # integration/ files, flask 31 examples/, fastify 19 examples/. Re-enable
    # per project with `[pack] ignore_remove` when the repo keeps real code there.
    "**/sample/**", "**/samples/**", "**/examples/**", "**/integration/**",
]

CODE_DIR_MIN = int(os.environ.get("NOVUS_CODE_DIR_MIN") or 5)
_CODE_EXT = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".py", ".php", ".go", ".rs", ".vue", ".svelte",
             ".java", ".kt")
_ARTIFACTS = {
    "node_modules", "vendor", "dist", "build", "out", "target", "coverage", "var", "storage", "public", "logs",
    "tmp", "temp", "cache", "venv", ".venv", "env", "__pycache__", ".git", ".next", ".nuxt", ".turbo", ".idea",
    ".vscode", "graphify-out", "releases", "skills-releases", "patches", "screenshots", "maps", "report",
    "announcements", "docs", "doc", "images", "static", "test", "tests", "__tests__", "e2e", "fixtures", "lang",
    "locales", "i18n", "node", "bower_components", "site-packages", "backups", "backup",
}


_CODE_SOURCE_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".py", ".php",
                     ".go", ".rs", ".vue", ".svelte", ".java", ".kt")
# Runtime-sounding names that can also be real source modules
# (`src/shared/services/log/enums/...`). The on-disk content decides.
_AMBIGUOUS_RUNTIME_DIRS = ("log", "logs", "tmp", "temp")
# JS/TS extensions the indexer parses (index_project.LANG_MAP). Kept local:
# index_project imports novus_pack, so importing it here would be circular, and
# _CODE_SOURCE_EXTS is broader (.py/.php/.go/...) and misses .mts/.cts.
_ROOT_SOURCE_EXTS = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")
# Root source files are stored as exact includes, not globs: `_match_glob` matches a
# bare name at every level, and glob chars in a real filename would be read as syntax.
_ROOT_EXACT = "@root:"
_SOURCE_DIR_CACHE: dict[str, bool] = {}


# A service worker is real application logic (background sync, push, cache),
# not a static asset. `public/**` is excluded as a bundle directory, but these
# files must stay queryable: on an indexed app their absence made the RAG declare
# a false GAP and blame the app for a consumer that did exist.
SERVICE_WORKER_FILES = frozenset({
    "sw.js", "sw.ts", "service-worker.js", "service-worker.ts",
    "service_worker.js", "service_worker.ts", "firebase-messaging-sw.js",
})


def is_service_worker(path: str) -> bool:
    return os.path.basename((path or "").replace("\\", "/")) in SERVICE_WORKER_FILES


def has_service_worker(dir_path: str) -> bool:
    try:
        return any(name in SERVICE_WORKER_FILES for name in os.listdir(dir_path))
    except OSError:
        return False


def _dir_has_code_source(path: str) -> bool:
    """True when `path` holds real code, not only compiled bundles.

    `build/` is usually an artifact directory, but in monorepos it is also a
    package name with source (e.g. `build/src/*.ts`). Skipping it blindly lost
    code. Bounded walk (depth 2) and cached, so the walkers pay it once.
    """
    if not path or not os.path.isdir(path):
        return False
    key = os.path.abspath(path)
    if key in _SOURCE_DIR_CACHE:
        return _SOURCE_DIR_CACHE[key]
    found = False
    project_root = os.path.dirname(key)
    python_build = os.path.basename(key) == "build" and any(
        os.path.isfile(os.path.join(project_root, name))
        for name in ("pyproject.toml", "setup.py", "setup.cfg"))
    base_depth = key.rstrip(os.sep).count(os.sep)
    try:
        for root, dirs, files in os.walk(key):
            if python_build and root == key:
                dirs[:] = [d for d in dirs if d != "lib" and not d.startswith("lib.")]
            depth = root.rstrip(os.sep).count(os.sep) - base_depth
            if depth >= 2:
                dirs[:] = []
            if any(p in ("node_modules", "vendor", ".git") for p in root.split(os.sep)):
                continue
            for fname in files:
                low = fname.lower()
                if low.endswith(_CODE_SOURCE_EXTS) and ".min." not in low and ".bundle." not in low:
                    found = True
                    break
            if found:
                break
    except OSError:
        found = False
    _SOURCE_DIR_CACHE[key] = found
    return found


def _strip_source_runtime_dirs(rel: str, root: str, is_dir: bool = False) -> str:
    """`rel` without directory segments that are source despite a runtime-like
    name. Used only for ignore-glob matching; includes and gitignore keep the
    real path."""
    parts = rel.split("/")
    last = len(parts) if is_dir else len(parts) - 1
    out = []
    for i, part in enumerate(parts):
        if i < last and part in _AMBIGUOUS_RUNTIME_DIRS:
            rel_dir = "/".join(parts[:i + 1])
            if _dir_has_code_source(os.path.join(root, rel_dir)):
                continue
        out.append(part)
    return "/".join(out)


def ignore_list(proyecto_dir: str | None = None) -> list[str]:
    """Effective exclusions. The SINGLE source for the pack and for the indexer (sync, update, auto-patch).

    `DEFAULT_IGNORE` by default. Each layer (user < workspace/company < project) can, in `[pack]`:
      ignore        = [...]   replaces the whole list from that layer on
      ignore_extra  = [...]   adds patterns
      ignore_remove = [...]   removes patterns (e.g. a company that does want its tests indexed)
    `NOVUS_MASTER_IA_IGNORE` in the environment, when present, wins whole (compatibility).

    NOTE: the argument name `proyecto_dir` is part of the public signature used elsewhere."""
    env = os.environ.get("NOVUS_MASTER_IA_IGNORE")
    if env:
        return [p.strip() for p in env.split(",") if p.strip()]
    patterns = list(DEFAULT_IGNORE)
    try:
        import novus_config
        for _name, layer in novus_config.layers(proyecto_dir if proyecto_dir is not None else os.getcwd()):
            pk = layer.get("pack") or {}
            if isinstance(pk.get("ignore"), list):
                patterns = [str(x) for x in pk["ignore"]]
            patterns += [str(x) for x in pk.get("ignore_extra") or [] if str(x) not in patterns]
            if isinstance(pk.get("ignore_remove"), list):
                patterns = [x for x in patterns if x not in {str(y) for y in pk["ignore_remove"]}]
            # `[index] exclude` is the indexing-side knob: noise dirs that must
            # not be walked. It ADDS to the pack list; `ignore_remove` still wins.
            idx = layer.get("index") or {}
            if isinstance(idx.get("exclude"), list):
                patterns += [str(x) for x in idx["exclude"] if str(x) not in patterns]
    except (OSError, ValueError) as exc:
        print(f"⚠️ [pack] could not read the config layers: {exc}", file=sys.stderr)
    # A `build/` directory that holds SOURCE is not an artifact: generated
    # monorepos and apps with a `build` package keep real code there. Only
    # drop the bare pattern when the directory actually has code sources.
    root = proyecto_dir if proyecto_dir is not None else os.getcwd()
    if any(os.path.isfile(os.path.join(root, name))
           for name in ("pyproject.toml", "setup.py", "setup.cfg")):
        patterns += ["build/lib/**", "build/lib.*/**"]
    if _dir_has_code_source(os.path.join(root, "build")):
        patterns = [p for p in patterns if p not in ("**/build/**", "build/**")]
    return list(dict.fromkeys(patterns))


def get_removed_ignores(proyecto_dir: str | None = None) -> set[str]:
    """The patterns the layers REMOVED from ignore (`[pack] ignore_remove`).
    should_ignore honors them: the pack is the single source, and if the project said
    that `static` is its own code, the indexer cannot re-ignore it on its own."""
    removed: set[str] = set()
    try:
        import novus_config
        for _name, layer in novus_config.layers(proyecto_dir if proyecto_dir is not None else os.getcwd()):
            pk = layer.get("pack") or {}
            if isinstance(pk.get("ignore_remove"), list):
                removed.update(str(x) for x in pk["ignore_remove"])
    except (OSError, ValueError) as exc:
        print(f"⚠️ [pack] could not read the config layers (ignore_remove): {exc}", file=sys.stderr)
    return removed


def _deps(root: str) -> set[str]:
    try:
        with open(os.path.join(root, "package.json")) as f:
            pk = json.load(f)
    except (OSError, ValueError):
        return set()
    out = set()
    for k in ("dependencies", "devDependencies", "peerDependencies"):
        out.update((pk.get(k) or {}).keys())
    return out

def _is_gin_project(root):
    go_mod = os.path.join(root, "go.mod")

    try:
        with open(go_mod, encoding="utf-8") as f:
            return "github.com/gin-gonic/gin" in f.read()
    except OSError:
        return False


def detect_stack(root: str = ".") -> tuple[str, str]:
    """(stack, label). Most specific markers first (Next also brings react)."""
    if _is_gin_project(root):
        return "go", "Go (Gin) project detected"

    d = _deps(root)
    if "@nestjs/core" in d:
        return "nestjs", "🟢 Estructura: NestJS Detectado"
    if "next" in d or nextjs_app.has_config(root):
        stack = nextjs_app.router_stack(root)
        label = "▲ Estructura: Next.js Detectado"
        return stack, label + (" (App Router)" if stack == "nextjs-app" else "")
    if not d:
        return "", ""
    markers = [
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
    for st, label, f in markers:
        if f():
            return st, label
    return "node", "🟢 Estructura: Node.js (genérico) Detectado"


def _exists(root, *p):
    return os.path.exists(os.path.join(root, *p))


def _template(root: str, stack: str, label: str) -> tuple[list[str], str]:
    """Includes of the stack template and its label. Same decision order as the old `mix`."""
    inc: list[str] = []
    E = lambda *p: _exists(root, *p)
    has_json = any(f.endswith(".json") for f in os.listdir(root))
    if any(E(f) for f in ("krakend-flexible-config.tmpl", "krakend.tmpl", "krakend.json", "krakend.yaml")):
        if E("config"): inc.append("config/**/*")
        inc.append("*.tmpl")
        if has_json: inc.append("*.json")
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
    if E("composer.json") and E("src") and E("config") and E("templates"):
        # Symfony: routes, DI and Twig views live here, not in src. Without them
        # the RAG sees entities/services but not the wiring that exposes them.
        inc += ["src/**/*", "config/**/*", "templates/**/*", "composer.json"]
        if E("translations"): inc.append("translations/**/*")
        if E("assets"): inc.append("assets/**/*")
        return inc, "🐘 Estructura: Symfony Detectado"
    if not stack and any(E(f) for f in
                         ("pyproject.toml", "requirements.txt", "setup.py", "setup.cfg")):
        inc += ["**/*.py", "pyproject.toml", "requirements.txt", "setup.py", "setup.cfg"]
        for d_ in ("docs", "extractors", "scripts"):
            if E(d_): inc.append(f"{d_}/**/*")
        return inc, "🐍 Estructura: Python Detectado"
    if stack == "nestjs":
        inc.append("src/**/*")
        if E("scripts"): inc.append("scripts/**/*")
        if E("nest-cli.json"): inc.append("nest-cli.json")
        inc.append("package.json")
    elif stack == "go":
         inc.extend(["*.go", "go.mod", "go.sum"])

         if E("cmd"):
             inc.append("cmd/**/*")

         if E("internal"):
             inc.append("internal/**/*")

         if E("pkg"):
             inc.append("pkg/**/*")

         if E("api"):
             inc.append("api/**/*")
    elif stack in ("remix", "react-router"):
        inc.append("app/**/*")
        for f in ("react-router.config.ts", "remix.config.js", "vite.config.ts"):
            if E(f): inc.append(f)
        inc.append("package.json")
    elif stack in ("nextjs", "nextjs-app"):
        for d_ in ("app", "pages", "src", "components", "lib"):
            if E(d_): inc.append(f"{d_}/**/*")
        for f in nextjs_app.CONFIG_FILES:
            if E(f): inc.append(f)
        if stack == "nextjs-app":
            for f in ("middleware.ts", "middleware.js", "proxy.ts", "proxy.js"):
                if E(f): inc.append(f)
        if E("package.json"): inc.append("package.json")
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
        # A Node entry point often sits at the repo root (`server.js`, `index.ts`).
        # Naming only subdirectories left it out of the pack and the indexer never
        # saw it. Add the real files as exact root names: dotfiles and symlinks stay
        # out, and a same-named file in an unrelated folder must not ride along.
        for name in sorted(os.listdir(root)):
            full = os.path.join(root, name)
            if name.startswith(".") or os.path.islink(full) or not os.path.isfile(full):
                continue
            if name.endswith(_ROOT_SOURCE_EXTS):
                inc.append(_ROOT_EXACT + name)
        inc.append("package.json")
    elif E("src"):
        inc.append("src/**/*")
        if E("scripts"): inc.append("scripts/**/*")
        return inc, "🟢 Estructura: Node/Generic (src) — sin package.json identificable"
    elif E("config") and E("package.json"):
        inc.append("config/**/*")
        for ext in (".json", ".yaml", ".yml"):
            if any(f.endswith(ext) for f in os.listdir(root)): inc.append(f"*{ext}")
        if E("Makefile"): inc.append("Makefile")
        return inc, "🕸️ Estructura: API Gateway/Config-Heavy Detectado"
    return inc, label




def _count_code(path: str, cap: int = 2000) -> int:
    n = 0
    skip = ("node_modules", "dist", "build", "vendor", ".next", "coverage")
    for base, dirs, files in os.walk(path):
        dirs[:] = [x for x in dirs if x not in skip]
        for f in files:
            if f.endswith(_CODE_EXT) and ".test." not in f and ".spec." not in f and not f.endswith(".d.ts"):
                n += 1
                if n >= cap:
                    return n
    return n


def _vendored_deps(root: str) -> set[str]:
    """Directories the manifest itself declares as a dependency installed in place."""
    norm = lambda u: (u or "").removeprefix("file:").removeprefix("./").strip("/")
    out = set()
    try:
        with open(os.path.join(root, "composer.json")) as f:
            c = json.load(f)
        repos = c.get("repositories") or []
        repos = list(repos.values()) if isinstance(repos, dict) else repos
        out |= {norm(r.get("url")) for r in repos if isinstance(r, dict) and r.get("type") == "path"}
    except FileNotFoundError:
        pass  # no composer.json (non-PHP projects): no vendored dependencies
    except (OSError, ValueError) as exc:
        print(f"⚠️ [pack] unreadable composer.json: {exc}", file=sys.stderr)
    try:
        with open(os.path.join(root, "package.json")) as f:
            pk = json.load(f)
        for k in ("dependencies", "devDependencies", "optionalDependencies"):
            out |= {norm(v) for v in (pk.get(k) or {}).values() if isinstance(v, str) and v.startswith("file:")}
    except FileNotFoundError:
        pass  # no package.json (non-Node projects): no vendored dependencies
    except (OSError, ValueError) as exc:
        print(f"⚠️ [pack] unreadable package.json: {exc}", file=sys.stderr)
    return {x for x in out if x}


def _autodetect(root: str, already: list[str], log) -> list[str]:
    already_txt = "," + ",".join(already) + ","
    vendored = _vendored_deps(root)
    out = []
    for name in sorted(os.listdir(root)):
        # Hidden folders (.github, .react-router, .agents) are not project code.
        if name.startswith(".") or not os.path.isdir(os.path.join(root, name)) or name in _ARTIFACTS:
            continue
        if name in vendored:
            log(f"   - {name}/ omitido: el manifiesto de la raiz lo declara dependencia")
            continue
        if f",{name}/**/*," in already_txt:
            continue
        if f",{name}/" in already_txt:
            for sub in sorted(os.listdir(os.path.join(root, name))):
                subp = f"{name}/{sub}"
                if sub.startswith(".") or not os.path.isdir(os.path.join(root, subp)) or sub in _ARTIFACTS \
                        or f",{subp}/" in already_txt:
                    continue
                n = _count_code(os.path.join(root, subp))
                if n >= CODE_DIR_MIN:
                    out.append(f"{subp}/**/*")
                    log(f"   + {subp}/ ({n} ficheros de codigo, hermano de uno ya incluido)")
            continue
        n = _count_code(os.path.join(root, name))
        if n >= CODE_DIR_MIN:
            out.append(f"{name}/**/*")
            log(f"   + {name}/ ({n} ficheros de codigo)")
    return out


def _has_markdown(root: str) -> bool:
    for base, dirs, files in os.walk(root):
        if base.count(os.sep) - root.count(os.sep) > 2:
            dirs[:] = []
            continue
        dirs[:] = [x for x in dirs if x != "node_modules"]
        if any(f.endswith(".md") for f in files):
            return True
    return False


# Folders where a project defines its tables, wherever its stack template does not reach.
_SCHEMA_FOLDERS = ("migrations", "db/migrations", "database/migrations", "database/schema", "prisma", "sql", "schema")


def includes(raiz: str = ".", log=None) -> tuple[list[str], str]:
    """(includes, label). Empty list = the whole pack minus the exclusions (total fallback).

    NOTE: the `raiz` argument keeps its Spanish name because callers use it positionally and it is
    documented; the strings passed to `log` are translated by i18n.py and stay in Spanish.
    """
    log = log or print
    stack, label = detect_stack(raiz)
    inc, label = _template(raiz, stack, label)
    if inc:
        auto = _autodetect(raiz, inc, log)
        if auto:
            log("🔍 Autodetectados directorios de codigo fuera de la plantilla del stack:")
            inc += auto
        schema = [f"{d}/**/*" for d in _SCHEMA_FOLDERS if _exists(raiz, d) and f"{d}/**/*" not in inc]
        if schema:
            # Tables are defined there (SQL migrations, Prisma schema): without them the
            # agent does not know how this project creates or alters a table.
            log("🗄️ Esquema y migraciones fuera de la plantilla del stack:")
            for e in schema:
                log(f"   + {e}")
            inc += schema
        if _has_markdown(raiz):
            log("📚 Documentación del proyecto (se indexa como type=documentation):")
            log("   + **/*.md (menos plans/, logs/ y demás descartes)")
            inc += ["**/*.md", "**/*.mdx"]
    return inc, label


def empaquetar(raiz: str = ".", log=None) -> int:
    """Builds repomix-output.xml. Returns repomix's exit code (0 = fine).

    NOTE: Spanish name kept: novus_cli.py and test/test_status_indexing_level.py call it.
    """
    log = log or print
    log("🔍 Detectando firma tecnológica del proyecto...")
    inc, label = includes(raiz, log)
    if label:
        log(label)
    # repomix takes plain patterns; the exact-root marker is internal to pack_files.
    inc_repomix = [p.removeprefix(_ROOT_EXACT) for p in inc]
    expected = os.environ.get("NOVUS_REPOMIX_EXPECTED")
    try:
        ver = subprocess.run(["repomix", "--version"], capture_output=True, text=True, check=False).stdout.strip()
    except FileNotFoundError:
        log("❌ repomix no está instalado (npm install -g repomix).")
        return 127
    if expected and ver != expected:
        log(f"⚠️  repomix {ver} != esperado {expected}: verifica con test/test_repomix_contract.py")
    budget = os.environ.get("NOVUS_REPOMIX_TOKEN_BUDGET")
    cmd = ["repomix"] + (["--include", ",".join(inc_repomix)] if inc else ["."]) + \
        ["--style", "xml", "--output", "repomix-output.xml", "--ignore", ",".join(ignore_list())] + \
        (["--token-budget", budget] if budget else [])
    log(("📦 Empaquetando lógica vital (Inclusión Forzada): " + ",".join(inc_repomix)) if inc else
        "⚠️ Sin plantilla de stack conocida; empaquetando todo el repo con exclusiones...")
    p = subprocess.run(cmd, cwd=raiz, capture_output=True, text=True, check=False)
    output = _collapse_binaries(p.stdout + p.stderr)
    if p.returncode != 0:
        # Repomix's success output is a banner, a config probe and a token
        # report: noise for the CLI user. Detail only when it actually fails.
        log(output.rstrip())
        log(f"❌ repomix fallo (rc={p.returncode}). No se indexa un pack a medias.")
        return p.returncode
    if os.path.exists(os.path.join(raiz, "repomix-output.xml")):
        with open(os.path.join(raiz, "repomix-output.xml"), encoding="utf-8", errors="ignore") as f:
            log(f"✅ Pack listo: {sum(1 for _ in f)} líneas.")
    return 0


def _collapse_binaries(txt: str) -> str:
    out, inside, n, shown = [], False, 0, False
    for line in txt.splitlines():
        if "files detected as binary" in line:
            out.append(line); inside, n, shown = True, 0, False; continue
        if inside and line.startswith("These files have been excluded"):
            out.append(f"   ... ({n} ficheros binarios en total, excluidos)\n"); inside = False
        if inside:
            if re.match(r"^ *\d+\.", line):
                n += 1
                if not shown:
                    out.append(line); shown = True
            continue
        out.append(line)
    return "\n".join(out)


# ── Native packer (P5-A): returns [(path, content)] without going through repomix ──
# Replaces the `empaquetar()` -> repomix-output.xml -> parse_repomix_xml() chain.
# It honors: per-stack includes (includes()), ignore_list(), .gitignore, repomix
# defaults, binaries, symlinks and encodings. Path order replicates repomix's
# sortPaths (directories before files, case-insensitive).

REPOMIX_DEFAULT_IGNORE = [
    '.git/**', '.hg/**', '.hgignore', '.svn/**', '**/node_modules/**',
    '**/bower_components/**', '**/jspm_packages/**', 'vendor/**', '**/.bundle/**',
    '**/.gradle/**', 'target/**', 'logs/**', '**/*.log', '**/npm-debug.log*',
    '**/yarn-debug.log*', '**/yarn-error.log*', 'pids/**', '*.pid', '*.seed',
    '*.pid.lock', 'lib-cov/**', 'coverage/**', '.nyc_output/**', '.grunt/**',
    '.lock-wscript', 'build/Release/**', 'typings/**', '**/.npm/**', '.eslintcache',
    '.rollup.cache/**', '.webpack.cache/**', '.parcel-cache/**', '.sass-cache/**',
    '*.cache', '.node_repl_history', '*.tgz', '**/.yarn/**', '**/.yarn-integrity',
    '.env', '.next/**', '.nuxt/**', '.vuepress/dist/**', '.serverless/**',
    '.fusebox/**', '.dynamodb/**', 'dist/**', '**/.DS_Store', '**/Thumbs.db',
    '.idea/**', '.vscode/**', '**/*.swp', '**/*.swo', '**/*.swn', '**/*.bak',
    'build/**', 'out/**', 'tmp/**', 'temp/**', '**/repomix-output.*',
    '**/repopack-output.*', '**/package-lock.json', '**/yarn-error.log',
    '**/yarn.lock', '**/pnpm-lock.yaml', '**/bun.lockb', '**/bun.lock',
    '**/__pycache__/**', '**/*.py[cod]', 'venv/**', '**/venv/**', '**/.venv/**',
    '**/.pytest_cache/**', '**/.mypy_cache/**', '**/.ipynb_checkpoints/**',
    'Pipfile.lock', 'poetry.lock', 'uv.lock', 'Cargo.lock', 'Cargo.toml.orig',
    'target/**', '**/*.min.js', '**/*.min.css', '**/*.map', '**/*.gz', '**/*.zip',
    '**/*.tar', '**/*.tgz', '**/*.rar', '**/*.7z', '**/*.exe', '**/*.dll',
    '**/*.so', '**/*.dylib', '**/*.bin', '**/*.o', '**/*.a', '**/*.class',
    '**/*.jar', '**/*.war', '**/*.ear', '**/*.pyc', '**/*.pyo', '**/*.pyd',
]


def _is_binary_file(path: str) -> bool:
    """Replicates isbinaryfile (repomix) with MAX_BYTES=512."""
    try:
        with open(path, "rb") as f:
            buf = f.read(512 + 3)
    except OSError:
        return True
    n = len(buf)
    if n == 0:
        return False
    total = min(n, 512 + 3)
    scan = min(total, 512)
    # BOMs -> text
    if n >= 3 and buf[0] == 0xEF and buf[1] == 0xBB and buf[2] == 0xBF:
        return False
    if n >= 4 and buf[0] == 0x00 and buf[1] == 0x00 and buf[2] == 0xFE and buf[3] == 0xFF:
        return False
    if n >= 4 and buf[0] == 0xFF and buf[1] == 0xFE and buf[2] == 0x00 and buf[3] == 0x00:
        return False
    if n >= 4 and buf[0] == 0x84 and buf[1] == 0x31 and buf[2] == 0x95 and buf[3] == 0x33:
        return False
    if total >= 5 and buf[:5] == b"%PDF-":
        return True
    if n >= 2 and buf[0] == 0xFE and buf[1] == 0xFF:
        return False
    if n >= 2 and buf[0] == 0xFF and buf[1] == 0xFE:
        return False
    suspicious = 0
    i = 0
    while i < scan:
        b = buf[i]
        if b == 0:
            return True
        if (b < 7 or b > 14) and (b < 32 or b > 127):
            adv = 0
            if 0xC0 <= b <= 0xDF and i + 1 < total:
                if 0x80 <= buf[i + 1] <= 0xBF:
                    adv = 1
            elif 0xE0 <= b <= 0xEF and i + 2 < total:
                if 0x80 <= buf[i + 1] <= 0xBF and 0x80 <= buf[i + 2] <= 0xBF:
                    adv = 2
            elif (0xF0 <= b <= 0xF7 and i + 3 < total
                    and 0x80 <= buf[i + 1] <= 0xBF and 0x80 <= buf[i + 2] <= 0xBF
                    and 0x80 <= buf[i + 3] <= 0xBF):
                adv = 3
            if adv:
                i += adv + 1
                continue
            suspicious += 1
            if i >= 32 and (suspicious * 100) / scan > 10:
                return True
        i += 1
    return (suspicious * 100) / scan > 10


def _glob_to_regex(pattern: str, match_base: bool = False):
    """Converts a glob (with **, *, ?, []) to a regex. match_base=True lets a
    pattern without '/' match the basename at any level."""
    p = pattern.rstrip("/")
    if match_base and "/" not in p.lstrip("!"):
        p2 = p
    else:
        p2 = p
    # negation handling done by caller; here assume plain
    regex = "^"
    if match_base and "/" not in p.lstrip("!").rstrip("/"):
        regex += "(?:.*/)?"
    i = 0
    n = len(p2)
    while i < n:
        c = p2[i]
        if c == "*":
            if i + 1 < n and p2[i + 1] == "*":
                if i + 2 < n and p2[i + 2] == "/":
                    regex += "(?:.*/)?"
                    i += 3
                    continue
                else:
                    regex += ".*"
                    i += 2
                    continue
            else:
                regex += "[^/]*"
                i += 1
                continue
        elif c == "?":
            regex += "[^/]"
            i += 1
        elif c == "[":
            j = p2.find("]", i)
            if j == -1:
                regex += re.escape(c)
                i += 1
            else:
                regex += p2[i:j + 1]
                i = j + 1
        else:
            regex += re.escape(c)
            i += 1
    regex += "$"
    return re.compile(regex)


def _match_glob(path: str, pattern: str) -> bool:
    """True when `path` (posix) matches the glob pattern."""
    if not pattern:
        return False
    neg = pattern.startswith("!")
    pat = pattern[1:] if neg else pattern
    pat = pat.strip()
    if not pat:
        return False
    rx = _glob_to_regex(pat, match_base=True)
    res = bool(rx.match(path))
    return (not res) if neg else res


def _inc_matches(path: str, inc: list[str]) -> bool:
    """Include check: '@root:' entries are exact root filenames, never globs."""
    for pat in inc:
        if pat.startswith(_ROOT_EXACT):
            if "/" not in path and path == pat[len(_ROOT_EXACT):]:
                return True
        elif _match_glob(path, pat):
            return True
    return False


def _collect_gitignore(root: str):
    """List of (relative base, pattern list) for every .gitignore in the tree."""
    out = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        if ".gitignore" in filenames:
            base = os.path.relpath(dirpath, root)
            base = "" if base == "." else base.replace(os.sep, "/")
            try:
                with open(os.path.join(dirpath, ".gitignore"), "r", encoding="utf-8", errors="ignore") as f:
                    lines = f.read().splitlines()
            except OSError:
                lines = []
            pats = []
            for ln in lines:
                s = ln.strip()
                if not s or s.startswith("#"):
                    continue
                pats.append(s)
            out.append((base, pats))
    return out


def _gitignore_ignored(relpath: str, gitignores, is_dir: bool) -> bool:
    """Applies .gitignore patterns with basic semantics (negation included)."""
    ignored = False
    # sort by base depth (root first)
    ordered = sorted(gitignores, key=lambda x: (x[0].count("/"), x[0]))
    for base, pats in ordered:
        # only applies when base is an ancestor of (or equal to) relpath
        if base and not (relpath == base or relpath.startswith(base + "/")):
            continue
        # path relative to the gitignore's base
        if base:
            rel_to_base = relpath[len(base) + 1:] if relpath.startswith(base + "/") else relpath
        else:
            rel_to_base = relpath
        if not rel_to_base:
            continue
        for pat in pats:
            neg = pat.startswith("!")
            p = pat[1:].strip() if neg else pat.strip()
            if not p:
                continue
            dir_only = p.endswith("/")
            p = p.rstrip("/")
            # anchoring: if the pattern contains '/' (besides the trailing one) it is relative to the base
            anchored = "/" in p
            # convert to regex
            # match_base: when not anchored, it can match at any level of rel_to_base
            if anchored:
                target = rel_to_base
                match_base_local = False
            else:
                target = rel_to_base
                match_base_local = True
            if dir_only and not is_dir:
                # a directory pattern does not apply to files, but files inside it
                # are already filtered by the directory; here we only mark directories
                # For files, the dir_only rule is ignored (it does not apply directly)
                pass
            rx = _glob_to_regex(p, match_base=match_base_local)
            if rx.match(target):
                if dir_only and not is_dir:
                    # do not mark the file directly; the directory is already pruned
                    continue
                ignored = (not neg)
    return ignored


def _sort_paths(paths):
    """Replicates repomix's sortPaths."""
    def parts(p):
        return p.replace("\\", "/").split("/")
    decorated = [(p, parts(p)) for p in paths]

    def cmp(a, b):
        pa, pb = a[1], b[1]
        for i in range(min(len(pa), len(pb))):
            if pa[i] != pb[i]:
                is_last_a = (i == len(pa) - 1)
                is_last_b = (i == len(pb) - 1)
                if (not is_last_a) and is_last_b:
                    return -1
                if is_last_a and (not is_last_b):
                    return 1
                la, lb = pa[i].lower(), pb[i].lower()
                if la < lb:
                    return -1
                if la > lb:
                    return 1
                return 0
        return len(pa) - len(pb)

    import functools
    decorated.sort(key=functools.cmp_to_key(lambda x, y: cmp(x, y)))
    return [d[0] for d in decorated]


def pack_files(raiz: str = ".", log=None) -> list:
    """Native packer: returns [(relative posix path, content)] of the repo, without building XML.

    It honors per-stack includes (novus_pack.includes), ignore_list(), repomix
    defaults, .gitignore, binaries, symlinks and encodings. It sorts like repomix.

    NOTE: the `raiz` argument keeps its Spanish name because index_project.py calls it and the
    aliases below are public.
    """
    if log is None:
        log = lambda *a, **k: None
    root = os.path.abspath(raiz)
    inc, _label = includes(root, log=log)
    if not inc:
        inc = ["**/*"]
    defaults = list(REPOMIX_DEFAULT_IGNORE)
    if _dir_has_code_source(os.path.join(root, "build")):
        defaults = [p for p in defaults if p not in ("build/**", "**/build/**")]
    ig_list = defaults + list(ignore_list(root))
    gitignores = _collect_gitignore(root)

    # Candidates
    collected = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
        # prune ignored directories / symlinks
        new_dirs = []
        for d in sorted(dirnames):
            full = os.path.join(dirpath, d)
            if os.path.islink(full):
                continue
            rel = (rel_dir + "/" + d) if rel_dir else d
            # ignore check for dir
            ignored_dir = False
            rel_ignore = _strip_source_runtime_dirs(rel, root, is_dir=True)
            for pat in ig_list:
                if _match_glob(rel_ignore, pat):
                    ignored_dir = True
                    break
            if not ignored_dir and _gitignore_ignored(rel, gitignores, True):
                ignored_dir = True
            if ignored_dir and not (d == "public" and has_service_worker(full)):
                continue
            new_dirs.append(d)
        dirnames[:] = new_dirs

        for fn in filenames:
            full = os.path.join(dirpath, fn)
            if os.path.islink(full):
                continue
            rel = (rel_dir + "/" + fn) if rel_dir else fn
            rel_posix = rel.replace(os.sep, "/")
            # include check — a service worker is application logic even when
            # the stack's include pattern only names `src/**`.
            if not _inc_matches(rel_posix, inc) and not is_service_worker(rel_posix):
                continue
            # ignore globs
            ignored = False
            rel_ignore = _strip_source_runtime_dirs(rel_posix, root)
            for pat in ig_list:
                if _match_glob(rel_ignore, pat):
                    ignored = True
                    break
            if ignored and not is_service_worker(rel_posix):
                continue
            # gitignore
            if _gitignore_ignored(rel_posix, gitignores, False):
                continue
            # binary
            if _is_binary_file(full):
                continue
            # read content
            try:
                with open(full, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
            except OSError:
                continue
            if not content.endswith("\n"):
                content = content + "\n"
            collected.append((rel_posix, content))

    # sort paths
    ordered_paths = _sort_paths([c[0] for c in collected])
    path_to_content = {c[0]: c[1] for c in collected}
    return [(p, path_to_content[p]) for p in ordered_paths]


# Aliases for compatibility with possible names used by tests / callers
native_pack = pack_files
pack_native = pack_files
collect_files = pack_files
read_pack = pack_files
pack_repo = pack_files
