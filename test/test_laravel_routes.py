"""Laravel routes as the framework registers them, and what a review says when they change."""
import subprocess

import index_project as I
import laravel_routes as L
import novus_mcp as M

API = """<?php
Route::group(['namespace' => 'Api'], function () {
    // Route::get('old', 'OldController@index');
    Route::resource('articles', 'ArticleController', ['except' => ['create', 'edit']]);
    Route::resource('articles/{article}/comments', 'CommentController', [
        'only' => ['index', 'store', 'destroy']
    ]);
});
"""
CONTROLLER = """<?php
class CommentController extends ApiController {
    public function index(Article $article) {}
    public function destroy(DestroyComment $request, Article $article, Comment $comment) { $comment->delete(); }
}
"""


def _paths(text, prefix=""):
    return [(v, p, h) for _line, v, p, h in L.routes("<?php\n" + text, prefix)]


def test_a_resource_is_the_routes_it_registers():
    got = [(v, p, h) for _l, v, p, h in L.routes(API, "api")]
    assert [x for x in got if "Comment" in x[2]] == [
        ("GET", "/api/articles/{article}/comments", "CommentController.index"),
        ("POST", "/api/articles/{article}/comments", "CommentController.store"),
        ("DELETE", "/api/articles/{article}/comments/{comment}", "CommentController.destroy")]
    assert len([x for x in got if x[2].startswith("ArticleController.")]) == 6
    assert not any("old" in p for _v, p, _h in got), "a commented route does not exist"


def test_groups_chains_and_the_other_ways_to_write_a_route():
    assert _paths("""
Route::middleware(['auth:sanctum'])->prefix('v1')->group(function () {
  Route::get('/me', function (Request $r) { return $r->user(); });
  Route::controller(OrderController::class)->group(function () { Route::get('/orders/{id}', 'show')->name('x'); });
  Route::prefix('a')->middleware('x')->get('b', [\\App\\Http\\C::class, 'm']);
});
$router->group(['prefix' => 'lumen'], function () use ($router) { $router->post('z', ['uses' => 'Z@go']); });
Route::match(['get', 'post'], '/m', 'M@n');
Route::get('last', L::class);
""") == [("GET", "/v1/me", ""), ("GET", "/v1/orders/{id}", "OrderController.show"), ("GET", "/v1/a/b", "C.m"),
         ("POST", "/lumen/z", "Z.go"), ("GET", "/m", "M.n"), ("POST", "/m", "M.n"), ("GET", "/last", "L.__invoke")]


def test_options_of_a_resource():
    assert _paths("Route::apiResource('photos.comments', P::class)->shallow()->only(['index', 'show']);") == [
        ("GET", "/photos/{photo}/comments", "P.index"), ("GET", "/comments/{comment}", "P.show")]
    assert _paths("Route::apiResource('notes', N::class)->parameters(['notes' => 'comment'])->only('show');") == [
        ("GET", "/notes/{comment}", "N.show")]
    assert [p for _v, p, _h in _paths("Route::apiResources(['order-items' => I::class, 'tags' => T::class]);")
            if p.endswith("}")][:1] == ["/order-items/{order_item}"]


def test_the_name_of_the_parameter():
    assert [L.parameter(x) for x in ("addresses", "categories", "statuses", "courses", "boxes", "people", "news")] == [
        "address", "category", "status", "course", "box", "person", "news"]


def test_the_prefix_of_the_whole_file(tmp_path):
    (tmp_path / "bootstrap").mkdir()
    (tmp_path / "bootstrap/app.php").write_text(
        "<?php return Application::configure()->withRouting(web: __DIR__.'/../routes/web.php', "
        "api: __DIR__.'/../routes/api.php')->create();")
    assert L.file_prefix(str(tmp_path), "routes/api.php") == "api"
    assert L.file_prefix(str(tmp_path), "routes/web.php") == ""


def test_a_large_route_file_is_never_cut():
    text = "<?php\n" + "\n".join(f"Route::get('r{i}', 'C@m{i}');" for i in range(200))
    contracts = I.extract_all_chunks("routes/api.php", text, "php")["contracts"]
    assert sum(c.count(" en routes/api.php:") for c in contracts if c.startswith("ROUTES")) == 200


def _repo(tmp_path):
    for rel, text in {"routes/api.php": API, "app/Http/Controllers/Api/CommentController.php": CONTROLLER}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    return str(tmp_path)


def test_moving_a_resource_warns_about_the_model_it_stops_binding(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "_consumers_of_routes", lambda *_a, **_k: [])
    root, moved = _repo(tmp_path), API.replace("}/comments", "}/notes")
    found = M.route_consumer_findings("api", {"routes/api.php": API}, {"routes/api.php": moved}, root=root)
    assert len(found) == 1 and "`Comment $comment`" in found[0] and "/articles/{article}/notes/{note}" in found[0]
    kept = moved.replace("'destroy']", "'destroy'], 'parameters' => ['notes' => 'comment']")
    assert M.route_consumer_findings("api", {"routes/api.php": API}, {"routes/api.php": kept}, root=root) == []


def test_moving_a_resource_warns_about_who_calls_it(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(M, "_consumers_of_routes",
                        lambda _p, routes, **_k: asked.extend(routes) or [("web", "lib/api/comment.ts", "llama directo a `GET /x`")])
    found = M.route_consumer_findings("api", {"routes/api.php": API},
                                      {"routes/api.php": API.replace("}/comments", "}/notes")}, root=_repo(tmp_path))
    assert ("DELETE", "/articles/{article}/comments/{comment}") in asked
    assert any("`web`" in x and "lib/api/comment.ts" in x for x in found)
