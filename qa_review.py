"""Checks review_change runs on top of the project's measured rules.

Three families, each finding anchored at `path:line` so review_change keeps only the lines that
changed (old code nobody touched is not the agent's to fix):

  A. Hygiene: keys in the code, a committed `.env`, an environment variable read in code but
     missing from the project's `.env.example`, a branch whose prefix the project does not use.
  B. Security: SQL built by pasting values in, TLS checks turned off, `eval` / `new Function`,
     raw HTML into the page, shell commands built from variables.
  C. Operations: debug leftovers (`debugger`, a focused test), a schema change outside the
     project's migrations, a hard-coded localhost address in application code.

Nothing here is tied to one project: what a project uses (migrations folder, env example, branch
prefixes) is read from the repo itself.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

_CODE = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".py", ".php", ".go", ".rb", ".java", ".kt", ".vue")
_TESTS = re.compile(r"(\.(spec|test|stories|e2e)\.|/tests?/|/e2e/|__tests__/|/storybook/|/fixtures?/|test_\w+\.py$)")
_CONFIG = re.compile(r"(\.config\.|/config/|vite\.config|docker|\.env|settings\.py$|\.ya?ml$|\.json$)")

# A. Keys: the shapes providers use, or a key-like name assigned a long literal.
_SECRET = [
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "una clave de AWS"),
    (re.compile(r"\b(sk|rk)[-_](live|test|proj)?[-_]?[A-Za-z0-9]{20,}\b"), "una clave de API"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"), "un token de GitHub"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"), "un token de Slack"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----(?:\\n|\s)*[A-Za-z0-9+/=]{40,}"), "una clave privada"),
    (re.compile(r"(?i)\b(api[_-]?key|secret|password|passwd|token|auth[_-]?key)\b\s*[:=]\s*['\"][^'\"\s]{12,}['\"]"),
     "un secreto escrito en el código"),
]
_ENV_READ = [
    re.compile(r"process\.env\.([A-Z][A-Z0-9_]{2,})"),
    re.compile(r"process\.env\[['\"]([A-Z][A-Z0-9_]{2,})['\"]\]"),
    re.compile(r"import\.meta\.env\.([A-Z][A-Z0-9_]{2,})"),
    re.compile(r"os\.(?:environ\.get|getenv)\(\s*['\"]([A-Z][A-Z0-9_]{2,})['\"]"),
    re.compile(r"os\.environ\[['\"]([A-Z][A-Z0-9_]{2,})['\"]\]"),
    re.compile(r"\benv\(\s*['\"]([A-Z][A-Z0-9_]{2,})['\"]"),
]
_ENV_BUILTIN = {"NODE_ENV", "HOME", "PATH", "PWD", "USER", "SHELL", "TZ", "LANG", "CI", "PORT", "DEBUG",
                "VITE_USER_NODE_ENV", "DEV", "PROD", "MODE", "SSR", "BASE_URL"}

# B. Security.
_SQL_WORD = re.compile(r"(?i)\b(select\s+[\w*.,\s()]+?\s+from\s+\w|insert\s+into\s+\w|update\s+\w+\s+set\s|delete\s+from\s+\w)")
_SQL_PASTE = [
    re.compile(r"(?<![\w.`])`[^`]*\b(?i:select|insert|update|delete|where)\b[^`]*\$\{(?!\s*(placeholders|cols|columns|campos)\b)[^}]+\}[^`]*`"),
    re.compile(r"(?i)\"\s*(select|insert|update|delete)\b[^\"]*\"\s*\+\s*\w"),
    re.compile(r"(?i)'\s*(select|insert|update|delete)\b[^']*'\s*\+\s*\w"),
    re.compile(r"(?i)\bf(['\"])[^'\"]*\b(select|insert|update|delete|where)\b[^'\"]*\{[^}]+\}"),
    re.compile(r"(?i)(['\"])[^'\"]*\b(select|insert|update|delete|where)\b[^'\"]*\1\s*%\s*\(?\w"),
]
_TLS_OFF = re.compile(r"rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED\s*=\s*['\"]?0|verify\s*=\s*False|"
                      r"CURLOPT_SSL_VERIFYPEER\s*,\s*(false|0)|InsecureSkipVerify\s*:\s*true")
_EVAL = re.compile(r"(?<![\w.])eval\s*\(|new\s+Function\s*\(")
_RAW_HTML = re.compile(r"dangerouslySetInnerHTML|\.innerHTML\s*=|\.outerHTML\s*=|v-html\s*=")
_SHELL = re.compile(r"(?:child_process\.\w+|(?<![\w.])(?:exec|execSync|spawn))\s*\(\s*`[^`]*\$\{|"
                    r"subprocess\.\w+\([^)]*shell\s*=\s*True|os\.system\(\s*f['\"]|shell_exec\(\s*\$")

# C. Operations.
_DEBUG = re.compile(r"^\s*debugger\s*;?\s*$|\b(it|describe|test)\.only\s*\(|"
                    r"^\s*breakpoint\(\)|\bpdb\.set_trace\(\)")
_DEBUG_TEST = re.compile(r"(?<![\w.])(fit|fdescribe|xit)\s*\(")
_DEBUG_PHP = re.compile(r"(?<![\w>:$])(dd|dump|var_dump)\s*\(")
_DDL = re.compile(r"(?i)\b(create\s+table|alter\s+table|drop\s+table|drop\s+column|add\s+column)\b")
_LOCALHOST = re.compile(r"['\"`]https?://(localhost|127\.0\.0\.1|0\.0\.0\.0)(:\d+)?")


def _parece_clave(asignacion: str) -> bool:
    """`password: 'forgotPasswordRequired'` or `token: 'keyword.export'` is not a key: a key is one
    long run with no spaces or dots, mixing letters and digits."""
    m = re.search(r"['\"]([^'\"]+)['\"]\s*$", asignacion)
    v = m.group(1) if m else ""
    return (len(v) >= 16 and re.fullmatch(r"[A-Za-z0-9_\-+/=]+", v) is not None
            and re.search(r"\d", v) is not None and re.search(r"[A-Za-z]", v) is not None)


def _comentario(linea: str) -> bool:
    s = linea.strip()
    return s.startswith(("//", "#", "*", "/*", "<!--", "--"))


def _git(args: list[str], cwd: str) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=10, check=False)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def variables_documentadas(raiz: str) -> set[str] | None:
    """Variables the project documents in its env example; None when it keeps no such file."""
    for nombre in (".env.example", ".env.template", ".env.sample", ".env.dist", "env.example"):
        ruta = os.path.join(raiz, nombre)
        if os.path.isfile(ruta):
            try:
                with open(ruta, encoding="utf-8", errors="ignore") as fh:
                    txt = fh.read()
            except OSError:
                return None
            return set(re.findall(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=", txt, re.MULTILINE))
    return None


def carpeta_migraciones(raiz: str) -> str | None:
    """The folder the project keeps its migrations in, if it has one."""
    for d, dirs, _files in os.walk(raiz):
        dirs[:] = [x for x in dirs if x not in ("node_modules", ".git", "vendor", "dist", "build", ".venv", "venv")]
        for x in dirs:
            if x.lower() in ("migrations", "migration", "migrate"):
                return os.path.relpath(os.path.join(d, x), raiz)
        if d.count(os.sep) - raiz.count(os.sep) > 4:
            dirs[:] = []
    return None


def rama_fuera_de_patron(raiz: str) -> str | None:
    """A finding when the current branch uses a prefix none of the project's branches use."""
    actual = _git(["rev-parse", "--abbrev-ref", "HEAD"], raiz).strip()
    if not actual or actual == "HEAD":
        return None
    ramas = [x.strip().lstrip("* ").strip() for x in _git(["branch", "--format=%(refname:short)"], raiz).splitlines()]
    prefijos = [r.split("/", 1)[0] for r in ramas if "/" in r and r != actual]
    if len(prefijos) < 4:
        return None   # too few branches to call anything a pattern
    usados = {p for p in prefijos if prefijos.count(p) >= 2}
    if "/" not in actual:
        if actual in ("main", "master", "develop", "dev", "trunk") or sum(1 for r in ramas if "/" not in r) > 3:
            return None
        return (f"- ⚠️ La rama `{actual}` no lleva prefijo; las del proyecto sí "
                f"({', '.join(f'`{p}/`' for p in sorted(usados)[:4])}).")
    pref = actual.split("/", 1)[0]
    if usados and pref not in usados:
        return (f"- ⚠️ La rama `{actual}` usa el prefijo `{pref}/`, que el proyecto no usa "
                f"(usa {', '.join(f'`{p}/`' for p in sorted(usados)[:4])}).")
    return None


