"""English output contract for review, naming and task-probe messages.

The tests run the real detectors on small synthetic inputs and translate the
messages exactly as the CLI/MCP does. They also inspect ``qa_review.py`` with
AST so a new fixed Spanish message cannot silently bypass ``i18n.py``.
"""
from __future__ import annotations

import ast
import asyncio
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import i18n
import naming
import qa_review as qa
import task_resolver as tr

ROOT = Path(__file__).resolve().parents[1]

# High-signal Spanish words from the review/naming/probe messages. English
# words that are also Spanish (error, normal, total...) are left out; accents
# are checked separately.
_SPANISH_WORDS = {
    "el", "la", "los", "las", "del", "que", "una", "un", "para", "por", "con", "sin", "se", "su",
    "sus", "al", "es", "son", "hay", "de", "en", "lo", "le", "les", "como", "más", "pero", "si",
    "ya", "cuando", "donde", "desde", "hasta", "entre", "sobre", "también", "cada", "todo", "toda",
    "todos", "todas", "otro", "otra", "este", "esta", "estos", "estas", "ese", "esa", "fichero",
    "ficheros", "archivo", "archivos", "regla", "reglas", "proyecto", "proyectos", "clave", "claves",
    "entorno", "código", "línea", "líneas", "rama", "ramas", "mensaje", "mensajes", "escribe", "parece",
    "usa", "usan", "sigue", "patrón", "nombre", "nombres", "tabla", "tablas", "columna", "columnas",
    "ruta", "rutas", "servicio", "controlador", "datos", "consultas", "llaman", "llamadores", "prueba",
    "pruebas", "verificación", "errores", "seguridad", "inyección", "precio", "importe", "saldo", "cupón",
    "intentos", "contraseña", "sube", "borrado", "masivo", "destructivo", "traga", "registrarlo",
    "depuración", "esquema", "migraciones", "dirección", "fija", "comprobación", "añade", "añádela",
    "añádelo", "quita", "revisa", "actualiza", "actualízalos", "siguen", "funcionando", "cambio", "cambios",
    "índice", "indexado", "indexada", "disponible", "falló", "revisor", "incompleta", "aprobación",
    "ejecutada", "obsoleta", "redefínela", "sonda", "tarea", "abierta", "falta", "nunca", "bloqueado",
    "corrige", "emergencia", "detalle", "cuerpo", "asunto", "caracteres", "resúmelo", "corta", "deja",
    "inglés", "español", "mayoría", "tipa", "fuerte", "acceso", "repositorio", "validación", "propia",
    "inválido", "coincide", "medido", "métodos", "verbo", "principio", "sinónimo", "prefijo", "sufijo",
    "minúsculas", "foráneas", "booleana", "segmentos", "contraparte", "desincronizacion",
    "desincronización", "menciona", "comandos", "documentan", "subcomando", "leer", "leídos", "completarse",
    "comprobaciones", "pudieron", "aplicaron", "análisis", "impacto", "revisar", "hallazgos", "pendientes",
    "repetir", "presupuesto", "resultado", "herramienta", "declarar", "petición", "servidor", "producto",
    "contenido", "público", "adjunto", "imagen", "hecho", "solo", "verifica", "verifican", "vacío",
    "ningún", "ninguna", "alguno", "alguna", "mismo", "misma", "mayor", "menor", "antes", "después",
    "siempre", "ahora", "aquí", "allí", "así", "bien", "mal", "muy", "poco", "mucho", "tanto", "cuanto",
    "cual", "quien", "esto", "eso", "algo", "nada", "alguien", "nadie", "cualquiera", "demás", "varios",
    "varias", "ignora", "anterior", "conozca", "entra", "cambia", "calcúlalo", "partir", "comprueba",
    "tocar", "veces", "hazlo", "atómico", "sola", "condición", "transacción", "bloqueo", "parar", "limita",
    "renómbralo", "guárdalo", "sirve", "pierde", "confírmalo", "limítalo", "copias", "semanas", "entera",
    "día", "falla", "durante", "probar", "puede", "pueden", "pueda", "viene", "lleva", "llevan", "usar",
    "usando", "crear", "crea", "nuevo", "nueva", "nuevos", "nuevas", "debe", "deben", "hacer", "hace",
    "hacen", "sido", "siendo", "estar", "está", "están", "fue", "fueron", "ser", "tiene", "tienen",
    "tener", "ver", "visto", "vista", "dice", "dicen", "decir", "solamente", "tampoco", "además", "incluso",
    "aunque", "mientras", "porque", "pues", "entonces", "luego", "primero", "segundo", "tercero",
    "finalmente", "ejemplo", "sino", "hacia", "contra", "según", "mediante", "bajo", "unos", "unas", "esos",
    "esas", "aquel", "aquella", "nuestro", "nuestra", "vuestro", "ellos", "ellas", "tuyo", "tuya", "suyo",
    "suya", "aquello", "algunos", "algunas", "ninguno", "cuales", "qué", "quién", "cuál", "dónde",
    "cuándo", "cómo", "cuánto", "tan", "menos", "mucha", "muchos", "muchas", "poca", "pocos", "pocas",
    "bastante", "demasiado", "sendos", "ambos", "ambas", "mismas", "otros", "otras", "tales", "semejante",
    "salvo", "excepto", "conforme", "hoy", "mañana", "pronto", "tarde", "jamás", "todavía", "aún", "casi",
    "apenas", "únicamente", "ahí", "allá", "acá", "cerca", "lejos", "arriba", "abajo", "dentro", "fuera",
    "delante", "detrás", "encima", "debajo", "alrededor", "enfrente", "frente", "junto", "aparte", "mitad",
    "doble", "triple", "número", "texto", "palabra", "frase", "aviso", "búsqueda", "mejora", "problema",
    "solución", "pregunta", "respuesta", "opción", "elección", "decisión", "función", "objeto", "constante",
    "operador", "expresión", "sentencia", "bloque", "sección", "cabecera", "párrafo", "título", "enlace",
    "carpeta", "directorio", "versión", "cobertura", "calidad", "rendimiento", "memoria", "disco", "usuarios",
    "persona", "equipo", "empresa", "sistema", "aplicación", "programa", "proceso", "plan", "objetivo",
    "meta", "requisito", "restricción", "límite", "máximo", "mínimo", "completo", "incorrecto", "inválida",
    "disponibles", "obsoleto", "viejo", "actuales", "anteriores", "primera", "segunda", "tercera", "último",
    "última", "único", "distinto", "diferente", "similar", "igual", "altos", "bajos", "largos", "cortos",
    "grande", "pequeño", "fácil", "difícil", "rápido", "lento", "bueno", "malo", "mejor", "peor",
    "verdadero", "falso", "cierto", "seguro", "posible", "imposible", "necesario", "importante", "especial",
    "común", "raro", "preparado", "abierto", "cerrado", "activo", "inactivo", "parcial",
}

