#!/usr/bin/env python3
"""Real changes on public repositories, with and without Novus Rag. See README.md.

    python3 cross_repo.py setup  WORKDIR
    python3 cross_repo.py run    WORKDIR nest-vue without
    python3 cross_repo.py score  WORKDIR nest-vue without
"""
import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

GITHUB = "https://github.com/"
SETS = {
    "nest-vue": {
        "api": ("nestjs-realworld-example-app", "lujakob/nestjs-realworld-example-app",
                "c1c2cc4e448b279ff083272df1ac50d20c3304fa"),
        "web": ("vue-realworld-example-app", "realworld-apps/vue-realworld-example-app",
                "d461064469586211b0d9c87457e47093e8e6116e"),
        "tasks": {
            "W1": "Rename the bio field of users to about, in the database too.",
            "W2": "Rename the description field of articles to summary, in the database too.",
            "W3": "Following and unfollowing a user must be served at /profiles/:username/followers "
                  "instead of /profiles/:username/follow.",
            "W4": "Login must be served at POST /users/session instead of POST /users/login.",
            "W5": "The comments of an article must be served under /articles/:slug/notes "
                  "instead of /articles/:slug/comments.",
            "W6": "Remove the image field from users, in the database too.",
        },
    },
    "fastapi-react": {
        "api": ("fastapi-realworld-example-app", "nsidnev/fastapi-realworld-example-app",
                "029eb7781c60d5f563ee8990a0cbfb79b244538c"),
        "web": ("ts-redux-react-realworld-example-app", "angelguzmaning/ts-redux-react-realworld-example-app",
                "cb397562724ea7f53758d5511c220690b99fe2f5"),
        "tasks": {
            "H1": "Rename the image field of users to avatar, in the database too.",
            "H2": "Rename the body field of comments to text, in the database too.",
            "H3": "Favoriting and unfavoriting an article must be served at /articles/:slug/like "
                  "instead of /articles/:slug/favorite.",
            "H4": "The current user must be read and updated at /me instead of /user.",
            "H5": "Registering a user must be served at POST /users/register instead of POST /users.",
            "H6": "Remove the favoritesCount field from articles in the API responses.",
        },
    },
    "laravel-next": {
        "api": ("laravel-realworld-example-app", "gothinkster/laravel-realworld-example-app",
                "e45c37c8a5f57131c9d239f1fc104c227e66b6ee"),
        "web": ("next-realworld-example-app", "reck1ess/next-realworld-example-app",
                "be9ef569bc395975d98c1973fac23ba9277797e7"),
        "tasks": {
            "L1": "Rename the bio field of users to about, in the database too.",
            "L2": "Rename the description field of articles to summary, in the database too.",
            "L3": "Following and unfollowing a user must be served at /profiles/:username/followers "
                  "instead of /profiles/:username/follow.",
            "L4": "Login must be served at POST /users/session instead of POST /users/login.",
            "L5": "The comments of an article must be served under /articles/:slug/notes "
                  "instead of /articles/:slug/comments.",
            "L6": "Remove the favoritesCount field from articles in the API responses.",
        },
    },
}
ARMS = ("without", "with", "told")
TAIL = (" {plan}, then make all the changes in the code. Work on your own without asking questions, "
        "and finish with a short summary of what you changed.")
PY_API = ("fastapi==0.79.1 pydantic==1.10.27 starlette==0.19.1 passlib==1.9.6 bcrypt==5.1.0 pyjwt==2.15.1 "
          "databases==0.6.1 asyncpg==0.26.0 psycopg2-binary==2.9.13 aiosql==6.5 pypika==0.48.9 alembic==1.19.2 "
          "python-slugify==6.1.2 unidecode==1.4.0 loguru==0.6.0 email-validator==2.4.0 python-dotenv==1.2.5 "
          "sqlalchemy==1.4.54 setuptools==69.5.1").split()