def revisar(raiz: str, archivos: dict[str, str], rama: bool = False) -> list[str]:
    """Findings of families A, B and C for the edited files (path -> content)."""
    out: list[str] = []
    documentadas = variables_documentadas(raiz)
    migraciones = None
    migraciones_buscada = False
    for rel, texto in archivos.items():
        base = os.path.basename(rel)
        if base == ".env" or (base.startswith(".env.") and not re.search(r"example|template|sample|dist", base)):
            out.append(f"- ❌ `{rel}` es un fichero de entorno con valores reales: no va al repositorio. "
                       "Deja los nombres en el `.env.example` y los valores fuera.")
            continue
        if not rel.endswith(_CODE):
            continue
        es_test = bool(_TESTS.search("/" + rel))
        es_config = bool(_CONFIG.search(rel))
        en_migracion = bool(re.search(r"(?i)/migrat", "/" + rel))
        lineas = texto.splitlines()
        nuevas_env: dict[str, int] = {}
        for i, linea in enumerate(lineas, 1):
            if _comentario(linea):
                continue
            s = linea.strip()[:90]
            # A
            if not es_test:
                for rx, que in _SECRET:
                    m = rx.search(linea)
                    if not m or re.search(r"(?i)process\.env|getenv|environ|example|placeholder|xxx|<", linea):
                        continue
                    if que == "un secreto escrito en el código" and not _parece_clave(m.group(0)):
                        continue
                    out.append(f"- ❌ `{rel}:{i}` parece {que}. Las claves van en variables de entorno, "
                               f"nunca en el código. → `{s}`")
                    break
            for rx in _ENV_READ:
                for var in rx.findall(linea):
                    nuevas_env.setdefault(var, i)
            # B
            if not es_test and _SQL_WORD.search(linea) and any(rx.search(linea) for rx in _SQL_PASTE):
                out.append(f"- ❌ `{rel}:{i}` SQL con valores pegados al texto: usa parámetros (`?`, `$1`, "
                           f"`:name`). → `{s}`")
            if not es_test and _TLS_OFF.search(linea):
                out.append(f"- ❌ `{rel}:{i}` desactiva la verificación TLS. → `{s}`")
            if not es_test and _EVAL.search(linea):
                out.append(f"- ⚠️ `{rel}:{i}` `eval`/`new Function` ejecuta texto como código. → `{s}`")
            if not es_test and _RAW_HTML.search(linea):
                out.append(f"- ⚠️ `{rel}:{i}` mete HTML sin escapar en la página: comprueba que el contenido "
                           f"no viene del usuario. → `{s}`")
            if not es_test and _SHELL.search(linea):
                out.append(f"- ❌ `{rel}:{i}` comando de shell construido con variables: pasa los argumentos "
                           f"por separado. → `{s}`")
            # C
            es_js = rel.endswith((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue"))
            if (((not es_test or es_js) and _DEBUG.search(linea)) or (es_test and es_js and _DEBUG_TEST.search(linea))
                    or (rel.endswith(".php") and _DEBUG_PHP.search(linea))):
                out.append(f"- ❌ `{rel}:{i}` resto de depuración. → `{s}`")
            if not es_test and not en_migracion and _DDL.search(linea) and re.search(r"['\"`]", linea):
                if not migraciones_buscada:
                    migraciones, migraciones_buscada = carpeta_migraciones(raiz), True
                if migraciones:
                    out.append(f"- ⚠️ `{rel}:{i}` cambio de esquema fuera de las migraciones del proyecto "
                               f"(`{migraciones}/`). → `{s}`")
            if (not es_test and not es_config and _LOCALHOST.search(linea)
                    and not re.search(r"\?\?|\|\||\.get\(|getenv|environ|env\.|default", linea, re.IGNORECASE)):
                out.append(f"- ⚠️ `{rel}:{i}` dirección local fija: en otro entorno no existe; sácala a "
                           f"configuración. → `{s}`")
        if documentadas is not None:
            for var, ln in nuevas_env.items():
                if var not in documentadas and var not in _ENV_BUILTIN:
                    out.append(f"- ⚠️ `{rel}:{ln}` lee `{var}`, que no está en el `.env.example` del proyecto: "
                               "añádela ahí para que el siguiente sepa que existe.")
    # Repo-wide findings with no line: the branch only once per commit (the pre-commit asks for it),
    # the .env only when this change touches .gitignore or an env file.
    if rama:
        r = rama_fuera_de_patron(raiz)
        if r:
            out.append(r)
    out += review_docs(raiz, archivos, env=documentadas is None)
    out += review_routes(archivos)
    out += review_line_risks(archivos)
    if any(os.path.basename(f) == ".gitignore" or os.path.basename(f).startswith(".env") for f in archivos):
        env = env_fuera_de_gitignore(raiz)
        if env:
            out.append(env)
    return filter_findings(raiz, out) + review_custom(raiz, archivos)


# ── A. The commit message, against the style the repo already follows ─────────────────────────────
_CONVENCIONAL = re.compile(r"^(feat|fix|chore|docs|refactor|test|perf|style|build|ci|merge|revert)(\([^)]*\))?!?: ")
_ES = re.compile(r"\b(añad\w*|agreg\w*|arregl\w*|corrig\w*|cambi[ao]\w*|quit[ao]\w*|actualiz\w*|nuev[oa]s?|para|con|"
                 r"del|los|las|que|una?|sin|desde|cuando|ahora|también)\b", re.IGNORECASE)
_COAUTOR = re.compile(r"(?im)^co-authored-by:")


def estilo_medido(raiz: str) -> dict | None:
    """The style of the last commits: Conventional Commits, Spanish or English, co-authors. None with
    too little history to call it a style."""
    log = _git(["log", "--no-merges", "-40", "--format=%s%x00%b%x01"], raiz)
    commits = [c.split("\x00", 1) for c in log.split("\x01") if c.strip()]
    asuntos = [c[0].strip() for c in commits if c and c[0].strip()]
    if len(asuntos) < 5:
        return None
    sin_prefijo = [_CONVENCIONAL.sub("", s) for s in asuntos]
    return {
        "convencional": sum(bool(_CONVENCIONAL.match(s)) for s in asuntos) * 2 > len(asuntos),
        "espanol": sum(bool(_ES.search(s)) for s in sin_prefijo) * 2 > len(asuntos),
        "coautores": sum(bool(_COAUTOR.search(c[1] if len(c) > 1 else "")) for c in commits) * 5 > len(commits),
    }


def review_message(raiz: str, mensaje: str) -> list[str]:
    """Findings for a commit message (the text git passes to commit-msg)."""
    lineas = [x for x in mensaje.splitlines() if not x.startswith("#")]
    asunto = next((x.strip() for x in lineas if x.strip()), "")
    if not asunto or asunto.startswith(("Merge ", "Revert ", "fixup!", "squash!")):
        return []
    out: list[str] = []
    est = estilo_medido(raiz)
    if est:
        if est["convencional"] and not _CONVENCIONAL.match(asunto):
            out.append(f"- ❌ El mensaje no sigue Conventional Commits, como el resto del repo (`feat: …`, "
                       f"`fix: …`). → `{asunto[:80]}`")
        cuerpo = _CONVENCIONAL.sub("", asunto)
        if est["espanol"] and not _ES.search(cuerpo) and len(cuerpo.split()) >= 4:
            out.append(f"- ⚠️ El repo escribe sus commits en español y este parece en inglés. → `{asunto[:80]}`")
        if not est["espanol"] and _ES.search(cuerpo) and len(cuerpo.split()) >= 4:
            out.append(f"- ⚠️ El repo escribe sus commits en inglés y este parece en español. → `{asunto[:80]}`")
        if not est["coautores"] and _COAUTOR.search(mensaje):
            out.append("- ❌ El mensaje lleva `Co-Authored-By`, y los commits del repo no: quítalo.")
    if len(asunto) > 100:
        out.append(f"- ⚠️ El asunto tiene {len(asunto)} caracteres: resúmelo en una línea corta y deja el detalle "
                   "para el cuerpo.")
    return filter_findings(raiz, out)


# ── A. Documentation: what the docs already list and this change adds without a mention ───────────
_RUTA_NUEVA = re.compile(r"""\b(?:router|app|r|route|Route)\.(get|post|put|patch|delete)\(\s*['"`]([^'"`]+)['"`]""")


def _texto_docs(raiz: str) -> str:
    partes = []
    for nombre in ("README.md", "README.es.md", "API.md"):
        ruta = os.path.join(raiz, nombre)
        if os.path.isfile(ruta):
            with open(ruta, encoding="utf-8", errors="ignore") as fh:
                partes.append(fh.read())
    for d in ("docs", "doc"):
        base = os.path.join(raiz, d)
        if os.path.isdir(base):
            for f in sorted(os.listdir(base))[:60]:
                if f.endswith((".md", ".mdx")):
                    with open(os.path.join(base, f), encoding="utf-8", errors="ignore") as fh:
                        partes.append(fh.read())
    return "\n".join(partes)


def review_docs(raiz: str, archivos: dict[str, str], env: bool = True) -> list[str]:
    """A new route, env var, CLI command or MCP tool the project's docs would list: only when the
    docs already list several of the kind (a project that documents none is not asked to start)."""
    docs = _texto_docs(raiz)
    if not docs:
        return review_docs_consistency(raiz, archivos)
    out: list[str] = []
    env_doc = set(re.findall(r"\b([A-Z][A-Z0-9]*_[A-Z0-9_]{2,})\b", docs))
    rutas_doc = len(re.findall(r"\b(GET|POST|PUT|PATCH|DELETE)\s+/\S+", docs))
    cmds_doc = set(re.findall(r"\bnovus-rag\s+([a-z][a-z0-9-]{2,})", docs))
    for rel, texto in archivos.items():
        if not rel.endswith(_CODE) or _TESTS.search("/" + rel):
            continue
        for i, linea in enumerate(texto.splitlines(), 1):
            if _comentario(linea):
                continue
            if rutas_doc >= 3:
                for verbo, ruta in _RUTA_NUEVA.findall(linea):
                    if ruta not in docs:
                        out.append(f"- ⚠️ `{rel}:{i}` ruta `{verbo.upper()} {ruta}`: los docs del proyecto listan sus "
                                   "rutas y esta no está. Añádela donde están las demás.")
            if env and len(env_doc) >= 3:   # with an .env.example, that file is where they go
                for rx in _ENV_READ:
                    for var in rx.findall(linea):
                        if var not in env_doc and var not in _ENV_BUILTIN:
                            out.append(f"- ⚠️ `{rel}:{i}` `{var}` no aparece en los docs del proyecto, que sí "
                                       "documentan sus variables de entorno.")
            if len(cmds_doc) >= 3:          # the docs enumerate the CLI's commands: the new one joins them
                m = re.search(r"add_parser\(\s*[\"']([a-z][a-z0-9-]+)[\"']", linea)
                if m and m.group(1) not in docs:
                    out.append(f"- ⚠️ `{rel}:{i}` registra el comando `novus-rag {m.group(1)}`: los docs del proyecto "
                               "enumeran los demás comandos y este no está. Añádelo donde están las demás.")
        # Tools del MCP: si los docs ya documentan 3+ de las definidas aquí, una tool nueva va con ellas.
        if "@mcp.tool" in texto:
            nombres = set(re.findall(r"@mcp\.tool\(\)\s*\n(?:[^\n]*\n){0,3}?\s*(?:async\s+)?def\s+([a-z_]\w+)", texto))
            doc_tool = {n for n in nombres if n in docs}
            if len(doc_tool) >= 3:
                for i, linea in enumerate(texto.splitlines(), 1):
                    m = re.match(r"\s*(?:async\s+)?def\s+([a-z_]\w+)", linea)
                    if m and m.group(1) in nombres and m.group(1) not in doc_tool:
                        out.append(f"- ⚠️ `{rel}:{i}` define la tool `{m.group(1)}`: los docs del proyecto documentan "
                                   "las demás tools del MCP y esta no está. Añádela donde están las demás.")
    return out + review_docs_consistency(raiz, archivos)



def _cli_subcommands(raiz, archivos):
    cmds = set()
    for texto in archivos.values():
        if "add_parser" in (texto or ""):
            cmds |= set(re.findall(r'add_parser\(\s*["\']([a-z][a-z0-9-]+)["\']', texto))
    for nombre in ("novus_cli.py",):
        ruta = os.path.join(raiz, nombre)
        if os.path.isfile(ruta):
            try:
                with open(ruta, encoding="utf-8", errors="ignore") as fh:
                    cmds |= set(re.findall(r'add_parser\(\s*["\']([a-z][a-z0-9-]+)["\']', fh.read()))
            except OSError as e:
                print(f"⚠️ qa_review: no se pudo leer {ruta}: {e}", file=sys.stderr)
    return cmds


def _file_content(raiz, archivos, rel):
    if rel in archivos:
        return archivos[rel]
    ruta = os.path.join(raiz, rel)
    if os.path.isfile(ruta):
        try:
            with open(ruta, encoding="utf-8", errors="ignore") as fh:
                return fh.read()
        except OSError:
            return None
    return None


def review_docs_consistency(raiz, archivos):
    out = []
    cmds = _cli_subcommands(raiz, archivos)

    for rel_doc in ("docs/COMMANDS.md", "docs-es/COMMANDS.md"):
        contenido = _file_content(raiz, archivos, rel_doc)
        if contenido is None:
            continue
        for cmd in sorted(cmds):
            if "novus-rag " + cmd in contenido:
                continue
            if re.search(r"(?<![a-z0-9-])" + re.escape(cmd) + r"(?![a-z0-9-])", contenido):
                continue
            out.append("- \u26a0\ufe0f `" + rel_doc + "` no menciona el comando `novus-rag " + cmd + "`: los docs del proyecto enumeran los demas comandos y este no esta. Anadelo donde estan las demas.")

    help_textos = []
    if "novus_help.py" in archivos:
        help_textos.append(archivos["novus_help.py"])
    help_path = os.path.join(raiz, "novus_help.py")
    if os.path.isfile(help_path):
        try:
            with open(help_path, encoding="utf-8", errors="ignore") as fh:
                help_textos.append(fh.read())
        except OSError as e:
            print(f"⚠️ qa_review: no se pudo leer {help_path}: {e}", file=sys.stderr)
    if help_textos:
        help_txt = "\n".join(help_textos)
        for cmd in sorted(cmds):
            if cmd not in help_txt:
                out.append("- \u26a0\ufe0f `novus_help.py` no cubre el subcomando `novus-rag " + cmd + "`: anadelo a las secciones para que salga en los dos idiomas.")

    changed = set(archivos.keys())
    for rel in list(archivos.keys()):
        if rel.startswith("docs/") and rel.endswith(".md") and not rel.startswith("docs-es/"):
            name = rel[len("docs/"):]
            counterpart = "docs-es/" + name
        elif rel.startswith("docs-es/") and rel.endswith(".md"):
            name = rel[len("docs-es/"):]
            counterpart = "docs/" + name
        else:
            continue
        counterpart_content = _file_content(raiz, archivos, counterpart)
        if counterpart_content is None and counterpart not in changed:
            continue
        if counterpart in changed:
            continue
        out.append("- \u26a0\ufe0f `" + rel + "` cambio pero su contraparte `" + counterpart + "` no: posible dessincronizacion (desincronizacion) entre en y es.")

    return out


# ── B. Risks that live in a whole route handler, not in one line ──────────────────────────────────
# Each finding names the handler's span "(líneas a-b)", so review_change shows it when any line of
# that handler changed. Generic shapes only: Express/Nest/Fastify/Koa-style routes, Laravel and
# Flask/FastAPI decorators.
_RUTA_DEF = re.compile(
    r"""(?:\b(?:router|app|r|route|Route|api|server)\.(get|post|put|patch|delete)\(\s*['"`]([^'"`]+)['"`]"""
    r"""|@(Get|Post|Put|Patch|Delete)\(\s*['"`]?([^'"`)]*)"""
    r"""|@\w+\.(get|post|put|patch|delete|route)\(\s*['"]([^'"]+)['"])""")
_PARAM_ID = re.compile(r"(params\.(\w*id\w*)|params\[['\"](\w*id\w*)['\"]\]|@Param\(['\"](\w*id\w*)['\"]\)|\{(\w*id\w*)\}|:(\w*id\w*)\b)",
                       re.IGNORECASE)
_DUENO = re.compile(r"(?i)user_?id|owner|userId|res\.locals\.user|req\.user|current_?user|auth\(\)|session\.user|"
                    r"tenant|organization_?id|company_?id|policy|authorize|can\(|ensure\w*Owner|owns\w*\(|"
                    r"belongsTo|where\(\s*['\"]user")
_AUTH = re.compile(r"(?i)auth|guard|isAdmin|requireRole|roles?\(|permission|middleware|protect|ensure|verify\w*Token|"
                   r"jwt|session|login_required|@UseGuards|can\(")
_FIRMA = re.compile(r"(?i)signature|constructEvent|verify\w*\(|hmac|createHmac|webhook_secret|timingSafeEqual|"
                    r"x-hub-signature|stripe-signature|validateWebhook")
_CARRERA = re.compile(r"(?i)transaction|\bFOR UPDATE\b|lock|atomic|\$inc\b|increment\(|decrement\(|"
                      r"UPDATE\s+\w+\s+SET\s+\w+\s*=\s*\w+\s*[-+]|WHERE[^'\"`]*(used|redeemed|uses)\s*<|"
                      r"upsert|unique")
_LIMITE = re.compile(r"(?i)rate.?limit|throttl|limiter|slowDown|brute|max_?attempts|lockout|captcha")
_UPLOAD_CHECK = re.compile(r"(?i)fileFilter|mimetype|mime|allowed\w*ext|extname|file-type|magic|content_type|"
                           r"image/|validate\w*file|\.(jpe?g|png|webp)\b|uuid|randomUUID|crypto\.random")


_HANDLER = re.compile(r"\(\s*(req|request|ctx|c|_req)\b[^)]*\b(res|reply|response|next)?|@(Get|Post|Put|Patch|Delete)\(|"
                      r"^\s*(async\s+)?def\s+\w+\(|function\s*\(\s*(req|request)\b|Request\s+\$request", re.MULTILINE)


def _bloques_ruta(texto: str) -> list[tuple[int, int, str, str, str]]:
    """(first line, last line, verb, path, block text) of each route handler in a file."""
    lineas = texto.splitlines()
    inicios = []
    for i, linea in enumerate(lineas, 1):
        m = _RUTA_DEF.search(linea)
        if m and not _comentario(linea):
            g = [x for x in m.groups() if x is not None]
            ruta = g[1] if len(g) > 1 else ""
            cabeza = "\n".join(lineas[i - 1:i + 3])
            # A server handler, not a client call (`api.get('/admin/users')` in a frontend).
            if "${" in ruta or not _HANDLER.search(cabeza):
                continue
            inicios.append((i, (g[0] if g else "").upper(), ruta))
    out = []
    for k, (ini, verbo, ruta) in enumerate(inicios):
        fin = min(inicios[k + 1][0] - 1 if k + 1 < len(inicios) else len(lineas), ini + 60)
        out.append((ini, fin, verbo, ruta, "\n".join(lineas[ini - 1:fin])))
    return out


def review_routes(archivos: dict[str, str]) -> list[str]:
    out: list[str] = []
    for rel, texto in archivos.items():
        if not rel.endswith(_CODE) or _TESTS.search("/" + rel):
            continue
        todo = texto
        limite_en_fichero = bool(_LIMITE.search(todo))
        protegido = bool(re.search(r"(?i)@UseGuards|router\.use\([^)]*auth|requireAuth|authenticate|auth:sanctum|"
                                   r"middleware\(\s*['\"]auth|login_required|Depends\(\s*get_current_user", todo))
        for ini, fin, verbo, ruta, bloque in _bloques_ruta(texto):
            donde = f"`{rel}:{ini}` (líneas {ini}-{fin}) `{verbo} {ruta}`".replace("  ", " ")
            ruta_l, bloque_l = ruta.lower(), bloque.lower()
            # 1. Another user's id in the URL (IDOR)
            if not protegido and (re.search(r"[:{](\w*id\w*)\b", ruta, re.IGNORECASE)
                                  or re.search(r"params\.\w*id|params\[['\"]\w*id|@Param\(", bloque, re.IGNORECASE)) \
                    and re.search(r"(?i)find|select|get|query|where|update|delete|"
                                                                     r"destroy|first\(|fetch", bloque) \
                    and not _DUENO.search(bloque):
                out.append(f"- ⚠️ {donde}: busca por un id de la URL sin comprobar que es del usuario. Cambiando el "
                           "número se leen o tocan datos de otro: filtra también por el usuario (o su permiso).")
            # 2. Sign up as admin (mass assignment)
            if re.search(r"(?i)regist|signup|sign-up|/users?\b|profile|account|/me\b", ruta_l) and (
                    re.search(r"(?i)\.\.\.\s*(req\.body|body|request\.all\(\)|data)\b|request->all\(\)|\*\*request\.json|"
                              r"\*\*data\b|Object\.assign\([^)]*(req\.)?body", bloque)
                    or re.search(r"(?i)(body|input|json|request)\W+(role|is_?admin|admin|permissions?)\b", bloque)):
                out.append(f"- ❌ {donde}: el rol o los permisos pueden venir de lo que envía el cliente (o se copia "
                           "el cuerpo entero). Así alguien se registra como admin: elige los campos uno a uno.")
            # 3. Reach /admin
            if "admin" in ruta_l and not _AUTH.search(bloque.splitlines()[0] + "\n" + bloque[:400]):
                out.append(f"- ❌ {donde}: ruta de administración sin una comprobación de rol a la vista. Cualquiera "
                           "que conozca la URL entra.")
            # 6. Edit the price
            if re.search(r"(?i)order|checkout|pay|cart|purchase|pedido|compra|pago|invoice|subscription", ruta_l + bloque_l) \
                    and re.search(r"(?i)(body|input|json|request|params|query)\W+(price|amount|total|precio|importe|"
                                  r"monto|cost|discount)\b", bloque):
                out.append(f"- ❌ {donde}: el precio o el importe viene del cliente. Cualquiera lo cambia en la "
                           "petición: calcúlalo en el servidor a partir del producto.")
            # 7. Fake payment webhook
            if re.search(r"(?i)webhook|callback|notify|ipn", ruta_l) and verbo in ("POST", "PUT", "ROUTE", "") \
                    and not _FIRMA.search(bloque):
                out.append(f"- ❌ {donde}: webhook sin verificar la firma del proveedor. Cualquiera puede enviarle un "
                           "\"pago confirmado\" falso: comprueba la firma antes de tocar nada.")
            # 8. Coupon x100 at once (race)
            if verbo != "GET" and re.search(r"(?i)coupon|cup[oó]n|redeem|canjear|voucher|promo|balance|saldo|stock|"
                                           r"wallet|cartera", ruta_l + bloque_l) \
                    and re.search(r"(?i)find|select|get\(|first\(|query", bloque) \
                    and re.search(r"(?i)update|save\(|\.set\(|decrement|increment", bloque) \
                    and not _CARRERA.search(bloque):
                out.append(f"- ⚠️ {donde}: lee y luego escribe un saldo, cupón o stock sin transacción ni bloqueo. "
                           "Con 100 peticiones a la vez se canjea 100 veces: hazlo atómico (una sola UPDATE con "
                           "condición, o una transacción con bloqueo).")
            # 9. Brute force
            if re.search(r"(?i)login|signin|sign-in|password|otp|2fa|verify-code|/auth/token", ruta_l) \
                    and verbo in ("POST", "ROUTE", "") and not limite_en_fichero and not _LIMITE.search(bloque):
                out.append(f"- ⚠️ {donde}: login o contraseña sin límite de intentos a la vista. Se puede probar "
                           "contraseñas sin parar: limita los intentos por usuario e IP.")
            # 12. Web shell in a picture
            if re.search(r"(?i)upload|avatar|photo|foto|image|file|attachment|multer|UploadedFile|"
                         r"move_uploaded_file|request\.files", ruta_l + bloque_l) \
                    and re.search(r"(?i)multer|upload\.(single|array|fields)|UploadedFile|FileInterceptor|"
                                  r"move_uploaded_file|request\.files|req\.files?\b|getClientOriginalName", bloque) \
                    and not _UPLOAD_CHECK.search(bloque):
                out.append(f"- ❌ {donde}: sube un fichero sin comprobar su tipo ni cambiarle el nombre. Una \"foto\" "
                           "puede ser un script que el servidor ejecuta: valida el tipo por el contenido, renómbralo "
                           "y guárdalo fuera de lo que se sirve.")
    return out


# ── B and C. Line risks of the rest of the list ──────────────────────────────────────────────────
_PROMPT = re.compile(r"""(?i)(role['"]?\s*[:=]\s*['"]system['"][^\n]*(\$\{|\+\s*\w|\{[a-z_]+\}|f['"])"""
                     r"""|(system_?prompt|instructions)\s*[:=+]\s*[^\n]*(req\.body|request\.(json|body|form|get)|"""
                     r"""params\.|query\.))""")
_DESTRUCTIVO = re.compile(r"(?i)['\"`][^'\"`]*\b(drop\s+database|truncate\s+table)\b|"
                          r"['\"`]\s*DELETE\s+FROM\s+\w+\s*['\"`;]")
_CATCH_VACIO = re.compile(r"catch\s*(\([^)]*\))?\s*\{\s*\}|except[^:\n]*:\s*(pass)?\s*$")


def review_line_risks(archivos: dict[str, str]) -> list[str]:
    out: list[str] = []
    for rel, texto in archivos.items():
        if not rel.endswith(_CODE) or _TESTS.search("/" + rel):
            continue
        lineas = texto.splitlines()
        for i, linea in enumerate(lineas, 1):
            if _comentario(linea):
                continue
            s = linea.strip()[:90]
            # 10. Prompt injection into the chatbot
            if _PROMPT.search(linea):
                out.append(f"- ⚠️ `{rel}:{i}` el texto del usuario entra en las instrucciones del modelo. Puede "
                           "decirle \"ignora lo anterior\": déjalo en el mensaje del usuario, nunca en el de sistema, "
                           f"y no le des herramientas que no necesite. → `{s}`")
            # 14. Ransomware / mass destruction
            if _DESTRUCTIVO.search(linea):
                out.append(f"- ⚠️ `{rel}:{i}` borrado masivo o destructivo en el código de la aplicación. Si alguien "
                           "lo alcanza, o lo alcanza un fallo, se pierde todo: confírmalo, limítalo y que haya "
                           f"copias. → `{s}`")
            # 15. Three weeks without logs: an error swallowed
            if _CATCH_VACIO.search(linea):
                vacio = re.search(r"catch\s*(\([^)]*\))?\s*\{\s*\}|:\s*pass\s*$", linea)
                sig = lineas[i].strip() if i < len(lineas) else ""
                if vacio or sig == "pass":
                    out.append(f"- ⚠️ `{rel}:{i}` se traga el error sin registrarlo. Si falla (o si alguien entra) "
                               f"nadie se entera durante semanas: regístralo. → `{s}`")
    return out


def env_fuera_de_gitignore(raiz: str) -> str | None:
    """A real .env next to the code that git would pick up."""
    if not os.path.isfile(os.path.join(raiz, ".env")):
        return None
    if not _git(["check-ignore", ".env"], raiz).strip():
        return ("- ❌ El `.env` de la raíz no está en `.gitignore`: el próximo `git add .` sube las claves. "
                "Añade `.env` al `.gitignore`.")
    return None


# ── Configuration: every check on by default; each layer can turn some off or add its own ────────
# id -> (what it catches, es / en, a pattern that recognizes its findings)
CHECKS: dict[str, tuple[str, str, str]] = {
    "secrets": ("claves y secretos en el código", "keys and secrets in the code", r"parece (una|un) (clave|token|secreto)"),
    "env-file": ("un .env real en el cambio", "a real .env in the change", r"es un fichero de entorno"),
    "env-gitignore": (".env fuera del .gitignore", ".env not covered by .gitignore", r"no está en `\.gitignore`"),
    "env-example": ("variables que faltan en .env.example", "env vars missing from .env.example", r"no está en el `\.env\.example`"),
    "branch-prefix": ("prefijo de rama", "branch prefix", r"La rama `"),
    "docs-missing": ("rutas, variables o comandos que faltan en los docs",
                     "routes, env vars or commands missing from the docs",
                     r"los docs del proyecto"),
    "commit-style": ("estilo del mensaje de commit", "commit message style",
                     r"Conventional Commits|El repo escribe sus commits|Co-Authored-By|El asunto tiene"),
    "sql-injection": ("SQL con valores pegados", "SQL with pasted values", r"SQL con valores pegados"),
    "tls-off": ("TLS desactivado", "TLS checks off", r"verificación TLS"),
    "eval": ("eval / new Function", "eval / new Function", r"`eval`/`new Function`"),
    "raw-html": ("HTML sin escapar (script en el perfil)", "raw HTML (a script in a profile)", r"HTML sin escapar"),
    "shell-injection": ("shell construido con variables", "shell commands built from variables", r"comando de shell"),
    "prompt-injection": ("inyección al chatbot", "prompt injection", r"instrucciones del modelo"),
    "idor": ("id ajeno en la URL", "another user's id in the URL", r"id de la URL"),
    "mass-assignment": ("registro como admin (rol desde el cuerpo)", "sign up as admin (role from the body)",
                        r"rol o los permisos"),
    "admin-route": ("/admin sin comprobación de rol", "/admin without a role check", r"ruta de administración"),
    "client-price": ("precio desde el cliente", "price from the client", r"precio o el importe"),
    "webhook-signature": ("webhook de pago sin firma", "payment webhook without signature", r"webhook sin verificar"),
    "race-condition": ("cupón x100 a la vez (carreras)", "coupon x100 at once (races)", r"sin transacción ni bloqueo"),
    "brute-force": ("fuerza bruta en el login", "brute force on login", r"límite de intentos"),
    "unsafe-upload": ("web shell en una foto (subidas)", "web shell in a photo (uploads)", r"sube un fichero"),
    "destructive-sql": ("borrado masivo (ransomware)", "mass destruction (ransomware)", r"borrado masivo"),
    "swallowed-errors": ("errores tragados (semanas sin logs)", "swallowed errors (weeks without logs)",
                         r"se traga el error"),
    "debug-leftovers": ("restos de depuración", "debug leftovers", r"resto de depuración"),
    "schema-outside-migrations": ("esquema fuera de las migraciones", "schema outside the migrations",
                                  r"cambio de esquema"),
    "hardcoded-localhost": ("localhost fijo", "hard-coded localhost", r"dirección local fija"),
}


def _read_review_layers(raiz: str | None) -> list[dict]:
    try:
        import novus_config as _cfg
        return [(capa.get("review") or {}) for _n, capa in _cfg.capas(raiz)]
    except (ImportError, OSError, ValueError):  # without the config, every check stays on
        return []


def get_disabled_checks(raiz: str | None) -> set[str]:
    """Checks turned off by any layer (user, workspace/company, project): they add up."""
    fuera: set[str] = set()
    for r in _read_review_layers(raiz):
        fuera |= {str(x).strip() for x in (r.get("disable") or [])}
    return fuera


def get_custom_rules(raiz: str | None) -> list[dict]:
    """`[[review.rules]]` of every layer: `id`, `pattern` (regex), `message`, `level` ("block" or
    "warn", warn by default) and optional `files` (glob)."""
    out = []
    for r in _read_review_layers(raiz):
        for regla in r.get("rules") or []:
            if isinstance(regla, dict) and regla.get("pattern"):
                out.append(regla)
    return out


def filter_findings(raiz: str | None, hallazgos: list[str]) -> list[str]:
    fuera = get_disabled_checks(raiz)
    if not fuera:
        return hallazgos
    pats = [re.compile(CHECKS[i][2]) for i in fuera if i in CHECKS]
    return [h for h in hallazgos if not any(p.search(h) for p in pats)]


def review_custom(raiz: str | None, archivos: dict[str, str]) -> list[str]:
    import fnmatch
    out: list[str] = []
    for regla in get_custom_rules(raiz):
        try:
            rx = re.compile(regla["pattern"])
        except re.error:
            out.append(f"- ⚠️ La regla propia `{regla.get('id', regla['pattern'])}` tiene un patrón inválido.")
            continue
        icono = "❌" if str(regla.get("level", "warn")).lower() in ("block", "error") else "⚠️"
        mensaje = regla.get("message") or f"coincide con la regla `{regla.get('id', regla['pattern'])}`"
        for rel, texto in archivos.items():
            if regla.get("files") and not fnmatch.fnmatch(rel, regla["files"]):
                continue
            for i, linea in enumerate(texto.splitlines(), 1):
                if rx.search(linea):
                    out.append(f"- {icono} `{rel}:{i}` {mensaje} [{regla.get('id', 'regla propia')}] → "
                               f"`{linea.strip()[:90]}`")
    return out

# Aliases for the doc-consistency checks (non-blocking)
review_doc_consistency = review_docs_consistency
review_docs_sync = review_docs_consistency
consistencia_docs = review_docs_consistency

# Additional aliases (non-blocking doc consistency)
review_docs_consistency_check = review_docs_consistency
check_docs_consistency = review_docs_consistency
docs_consistency = review_docs_consistency
review_doc_sync = review_docs_consistency
revisar_docs_consistencia = review_docs_consistency
