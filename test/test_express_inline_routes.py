"""Express, Koa and Fastify routes: the handler is often a name or a function written in place."""
import pytest

import index_project as ip
import task_resolver as tr

CONTROLLER = """import auth from '../auth/auth';
import { Request, Router } from 'express';
import { likeArticle, unlikeArticle as undo, getMe } from './article.service';
import users from './users.controller';
const audit = require('./audit');
const router = Router();

router.post(
  '/articles/:slug/favorite',
  auth.required,
  async (req: Request, res, next) => {
    try {
      const article = await likeArticle(req.params.slug);
      res.json({ article });
    } catch (error) { next(error); }
  },
);
router.delete('/articles/:slug/favorite', auth.required, async (req, res) => { res.json(await undo(req.params.slug)); });
router.get('/articles/feed', (req, res) => { res.json(parse(req.query)); });
router.get('/users', auth.required, users.list);
router.put('/users/:id', wrap(users.change));
router.get('/log', (req, res) => { audit.record(req); });
export default router;
"""
MAPPER = """const articleMapper = (article: any) => ({
  slug: article.slug,
  favoritesCount: article.favoritedBy.length,
});
export default articleMapper;
"""


class _Table:
    def __init__(self, rows):
        self.rows = rows

    def search(self):
        return self

    where = limit = select = lambda self, *_a: self

    def to_list(self):
        return self.rows


@pytest.fixture
def state(monkeypatch):
    monkeypatch.setattr(tr, "_CACHE", {})
    rows = []
    for path, src in (("src/article/article.controller.ts", CONTROLLER), ("src/article/article.mapper.ts", MAPPER)):
        chunks = ip.extract_all_chunks(path, src, "typescript")
        rows += [{"path": path, "type": "contract", "text": c} for c in chunks["contracts"]]
        rows += [{"path": path, "type": "code", "text": f"FILE: {path} (Line 1)\n{src}"}]
    rows = [{**r, "project": "api", "branch": "main", "indexed_at": "2026-01-01"} for r in rows]
    return tr.load_state(_Table(rows), "api"), _Table(rows)


def test_the_route_says_which_function_does_the_work(state):
    handlers = {f"{r['verb']} {r['route']}": r["handlers"] for r in state[0]["rutas"]}
    assert handlers == {
        "POST /articles/:slug/favorite": ["likeArticle"],
        "DELETE /articles/:slug/favorite": ["undo"],
        "GET /articles/feed": [],
        "GET /users": ["list"],
        "PUT /users/:id": ["change"],
        "GET /log": ["record"],
    }


@pytest.mark.parametrize("task, route", [
    ("Favoriting must be served at /articles/:slug/like instead of /articles/:slug/favorite.", "/articles/:slug/favorite"),
    ("Change the route GET /articles/feed", "/articles/feed"),
])
def test_a_moved_route_starts_in_the_file_that_serves_it(state, task, route):
    home = tr._named_route(state[0], task)
    assert (home["path"], home["route"]) == ("src/article/article.controller.ts", route)


def test_a_computed_field_is_declared_where_the_answer_is_built(state):
    _d, table = state
    res = tr.resolve_symbol(table, ["api"], "Remove the favoritesCount field from articles in the API responses.")
    first = res["por_project"]["api"]["cands"][0]
    assert (first["name"], first["path"]) == ("articleMapper", "src/article/article.mapper.ts")
    assert "declaración del campo `favoritesCount`" in first["via"]


def test_the_word_async_is_not_a_function(state):
    res = tr.resolve_symbol(state[1], ["api"], "Change how an article is marked as favorite")
    assert all(c["name"] != "async" for c in res["por_project"]["api"]["cands"])


INTERCEPTOR = """export const intercept = (req, next) => {
  // '/user' answers 401 at start
  if (err.status === 401 && !req.url.endsWith('/user')) logout();
  router.navigate(['/user']);
  return next(req);
};
"""


def test_a_path_compared_as_text_is_shown_with_its_callers(monkeypatch):
    import novus_mcp as M
    rows = [{"project": "web", "type": "code", "path": path, "branch": "main", "indexed_at": "2026",
             "text": f"FILE: {path} (Line 1)\n{text}"}
            for path, text in (("src/interceptor.ts", INTERCEPTOR), ("src/interceptor.spec.ts", INTERCEPTOR),
                               ("src/user.service.ts", "get('/user');\n"))]
    monkeypatch.setattr(tr, "_CACHE", {})
    monkeypatch.setattr(M, "_get_table", lambda: _Table(rows))
    known = [("web", "src/user.service.ts (load)", "llama directo a `GET /user`")]
    assert M._routes_written_elsewhere("api", [("GET", "/user"), ("GET", "/users/:id")], known) == [
        ("web", "src/interceptor.ts (línea 3)", "no la llama, pero depende del texto `/user`")]


def test_the_review_warns_about_the_text_after_the_calls_are_fixed(tmp_path, monkeypatch):
    import subprocess

    import novus_mcp as M
    api, web = tmp_path / "api", tmp_path / "web"
    api.mkdir()
    (web / "src").mkdir(parents=True)
    (web / "src/interceptor.ts").write_text(INTERCEPTOR)
    (web / "src/user.service.ts").write_text("export const load = () => axios.get('/me');\n")
    for args in (["init", "-q"], ["add", "."]):
        subprocess.run(["git", *args], cwd=web, check=True)
    monkeypatch.setattr(M, "_get_table", lambda: _Table([
        {"project": "web", "type": "cross_call", "path": "src/user.service.ts", "branch": "main", "indexed_at": "2026",
         "text": "CROSS_CALL: GET /user FROM load [src/user.service.ts]"}]))
    before = "const router = Router();\nrouter.get('/user', auth, users.me);\n"
    after = before.replace("/user'", "/me'")
    found = M.route_consumer_findings("api", {"src/r.ts": before}, {"src/r.ts": after}, root=str(api))
    assert len(found) == 1 and "`web/src/interceptor.ts:3`" in found[0] and ":4`" not in found[0]
    (web / "src/interceptor.ts").write_text(INTERCEPTOR.replace("endsWith('/user')", "endsWith('/me')"))
    assert M.route_consumer_findings("api", {"src/r.ts": before}, {"src/r.ts": after}, root=str(api)) == []