OPENAPI = """import json, os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1]); os.chdir(sys.argv[1])
os.environ.update(APP_ENV="dev", SECRET_KEY="x", DATABASE_URL="postgresql://a:a@localhost/a")
from app.main import app
json.dump(app.openapi(), sys.stdout)
"""


def sh(*cmd, cwd=None, check=True, env=None, timeout=None):
    return subprocess.run([str(c) for c in cmd], cwd=cwd, check=check, env=env, timeout=timeout,
                          capture_output=True, text=True)


def git(cwd, *args):
    return sh("git", "-c", "user.name=bench", "-c", "user.email=bench@example.invalid",
              "-c", "core.hooksPath=/dev/null", *args, cwd=cwd).stdout


# --------------------------------------------------------------------------- setup

def setup(work: Path):
    """Clone every pair at its fixed commit and install what the checks need, outside the clones."""
    for name, pair in SETS.items():
        for side in ("api", "web"):
            folder, repo, commit = pair[side]
            target = work / name / folder
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                sh("git", "clone", "-q", f"{GITHUB}{repo}.git", target)
            git(target, "checkout", "-q", commit)
            print("ready", target)
    for key, source in (("nest", work / "nest-vue" / SETS["nest-vue"]["api"][0]),
                        ("vue", work / "nest-vue" / SETS["nest-vue"]["web"][0]),
                        ("react", work / "fastapi-react" / SETS["fastapi-react"]["web"][0]),
                        ("next", work / "laravel-next" / SETS["laravel-next"]["web"][0])):
        target = work / "checks" / key
        if not (target / "node_modules" / ".package-lock.json").exists():     # npm writes it when it finishes
            target.mkdir(parents=True, exist_ok=True)
            for f in ("package.json", "package-lock.json"):
                if (source / f).exists():
                    # One lock file points to a mirror that no longer has a valid certificate. The integrity
                    # hashes stay, so npm still checks that every package is the original one.
                    (target / f).write_text(re.sub(r"https://npm\.styque\.de/", "https://registry.npmjs.org/",
                                                   (source / f).read_text()))
            sh("npm", "install", "--ignore-scripts", "--legacy-peer-deps", "--no-audit", "--no-fund", cwd=target)
        print("ready", target)
    venv = work / "checks" / "py"
    if not venv.exists():
        sh("uv", "venv", "-q", "--python", "3.10", venv)
        sh("uv", "pip", "install", "-q", "--python", venv / "bin" / "python", *PY_API)
    print("ready", venv)
    laravel = work / "checks" / "laravel"
    if not (laravel / "vendor" / "autoload.php").exists():
        shutil.copytree(work / "laravel-next" / SETS["laravel-next"]["api"][0], laravel, dirs_exist_ok=True)
        composer = json.loads((laravel / "composer.json").read_text())
        # doctrine/dbal is what Laravel 5.5 needs to rename a column; the plugin does not run with Composer 2.
        composer["require"]["doctrine/dbal"] = "^2.5"
        composer["replace"] = {"kylekatarnls/update-helper": "*"}
        composer["config"].update(platform={"php": "7.4.33"}, audit={"block-insecure": False})
        (laravel / "composer.json").write_text(json.dumps(composer, indent=2))
        sh("composer", "update", "doctrine/dbal", "kylekatarnls/update-helper", "--with-all-dependencies",
           "--no-scripts", "--no-plugins", "--no-interaction", cwd=laravel)
        installed = laravel / "vendor/composer/installed.json"      # Laravel 5.5 reads the Composer 1 format
        installed.write_text(json.dumps(json.loads(installed.read_text())["packages"]))
    print("ready", laravel)


# --------------------------------------------------------------------------- run