_ACCENTS = re.compile(r"[áéíóúñü¿¡]")
_WORD = re.compile(r"[a-záéíóúñü]+")
_CODE_SPAN = re.compile(r"`[^`\n]*`")
_SPANISH_HINT = re.compile(
    r"[áéíóúñü]|\b(?:el|la|los|las|del|que|una|para|por|con|sin|se|su|sus|al|es|son|hay|de|en|lo|"
    r"como|pero|ya|cuando|donde|desde|hasta|entre|sobre|también|cada|todo|toda|parece|usa|usan|"
    r"sigue|fichero|regla|proyecto|clave|entorno|código|línea|rama|mensaje|nombre|tabla|columna|"
    r"ruta|ruta|sonda|tarea|nunca|falta|revisa|añade|añádela|añádelo|quita|deja|corta|solo)\b",
    re.IGNORECASE,
)


def _without_code(text: str) -> str:
    # Drop the cited code at the end of a finding (` → \`...\``); it may itself
    # contain backticks (template strings), so a span regex alone is not enough.
    plain = re.sub(r"\s*→\s*`.*$", "", text, flags=re.MULTILINE)
    return _CODE_SPAN.sub("", plain).replace("between en and es", "between languages")


def _is_spanish_text(value: str) -> bool:
    plain = _without_code(value)
    if _ACCENTS.search(plain):
        return True
    return bool(set(_WORD.findall(plain.lower())) & _SPANISH_WORDS)


def _assert_no_spanish(message: str) -> None:
    plain = _without_code(message)
    assert not _ACCENTS.search(plain), f"accented Spanish left in {message!r}"
    bad = sorted(set(_WORD.findall(plain.lower())) & _SPANISH_WORDS)
    assert not bad, f"Spanish words {bad} left in {message!r}"


def _assert_english(message: str) -> str:
    out = i18n.traducir(message, "en")
    assert out != message, f"not translated: {message!r}"
    _assert_no_spanish(out)
    return out


@pytest.fixture(autouse=True)
def _isolate_git_config(tmp_path_factory, monkeypatch):
    empty_config = tmp_path_factory.mktemp("git-config") / "gitconfig"
    empty_config.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture(autouse=True)
def _isolate_config(tmp_path, monkeypatch):
    import novus_config as cfg
    monkeypatch.setattr(cfg, "USER_CONFIG", str(tmp_path / "sin-config.toml"))
    monkeypatch.setattr(cfg, "WORKSPACES_DIR", str(tmp_path / "sin-workspaces"))
    cfg.load_state.cache_clear()
    yield
    cfg.load_state.cache_clear()


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _init_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "base.ts").write_text("export const base = 1;\n", encoding="utf-8")
    _git(repo, "add", "base.ts")
    _git(repo, "commit", "-qm", "init")
    return repo


def _qa_revisar_findings(tmp_path: Path) -> list[str]:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "src" / "migrations").mkdir(parents=True)
    (root / ".env").write_text("K=1\n", encoding="utf-8")
    (root / ".env.example").write_text("KNOWN=1\n", encoding="utf-8")

    files = {
        "src/a.ts": (
            "const k = 'AKIAABCDEFGHIJKLMNOP';\n"
            "const env = process.env.NEW_THING;\n"
            "debugger;\n"
            "const agent = new https.Agent({ rejectUnauthorized: false });\n"
            "eval(userInput);\n"
            "el.innerHTML = html;\n"
            "exec(`rm -rf ${dir}`);\n"
            "fetch('http://localhost:3000/api');\n"
            "const msgs = [{ role: 'system', content: `Eres un bot. ${req.body.text}` }];\n"
            "db.exec('DROP DATABASE app');\n"
            "try { x() } catch (e) {}\n"
            "db.exec(`ALTER TABLE notes ADD COLUMN x TEXT`);\n"
            "db.prepare(`SELECT * FROM notes WHERE id = ${id}`).get();\n"
        ),
        "src/routes.ts": (
            "router.get('/notes/:id', (req, res) => {\n"
            "  const n = repo.findById(req.params.id);\n"
            "  res.json(n);\n"
            "});\n"
            "router.post('/register', (req, res) => {\n"
            "  User.create({ ...req.body });\n"
            "});\n"
            "router.get('/admin/users', (req, res) => {\n"
            "  res.json(all());\n"
            "});\n"
            "router.post('/checkout', (req, res) => {\n"
            "  charge(req.body.amount);\n"
            "});\n"
            "router.post('/webhooks/stripe', (req, res) => {\n"
            "  markPaid(req.body);\n"
            "});\n"
            "router.post('/coupons/redeem', async (req, res) => {\n"
            "  const c = await repo.find(code);\n"
            "  if (c.uses < c.max) await repo.update(c.id, { uses: c.uses + 1 });\n"
            "});\n"
            "router.post('/login', (req, res) => {\n"
            "  check(req.body);\n"
            "});\n"
            "router.post('/avatar', upload.single('f'), (req, res) => {\n"
            "  fs.writeFile('public/' + req.file.originalname, b);\n"
            "});\n"
        ),
        ".env": "K=1\n",
        ".gitignore": "node_modules\n",
    }
    findings = qa.revisar(str(root), files, rama=False)

    repo = _init_repo(tmp_path, "repo-env")
    (repo / ".env").write_text("K=1\n", encoding="utf-8")
    (repo / ".gitignore").write_text("node_modules\n", encoding="utf-8")
    env_finding = qa.env_fuera_de_gitignore(str(repo))
    assert env_finding
    findings.append(env_finding)

    for b in ("feat/a", "feat/b", "fix/c", "fix/d"):
        _git(repo, "branch", b)
    _git(repo, "checkout", "-q", "-b", "cosa/nueva")
    branch_finding = qa.branch_off_pattern(str(repo))
    assert branch_finding
    findings.append(branch_finding)
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "sin-prefijo")
    branch_finding = qa.branch_off_pattern(str(repo))
    assert branch_finding
    findings.append(branch_finding)
    return findings


