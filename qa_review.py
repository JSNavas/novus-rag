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

import i18n
import naming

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
# A sentence is not SQL: no column or table is called "the" or "your" ("Select an option from the list").
_SQL_PROSE = r"(?!(?:an?|the|your|our|this|these|one|any)\b)"
_SQL_WORD = re.compile(rf"(?i)\b(select\s+{_SQL_PROSE}[\w*.,\s()]+?\s+from\s+{_SQL_PROSE}\w|insert\s+into\s+{_SQL_PROSE}\w"
                       rf"|update\s+\w+\s+set\s|delete\s+from\s+{_SQL_PROSE}\w)")
_SQL_PASTE = [
    re.compile(r"(?<![\w.`])`[^`]*\b(?i:select|insert|update|delete|where)\b[^`]*\$\{(?!\s*(placeholders|cols|columns|campos)\b)[^}]+\}[^`]*`"),
    re.compile(r"(?i)\"\s*(select|insert|update|delete)\b[^\"]*\"\s*\+\s*\w"),
    re.compile(r"(?i)'\s*(select|insert|update|delete)\b[^']*'\s*\+\s*\w"),
    # The other kind of quote belongs to the SQL: f"… WHERE name = '{name}'".
    re.compile(r"(?i)\bf\"[^\"]*\b(select|insert|update|delete|where)\b[^\"]*\{[^}]+\}"),
    re.compile(r"(?i)\bf'[^']*\b(select|insert|update|delete|where)\b[^']*\{[^}]+\}"),
    re.compile(r"(?i)\"[^\"]*\b(select|insert|update|delete|where)\b[^\"]*\"\s*%\s*\(?\w"),
    re.compile(r"(?i)'[^']*\b(select|insert|update|delete|where)\b[^']*'\s*%\s*\(?\w"),
]
# Only JavaScript writes `…${x}…`; in any other file a backtick is text.
_SQL_TEMPLATE = _SQL_PASTE[0]
_JS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue")
# A string that writes a program (`f"const query = `SELECT …"`) holds SQL that this file never runs.
_WRITES_CODE = re.compile(r"\b(?:const|let|var)\s+\w+\s*=|\$\w+\s*=|\breturn\b|\.\w+\(")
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


def _looks_like_key(assignment: str) -> bool:
    """`password: 'forgotPasswordRequired'` or `token: 'keyword.export'` is not a key: a key is one
    long run with no spaces or dots, mixing letters and digits."""
    m = re.search(r"['\"]([^'\"]+)['\"]\s*$", assignment)
    v = m.group(1) if m else ""
    return (len(v) >= 16 and re.fullmatch(r"[A-Za-z0-9_\-+/=]+", v) is not None
            and re.search(r"\d", v) is not None and re.search(r"[A-Za-z]", v) is not None)


def pastes_sql(line: str, path: str) -> bool:
    """Whether this line of code builds SQL by pasting values into the text."""
    if not _SQL_WORD.search(line):
        return False
    for rx in _SQL_PASTE:
        if rx is _SQL_TEMPLATE and not path.endswith(_JS):
            continue
        for m in rx.finditer(line):
            sql = _SQL_WORD.search(m.group(0))
            if not sql or not _WRITES_CODE.search(m.group(0)[:sql.start()]):
                return True
    return False


def _is_comment(line: str) -> bool:
    s = line.strip()
    return s.startswith(("//", "#", "*", "/*", "<!--", "--"))


