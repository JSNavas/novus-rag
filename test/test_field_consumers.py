"""A field removed from an API is reported when a project that calls it still uses it."""
import subprocess

import pytest

import novus_mcp as M

ENTITY = "export class UserEntity {\n  @Column()\n  bio: string;\n\n  @Column({default: ''})\n  image: string;\n}\n"


def _repo(folder, files):
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    subprocess.run(["git", "add", "-A"], cwd=folder, check=True)


@pytest.fixture
def two_projects(tmp_path, monkeypatch):
    import task_resolver
    _repo(tmp_path / "web", {
        "src/Profile.vue": "<template><img :src=\"profile.image\" /></template>\n",
        "src/images.js": "export const imageSize = 3;\n",
    })
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(task_resolver, "load_state", lambda *_: {"rutas": [{"verb": "GET", "route": "/user", "path": "x.ts"}]})
    monkeypatch.setattr(M, "_consumers_of_routes", lambda *_a, **_k: [("web", "src/a.js (load)", "llama directo a `GET /user`")])

    def review(new, others=None):
        _repo(tmp_path / "api", {"src/user.entity.ts": new, **(others or {})})
        return M.route_consumer_findings("api", {"src/user.entity.ts": ENTITY}, {"src/user.entity.ts": new},
                                         root=str(tmp_path / "api"))
    return tmp_path, review


WITHOUT = ENTITY.replace("  @Column({default: ''})\n  image: string;\n", "")


def test_the_client_that_still_uses_the_field_is_named(two_projects):
    _, review = two_projects
    out = review(WITHOUT)
    assert len(out) == 1
    assert "`image`" in out[0] and "`src/Profile.vue:1`" in out[0] and "../web" in out[0]
    assert "images.js" not in out[0] and "`bio`" not in out[0]


def test_no_finding_once_the_client_is_corrected(two_projects):
    folder, review = two_projects
    (folder / "web/src/Profile.vue").write_text("<template><p /></template>\n", encoding="utf-8")
    assert review(WITHOUT) == []


def test_a_field_still_declared_elsewhere_in_the_api_is_not_reported(two_projects):
    _, review = two_projects
    assert review(WITHOUT, {"src/product.entity.ts": "export class Product {\n  image: string;\n}\n"}) == []


def test_a_change_that_removes_nothing_reports_nothing(two_projects):
    _, review = two_projects
    assert review(ENTITY + "// more\n") == []


@pytest.mark.parametrize("line, name", [
    ("  readonly bio?: string;", "bio"),
    ("  image: string | null", "image"),
    ("  @Column() price: number;", "price"),
    ("    tags: List[str] = []", "tags"),
    ("    image: Optional[str] = None", "image"),
    ("            'bio' => $this->bio,", "bio"),
    ("      image: user.image,", None),
    ("    default: return;", None),
])
def test_what_counts_as_a_field_declaration(line, name):
    m = M._FIELD_DECLARATION.match(line)
    assert (m and (m.group(1) or m.group(2))) == name


def test_routes_of_a_search_answer_name_their_external_callers(monkeypatch):
    monkeypatch.setattr(M, "_consumers_of_routes", lambda *_a, **_k: [
        ("web", "src/store/auth.js (login)", "llama directo a `POST /users/login`")])
    blocks, marked = M._with_external_callers("api", [
        "  POST /users/login en src/user.controller.ts:43  ::  @Post('login') -> login\n"
        "  GET /users en src/user.controller.ts:20  ::  @Get() -> list"])
    assert marked
    login, users = blocks[0].split("\n")
    assert login.endswith("⇐ `web` src/store/auth.js (login)")
    assert "⇐" not in users


def test_routes_without_external_callers_stay_as_they_were(monkeypatch):
    monkeypatch.setattr(M, "_consumers_of_routes", lambda *_a, **_k: [])
    assert M._with_external_callers("api", ["  GET /users en a.ts:1"]) == (["  GET /users en a.ts:1"], False)


def test_a_test_or_migration_that_still_names_the_field_does_not_hide_it(two_projects):
    folder, _ = two_projects
    test = {"tests/user.py": "    image: str\nassert 'image' not in user\n"}
    migration = {"src/migrations/002-rename.ts": "await q.renameColumn('user', 'image', 'avatar');\n"}
    _repo(folder / "api", {"src/user.entity.ts": WITHOUT, **test, **migration})
    out = M._field_consumer_findings("api", {"src/user.entity.ts": ENTITY},
                                     {"src/user.entity.ts": WITHOUT, **test, **migration}, str(folder / "api"))
    assert len(out) == 1 and "`image`" in out[0]


def test_a_field_that_another_entity_keeps_is_reported_only_for_its_own(two_projects):
    """`body` leaves Comment and stays in Article: only the client's comments are broken."""
    folder, _ = two_projects
    _repo(folder / "web", {
        "src/types/comment.ts": "export interface Comment {\n  id: number;\n  body: string;\n}\n",
        "src/types/article.ts": "export interface Article {\n  body: string;\n}\n",
        "src/CommentCard.vue": "<template><p>{{ comment.body }}</p></template>\n",
        "src/Article.vue": "<template><p>{{ article.body }}</p></template>\n",
    })
    old = "class Comment(Model):\n    id: int\n    body: str\n"
    new = old.replace("body", "text")
    _repo(folder / "api", {"app/comments.py": new, "app/articles.py": "class Article(Model):\n    body: str\n"})
    root = str(folder / "api")
    out = M.route_consumer_findings("api", {"app/comments.py": old}, {"app/comments.py": new}, root=root)
    assert len(out) == 1 and "`body` (de `comment`)" in out[0]
    assert "src/types/comment.ts:3" in out[0] and "src/CommentCard.vue:1" in out[0]
    assert "rticle" not in out[0]
    # The field only moved to another type of the same entity: the API still has it.
    split = "class CommentBase(Model):\n    body: str\n\nclass Comment(CommentBase):\n    id: int\n"
    assert M.route_consumer_findings("api", {"app/comments.py": old}, {"app/comments.py": split}, root=root) == []


def test_types_of_the_same_entity():
    assert {M._entity_of_type(x) for x in ("Comment", "CommentInCreate", "ListOfCommentsInResponse", "CreateCommentDto")} == {"comment"}
    assert M._entity_of_type("OrderItem") == "order-item"


def test_a_cited_line_of_code_is_never_translated():
    import i18n
    line = "  - `web/a.ts:3` → `ruta: \"no hay más datos\", // `más``"
    assert i18n.traducir("- ⚠️ El campo `body` ya no existe en este proyecto y `web`\n" + line, "en").endswith(line)