def test_qa_review_findings_are_translated(tmp_path):
    findings = _qa_revisar_findings(tmp_path)
    text = "\n".join(findings)
    for marker in (
        "parece", "es un fichero de entorno", "SQL con valores pegados", "verificación TLS",
        "`eval`/`new Function`", "HTML sin escapar", "comando de shell", "instrucciones del modelo",
        "id de la URL", "rol o los permisos", "ruta de administración", "precio o el importe",
        "webhook sin verificar", "sin transacción ni bloqueo", "límite de intentos", "sube un fichero",
        "borrado masivo", "se traga el error", "resto de depuración", "cambio de esquema",
        "dirección local fija", "no está en el `.env.example`", "no está en `.gitignore`",
        "no lleva prefijo", "usa el prefijo",
    ):
        assert marker in text, f"detector did not emit {marker!r}: {text}"
    for finding in findings:
        _assert_english(finding)


def _qa_docs_and_custom_findings(tmp_path: Path) -> list[str]:
    root = tmp_path / "docsproj"
    root.mkdir()
    (root / "docs").mkdir()
    (root / "README.md").write_text(
        "## API\n- GET /api/notes\n- POST /api/notes\n- DELETE /api/notes/:id\n\n"
        "## Env\nDB_PATH, API_TOKEN_TTL, LOG_LEVEL_X\n\n"
        "Use `novus-rag sync`, `novus-rag update`, `novus-rag pack` and `novus-rag exportar`.\n\n"
        "MCP tools: `search_novus_knowledge`, `remember`, `forget`, `project_memory`.\n",
        encoding="utf-8",
    )
    (root / "docs" / "COMMANDS.md").write_text(
        "Use `novus-rag sync`, `novus-rag update` and `novus-rag pack` daily.\n", encoding="utf-8")
    (root / "novus_help.py").write_text("HELP = 'sync update pack'\n", encoding="utf-8")
    files = {
        "src/routes.ts": (
            "router.post('/api/notes/:id/archive', h);\n"
            "const t = process.env.NEW_SETTING;\n"
        ),
        "src/cli.py": "sub.add_parser(\"exportar\").set_defaults(f=cmd_exportar)\n",
        "src/server.py": (
            "@mcp.tool()\nasync def search_novus_knowledge(q: str) -> str:\n    return q\n\n"
            "@mcp.tool()\nasync def remember(k: str) -> str:\n    return k\n\n"
            "@mcp.tool()\nasync def forget(k: str) -> str:\n    return k\n\n"
            "@mcp.tool()\nasync def project_memory(p: str) -> str:\n    return p\n\n"
            "@mcp.tool()\nasync def analyze_new_thing(q: str) -> str:\n    return q\n"
        ),
        "docs/ARCH.md": "# Arch\n",
    }
    (root / "docs-es").mkdir()
    (root / "docs-es" / "ARCH.md").write_text("# Arch\n", encoding="utf-8")
    findings = qa.revisar(str(root), files)
    text = "\n".join(findings)
    for marker in ("los docs del proyecto", "no menciona el comando",
                   "no cubre el subcomando", "contraparte", "analyze_new_thing"):
        assert marker in text, f"detector did not emit {marker!r}: {text}"

    (root / ".novus.toml").write_text(
        '[review]\ndisable = ["debug-leftovers"]\n\n'
        '[[review.rules]]\nid = "no-moment"\npattern = "from [\'\\"]moment[\'\\"]"\n'
        'message = "use date-fns, not moment"\nlevel = "block"\nfiles = "src/*"\n\n'
        '[[review.rules]]\nid = "no-lodash"\npattern = "lodash"\nlevel = "warn"\nfiles = "src/*"\n\n'
        '[[review.rules]]\nid = "bad"\npattern = "["\n',
        encoding="utf-8",
    )
    findings += qa.revisar(str(root), {"src/a.ts": "import m from 'moment';\nimport l from 'lodash';\ndebugger;\n"})
    return findings


def test_qa_review_docs_and_custom_rules_are_translated(tmp_path):
    findings = _qa_docs_and_custom_findings(tmp_path)
    text = "\n".join(findings)
    assert "patrón inválido" in text and "no-moment" in text and "coincide" in text
    for finding in findings:
        if "use date-fns, not moment" in finding:
            # A custom rule's own message is user text and must stay verbatim.
            out = i18n.traducir(finding, "en")
            assert "use date-fns, not moment" in out
            assert not _is_spanish_text(_without_code(out))
            continue
        out = _assert_english(finding)
        if "coincide con la regla" in finding:
            assert "matches the rule `no-lodash`" in out


def test_custom_rule_user_message_and_id_stay_verbatim_in_english(tmp_path):
    root = tmp_path / "customproj"
    root.mkdir()
    message = (
        "No uses moment en el proyecto: usa date-fns, tiene un patrón inválido; "
        "el proyecto usa su logger"
    )
    (root / ".novus.toml").write_text(
        '[[review.rules]]\n'
        'id = "regla propia"\n'
        'pattern = "moment"\n'
        f'message = "{message}"\n'
        'level = "block"\n'
        'files = "src/*"\n\n'
        '[[review.rules]]\n'
        'pattern = "lodash"\n'
        'level = "warn"\n'
        'files = "src/*"\n\n'
        '[[review.rules]]\n'
        'pattern = "["\n',
        encoding="utf-8",
    )
    findings = qa.review_custom(
        str(root), {"src/a.ts": "import m from 'moment';\nimport l from 'lodash';\n"})
    moment_es = next(f for f in findings if "No uses moment" in f)
    assert f"{message} [regla propia]" in moment_es
    moment_en = i18n.traducir(moment_es, "en")
    assert f"{message} [regla propia]" in moment_en
    assert "`import m from 'moment';`" in moment_en
    assert "\x00" not in moment_en

    lodash_en = i18n.traducir(next(f for f in findings if "lodash" in f), "en")
    assert "matches the rule `lodash`" in lodash_en
    assert "[custom rule]" in lodash_en
    assert "\x00" not in lodash_en

    invalid_en = i18n.traducir(
        next(f for f in findings if f.startswith("- ⚠️ La regla propia")), "en")
    assert "The custom rule `[` has an invalid pattern." in invalid_en