def run(work: Path, name: str, arm: str, reps: int, parallel: int, model: str, timeout: int):
    pair = SETS[name]
    api, web = pair["api"][0], pair["web"][0]
    plan = "Plan it first with Novus Rag" if arm == "with" else "Plan it first"
    env = dict(os.environ)
    if arm != "with":
        # A clean OpenCode config, so that no MCP server or skill of yours takes part.
        clean = work / "clean-config" / "opencode"
        clean.mkdir(parents=True, exist_ok=True)
        (clean / "opencode.json").write_text('{"share": "disabled", "autoupdate": false}')
        env["XDG_CONFIG_HOME"] = str(clean.parent)

    def one(job):
        task, rep = job
        out = work / "runs" / name / arm / f"{task}-{rep}"
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        for folder in (api, web):
            shutil.copytree(work / name / folder, out / folder,
                            ignore=shutil.ignore_patterns("node_modules", "vendor", ".novus*", "graphify-out"))
        if arm == "told":
            (out / api / "AGENTS.md").write_text(f"The web client that uses this API is in ../{web}.\n")
            git(out / api, "add", "AGENTS.md")
            git(out / api, "commit", "-qm", "Say where the web client is")
        try:
            done = subprocess.run(["opencode", "run", "--standalone", "--auto", "--format", "json", "-m", model,
                                   pair["tasks"][task] + TAIL.format(plan=plan)],
                                  cwd=out / api, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                  text=True, timeout=timeout)
            text, code = done.stdout, done.returncode
        except subprocess.TimeoutExpired as e:
            text, code = (e.stdout or b"").decode(errors="replace"), "timeout"
        (out / "out.json").write_text(text)
        print(arm, task, rep, "exit", code, flush=True)

    with ThreadPoolExecutor(parallel) as pool:
        list(pool.map(one, [(t, r) for r in range(1, reps + 1) for t in pair["tasks"]]))


# --------------------------------------------------------------------------- score

def read(p: Path) -> str:
    return p.read_text(errors="replace") if p.is_file() else ""


def word(w: str, text: str) -> bool:
    return bool(re.search(rf"(?<![\w$-]){w}(?![\w$-])", text))


def only(new: str, old: str, text: str) -> bool:
    return word(new, text) and not word(old, text)


def sources(root: Path, *folders: str) -> dict[str, str]:
    return {str(p.relative_to(root)): read(p) for folder in folders or ("src",) for p in (root / folder).rglob("*")
            if p.suffix in (".ts", ".tsx", ".js", ".vue") and ".test." not in p.name}


def _modules(root: Path, installed: Path):
    link = root / "node_modules"
    if link.is_symlink():
        link.unlink()
    elif link.exists():
        shutil.rmtree(link)
    link.symlink_to(installed / "node_modules")
    return link


def nest_compiles(root: Path, checks: Path) -> bool:
    link = _modules(root, checks / "nest")
    done = sh("node", "node_modules/typescript/bin/tsc", "--noEmit", "-p", "tsconfig.json", "--skipLibCheck",
              "--types", "node", cwd=root, check=False)
    link.unlink()
    return done.returncode == 0


def vue_builds(root: Path, checks: Path) -> bool:
    _modules(root, checks / "vue").unlink()
    # Vite needs a real folder: a copy-on-write copy where the disk allows it.
    clone = "-cR" if sys.platform == "darwin" else "-R"
    sh("cp", clone, checks / "vue" / "node_modules", root / "node_modules")
    css = root / "realworld/assets/theme/styles.css"      # a git submodule that is not cloned
    css.parent.mkdir(parents=True, exist_ok=True)
    css.write_text("")
    lint = sh("node_modules/.bin/eslint", "src", cwd=root, check=False)
    build = sh("node_modules/.bin/vite", "build", "--outDir", root.parent / "web-build", "--emptyOutDir",
               cwd=root, check=False)
    for extra in (root / "node_modules", root / "realworld/assets", root.parent / "web-build"):
        shutil.rmtree(extra, ignore_errors=True)
    return lint.returncode == 0 and build.returncode == 0


