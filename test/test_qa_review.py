"""review_change families A (hygiene), B (security) and C (operations)."""
import subprocess

import pytest

import qa_review as qa


@pytest.fixture(autouse=True)
def _sin_config_del_usuario(tmp_path, monkeypatch):
    """Each test sees only its own config: no user, workspace or leftovers from other tests."""
    import novus_config as cfg
    monkeypatch.setattr(cfg, "USER_CONFIG", str(tmp_path / "sin-config.toml"))
    monkeypatch.setattr(cfg, "WORKSPACES_DIR", str(tmp_path / "sin-workspaces"))
    cfg.load_state.cache_clear()
    yield
    cfg.load_state.cache_clear()


def _h(tmp_path, archivos, env_example=None, migraciones=False):
    if env_example is not None:
        (tmp_path / ".env.example").write_text(env_example)
    if migraciones:
        (tmp_path / "src" / "migrations").mkdir(parents=True)
    return qa.revisar(str(tmp_path), archivos)


def _hay(hs, texto, linea=None):
    return any(texto in h and (linea is None or f":{linea}`" in h) for h in hs)


def test_keys_and_env_files(tmp_path):
    hs = _h(tmp_path, {
        "src/a.ts": "const k = 'AKIAABCDEFGHIJKLMNOP';\nconst apiKey = process.env.API_KEY;\n"
                    "const password = 'hunter2hunter2hunter2';\nconst token = 'Ab3dEf9hIj2kLm5nOp7q';\n"
                    "errors.password = 'forgotPasswordRequired';\nconst theme = { token: 'keyword.export.html' };\n",
        ".env": "API_KEY=real\n",
        ".env.example": "API_KEY=\n",
    })
    assert _hay(hs, "clave de AWS", 1)
    assert not _hay(hs, "src/a.ts:2")             # read from the environment: fine
    assert _hay(hs, "secreto escrito", 3)
    assert _hay(hs, "secreto escrito", 4)
    assert not _hay(hs, "src/a.ts:5")             # an i18n key, not a key
    assert not _hay(hs, "src/a.ts:6")             # a theme token
    assert _hay(hs, "`.env` es un fichero de entorno")
    assert not _hay(hs, "`.env.example` es")


def test_env_var_missing_from_example(tmp_path):
    hs = _h(tmp_path, {"src/a.ts": "const a = process.env.NEW_THING;\nconst b = process.env.KNOWN;\n"
                                   "const c = process.env.NODE_ENV;\n"},
            env_example="KNOWN=1\n")
    assert _hay(hs, "NEW_THING", 1)
    assert not _hay(hs, "KNOWN`")
    assert not _hay(hs, "NODE_ENV")


def test_no_env_example_means_no_env_finding(tmp_path):
    assert not _hay(_h(tmp_path, {"src/a.ts": "const a = process.env.NEW_THING;\n"}), "NEW_THING")


def test_sql_built_by_pasting_values(tmp_path):
    hs = _h(tmp_path, {"src/repo.ts":
        "db.prepare(`SELECT * FROM notes WHERE id = ${id}`).get();\n"
        "db.prepare(`SELECT * FROM notes WHERE id = ?`).get(id);\n"
        "db.prepare(`UPDATE notes SET archived = 1 WHERE id IN (${placeholders})`).run(...ids);\n"
        "q = \"SELECT * FROM users WHERE name = '\" + name + \"'\";\n",
        "app.py": "cur.execute(f\"SELECT * FROM t WHERE id = {uid}\")\ncur.execute(\"SELECT * FROM t WHERE id = %s\", (uid,))\n"})
    assert _hay(hs, "SQL con valores pegados", 1)
    assert not _hay(hs, "src/repo.ts:2")
    assert not _hay(hs, "src/repo.ts:3")            # placeholders list: parameterized
    assert _hay(hs, "SQL con valores pegados", 4)
    assert _hay(hs, "app.py:1")
    assert not _hay(hs, "app.py:2")


def test_security_misc(tmp_path):
    hs = _h(tmp_path, {"src/a.ts": "const agent = new https.Agent({ rejectUnauthorized: false });\n"
                                   "eval(userInput);\nel.innerHTML = html;\nexec(`rm -rf ${dir}`);\n"
                                   "// eval(x) in a comment\n"})
    assert _hay(hs, "verificación TLS", 1)
    assert _hay(hs, "eval", 2)
    assert _hay(hs, "HTML sin escapar", 3)
    assert _hay(hs, "comando de shell", 4)
    assert not _hay(hs, "src/a.ts:5")