def test_one_word_custom_message_does_not_freeze_other_findings(tmp_path):
    root = tmp_path / "shortproj"
    root.mkdir()
    message = (
        "No uses moment en el proyecto: usa date-fns, tiene un patrón inválido; "
        "el proyecto usa su logger"
    )
    (root / ".novus.toml").write_text(
        '[[review.rules]]\n'
        'id = "one"\n'
        'pattern = "moment"\n'
        'message = "en"\n'
        'level = "block"\n'
        'files = "src/*"\n\n'
        '[[review.rules]]\n'
        'id = "two"\n'
        'pattern = "lodash"\n'
        f'message = "{message}"\n'
        'level = "warn"\n'
        'files = "src/*"\n',
        encoding="utf-8",
    )
    findings = qa.review_custom(
        str(root), {"src/a.ts": "import m from 'moment';\nimport l from 'lodash';\n"})
    one_en = i18n.traducir(next(f for f in findings if "moment" in f), "en")
    assert "- ❌ `src/a.ts:1` en [one] → " in one_en
    two_en = i18n.traducir(next(f for f in findings if "lodash" in f), "en")
    assert f"{message} [two]" in two_en
    other = "- ⚠️ `a.ts:2` en español; las tablas del proyecto van en inglés → `x`"
    assert "in Spanish; the project's tables are in English" in i18n.traducir(other, "en")


def test_missing_verifier_path_reads_naturally_in_english():
    tsc = "/proj/node_modules/.bin/tsc"
    es = (
        f"No existe {tsc} y el `tsc` global no es TypeScript (hay un paquete npm "
        "llamado `tsc` que no es el compilador). Instala TypeScript en el proyecto."
    )
    en = i18n.traducir(es, "en")
    assert en == (
        f"{tsc} does not exist and the global `tsc` is not TypeScript (there is an "
        "npm package named `tsc` that is not the compiler). Install TypeScript in "
        "the project."
    )
    assert "Does not exist" not in en
    php = "/proj/vendor/bin/phpstan"
    es_php = f"No existe {php}."
    assert i18n.traducir(es_php, "en") == f"{php} does not exist."
    assert i18n.traducir(es, "es") == es