def _git(args: list[str], cwd: str) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=10, check=False)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def documented_variables(root: str) -> set[str] | None:
    """Variables the project documents in its env example; None when it keeps no such file."""
    for name in (".env.example", ".env.template", ".env.sample", ".env.dist", "env.example"):
        route = os.path.join(root, name)
        if os.path.isfile(route):
            try:
                with open(route, encoding="utf-8", errors="ignore") as fh:
                    txt = fh.read()
            except OSError:
                return None
            return set(re.findall(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=", txt, re.MULTILINE))
    return None


def migrations_folder(root: str) -> str | None:
    """The folder the project keeps its migrations in, if it has one."""
    for d, dirs, _files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in ("node_modules", ".git", "vendor", "dist", "build", ".venv", "venv")]
        for x in dirs:
            if x.lower() in ("migrations", "migration", "migrate"):
                return os.path.relpath(os.path.join(d, x), root)
        if d.count(os.sep) - root.count(os.sep) > 4:
            dirs[:] = []
    return None


def branch_off_pattern(root: str) -> str | None:
    """A finding when the current branch uses a prefix none of the project's branches use."""
    current = _git(["rev-parse", "--abbrev-ref", "HEAD"], root).strip()
    if not current or current == "HEAD":
        return None
    branches = [x.strip().lstrip("* ").strip() for x in _git(["branch", "--format=%(refname:short)"], root).splitlines()]
    prefixes = [r.split("/", 1)[0] for r in branches if "/" in r and r != current]
    if len(prefixes) < 4:
        return None   # too few branches to call anything a pattern
    used_prefixes = {p for p in prefixes if prefixes.count(p) >= 2}
    if "/" not in current:
        if current in ("main", "master", "develop", "dev", "trunk") or sum(1 for r in branches if "/" not in r) > 3:
            return None
        return (f"- ⚠️ La rama `{current}` no lleva prefijo; las del proyecto sí "
                f"({', '.join(f'`{p}/`' for p in sorted(used_prefixes)[:4])}).")
    prefix = current.split("/", 1)[0]
    if used_prefixes and prefix not in used_prefixes:
        return (f"- ⚠️ La rama `{current}` usa el prefijo `{prefix}/`, que el proyecto no usa "
                f"(usa {', '.join(f'`{p}/`' for p in sorted(used_prefixes)[:4])}).")
    return None


def revisar(root: str, files: dict[str, str], rama: bool = False) -> list[str]:
    """Findings of families A, B and C for the edited files (path -> content).

    NOTE: Spanish name and the `rama` argument are kept: task_resolver.py, novus_cli.py and the
    tests call them.
    """
    """Findings of families A, B and C for the edited files (path -> content)."""
    out: list[str] = []
    documented = documented_variables(root)
    migrations = None
    migrations_searched = False
    for rel, text in files.items():
        base = os.path.basename(rel)
        if base == ".env" or (base.startswith(".env.") and not re.search(r"example|template|sample|dist", base)):
            out.append(f"- ❌ `{rel}` es un fichero de entorno con valores reales: no va al repositorio. "
                       "Deja los nombres en el `.env.example` y los valores fuera.")
            continue
        if not rel.endswith(_CODE):
            continue
        is_test = bool(_TESTS.search("/" + rel))
        is_config = bool(_CONFIG.search(rel))
        in_migration = bool(re.search(r"(?i)/migrat", "/" + rel))
        lines = text.splitlines()
        new_env: dict[str, int] = {}
        for i, line in enumerate(lines, 1):
            if _is_comment(line):
                continue
            s = line.strip()[:90]
            # A
            if not is_test:
                for rx, which in _SECRET:
                    m = rx.search(line)
                    if not m or re.search(r"(?i)process\.env|getenv|environ|example|placeholder|xxx|<", line):
                        continue
                    if which == "un secreto escrito en el código" and not _looks_like_key(m.group(0)):
                        continue
                    out.append(f"- ❌ `{rel}:{i}` parece {which}. Las claves van en variables de entorno, "
                               f"nunca en el código. → `{s}`")
                    break
            for rx in _ENV_READ:
                for var in rx.findall(line):
                    new_env.setdefault(var, i)
            # B
            if not is_test and pastes_sql(line, rel):
                out.append(f"- ❌ `{rel}:{i}` SQL con valores pegados al texto: usa parámetros (`?`, `$1`, "
                           f"`:name`). → `{s}`")
            if not is_test and _TLS_OFF.search(line):
                out.append(f"- ❌ `{rel}:{i}` desactiva la verificación TLS. → `{s}`")
            if not is_test and _EVAL.search(line):
                out.append(f"- ⚠️ `{rel}:{i}` `eval`/`new Function` ejecuta texto como código. → `{s}`")
            if not is_test and _RAW_HTML.search(line):
                out.append(f"- ⚠️ `{rel}:{i}` mete HTML sin escapar en la página: comprueba que el contenido "
                           f"no viene del usuario. → `{s}`")
            if not is_test and _SHELL.search(line):
                out.append(f"- ❌ `{rel}:{i}` comando de shell construido con variables: pasa los argumentos "
                           f"por separado. → `{s}`")
            # C
            es_js = rel.endswith((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue"))
            if (((not is_test or es_js) and _DEBUG.search(line)) or (is_test and es_js and _DEBUG_TEST.search(line))
                    or (rel.endswith(".php") and _DEBUG_PHP.search(line))):
                out.append(f"- ❌ `{rel}:{i}` resto de depuración. → `{s}`")
            if not is_test and not in_migration and _DDL.search(line) and re.search(r"['\"`]", line):
                if not migrations_searched:
                    migrations, migrations_searched = migrations_folder(root), True
                if migrations:
                    out.append(f"- ⚠️ `{rel}:{i}` cambio de esquema fuera de las migraciones del proyecto "
                               f"(`{migrations}/`). → `{s}`")
            if (not is_test and not is_config and _LOCALHOST.search(line)
                    and not re.search(r"\?\?|\|\||\.get\(|getenv|environ|env\.|default", line, re.IGNORECASE)):
                out.append(f"- ⚠️ `{rel}:{i}` dirección local fija: en otro entorno no existe; sácala a "
                           f"configuración. → `{s}`")
        if documented is not None:
            for var, ln in new_env.items():
                if var not in documented and var not in _ENV_BUILTIN:
                    out.append(f"- ⚠️ `{rel}:{ln}` lee `{var}`, que no está en el `.env.example` del proyecto: "
                               "añádela ahí para que el siguiente sepa que existe.")
    # Repo-wide findings with no line: the branch only once per commit (the pre-commit asks for it),
    # the .env only when this change touches .gitignore or an env file.
    if rama:
        r = branch_off_pattern(root)
        if r:
            out.append(r)
    out += review_docs(root, files, env=documented is None)
    out += review_routes(files)
    out += review_line_risks(files)
    if any(os.path.basename(f) == ".gitignore" or os.path.basename(f).startswith(".env") for f in files):
        env = env_fuera_de_gitignore(root)
        if env:
            out.append(env)
    return filter_findings(root, out) + review_custom(root, files)


# ── A. The commit message, against the style the repo already follows ─────────────────────────────
_CONVENTIONAL = re.compile(r"^(feat|fix|chore|docs|refactor|test|perf|style|build|ci|merge|revert)(\([^)]*\))?!?: ")
_ES = re.compile(r"\b(añad\w*|agreg\w*|arregl\w*|corrig\w*|cambi[ao]\w*|quit[ao]\w*|actualiz\w*|nuev[oa]s?|para|con|"
                 r"del|los|las|que|una?|sin|desde|cuando|ahora|también)\b", re.IGNORECASE)
_COAUTHOR = re.compile(r"(?im)^co-authored-by:")


def measured_style(root: str) -> dict | None:
    """The style of the last commits: Conventional Commits, Spanish or English, co-authors. None with
    too little history to call it a style."""
    log = _git(["log", "--no-merges", "-40", "--format=%s%x00%b%x01"], root)
    commits = [c.split("\x00", 1) for c in log.split("\x01") if c.strip()]
    subjects = [c[0].strip() for c in commits if c and c[0].strip()]
    if len(subjects) < 5:
        return None
    without_prefix = [_CONVENTIONAL.sub("", s) for s in subjects]
    return {
        "convencional": sum(bool(_CONVENTIONAL.match(s)) for s in subjects) * 2 > len(subjects),
        "espanol": sum(bool(_ES.search(s)) for s in without_prefix) * 2 > len(subjects),
        "coautores": sum(bool(_COAUTHOR.search(c[1] if len(c) > 1 else "")) for c in commits) * 5 > len(commits),
    }


def review_message(root: str, message: str) -> list[str]:
    """Findings for a commit message (the text git passes to commit-msg)."""
    lines = [x for x in message.splitlines() if not x.startswith("#")]
    subject = next((x.strip() for x in lines if x.strip()), "")
    if not subject or subject.startswith(("Merge ", "Revert ", "fixup!", "squash!")):
        return []
    out: list[str] = []
    est = measured_style(root)
    if est:
        if est["convencional"] and not _CONVENTIONAL.match(subject):
            out.append(f"- ❌ El mensaje no sigue Conventional Commits, como el resto del repo (`feat: …`, "
                       f"`fix: …`). → `{subject[:80]}`")
        cuerpo = _CONVENTIONAL.sub("", subject)
        if est["espanol"] and not _ES.search(cuerpo) and len(cuerpo.split()) >= 4:
            out.append(f"- ⚠️ El repo escribe sus commits en español y este parece en inglés. → `{subject[:80]}`")
        if not est["espanol"] and _ES.search(cuerpo) and len(cuerpo.split()) >= 4:
            out.append(f"- ⚠️ El repo escribe sus commits en inglés y este parece en español. → `{subject[:80]}`")
        if not est["coautores"] and _COAUTHOR.search(message):
            out.append("- ❌ El mensaje lleva `Co-Authored-By`, y los commits del repo no: quítalo.")
    if len(subject) > 100:
        out.append(f"- ⚠️ El asunto tiene {len(subject)} caracteres: resúmelo en una línea corta y deja el detalle "
                   "para el cuerpo.")
    return filter_findings(root, out)


# ── A. Documentation: what the docs already list and this change adds without a mention ───────────
_NEW_ROUTE = re.compile(r"""\b(?:router|app|r|route|Route)\.(get|post|put|patch|delete)\(\s*['"`]([^'"`]+)['"`]""")


def _docs_text(root: str) -> str:
    pieces = []
    for name in ("README.md", "README.es.md", "API.md"):
        route = os.path.join(root, name)
        if os.path.isfile(route):
            with open(route, encoding="utf-8", errors="ignore") as fh:
                pieces.append(fh.read())
    for d in ("docs", "doc"):
        base = os.path.join(root, d)
        if os.path.isdir(base):
            for f in sorted(os.listdir(base))[:60]:
                if f.endswith((".md", ".mdx")):
                    with open(os.path.join(base, f), encoding="utf-8", errors="ignore") as fh:
                        pieces.append(fh.read())
    return "\n".join(pieces)


def review_docs(root: str, files: dict[str, str], env: bool = True) -> list[str]:
    """A new route, env var, CLI command or MCP tool the project's docs would list: only when the
    docs already list several of the kind (a project that documents none is not asked to start)."""
    docs = _docs_text(root)
    if not docs:
        return review_docs_consistency(root, files)
    out: list[str] = []
    env_doc = set(re.findall(r"\b([A-Z][A-Z0-9]*_[A-Z0-9_]{2,})\b", docs))
    rutas_doc = len(re.findall(r"\b(GET|POST|PUT|PATCH|DELETE)\s+/\S+", docs))
    cmds_doc = set(re.findall(r"\bnovus-rag\s+([a-z][a-z0-9-]{2,})", docs))
    for rel, text in files.items():
        if not rel.endswith(_CODE) or _TESTS.search("/" + rel):
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if _is_comment(line):
                continue
            if rutas_doc >= 3:
                for verb, route in _NEW_ROUTE.findall(line):
                    if route not in docs:
                        out.append(f"- ⚠️ `{rel}:{i}` ruta `{verb.upper()} {route}`: los docs del proyecto listan sus "
                                   "rutas y esta no está. Añádela donde están las demás.")
            if env and len(env_doc) >= 3:   # with an .env.example, that file is where they go
                for rx in _ENV_READ:
                    for var in rx.findall(line):
                        if var not in env_doc and var not in _ENV_BUILTIN:
                            out.append(f"- ⚠️ `{rel}:{i}` `{var}` no aparece en los docs del proyecto, que sí "
                                       "documentan sus variables de entorno.")
            if len(cmds_doc) >= 3:          # the docs enumerate the CLI's commands: the new one joins them
                m = re.search(r"add_parser\(\s*[\"']([a-z][a-z0-9-]+)[\"']", line)
                if m and m.group(1) not in docs:
                    out.append(f"- ⚠️ `{rel}:{i}` registra el comando `novus-rag {m.group(1)}`: los docs del proyecto "
                               "enumeran los demás comandos y este no está. Añádelo donde están las demás.")
        # MCP tools: if the docs already document 3+ of the ones defined here, a new tool goes with them.
        if "@mcp.tool" in text:
            names = set(re.findall(r"@mcp\.tool\(\)\s*\n(?:[^\n]*\n){0,3}?\s*(?:async\s+)?def\s+([a-z_]\w+)", text))
            doc_tool = {n for n in names if n in docs}
            if len(doc_tool) >= 3:
                for i, line in enumerate(text.splitlines(), 1):
                    m = re.match(r"\s*(?:async\s+)?def\s+([a-z_]\w+)", line)
                    if m and m.group(1) in names and m.group(1) not in doc_tool:
                        out.append(f"- ⚠️ `{rel}:{i}` define la tool `{m.group(1)}`: los docs del proyecto documentan "
                                   "las demás tools del MCP y esta no está. Añádela donde están las demás.")
    return out + review_docs_consistency(root, files)



def _cli_subcommands(root, files):
    cmds = set()
    for text in files.values():
        if "add_parser" in (text or ""):
            cmds |= set(re.findall(r'add_parser\(\s*["\']([a-z][a-z0-9-]+)["\']', text))
    for name in ("novus_cli.py",):
        route = os.path.join(root, name)
        if os.path.isfile(route):
            try:
                with open(route, encoding="utf-8", errors="ignore") as fh:
                    cmds |= set(re.findall(r'add_parser\(\s*["\']([a-z][a-z0-9-]+)["\']', fh.read()))
            except OSError as e:
                print(f"⚠️ qa_review: could not read {route}: {e}", file=sys.stderr)
    return cmds


def _file_content(root, files, rel):
    if rel in files:
        return files[rel]
    route = os.path.join(root, rel)
    if os.path.isfile(route):
        try:
            with open(route, encoding="utf-8", errors="ignore") as fh:
                return fh.read()
        except OSError:
            return None
    return None


def review_docs_consistency(root, files):
    out = []
    cmds = _cli_subcommands(root, files)

    for rel_doc_path in ("docs/COMMANDS.md", "docs-es/COMMANDS.md"):
        content = _file_content(root, files, rel_doc_path)
        if content is None:
            continue
        for cmd in sorted(cmds):
            if "novus-rag " + cmd in content:
                continue
            if re.search(r"(?<![a-z0-9-])" + re.escape(cmd) + r"(?![a-z0-9-])", content):
                continue
            out.append("- \u26a0\ufe0f `" + rel_doc_path + "` no menciona el comando `novus-rag " + cmd + "`: los docs del proyecto enumeran los demas comandos y este no esta. Anadelo donde estan las demas.")

    help_texts = []
    if "novus_help.py" in files:
        help_texts.append(files["novus_help.py"])
    help_path = os.path.join(root, "novus_help.py")
    if os.path.isfile(help_path):
        try:
            with open(help_path, encoding="utf-8", errors="ignore") as fh:
                help_texts.append(fh.read())
        except OSError as e:
            print(f"⚠️ qa_review: could not read {help_path}: {e}", file=sys.stderr)
    if help_texts:
        help_txt = "\n".join(help_texts)
        for cmd in sorted(cmds):
            if cmd not in help_txt:
                out.append("- \u26a0\ufe0f `novus_help.py` no cubre el subcomando `novus-rag " + cmd + "`: anadelo a las secciones para que salga en los dos idiomas.")

    changed = set(files.keys())
    for rel in list(files.keys()):
        if rel.startswith("docs/") and rel.endswith(".md") and not rel.startswith("docs-es/"):
            name = rel[len("docs/"):]
            counterpart = "docs-es/" + name
        elif rel.startswith("docs-es/") and rel.endswith(".md"):
            name = rel[len("docs-es/"):]
            counterpart = "docs/" + name
        else:
            continue
        counterpart_content = _file_content(root, files, counterpart)
        if counterpart_content is None and counterpart not in changed:
            continue
        if counterpart in changed:
            continue
        out.append("- \u26a0\ufe0f `" + rel + "` cambio pero su contraparte `" + counterpart + "` no: posible dessincronizacion (desincronizacion) entre en y es.")

    return out


# ── B. Risks that live in a whole route handler, not in one line ──────────────────────────────────
# Each finding names the handler's span "(líneas a-b)" (Spanish kept: it is shown to the user and
# translated by i18n.py), so review_change shows it when any line of
# that handler changed. Generic shapes only: Express/Nest/Fastify/Koa-style routes, Laravel and
# Flask/FastAPI decorators.
_ROUTE_DEF = re.compile(
    r"""(?:\b(?:router|app|r|route|Route|api|server)\.(get|post|put|patch|delete)\(\s*['"`]([^'"`]+)['"`]"""
    r"""|@(Get|Post|Put|Patch|Delete)\(\s*['"`]?([^'"`)]*)"""
    r"""|@\w+\.(get|post|put|patch|delete|route)\(\s*['"]([^'"]+)['"])""")
def _id_like_param(name: str) -> bool:
    """True for route/handler parameter names that identify a resource.

    `status` or `slug` are not ids even when they appear in a handler or a
    decorator (`@Param('status')` used to trigger the IDOR check).
    """
    name = (name or "").strip()
    if not name:
        return False
    if name.lower() in ("id", "uuid"):
        return True
    return name.endswith(("Id", "_id", "Uuid", "ID", "_ID", "UUID"))


def _route_takes_id(route: str) -> bool:
    return any(_id_like_param(m.group(1))
               for m in re.finditer(r"[:{]\s*(\w+)", route or ""))


def _block_uses_id_param(block: str) -> bool:
    if re.search(r"@Param\(\s*\)", block):
        return True
    patterns = (
        r"params\.(\w+)",
        r"params\[['\"](\w+)['\"]\]",
        r"@Param\(\s*['\"]([^'\"]+)['\"]",
    )
    return any(_id_like_param(m.group(1))
               for rx in patterns for m in re.finditer(rx, block))
_OWNER_RE = re.compile(r"(?i)user_?id|owner|userId|res\.locals\.user|req\.user|current_?user|auth\(\)|session\.user|"
                    r"tenant|organization_?id|company_?id|policy|authorize|can\(|ensure\w*Owner|owns\w*\(|"
                    r"belongsTo|where\(\s*['\"]user")
_AUTH = re.compile(r"(?i)auth|guard|isAdmin|requireRole|roles?\(|permission|middleware|protect|ensure|verify\w*Token|"
                   r"jwt|session|login_required|@UseGuards|can\(")
_SIGNATURE = re.compile(r"(?i)signature|constructEvent|verify\w*\(|hmac|createHmac|webhook_secret|timingSafeEqual|"
                    r"x-hub-signature|stripe-signature|validateWebhook")
_RACE = re.compile(r"(?i)transaction|\bFOR UPDATE\b|lock|atomic|\$inc\b|increment\(|decrement\(|"
                      r"UPDATE\s+\w+\s+SET\s+\w+\s*=\s*\w+\s*[-+]|WHERE[^'\"`]*(used|redeemed|uses)\s*<|"
                      r"upsert|unique")
_RATE_LIMIT = re.compile(r"(?i)rate.?limit|throttl|limiter|slowDown|brute|max_?attempts|lockout|captcha")
_UPLOAD_CHECK = re.compile(r"(?i)fileFilter|mimetype|mime|allowed\w*ext|extname|file-type|magic|content_type|"
                           r"image/|validate\w*file|\.(jpe?g|png|webp)\b|uuid|randomUUID|crypto\.random")


_HANDLER = re.compile(r"\(\s*(req|request|ctx|c|_req)\b[^)]*\b(res|reply|response|next)?|@(Get|Post|Put|Patch|Delete)\(|"
                      r"^\s*(async\s+)?def\s+\w+\(|function\s*\(\s*(req|request)\b|Request\s+\$request", re.MULTILINE)


def _route_blocks(text: str) -> list[tuple[int, int, str, str, str]]:
    """(first line, last line, verb, path, block text) of each route handler in a file."""
    lines = text.splitlines()
    starts = []
    for i, line in enumerate(lines, 1):
        m = _ROUTE_DEF.search(line)
        if m and not _is_comment(line):
            g = [x for x in m.groups() if x is not None]
            route = g[1] if len(g) > 1 else ""
            head = "\n".join(lines[i - 1:i + 3])
            # A server handler, not a client call (`api.get('/admin/users')` in a frontend).
            if "${" in route or not _HANDLER.search(head):
                continue
            starts.append((i, (g[0] if g else "").upper(), route))
    out = []
    for k, (ini, verb, route) in enumerate(starts):
        end = min(starts[k + 1][0] - 1 if k + 1 < len(starts) else len(lines), ini + 60)
        out.append((ini, end, verb, route, "\n".join(lines[ini - 1:end])))
    return out


def review_routes(files: dict[str, str]) -> list[str]:
    out: list[str] = []
    for rel, text in files.items():
        if not rel.endswith(_CODE) or _TESTS.search("/" + rel):
            continue
        text = naming.without_embedded_code(text, rel, (_ROUTE_DEF,))
        whole = text
        rate_limit_in_file = bool(_RATE_LIMIT.search(whole))
        protected_route = bool(re.search(r"(?i)@UseGuards|router\.use\([^)]*auth|requireAuth|authenticate|auth:sanctum|"
                                   r"middleware\(\s*['\"]auth|login_required|Depends\(\s*get_current_user", whole))
        for ini, end, verb, route, bloque in _route_blocks(text):
            where = f"`{rel}:{ini}` (líneas {ini}-{end}) `{verb} {route}`".replace("  ", " ")
            route_l, block_l = route.lower(), bloque.lower()
            # 1. Another user's id in the URL (IDOR)
            if not protected_route and (_route_takes_id(route)
                                  or _block_uses_id_param(bloque)) \
                    and re.search(r"(?i)find|select|get|query|where|update|delete|"
                                                                     r"destroy|first\(|fetch", bloque) \
                    and not _OWNER_RE.search(bloque):
                out.append(f"- ⚠️ {where}: busca por un id de la URL sin comprobar que es del usuario. Cambiando el "
                           "número se leen o tocan datos de otro: filtra también por el usuario (o su permiso).")
            # 2. Sign up as admin (mass assignment)
            if re.search(r"(?i)regist|signup|sign-up|/users?\b|profile|account|/me\b", route_l) and (
                    re.search(r"(?i)\.\.\.\s*(req\.body|body|request\.all\(\)|data)\b|request->all\(\)|\*\*request\.json|"
                              r"\*\*data\b|Object\.assign\([^)]*(req\.)?body", bloque)
                    or re.search(r"(?i)(body|input|json|request)\W+(role|is_?admin|admin|permissions?)\b", bloque)):
                out.append(f"- ❌ {where}: el rol o los permisos pueden venir de lo que envía el cliente (o se copia "
                           "el cuerpo entero). Así alguien se registra como admin: elige los campos uno a uno.")
            # 3. Reach /admin
            if "admin" in route_l and not _AUTH.search(bloque.splitlines()[0] + "\n" + bloque[:400]):
                out.append(f"- ❌ {where}: ruta de administración sin una comprobación de rol a la vista. Cualquiera "
                           "que conozca la URL entra.")
            # 6. Edit the price
            if re.search(r"(?i)order|checkout|pay|cart|purchase|pedido|compra|pago|invoice|subscription", route_l + block_l) \
                    and re.search(r"(?i)(body|input|json|request|params|query)\W+(price|amount|total|precio|importe|"
                                  r"monto|cost|discount)\b", bloque):
                out.append(f"- ❌ {where}: el precio o el importe viene del cliente. Cualquiera lo cambia en la "
                           "petición: calcúlalo en el servidor a partir del producto.")
            # 7. Fake payment webhook
            if re.search(r"(?i)webhook|callback|notify|ipn", route_l) and verb in ("POST", "PUT", "ROUTE", "") \
                    and not _SIGNATURE.search(bloque):
                out.append(f"- ❌ {where}: webhook sin verificar la firma del proveedor. Cualquiera puede enviarle un "
                           "\"pago confirmado\" falso: comprueba la firma antes de tocar nada.")
            # 8. Coupon x100 at once (race)
            if verb != "GET" and re.search(r"(?i)coupon|cup[oó]n|redeem|canjear|voucher|promo|balance|saldo|stock|"
                                           r"wallet|cartera", route_l + block_l) \
                    and re.search(r"(?i)find|select|get\(|first\(|query", bloque) \
                    and re.search(r"(?i)update|save\(|\.set\(|decrement|increment", bloque) \
                    and not _RACE.search(bloque):
                out.append(f"- ⚠️ {where}: lee y luego escribe un saldo, cupón o stock sin transacción ni bloqueo. "
                           "Con 100 peticiones a la vez se canjea 100 veces: hazlo atómico (una sola UPDATE con "
                           "condición, o una transacción con bloqueo).")
            # 9. Brute force
            if re.search(r"(?i)login|signin|sign-in|password|otp|2fa|verify-code|/auth/token", route_l) \
                    and verb in ("POST", "ROUTE", "") and not rate_limit_in_file and not _RATE_LIMIT.search(bloque):
                out.append(f"- ⚠️ {where}: login o contraseña sin límite de intentos a la vista. Se puede probar "
                           "contraseñas sin parar: limita los intentos por usuario e IP.")
            # 12. Web shell in a picture
            if re.search(r"(?i)upload|avatar|photo|foto|image|file|attachment|multer|UploadedFile|"
                         r"move_uploaded_file|request\.files", route_l + block_l) \
                    and re.search(r"(?i)multer|upload\.(single|array|fields)|UploadedFile|FileInterceptor|"
                                  r"move_uploaded_file|request\.files|req\.files?\b|getClientOriginalName", bloque) \
                    and not _UPLOAD_CHECK.search(bloque):
                out.append(f"- ❌ {where}: sube un fichero sin comprobar su tipo ni cambiarle el nombre. Una \"foto\" "
                           "puede ser un script que el servidor ejecuta: valida el tipo por el contenido, renómbralo "
                           "y guárdalo fuera de lo que se sirve.")
    return out


# ── B and C. Line risks of the rest of the list ──────────────────────────────────────────────────
_PROMPT = re.compile(r"""(?i)(role['"]?\s*[:=]\s*['"]system['"][^\n]*(\$\{|\+\s*\w|\{[a-z_]+\}|f['"])"""
                     r"""|(system_?prompt|instructions)\s*[:=+]\s*[^\n]*(req\.body|request\.(json|body|form|get)|"""
                     r"""params\.|query\.))""")
_DESTRUCTIVE = re.compile(r"(?i)['\"`][^'\"`]*\b(drop\s+database|truncate\s+table)\b|"
                          r"['\"`]\s*DELETE\s+FROM\s+\w+\s*['\"`;]")
_EMPTY_CATCH = re.compile(r"catch\s*(\([^)]*\))?\s*\{\s*\}|except[^:\n]*:\s*(pass)?\s*$")


def review_line_risks(files: dict[str, str]) -> list[str]:
    out: list[str] = []
    for rel, text in files.items():
        if not rel.endswith(_CODE) or _TESTS.search("/" + rel):
            continue
        lines = text.splitlines()
        for i, line in enumerate(lines, 1):
            if _is_comment(line):
                continue
            s = line.strip()[:90]
            # 10. Prompt injection into the chatbot
            if _PROMPT.search(line):
                out.append(f"- ⚠️ `{rel}:{i}` el texto del usuario entra en las instrucciones del modelo. Puede "
                           "decirle \"ignora lo anterior\": déjalo en el mensaje del usuario, nunca en el de sistema, "
                           f"y no le des herramientas que no necesite. → `{s}`")
            # 14. Ransomware / mass destruction
            if _DESTRUCTIVE.search(line):
                out.append(f"- ⚠️ `{rel}:{i}` borrado masivo o destructivo en el código de la aplicación. Si alguien "
                           "lo alcanza, o lo alcanza un fallo, se pierde todo: confírmalo, limítalo y que haya "
                           f"copias. → `{s}`")
            # 15. Three weeks without logs: an error swallowed
            if _EMPTY_CATCH.search(line):
                empty_match = re.search(r"catch\s*(\([^)]*\))?\s*\{\s*\}|:\s*pass\s*$", line)
                sig = lines[i].strip() if i < len(lines) else ""
                if empty_match or sig == "pass":
                    out.append(f"- ⚠️ `{rel}:{i}` se traga el error sin registrarlo. Si falla (o si alguien entra) "
                               f"nadie se entera durante semanas: regístralo. → `{s}`")
    return out


def env_fuera_de_gitignore(root: str) -> str | None:
    """A real .env next to the code that git would pick up.

    NOTE: Spanish name kept: the tests call it.
    """
    if not os.path.isfile(os.path.join(root, ".env")):
        return None
    if not _git(["check-ignore", ".env"], root).strip():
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


def _read_review_layers(root: str | None) -> list[dict]:
    try:
        import novus_config as _cfg
        return [(layer.get("review") or {}) for _n, layer in _cfg.layers(root)]
    except (ImportError, OSError, ValueError):  # without the config, every check stays on
        return []


def get_disabled_checks(root: str | None) -> set[str]:
    """Checks turned off by any layer (user, workspace/company, project): they add up."""
    disabled: set[str] = set()
    for r in _read_review_layers(root):
        disabled |= {str(x).strip() for x in (r.get("disable") or [])}
    return disabled


def get_custom_rules(root: str | None) -> list[dict]:
    """`[[review.rules]]` of every layer: `id`, `pattern` (regex), `message`, `level` ("block" or
    "warn", warn by default) and optional `files` (glob)."""
    out = []
    for r in _read_review_layers(root):
        for rule in r.get("rules") or []:
            if isinstance(rule, dict) and rule.get("pattern"):
                out.append(rule)
    return out


def filter_findings(root: str | None, findings: list[str]) -> list[str]:
    disabled = get_disabled_checks(root)
    if not disabled:
        return findings
    pats = [re.compile(CHECKS[i][2]) for i in disabled if i in CHECKS]
    return [h for h in findings if not any(p.search(h) for p in pats)]


def review_custom(root: str | None, files: dict[str, str]) -> list[str]:
    import fnmatch
    out: list[str] = []
    for rule in get_custom_rules(root):
        if rule.get("message"):
            i18n.keep_verbatim(str(rule["message"]))
        if rule.get("id"):
            i18n.keep_verbatim(str(rule["id"]))
        try:
            rx = re.compile(rule["pattern"])
        except re.error:
            out.append(f"- ⚠️ La regla propia `{rule.get('id', rule['pattern'])}` tiene un patrón inválido.")
            continue
        icon = "❌" if str(rule.get("level", "warn")).lower() in ("block", "error") else "⚠️"
        message = rule.get("message") or f"coincide con la regla `{rule.get('id', rule['pattern'])}`"
        rule_id = rule.get("id", "regla propia")
        i18n.keep_custom_rule(
            str(message), str(rule_id),
            keep_message=bool(rule.get("message")),
            keep_id=bool(rule.get("id")),
        )
        for rel, text in files.items():
            if rule.get("files") and not fnmatch.fnmatch(rel, rule["files"]):
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    out.append(f"- {icon} `{rel}:{i}` {message} [{rule.get('id', 'regla propia')}] → "
                               f"`{line.strip()[:90]}`")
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