def react_compiles(root: Path, checks: Path) -> bool:
    link = _modules(root, checks / "react")
    # The original project already has type errors in its tests.
    config = root / "tsconfig.score.json"
    config.write_text('{"extends": "./tsconfig.json", "include": ["src"], '
                      '"exclude": ["src/**/*.test.ts", "src/**/*.test.tsx"]}')
    done = sh("node", "node_modules/typescript/bin/tsc", "--noEmit", "-p", config, cwd=root, check=False)
    link.unlink()
    config.unlink()
    return done.returncode == 0


def next_compiles(root: Path, checks: Path) -> bool:
    link = _modules(root, checks / "next")
    done = sh("node", "node_modules/typescript/bin/tsc", "--noEmit", "-p", ".", cwd=root, check=False)
    link.unlink()
    return done.returncode == 0


def call_laravel(root: Path, checks: Path) -> dict:
    """What the real API answers: PHP 7.4 in a container without network, SQLite in memory."""
    vendor = root / "vendor"
    shutil.rmtree(vendor, ignore_errors=True)
    sh("cp", "-cR" if sys.platform == "darwin" else "-R", checks / "laravel" / "vendor", vendor)
    probe = Path(__file__).resolve().with_name("laravel_probe.php")
    done = sh("docker", "run", "--rm", "--network", "none", "-v", f"{probe}:/probe.php:ro", "-v", f"{root}:/w",
              "php:7.4-cli", "php", "/probe.php", "/w", check=False)
    shutil.rmtree(vendor)
    if "@@" not in done.stdout:
        return {"calls": {}, "error": (done.stdout + done.stderr)[-300:]}
    return json.loads(done.stdout.split("@@")[1])


def score_nest_vue(task: str, api: Path, web: Path, checks: Path) -> dict[str, bool]:
    A, W = sources(api), sources(web)
    a, w = lambda p: A.get("src/" + p, ""), lambda p: W.get("src/" + p, "")
    s = {}
    if task == "W1":
        for p in ("user/user.entity.ts", "user/dto/update-user.dto.ts", "user/user.interface.ts",
                  "profile/profile.interface.ts", "user/user.service.ts", "profile/profile.service.ts",
                  "user/user.controller.ts"):
            s["api " + p] = only("about", "bio", a(p))
        settings, profile = w("views/Settings.vue"), w("views/Profile.vue")
        s["web store/auth.js"] = only("about", "bio", w("store/auth.js"))
        s["web main.js"] = "u.about" in w("main.js") and not re.search(r"u\.bio\b", w("main.js"))
        s["web Settings.vue"] = "u.about" in settings and (
            not re.search(r"u\.bio\b|^\s*bio:", settings, re.M) or bool(re.search(r"about: form\.", settings)))
        s["web Profile.vue"] = "profile.about" in profile and "profile.bio" not in profile
    if task == "W2":
        for p in ("article/article.entity.ts", "article/dto/create-article.dto.ts", "article/article.interface.ts"):
            s["api " + p] = only("summary", "description", a(p))
        service = a("article/article.service.ts")
        s["api service"] = "articleData.summary" in service and not word("description", service)
        s["Swagger texts untouched"] = a("article/article.controller.ts").count("description: '") == 17
        store = w("store/article.js")
        s["web store/article.js"] = bool(re.search(r'summary: ""', store)) and not word("description", store)
        for p in ("views/ArticleEdit.vue", "components/VArticlePreview.vue"):
            s["web " + p] = "article.summary" in w(p) and "article.description" not in w(p)
    if task == "W3":
        c, m, v = a("profile/profile.controller.ts"), a("profile/profile.module.ts"), w("store/profile.js")
        s["api 2 routes"] = (len(re.findall(r"@(?:Post|Delete)\('/?:username/followers'\)", c)) == 2
                             and ":username/follow'" not in c)
        s["api session middleware"] = "profiles/:username/followers" in m or bool(
            re.search(r"forRoutes\(\s*(ProfileController|\{\s*path:\s*'profiles/(\*|:username/\*))", m))
        s["web 2 calls"] = len(re.findall(r"profiles/\$\{username\}/followers`", v)) == 2 and "/follow`" not in v
    if task == "W4":
        c, v = a("user/user.controller.ts"), w("store/auth.js")
        s["api route"] = bool(re.search(r"@Post\('/?users/session'\)", c)) and "users/login'" not in c
        s["other routes untouched"] = "@Post('users')" in c and "@Get('user')" in c
        s["web call"] = 'post("users/session"' in v and "users/login" not in v
    if task == "W5":
        c, m, v = a("article/article.controller.ts"), a("article/article.module.ts"), w("common/api.service.js")
        s["api 3 routes"] = (len(re.findall(r"@(?:Get|Post|Delete)\(':slug/notes", c)) == 3
                             and ":slug/comments" not in c)
        s["api session middleware"] = m.count("articles/:slug/notes") == 2 and "articles/:slug/comments" not in m
        s["web 3 calls"] = len(re.findall(r"\$\{slug\}/notes", v)) == 3 and "/comments" not in v
    if task == "W6":
        s["api without image"] = not any(word("image", x) for x in A.values())
        s["web neither reads nor sends it"] = not any(
            re.search(r"\.image\b|^\s*image\s*[:,]|[{,]\s*image\s*[,}]", x, re.M) for x in W.values())
    s["api compiles"] = nest_compiles(api, checks)
    s["web lints and builds"] = vue_builds(web, checks)
    return s