def _qa_commit_findings(tmp_path: Path) -> list[str]:
    repo = tmp_path / "commitrepo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    for i, subject in enumerate(["feat: add login", "fix: null check", "feat: add tags",
                                 "chore: bump deps", "docs: readme", "fix: crash on save"]):
        (repo / f"f{i}").write_text(str(i), encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-qm", subject)
    findings = []
    for msg in (
        "Added the archive button\n",
        "feat: añade el botón para archivar las notas\n",
        "feat: add x\n\nCo-Authored-By: Bot <b@b>\n",
        "x" * 120 + "\n",
    ):
        findings.extend(qa.review_message(str(repo), msg))

    repo_es = tmp_path / "commitrepo-es"
    repo_es.mkdir()
    _git(repo_es, "init", "-q", "-b", "main")
    _git(repo_es, "config", "user.email", "t@t")
    _git(repo_es, "config", "user.name", "t")
    for i, subject in enumerate(["feat: añade login", "fix: corrige null", "feat: agrega tags",
                                 "chore: actualiza deps", "docs: readme", "fix: corrige crash"]):
        (repo_es / f"f{i}").write_text(str(i), encoding="utf-8")
        _git(repo_es, "add", ".")
        _git(repo_es, "commit", "-qm", subject)
    findings.extend(qa.review_message(repo_es, "feat: add the archive button now\n"))
    return findings


def test_commit_message_review_is_translated(tmp_path):
    findings = _qa_commit_findings(tmp_path)
    text = "\n".join(findings)
    for marker in ("Conventional", "español", "Co-Authored-By", "El asunto tiene"):
        assert marker in text, f"review_message did not emit {marker!r}: {text}"
    for finding in findings:
        _assert_english(finding)


def test_every_qa_review_check_id_emits_a_real_finding(tmp_path):
    findings = (
        _qa_revisar_findings(tmp_path)
        + _qa_docs_and_custom_findings(tmp_path)
        + _qa_commit_findings(tmp_path)
    )
    text = "\n".join(findings)
    missing = [cid for cid, (_es, _en, rx) in qa.CHECKS.items() if not re.search(rx, text)]
    assert not missing, f"CHECKS ids with no real finding in the test suite: {missing}"


def _task_state() -> dict:
    schemas = [
        "DB_SCHEMA: table 'user_accounts'\nCOLUMNS: id int; created_at timestamp; updated_at timestamp; deleted_at timestamp; is_active boolean; is_admin boolean; user_id int;",
        "DB_SCHEMA: table 'order_items'\nCOLUMNS: id int; created_at timestamp; updated_at timestamp; deleted_at timestamp; is_verified boolean; user_id int;",
        "DB_SCHEMA: table 'invoice_lines'\nCOLUMNS: id int; created_at timestamp; updated_at timestamp; deleted_at timestamp; has_orders boolean; user_id int;",
    ]
    bd = [{"kind": "DB_SCHEMA", "raw": s, "tables": []} for s in schemas]
    method_names = ["createUser", "createOrder", "getUser", "getOrder", "updateUser",
                    "updateOrder", "deleteUser", "deleteOrder", "calculateTotal"]
    metodos = [{"name": n, "path": "src/user.service.ts", "line": 1} for n in method_names]
    codigo = [
        {"path": "src/user.service.ts", "body": "export function getUser() { return 1; }\n", "line": 1},
        {"path": "src/userService.ts", "body": "export function createUser() { return 1; }\n", "line": 1},
        {"path": "src/orderService.ts", "body": "export function createOrder() { return 1; }\n", "line": 1},
        {"path": "src/itemService.ts", "body": "export function getItem() { return 1; }\n", "line": 1},
        {"path": "src/cartService.ts", "body": "export function getCart() { return 1; }\n", "line": 1},
        {"path": "src/authService.ts", "body": "export function getAuth() { return 1; }\n", "line": 1},
        {"path": "src/dto/user.dto.ts", "body": "export class UserDto {}\n", "line": 1},
        {"path": "src/dto/order.dto.ts", "body": "export class OrderDto {}\n", "line": 1},
        {"path": "src/dto/item.dto.ts", "body": "export class ItemDto {}\n", "line": 1},
        {"path": "src/other.ts", "body": "\n" * 9 + "service.calculateDiscount();\n", "line": 1},
    ]
    return {
        "project": "proj",
        "codigo": codigo,
        "metodos": metodos,
        "bd": bd,
        "rutas": [{"route": r} for r in ("/user-accounts", "/order-items", "/invoice-lines",
                                          "/payment-methods", "/shipping-addresses")],
        "tests": {"src/user.service.ts": "src/user.service.test.ts"},
        "vacio": False,
    }


def test_task_resolver_review_messages_are_translated(monkeypatch):
    d = _task_state()
    monkeypatch.setattr(tr, "load_state", lambda table, project: d)
    archivos = {
        "src/user.service.ts": (
            'const x: any = "en el índice";\n'
            "console.log(x);\n"
            "this.repo.query('select 1');\n"
            "export function userDelete() { return 1; }\n"
            "export function calculateTotal() {\n"
            "  const obj = {\n"
            "    a: row.total,\n"
            "    b: row.total,\n"
            "  };\n"
            "}\n"
            "export function calculateDiscount() { return 1; }\n"
        ),
        "src/user.controller.ts": "this.userRepository.find();\n",
        "src/user.dto.ts": "export class UserDto {\n  name: string;\n}\n",
        "src/dto/UserProfile.ts": (
            "@Get('/UserProfile')\n"
            "CREATE TABLE UserProfile (id int);\n"
            "$table->string('UserName');\n"
            "$table->date('fecha_nacimiento');\n"
            "$table->integer('id_user');\n"
            "$table->timestamp('creado_en');\n"
            "$table->boolean('activeFlag');\n"
        ),
    }
    findings = tr.revisar(None, "proj", archivos)
    text = "\n".join(findings)
    for marker in ("usa `any`", "usa `console.*`", "acceso a datos en el controller",
                   "query en el service", "repite el valor de", "DTO sin validación",
                   "lo llaman también", "tiene tests", "no sigue el patrón",
                   "tabla `UserProfile`", "columna `UserName`", "columna booleana `activeFlag`",
                   "fichero `src/dto/UserProfile.ts`", "ruta `/UserProfile`"):
        assert marker in text, f"task_resolver did not emit {marker!r}: {text}"
    for finding in findings:
        out = _assert_english(finding)
        if "en el índice" in finding:
            assert '"en el índice"' in out
        if "calculateDiscount" in finding and "🔎" in finding:
            assert "`src/user.service.ts:" in out


def test_naming_instructions_are_translated():
    P = tr.project_patterns(_task_state())
    for line in naming.instrucciones(P["metodos"].get("TypeScript/JavaScript")):
        _assert_english(line)
    for line in naming.instrucciones_bd(P["bd"]):
        _assert_english(line)


def test_cli_messages_are_translated(tmp_path, monkeypatch, capsys):
    import novus_cli as cli
    import novus_config as cfg
    import novus_mcp as mcp
    import novus_probes as probes

    monkeypatch.setattr(mcp, "TOOL_DIRECTIVE", "")
    # The staged skip message and the review header/blocker in English.
    _assert_english(cli._staged_verify_skip("a.py"))
    _assert_english("🧠 NOVUS RAG — revisión de proj (1 fichero(s))")

    repo = _init_repo(tmp_path, "commitrepo-cli")
    for i, subject in enumerate(["feat: add login", "fix: null check", "feat: add tags",
                                 "chore: bump deps", "docs: readme", "fix: crash on save"]):
        (repo / f"f{i}").write_text(str(i), encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-qm", subject)
    monkeypatch.setattr(cfg, "output_language", lambda: "en")
    monkeypatch.setattr(cfg, "field_value", lambda *a, **k: "block")
    monkeypatch.setattr(cli, "_repo", lambda: (str(repo), "proj", "main"))
    msg_file = tmp_path / "COMMIT_EDITMSG"
    msg_file.write_text("Added the archive button\n", encoding="utf-8")
    code = cli.cmd_review_msg(SimpleNamespace(fichero=str(msg_file)))
    assert code == 1
    out = capsys.readouterr().out
    assert "NOVUS RAG — commit message in proj" in out
    assert "Commit blocked by NOVUS RAG" in out
    plain = _without_code(out)
    assert not _ACCENTS.search(plain)
    assert not (set(_WORD.findall(plain.lower())) & _SPANISH_WORDS), out

    # review_change emits English probe headers when output_language=en.
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.chdir(workspace)
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(probes, "PROBES_ROOT", str(tmp_path / "probes-mcp"))
    monkeypatch.setattr(mcp, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(mcp, "_get_table", lambda: None)
    monkeypatch.setattr(mcp, "_changed_lines", lambda *a, **k: {1})
    monkeypatch.setattr(mcp, "_probe_index_version", lambda *a, **k: "proj:main:test")
    monkeypatch.setattr(tr, "revisar", lambda table, proj, archivos, *a, **k: [
        "- ✅ Sin hallazgos contra las reglas del proyecto ni llamadores pendientes."])
    monkeypatch.setattr(qa, "revisar", lambda root, archivos: [])

    async def verify_ok(path):
        return "[VERIFY_OK]"

    monkeypatch.setattr(mcp, "verify_file", verify_ok)
    probe = probes.new_probe("proj", "TASK-OK", [{"kind": "command", "run": "true"}],
                             index_version="proj:main:test", workdir=str(workspace))
    probes.save_probe("proj", probe)
    out = asyncio.run(mcp.review_change(["a.py"], project="proj", probe="TASK-OK"))
    assert "## Task probe" in out and "✅ PROBE OK" in out
    assert "SONDA" not in out
    plain = _without_code(out)
    assert not _ACCENTS.search(plain)
    assert not (set(_WORD.findall(plain.lower())) & _SPANISH_WORDS), out

    out_missing = asyncio.run(mcp.review_change(["a.py"], project="proj", probe="NO-EXISTE"))
    assert "## Task probe" in out_missing
    assert "define one with verify_task" in out_missing
    plain = _without_code(out_missing)
    assert not _ACCENTS.search(plain)
    assert not (set(_WORD.findall(plain.lower())) & _SPANISH_WORDS), out_missing

    # cmd_review header / findings / blocker.
    monkeypatch.setattr(cli, "_repo", lambda: (str(workspace), "proj", "main"))
    monkeypatch.setattr(cli, "_added_lines", lambda raiz, staged: {"a.py": {1}})
    monkeypatch.setattr(cli, "_table", lambda: None)
    monkeypatch.setattr(tr, "revisar",
                        lambda table, proj, archivos, *a, **k: [
                            "- ❌ `a.py:1` usa `console.*`; el proyecto usa su logger. → `console.log(x)`"])
    monkeypatch.setattr(qa, "revisar", lambda root, archivos, rama=False: [])
    code = cli.cmd_review(SimpleNamespace(staged=False, paths=["a.py"]))
    captured = capsys.readouterr().out
    assert code == 1
    assert "NOVUS RAG — review of proj" in captured
    assert "The review found problems to fix (the ones marked ❌)." in captured
    assert "Commit blocked by NOVUS RAG" not in captured
    plain = _without_code(captured)
    assert not _ACCENTS.search(plain)
    assert not (set(_WORD.findall(plain.lower())) & _SPANISH_WORDS), captured


def test_cited_code_in_findings_is_never_rewritten():
    msg = '- ❌ `src/a.ts:3` resto de depuración. → `const mensaje = "en el índice"`'
    out = i18n.traducir(msg, "en")
    assert '`const mensaje = "en el índice"`' in out
    assert "debug leftover" in out

    msg2 = ('- ⚠️ `src/a.ts:1` `eval`/`new Function` ejecuta texto como código. '
            '→ `const mensaje = "en el índice"`')
    out2 = i18n.traducir(msg2, "en")
    assert '`const mensaje = "en el índice"`' in out2
    assert "executes text as code" in out2

    # A Spanish phrase inside cited code survives; the surrounding message translates.
    msg3 = '- ❌ `a.ts:1` `calculateTotal` repite el valor de `total` en el mismo objeto: un dato, un campo. Quita el duplicado y usa el nombre que ya existe (o uno solo nuevo).'
    out3 = i18n.traducir(msg3, "en")
    assert "repeats the value of" in out3

    # Guide translation must keep translating the same phrase.
    guide = "Sin coincidencias para `x` en el índice"
    assert "in the index" in i18n.traducir(guide, "en")


def _qa_review_fixed_messages() -> list[tuple[int, str]]:
    source = (ROOT / "qa_review.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    skip_nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", [])
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                skip_nodes.add(id(body[0].value))
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and target.id == "CHECKS":
                    for child in ast.walk(node.value):
                        skip_nodes.add(id(child))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "compile"):
            for child in ast.walk(node):
                skip_nodes.add(id(child))
    out = []
    seen: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip_nodes:
            value = node.value
            if value in seen or " " not in value:
                continue
            if not _SPANISH_HINT.search(_without_code(value)):
                continue
            seen.add(value)
            out.append((node.lineno, value))
    return out


def test_every_fixed_qa_review_message_has_an_english_translation():
    messages = _qa_review_fixed_messages()
    assert messages, "AST scan found no Spanish messages in qa_review.py"
    missing = []
    for lineno, text in messages:
        translated = i18n.traducir(text, "en")
        if translated == text or _is_spanish_text(translated):
            missing.append((lineno, text, translated))
    assert not missing, "qa_review.py messages without English translation:\n" + "\n".join(
        f"{lineno}: {text!r} -> {translated!r}" for lineno, text, translated in missing)


def test_verify_file_skip_reasons_are_translated(tmp_path, monkeypatch):
    import novus_cli as cli
    import novus_mcp as mcp

    root = tmp_path / "proj"
    root.mkdir()
    files = {}
    for name in ("a.ts", "a.tsx", "a.js", "a.php", "a.py", "a.go"):
        path = root / name
        path.write_text("x = 1\n", encoding="utf-8")
        files[name] = str(path)

    async def _verify(name):
        return await mcp.verify_file(files[name], str(root))

    # Force every skip branch without installing any tool.
    monkeypatch.setattr(mcp, "_detect_verifier", lambda file_path, project_root: None)
    monkeypatch.setattr(mcp, "_copia_sin_dependencias", lambda ext, project_root: None)

    # unsupported_extension
    out = asyncio.run(_verify("a.go"))
    assert "reason=unsupported_extension" in out
    out = _assert_english(out)
    assert "The extension '.go' has no supported verifier." in out
    assert "Supported:" in out

    # missing_eslint_config (.js/.jsx/.mjs/.cjs)
    out = asyncio.run(_verify("a.js"))
    assert "reason=missing_eslint_config" in out
    out = _assert_english(out)
    assert "No eslint config was found in" in out
    assert "Searched:" in out
    assert "Hint: add eslint.config.js + npm install --save-dev eslint" in out
    assert "THIS IS A FALSE GREEN" in out

    # verifier_not_installed per language
    expected = {
        "a.py": (
            "Neither 'ruff' nor 'mypy' is on the MCP process PATH.",
            "brew install ruff (macOS) or pipx install ruff (Linux) — GLOBAL, not in the venv",
        ),
        "a.php": (
            "does not exist",
            "composer require --dev phpstan/phpstan (or larastan in Laravel)",
        ),
        "a.ts": (
            "and the global `tsc` is not TypeScript",
            "npm install --save-dev typescript",
        ),
        "a.tsx": (
            "and the global `tsc` is not TypeScript",
            "npm install --save-dev typescript",
        ),
    }
    for name, (marker, hint) in expected.items():
        out = asyncio.run(_verify(name))
        assert "reason=verifier_not_installed" in out
        out = _assert_english(out)
        assert marker in out, out
        assert f"Hint: {hint}" in out, out
        assert "THIS IS A FALSE GREEN" in out

    # copy_without_dependencies
    main_copy = tmp_path / "main"
    main_copy.mkdir()
    monkeypatch.setattr(mcp, "_copia_sin_dependencias", lambda ext, project_root: str(main_copy))
    for name, deps in (("a.ts", "node_modules"), ("a.php", "vendor")):
        out = asyncio.run(_verify(name))
        assert "reason=copy_without_dependencies" in out
        out = _assert_english(out)
        assert f"This copy ({root}) does not have `{deps}`" in out
        assert "does not count as an attempt" in out
        assert "Hint:" not in out and "FALSE GREEN" not in out

    # final fallback diagnosis (ext in hints but not one of the known branches)
    monkeypatch.setattr(mcp, "_copia_sin_dependencias", lambda ext, project_root: None)
    monkeypatch.setitem(mcp._VERIFY_INSTALL_HINTS, ".go", "go install verifier")
    out = asyncio.run(_verify("a.go"))
    assert "reason=verifier_not_installed" in out
    out = _assert_english(out)
    assert f"No verifier available for '.go' in {root}." in out

    # default install hint for an extension without a specific hint
    monkeypatch.delitem(mcp._VERIFY_INSTALL_HINTS, ".go", raising=False)
    assert i18n.traducir(mcp._verifier_install_hint(".go"), "en") == (
        "install an appropriate verifier for this extension")

    # staged_content_differs (CLI staged review)
    staged = cli._staged_verify_skip("a.ts")
    assert "reason=staged_content_differs" in staged
    staged = _assert_english(staged)


def test_verify_file_result_branches_are_translated(tmp_path, monkeypatch):
    import novus_mcp as mcp

    root = tmp_path / "proj"
    root.mkdir()
    target = root / "a.ts"
    target.write_text("const x = 1;\n", encoding="utf-8")
    monkeypatch.setattr(mcp, "_detect_verifier", lambda file_path, project_root: {
        "cmd": ["fake-tsc"], "tool": "tsc", "stack": "typescript"})
    monkeypatch.setattr(mcp, "_TSC_GLOBAL_OK", {})
    monkeypatch.setattr(mcp, "_copia_sin_dependencias", lambda ext, project_root: None)

    def run(result):
        monkeypatch.setattr(mcp, "_run_verifier_sync", lambda *a, **k: result)
        return asyncio.run(mcp.verify_file(str(target), str(root)))

    # verifier does not finish
    out = run("TIMEOUT")
    assert "[VERIFY_TIMEOUT" in out
    out = _assert_english(out)
    assert "The verifier did not finish. The change was NOT verified." in out

    # missing file
    out = asyncio.run(mcp.verify_file(str(root / "missing.ts"), str(root)))
    assert "[VERIFY_ERROR" in out
    out = _assert_english(out)
    assert "File does not exist." in out

    # binary not found (NOTFOUND) with a Spanish install hint
    js_target = root / "a.js"
    js_target.write_text("const x = 1;\n", encoding="utf-8")
    monkeypatch.setattr(mcp, "_detect_verifier", lambda file_path, project_root: {
        "cmd": ["fake-eslint"], "tool": "eslint", "stack": "javascript"})
    monkeypatch.setattr(mcp, "_run_verifier_sync", lambda *a, **k: (
        "NOTFOUND: [Errno 2] No such file or directory: 'fake-eslint'"))
    out = asyncio.run(mcp.verify_file(str(js_target), str(root)))
    assert "[VERIFY_ERROR" in out
    out = _assert_english(out)
    assert "Hint: add eslint.config.js + npm install --save-dev eslint" in out

    # tsc npm joke package -> skip, not failure
    monkeypatch.setattr(mcp, "_detect_verifier", lambda file_path, project_root: {
        "cmd": ["fake-tsc"], "tool": "tsc", "stack": "typescript"})
    out = run(SimpleNamespace(
        returncode=1, stdout="This is not the tsc command you are looking for", stderr=""))
    assert "reason=verifier_not_installed" in out
    out = _assert_english(out)
    assert "and the global `tsc` is not TypeScript" in out

    # VERIFY_OK
    out = run(SimpleNamespace(returncode=0, stdout="", stderr=""))
    assert "[VERIFY_OK" in out
    out = _assert_english(out)
    assert "No errors. Safe to proceed." in out

    # VERIFY_FAILED: raw compiler output is kept verbatim; fixed prose is English
    raw = "src/a.ts(1,1): error TS2322: No se encuentra el nombre 'foo'."
    out = run(SimpleNamespace(returncode=2, stdout=raw, stderr=""))
    assert "[VERIFY_FAILED" in out
    translated = i18n.traducir(out, "en")
    assert raw in translated
    assert "Fix the root causes" in translated and "call review_change again" in translated
    assert "Corregir las causas" not in translated and "Tras editar" not in translated
    assert "PROHIBIDO" not in translated
    _assert_no_spanish(translated.replace(raw, ""))

    # empty output fallback
    out = run(SimpleNamespace(returncode=2, stdout="", stderr=""))
    out = _assert_english(out)
    assert "(verifier returned code 2 with no output)" in out

    # truncated output
    monkeypatch.setattr(mcp, "_VERIFY_OUTPUT_MAX_CHARS", 10)
    out = run(SimpleNamespace(returncode=2, stdout="0123456789abcdefghij", stderr=""))
    out = _assert_english(out)
    assert "0123456789" in out
    assert "abcdefghij" not in out
    assert "(output truncated)" in out

    # every install hint translates
    for ext, expected in (
        (".ts", "npm install --save-dev typescript"),
        (".js", "add eslint.config.js + npm install --save-dev eslint"),
        (".php", "composer require --dev phpstan/phpstan (or larastan in Laravel)"),
        (".py", "brew install ruff (macOS) or pipx install ruff (Linux) — GLOBAL, not in the venv"),
    ):
        assert i18n.traducir(mcp._verifier_install_hint(ext), "en") == expected


def test_review_change_incomplete_reasons_are_translated(tmp_path, monkeypatch):
    import novus_config as cfg
    import novus_mcp as mcp
    import novus_probes as probes
    import qa_review
    import task_resolver

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.chdir(workspace)
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(cfg, "output_language", lambda: "en")
    monkeypatch.setattr(probes, "PROBES_ROOT", str(tmp_path / "probes"))
    monkeypatch.setattr(mcp, "TOOL_DIRECTIVE", "")
    monkeypatch.setattr(mcp, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(mcp, "_probe_index_version", lambda *a, **k: "proj:main:test")

    async def verify_ok(path):
        return "[VERIFY_OK]"

    async def verify_raises(path):
        raise RuntimeError("boom")

    monkeypatch.setattr(mcp, "verify_file", verify_ok)
    monkeypatch.setattr(task_resolver, "revisar", lambda table, proj, archivos, *a, **k: [])
    monkeypatch.setattr(qa_review, "revisar", lambda root, archivos, rama=False: [])

    # No readable file at all.
    out = asyncio.run(mcp.review_change(["missing.py"], project="proj", root=str(workspace)))
    assert "None of the given files could be read" in out
    _assert_no_spanish(out)

    # missing file + index unavailable + QA unavailable + git failed + verifier_error
    def table_raises():
        raise RuntimeError("no index")

    def changed_raises(*a, **k):
        raise RuntimeError("no git")

    def qa_raises(*a, **k):
        raise RuntimeError("no qa")

    monkeypatch.setattr(mcp, "_get_table", table_raises)
    monkeypatch.setattr(mcp, "_changed_lines", changed_raises)
    monkeypatch.setattr(qa_review, "revisar", qa_raises)
    monkeypatch.setattr(mcp, "verify_file", verify_raises)
    out = asyncio.run(mcp.review_change(
        ["a.py", "missing.py"], project="proj", root=str(workspace)))
    for marker in (
        "Partial review ([REVIEW_INCOMPLETE])",
        "some files could not be read",
        "index unavailable (project rules and impact analysis were not applied)",
        "QA engine unavailable (local QA checks not run)",
        "could not query Git (all lines were reviewed)",
        "verifier failed for at least one file",
        "VERIFY_SKIP on `a.py` (verification not run)",
        "reason=verifier_error",
        "the verifier failed before completing the check",
        "Partial result: it is not a global approval.",
    ):
        assert marker in out, f"missing {marker!r} in {out}"
    _assert_no_spanish(out)

    # project not indexed
    monkeypatch.setattr(mcp, "_get_table", lambda: object())
    monkeypatch.setattr(mcp, "_changed_lines", lambda *a, **k: {1})
    monkeypatch.setattr(qa_review, "revisar", lambda root, archivos, rama=False: [])
    monkeypatch.setattr(mcp, "verify_file", verify_ok)
    monkeypatch.setattr(task_resolver, "revisar", lambda table, proj, archivos, *a, **k: [
        "- ⚠️ `a.py` no está indexado: no hay reglas contra las que revisar."])
    out = asyncio.run(mcp.review_change(["a.py"], project="proj", root=str(workspace)))
    assert "project is not indexed (project rules and impact analysis were not applied)" in out
    _assert_no_spanish(out)

    # project reviewer failed
    def resolver_raises(table, proj, archivos, *a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(task_resolver, "revisar", resolver_raises)
    out = asyncio.run(mcp.review_change(["a.py"], project="proj", root=str(workspace)))
    assert "project reviewer failed (project rules and impact analysis were not applied)" in out
    _assert_no_spanish(out)


_VERIFY_FUNCTIONS = {
    "_verifier_install_hint", "_verify_skip_diagnosis", "_run_verifier_sync",
    "_verifier_for_typescript", "_verifier_for_javascript", "_verifier_for_php",
    "_verifier_for_python", "_detect_verifier", "_copia_sin_dependencias",
    "verify_file",
}

_VERIFY_SPANISH_HINT = re.compile(
    _SPANISH_HINT.pattern
    + r"|\b(?:archivo|archivos|existe|verificador|verificable|soportadas|buscadas|"
    r"agregar|sustituir|herramienta|falso|verde|corregir|causas|prohibido|suprimir|"
    r"tras|editar|llamar|otra|vez|truncado|output|terminó|cambio|verificado|declarar|"
    r"usuario|copia|dependencias|principal|tenga|trabaje|repite|cuenta|intento|"
    r"soportado|proceso|resuelven|instalarlos|basta|hacen|falta|globales|encontró|"
    r"config|available|comprobación|retornó|código|instalar|apropiado|tiene)\b",
    re.IGNORECASE,
)


def _verify_fixed_messages() -> list[tuple[int, str]]:
    source = (ROOT / "novus_mcp.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    selected: list[ast.AST] = []
    for node in tree.body:
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name in _VERIFY_FUNCTIONS):
            selected.append(node)
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Name) and t.id == "_VERIFY_INSTALL_HINTS"
                   for t in targets):
                selected.append(node.value)
    skip_nodes: set[int] = set()
    for node in selected:
        for sub in ast.walk(node):
            if isinstance(sub, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                                ast.ClassDef)):
                body = getattr(sub, "body", [])
                if (body and isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)):
                    skip_nodes.add(id(body[0].value))
    out = []
    seen: set[str] = set()
    for node in selected:
        for sub in ast.walk(node):
            if (isinstance(sub, ast.Constant) and isinstance(sub.value, str)
                    and id(sub) not in skip_nodes):
                value = sub.value
                if value in seen or " " not in value:
                    continue
                if not _VERIFY_SPANISH_HINT.search(_without_code(value)):
                    continue
                seen.add(value)
                out.append((sub.lineno, value))
    return out


def test_every_fixed_verify_message_has_an_english_translation():
    messages = _verify_fixed_messages()
    assert messages, "AST scan found no Spanish messages in verify_file helpers"
    missing = []
    for lineno, text in messages:
        translated = i18n.traducir(text, "en")
        if translated == text or _is_spanish_text(translated):
            missing.append((lineno, text, translated))
    assert not missing, (
        "novus_mcp verify messages without English translation:\n"
        + "\n".join(f"{lineno}: {text!r} -> {translated!r}"
                    for lineno, text, translated in missing)
    )