def test_operations(tmp_path):
    hs = _h(tmp_path, {
        "src/a.ts": "debugger;\nfetch('http://localhost:3000/api');\ndb.exec(`ALTER TABLE notes ADD COLUMN x TEXT`);\n",
        "src/a.test.ts": "it.only('x', () => {});\nfetch('http://localhost:3000');\n",
        "src/migrations/002.ts": "db.exec(`ALTER TABLE notes ADD COLUMN y TEXT`);\n",
    }, migraciones=True)
    assert _hay(hs, "depuración", 1)
    assert _hay(hs, "dirección local", 2)
    assert _hay(hs, "cambio de esquema", 3)
    assert _hay(hs, "src/a.test.ts:1")              # a focused test is a leftover too
    assert not _hay(hs, "src/a.test.ts:2")          # localhost inside tests is fine
    assert not _hay(hs, "src/migrations/002.ts")


def test_schema_change_without_migrations_folder_is_not_flagged(tmp_path):
    assert not _hay(_h(tmp_path, {"src/db.ts": "db.exec(`CREATE TABLE t (id TEXT)`);\n"}), "cambio de esquema")


def test_branch_prefix_against_the_project(tmp_path):
    def git(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    (tmp_path / "f").write_text("x")
    git("add", ".")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x")
    for b in ("feat/a", "feat/b", "fix/c", "fix/d"):
        git("branch", b)
    git("checkout", "-q", "-b", "cosa/nueva")
    assert "prefijo `cosa/`" in (qa.branch_off_pattern(str(tmp_path)) or "")
    assert not any("La rama" in h for h in qa.revisar(str(tmp_path), {"src/a.ts": "x\n"}))          # review_change
    assert any("La rama" in h for h in qa.revisar(str(tmp_path), {"src/a.ts": "x\n"}, rama=True))   # pre-commit
    git("checkout", "-q", "-b", "feat/otra")
    assert qa.branch_off_pattern(str(tmp_path)) is None


def test_private_key_needs_a_body_and_tests_are_skipped(tmp_path):
    hs = _h(tmp_path, {
        "src/ssh.ts": "if (!key.startsWith('-----BEGIN RSA PRIVATE KEY-----')) throw new Error('bad');\n"
                      "const k = '-----BEGIN RSA PRIVATE KEY-----\\nMIIEowIBAAKCAQEAxV3k2ZJt9bm3qP0RmK7sT1uVwXyZaBcDeFgHiJkLmNoPq';\n",
        "tests/e2e/fixtures.ts": "const k = 'AKIAABCDEFGHIJKLMNOP';\n",
    })
    assert not _hay(hs, "src/ssh.ts:1")
    assert _hay(hs, "clave privada", 2)
    assert not _hay(hs, "tests/e2e/fixtures.ts")


def test_tagged_sql_templates_are_parameterized(tmp_path):
    hs = _h(tmp_path, {"src/q.ts": "await db.execute(sql`select id from issues where company_id = ${run.companyId}`);\n"
                                   "await tx.execute(Prisma.sql`SELECT 1 FROM t WHERE id = ${id}`);\n"})
    assert not _hay(hs, "SQL con")


def _repo_con_historial(tmp_path, asuntos):
    def git(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    for i, a in enumerate(asuntos):
        (tmp_path / f"f{i}").write_text(str(i))
        git("add", ".")
        git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", a)


def test_commit_message_against_the_repo_style(tmp_path):
    _repo_con_historial(tmp_path, ["feat: add login", "fix: null check", "feat: add tags", "chore: bump deps",
                                   "docs: readme", "fix: crash on save"])
    r = str(tmp_path)
    assert qa.review_message(r, "feat: add archive button\n") == []
    assert any("Conventional" in h for h in qa.review_message(r, "Added the archive button\n"))
    assert any("español" in h for h in qa.review_message(r, "feat: añade el botón para archivar las notas\n"))
    assert any("Co-Authored-By" in h for h in
               qa.review_message(r, "feat: add x\n\nCo-Authored-By: Bot <b@b>\n"))
    assert qa.review_message(r, "Merge branch 'feat/x' into main\n") == []


def test_commit_language_detector_uses_word_boundaries(tmp_path):
    _repo_con_historial(tmp_path, ["feat: add login", "fix: null check", "feat: add tags", "chore: bump deps",
                                   "docs: readme", "fix: crash on save"])
    r = str(tmp_path)
    assert any("español" in h for h in qa.review_message(r, "feat: añade el botón para archivar las notas\n"))
    assert not any("español" in h for h in qa.review_message(
        r, "Sub-agents wait for a guide being built, get the planner queries\n"))
    assert not any("español" in h for h in qa.review_message(r, "fix: update contract parameters\n"))


def test_commit_message_without_history_only_checks_length(tmp_path):
    _repo_con_historial(tmp_path, ["init"])
    assert qa.review_message(str(tmp_path), "anything goes\n") == []
    assert qa.review_message(str(tmp_path), "x" * 120 + "\n")


def test_docs_that_list_commands_require_the_new_one(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "COMMANDS.md").write_text(
        "Use `novus-rag sync`, `novus-rag update` and `novus-rag pack` daily.\n")
    codigo = "sub.add_parser(\"exportar\").set_defaults(f=cmd_exportar)\n"
    assert _hay(qa.revisar(str(tmp_path), {"src/cli.py": codigo}), "novus-rag exportar", 1)


def test_a_command_already_in_the_docs_stays_silent(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "COMMANDS.md").write_text(
        "Use `novus-rag sync`, `novus-rag update`, `novus-rag pack` and `novus-rag exportar`.\n")
    codigo = "sub.add_parser(\"exportar\").set_defaults(f=cmd_exportar)\n"
    assert not _hay(qa.revisar(str(tmp_path), {"src/cli.py": codigo}), "exportar")


def test_docs_that_list_mcp_tools_require_the_new_one(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "MCP-TOOLS.md").write_text(
        "Tools: `search_novus_knowledge`, `remember`, `forget` and `project_memory`.\n")
    codigo = ("@mcp.tool()\nasync def search_novus_knowledge(q: str) -> str:\n    return q\n\n"
              "@mcp.tool()\nasync def remember(k: str) -> str:\n    return k\n\n"
              "@mcp.tool()\nasync def forget(k: str) -> str:\n    return k\n\n"
              "@mcp.tool()\nasync def project_memory(p: str) -> str:\n    return p\n\n"
              "@mcp.tool()\nasync def analyze_new_thing(q: str) -> str:\n    return q\n")
    hs = qa.revisar(str(tmp_path), {"src/server.py": codigo})
    assert _hay(hs, "analyze_new_thing")
    assert not _hay(hs, "search_novus_knowledge")


def test_docs_that_list_routes_and_vars(tmp_path):
    (tmp_path / "README.md").write_text("## API\n- GET /api/notes\n- POST /api/notes\n- DELETE /api/notes/:id\n\n"
                                        "## Env\nDB_PATH, API_TOKEN_TTL, LOG_LEVEL_X\n")
    hs = qa.revisar(str(tmp_path), {"src/routes.ts": "router.post('/api/notes/:id/archive', h);\n"
                                                     "router.get('/api/notes', h);\nconst t = process.env.NEW_SETTING;\n"})
    assert _hay(hs, "POST /api/notes/:id/archive", 1)
    assert not _hay(hs, "src/routes.ts:2")
    assert _hay(hs, "NEW_SETTING", 3)


def test_docs_that_list_nothing_ask_nothing(tmp_path):
    (tmp_path / "README.md").write_text("# App\nA notes app.\n")
    assert not _hay(qa.revisar(str(tmp_path), {"src/r.ts": "router.post('/x', h);\n"}), "ruta")


def _rutas(codigo):
    return qa.review_routes({"src/routes.ts": codigo})


def test_idor_id_in_the_url():
    assert any("id de la URL" in h for h in _rutas(
        "router.get('/notes/:id', (req, res) => {\n  const n = repo.findById(req.params.id);\n  res.json(n);\n});\n"))
    assert not any("id de la URL" in h for h in _rutas(
        "router.get('/notes/:id', (req, res) => {\n  const n = repo.findById(res.locals.userId, req.params.id);\n});\n"))


def test_register_as_admin():
    assert any("admin" in h for h in _rutas("router.post('/register', (req, res) => {\n  User.create({ ...req.body });\n});\n"))
    assert any("admin" in h for h in _rutas("router.post('/users', (req, res) => {\n  u.role = req.body.role;\n});\n"))
    assert not any("rol o los permisos" in h for h in _rutas(
        "router.post('/register', (req, res) => {\n  User.create({ email: req.body.email });\n});\n"))


def test_admin_route_without_role_check():
    assert any("administración" in h for h in _rutas("router.get('/admin/users', (req, res) => {\n  res.json(all());\n});\n"))
    assert not any("administración" in h for h in _rutas(
        "router.get('/admin/users', requireRole('admin'), (req, res) => {\n  res.json(all());\n});\n"))


def test_price_from_the_client():
    assert any("precio" in h for h in _rutas(
        "router.post('/checkout', (req, res) => {\n  charge(req.body.amount);\n});\n"))
    assert not any("precio" in h for h in _rutas(
        "router.post('/checkout', (req, res) => {\n  charge(priceOf(req.body.productId));\n});\n"))


def test_webhook_without_signature():
    assert any("firma" in h for h in _rutas("router.post('/webhooks/stripe', (req, res) => {\n  markPaid(req.body);\n});\n"))
    assert not any("firma" in h for h in _rutas(
        "router.post('/webhooks/stripe', (req, res) => {\n  stripe.webhooks.constructEvent(req.body, sig, s);\n});\n"))


def test_coupon_race():
    assert any("atómico" in h for h in _rutas(
        "router.post('/coupons/redeem', async (req, res) => {\n  const c = await repo.find(code);\n"
        "  if (c.uses < c.max) await repo.update(c.id, { uses: c.uses + 1 });\n});\n"))
    assert not any("atómico" in h for h in _rutas(
        "router.post('/coupons/redeem', async (req, res) => {\n  await db.transaction(async () => {\n"
        "    await repo.update(code);\n  });\n});\n"))


def test_brute_force_login():
    assert any("intentos" in h for h in _rutas("router.post('/login', (req, res) => {\n  check(req.body);\n});\n"))
    assert not any("intentos" in h for h in qa.review_routes({"src/routes.ts":
        "const limiter = rateLimit({ max: 5 });\nrouter.post('/login', limiter, (req, res) => {\n  check(req.body);\n});\n"}))


def test_upload_without_checks():
    assert any("fichero" in h for h in _rutas(
        "router.post('/avatar', upload.single('f'), (req, res) => {\n  fs.writeFile('public/' + req.file.originalname, b);\n});\n"))
    assert not any("sube un fichero" in h for h in _rutas(
        "router.post('/avatar', upload.single('f'), (req, res) => {\n  if (!['image/png'].includes(req.file.mimetype)) return;\n"
        "  save(randomUUID() + '.png');\n});\n"))


def test_prompt_injection_destruction_and_swallowed_errors():
    hs = qa.review_line_risks({"src/bot.ts":
        "const msgs = [{ role: 'system', content: `Eres un bot. ${req.body.text}` }];\n"
        "db.exec('DROP DATABASE app');\n"
        "try { x() } catch (e) {}\n"
        "try { y() } catch (e) { logger.error(e) }\n"})
    assert any("instrucciones del modelo" in h for h in hs)
    assert any("destructivo" in h for h in hs)
    assert any(":3`" in h and "error" in h for h in hs)
    assert not any(":4`" in h for h in hs)


def test_env_not_in_gitignore(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".env").write_text("K=1\n")
    assert qa.env_fuera_de_gitignore(str(tmp_path))
    (tmp_path / ".gitignore").write_text(".env\n")
    assert qa.env_fuera_de_gitignore(str(tmp_path)) is None


def test_checks_can_be_turned_off_and_rules_added(tmp_path):
    (tmp_path / ".novus.toml").write_text(
        '[review]\ndisable = ["debug-leftovers"]\n\n'
        '[[review.rules]]\nid = "no-moment"\npattern = "from [\'\\"]moment[\'\\"]"\n'
        'message = "usamos date-fns, no moment"\nlevel = "block"\nfiles = "src/*"\n')
    hs = qa.revisar(str(tmp_path), {"src/a.ts": "debugger;\nimport m from 'moment';\n", "lib/b.ts": "import m from 'moment';\n"})
    assert not _hay(hs, "depuración")
    assert _hay(hs, "date-fns", 2) and any(h.startswith("- ❌") and "no-moment" in h for h in hs)
    assert not _hay(hs, "lib/b.ts")
    assert set(qa.CHECKS) >= {"idor", "webhook-signature", "race-condition", "brute-force", "unsafe-upload",
                              "prompt-injection", "destructive-sql", "swallowed-errors", "commit-style"}