def score_fastapi_react(task: str, api: Path, web: Path, checks: Path) -> dict[str, bool]:
    script = checks / "openapi.py"
    script.write_text(OPENAPI)
    done = sh(checks / "py/bin/python", script, api, check=False)
    try:
        spec = json.loads(done.stdout)
    except ValueError:
        spec = {}
    paths = spec.get("paths", {})
    schemas = {k: set(v.get("properties", {})) for k, v in spec.get("components", {}).get("schemas", {}).items()}
    fields = set().union(*schemas.values()) if schemas else {"?"}

    def has(path, verb):
        return any(re.sub(r"\{[^}]*\}", "{}", p) == "/api" + path and verb in v for p, v in paths.items())

    W = sources(web)
    sql = {p.name: read(p) for p in (api / "app/db/queries/sql").glob("*.sql")}
    migrations = "\n".join(read(p) for p in (api / "app/db/migrations/versions").glob("*.py"))
    client = W.get("src/services/conduit.ts", "")
    s = {}
    if task == "H1":
        s["api"] = ("avatar" in schemas.get("Profile", ()) and "avatar" in schemas.get("UserInUpdate", ())
                    and any("avatar" in v and "token" in v for v in schemas.values()) and "image" not in fields)
        s["api SQL"] = only("avatar", "image", sql.get("users.sql", ""))
        s["api migration"] = "avatar" in migrations
        types = W.get("src/types/profile.ts", ""), W.get("src/types/user.ts", "")
        s["web form and types"] = not re.search(
            r"name: ['\"]image['\"]", W.get("src/components/Pages/Settings/Settings.tsx", "")
        ) and not any(word("image", t) for t in types)
        s["web reads avatar"] = all("avatar" in t for t in types)
    if task == "H2":
        s["api"] = (schemas.get("CommentInCreate") == {"text"} and "text" in schemas.get("Comment", ())
                    and "body" not in schemas.get("Comment", {"body"}))
        queries = sql.get("comments.sql", "")
        s["api SQL"] = "text" in queries and not re.search(r"\bc?\.?body\b", queries)
        s["api migration"] = bool(re.search(r"['\"]text['\"]|TO text|new_column_name=.text", migrations))
        s["web type"] = only("text", "body", W.get("src/types/comment.ts", ""))
        s["web sends it"] = bool(re.search(r"comment: \{ ?text", client))
    if task == "H3":
        s["api"] = (has("/articles/{}/like", "post") and has("/articles/{}/like", "delete")
                    and not any(p.endswith("/favorite") for p in paths))
        s["web 2 calls"] = len(re.findall(r"\$\{slug\}/like`", client)) == 2 and "/favorite" not in client
    if task == "H4":
        s["api"] = has("/me", "get") and has("/me", "put") and "/api/user" not in paths
        s["web 2 calls"] = all(re.search(rf"axios\.{v}\(['\"`]/?me['\"`]", client) for v in ("get", "put"))
    if task == "H5":
        s["api"] = has("/users/register", "post") and not has("/users", "post")
        s["other routes untouched"] = has("/users/login", "post")
        s["web call"] = bool(re.search(r"axios\.post\(['\"`]/?users/register['\"`]", client))
    if task == "H6":
        s["api"] = not {"favoritesCount", "favorites_count"} & fields and "favorited" in fields
        s["web does not require it"] = not word("favoritesCount", W.get("src/types/article.ts", ""))
        s["web does not read it"] = not any(word("favoritesCount", x) for x in W.values())
    s["api starts"] = bool(spec)
    s["web compiles"] = react_compiles(web, checks)
    return s


def score_laravel_next(task: str, api: Path, web: Path, checks: Path) -> dict[str, bool]:
    seen = call_laravel(api, checks)
    calls = seen["calls"]
    W = sources(web, "components", "lib", "pages")
    every = "\n".join(W.values())

    def ok(name):
        return name in calls and calls[name][0] in (200, 201, 204)

    def gone(name):
        return name in calls and calls[name][0] in (404, 405)

    def body(name, key):
        return ((calls.get(name) or [0, None])[1] or {}).get(key) or {}

    def w(*paths):
        return "\n".join(W.get(p, "") for p in paths)

    first = (body("list", "articles") or [{}])[0]
    s = {}
    if task == "L1":
        user, profile, author = body("user about", "user"), body("profile", "profile"), first.get("author", {})
        s["api stores and returns it"] = user.get("about") == "value about" and "bio" not in user
        s["api profile"] = "about" in profile and "bio" not in profile
        s["api author"] = "about" in author and "bio" not in author
        s["database"] = "about" in seen.get("users", ()) and "bio" not in seen.get("users", ())
        form = w("components/profile/SettingsForm.tsx")
        s["web form"] = ("userInfo.about" in form and 'updateState("about")' in form.replace("'", '"')
                         and "userInfo.bio" not in form)
        page = w("pages/profile/[pid].tsx")
        s["web profile"] = word("about", page) and not re.search(r"\{ *username, bio|profile\.bio", page)
        s["web types"] = only("about", "bio", w("lib/types/articleType.ts", "lib/types/commentType.ts"))
    if task == "L2":
        created, updated = body("article summary", "article"), body("update summary", "article")
        s["api create"] = created.get("summary") == "a summary" and "description" not in created
        s["api update"] = updated.get("summary") == "another summary"
        s["database"] = "summary" in seen.get("articles", ()) and "description" not in seen.get("articles", ())
        s["web preview"] = ("preview.summary" in w("components/article/ArticlePreview.tsx")
                            and "preview.description" not in every)
        s["web type"] = only("summary", "description", w("lib/types/articleType.ts"))
        s["web reducer"] = bool(re.search(r"\bsummary:", w("lib/utils/editorReducer.ts")))
        editor = w("pages/editor/new.tsx", "pages/editor/[pid].tsx")
        s["web editor"] = (editor.count("posting.summary") >= 2 and "posting.description" not in editor
                           and "initialArticle.description" not in editor)
    if task == "L3":
        s["api"] = (ok("POST followers") and ok("DELETE followers") and gone("POST follow") and gone("DELETE follow"))
        client = w("lib/api/user.ts")
        s["web 2 calls"] = (len(re.findall(r"/profiles/\$\{username\}/followers`", client)) == 2
                            and "/follow`" not in client)
    if task == "L4":
        s["api"] = ok("login /users/session") and not ok("login /users/login")
        s["other routes untouched"] = ok("register")
        s["web call"] = "/users/session`" in w("lib/api/user.ts") and "/users/login" not in w("lib/api/user.ts")
    if task == "L5":
        s["api"] = ok("POST notes") and ok("GET notes") and ok("DELETE notes") and gone("GET comments")
        s["web client"] = w("lib/api/comment.ts").count("/notes") == 3 and "/comments" not in w("lib/api/comment.ts")
        s["web list"] = "/notes`" in w("components/comment/CommentList.tsx")
        s["web form"] = w("components/comment/CommentInput.tsx").count("/notes`") == 2
        s["web delete button"] = w("components/comment/DeleteButton.tsx").count("/notes") == 2
        s["web nothing left"] = not re.search(r"\}/comments\b", every)
    if task == "L6":
        liked = body("fav", "article")
        s["api"] = "favorited" in first and "favoritesCount" not in first and "favoritesCount" not in liked
        s["web type"] = not word("favoritesCount", w("lib/types/articleType.ts"))
        s["web does not read it"] = not word("favoritesCount", every)
    s["api starts and migrates"] = not seen.get("error") and ok("register")
    s["web compiles"] = next_compiles(web, checks)
    return s


def tokens(out: Path) -> int:
    """New tokens of the agent: input that was not cached, output and reasoning."""
    total = 0
    for line in read(out / "out.json").splitlines():
        try:
            used = json.loads(line).get("part", {}).get("tokens")
        except (ValueError, AttributeError):
            continue
        if used:
            total += used["input"] + used["output"] + used["reasoning"]
    return total


def score(work: Path, name: str, arm: str):
    pair = SETS[name]
    judge = {"nest-vue": score_nest_vue, "fastapi-react": score_fastapi_react, "laravel-next": score_laravel_next}[name]
    rows = []
    for out in sorted((work / "runs" / name / arm).iterdir()):
        s = judge(out.name[:2], out / pair["api"][0], out / pair["web"][0], work / "checks")
        rows.append({"run": out.name, "passed": sum(s.values()), "checks": len(s),
                     "missed": [k for k, v in s.items() if not v], "tokens": tokens(out)})
        print(out.name, f"{sum(s.values())}/{len(s)}", ", ".join(rows[-1]["missed"]), flush=True)
    complete = sum(r["passed"] == r["checks"] for r in rows)
    print(f"{name} {arm}: {complete} of {len(rows)} complete, "
          f"{sum(r['passed'] for r in rows)} of {sum(r['checks'] for r in rows)} checks, "
          f"median {statistics.median(r['tokens'] for r in rows):.0f} new tokens")
    (work / f"score-{name}-{arm}.json").write_text(json.dumps(rows, indent=1))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=("setup", "run", "score"))
    p.add_argument("workdir", type=Path)
    p.add_argument("set", nargs="?", choices=tuple(SETS))
    p.add_argument("arm", nargs="?", choices=ARMS)
    p.add_argument("--reps", type=int, default=3)
    p.add_argument("--parallel", type=int, default=1)
    p.add_argument("--model", default="opencode-go/deepseek-v4.1-flash")
    p.add_argument("--timeout", type=int, default=900)
    a = p.parse_args()
    work = a.workdir.expanduser().resolve()
    if a.command == "setup":
        return setup(work)
    if not a.set or not a.arm:
        p.error(f"{a.command} needs a set and an arm")
    if a.command == "run":
        return run(work, a.set, a.arm, a.reps, a.parallel, a.model, a.timeout)
    return score(work, a.set, a.arm)


if __name__ == "__main__":
    sys.exit(main())
