"""The guide starts where the task says the change happens, and lists everything it stores."""
import pytest

import i18n
import task_resolver as tr


def _m(name, path):
    return {"name": name, "path": path, "params": "", "ret": "", "cls": ""}


ORDERS = "src/modules/orders/orders.service.ts"
STATE = {
    "metodos": [_m("createOrder", ORDERS), _m("updateOrder", ORDERS), _m("cancelOrder", ORDERS),
                _m("markOrderPaid", ORDERS), _m("createOrder", "src/api/orders.ts"),
                _m("createOrderLine", "src/modules/order-lines/order-lines.service.ts"),
                _m("createRefund", "src/modules/refunds/refunds.service.ts")],
    "rutas": [{"verb": "GET", "route": "/orders/:id", "handlers": ["get", "getOrder"],
               "path": "src/modules/orders/orders.controller.ts", "line": 21},
              {"verb": "PATCH", "route": "/orders/:id", "handlers": ["update"],
               "path": "src/modules/orders/orders.controller.ts", "line": 26}],
    "codigo": [{"path": "migrations/003_create_orders.sql", "body": "CREATE TABLE orders", "line": 1},
               {"path": "migrations/011_create_refunds.sql", "body": "CREATE TABLE refunds", "line": 1}],
    "bd": [{"kind": "DB_SCHEMA", "tables": ["orders"], "path": "src/modules/orders/order.entity.ts"}],
}


@pytest.mark.parametrize(("task", "expected"), [
    ("Customers with 5 or more paid orders get a 10% discount when creating an order", "createOrder"),
    ("Los clientes con 5 pedidos pagados reciben un descuento al crear un pedido", "createOrder"),
    ("Send an email when cancelling an order", "cancelOrder"),
    ("Recalculate the total when creating an order line", "createOrderLine"),
    ("Shipped orders cannot be cancelled", "cancelOrder"),
    ("No se puede cancelar un pedido enviado", "cancelOrder"),
    ("An order can only be refunded once", "createRefund"),
    ("Un pedido solo se puede reembolsar una vez", "createRefund"),
])
def test_the_named_operation_is_the_edit_point(task, expected):
    assert tr._named_operation(STATE, task)["name"] == expected


def test_no_operation_named_leaves_the_ranking_alone():
    assert tr._named_operation(STATE, "List the unpaid orders in the panel") is None


def test_the_domain_method_wins_over_the_client_with_the_same_name():
    assert tr._named_operation(STATE, "log it when creating an order")["path"] == ORDERS


def test_a_route_change_starts_in_its_controller():
    pick = tr._named_route(STATE, "Change the route GET /orders/:id to /orders/:id/detail")
    assert (pick["name"], pick["path"]) == ("get", "src/modules/orders/orders.controller.ts")
    assert tr._named_route(STATE, "Change the route /orders/:id") is None      # two verbs: ambiguous
    assert tr._named_route(STATE, "GET /orders/:id returns too much data") is None


@pytest.mark.parametrize("task", [
    "Give a discount when creating an order. Store the applied discount on the order.",
    "Guarda el descuento aplicado en el pedido",
    "Add a new column notes to orders",
])
def test_stored_data_brings_its_entity_and_a_new_migration(task):
    entities, migrations = tr.storage_change(STATE, task)
    assert entities == ["src/modules/orders/order.entity.ts"]
    assert len(migrations) == 1
    assert "012_" in migrations[0]
    assert "`orders`" in migrations[0]


def test_a_task_that_stores_nothing_adds_no_migration():
    assert tr.storage_change(STATE, "Send an email when cancelling an order") == ([], [])


def test_a_preposition_is_not_glued_to_the_concept():
    terms = tr.terminos("List the unpaid orders in the panel")
    assert "orders" in terms
    assert "ordersin" not in terms
    assert "powerup" in tr.terminos("Show the power up card") or "powerups" in tr.terminos("Show the power ups")


def test_translation_never_touches_code_or_the_words_of_the_user():
    task = "Pedidos con 5 o más pagos"
    code = "```ts\n// hay 3 más\nthrow new Error('sin más tests');\n```"
    out = i18n.traducir(f"**Tarea:** {task}\n{code}\n", "en", (task,))
    assert out == f"**Task:** {task}\n{code}\n"


def test_a_renamed_field_lists_every_literal_use_in_every_project(monkeypatch):
    states = {
        "api": {"codigo": [
            {"path": "src/order.entity.ts", "line": 3, "body": "class Order {\n  @Column({ name: 'is_paid' })\n  isPaid!: boolean;\n}"},
            {"path": "src/orders.service.ts", "line": 10, "body": "if (order.isPaid) throw e;"},
            {"path": "src/other.ts", "line": 1, "body": "const isPaidOut = 1;"}]},
        "web": {"codigo": [{"path": "src/api/orders.ts", "line": 7, "body": "export interface Order {\n  isPaid: boolean;\n}"}]},
    }
    monkeypatch.setattr(tr, "load_state", lambda _table, project: states[project])
    cands = [{"via": "declaración del campo `isPaid`"}]
    found = tr.field_uses(None, ["api", "web"], "Rename the isPaid field to isSettled", cands)
    assert found["fields"] == ["isPaid"]
    assert found["uses"] == {"api": {"src/order.entity.ts": [4, 5], "src/orders.service.ts": [10]},
                             "web": {"src/api/orders.ts": [8]}}
    assert tr.field_uses(None, ["api", "web"], "Show isPaid in the list", cands) == {}


def test_the_same_field_name_on_another_entity_is_reported_apart(monkeypatch):
    schema = [{"kind": "DB_SCHEMA", "tables": [t], "path": p} for t, p in
              (("orders", "src/order.entity.ts"), ("order_lines", "src/order-line.entity.ts"))]
    state = {"bd": schema, "codigo": [
        {"path": "src/order.entity.ts", "line": 1, "body": "total: number;"},
        {"path": "src/dto/update-order.dto.ts", "line": 1, "body": "total?: number;"},
        {"path": "src/views/OrderDetail.vue", "line": 1, "body": "{{ x.total }}"},
        {"path": "src/order-line.entity.ts", "line": 1, "body": "total: number;"},
        {"path": "src/invoices.service.ts", "line": 1, "body": "const { total } = invoice;"},
        {"path": "src/payments.service.ts", "line": 1, "body": "if (order.total > 0) pay();"}]}
    monkeypatch.setattr(tr, "load_state", lambda _table, _project: state)
    cands = [{"via": "declaración del campo `total`", "path": "src/order.entity.ts"}]
    found = tr.field_uses(None, ["api"], "Rename the total field of orders to amount", cands)
    assert sorted(found["uses"]["api"]) == [
        "src/dto/update-order.dto.ts", "src/order.entity.ts", "src/payments.service.ts",
        "src/views/OrderDetail.vue"]
    assert sorted(found["check"]["api"]) == ["src/invoices.service.ts", "src/order-line.entity.ts"]


def test_a_type_named_after_the_entity_belongs_to_it_whatever_the_file_is_called(monkeypatch):
    states = {
        "api": {"codigo": [{"path": "src/stock-count.entity.ts", "line": 1, "body": "class StockCount {\n  amount!: number;\n}"}]},
        "web": {"codigo": [
            {"path": "src/api/stock.ts", "line": 3, "body": "export interface StockCount {\n  amount: number;\n}"},
            {"path": "src/api/create.ts", "line": 1, "body": "export interface CreateStockCountRequest {\n  amount: number;\n}"},
            {"path": "src/api/bills.ts", "line": 1, "body": "export interface Bill {\n  amount: number;\n}"},
            {"path": "src/api/mixed.ts", "line": 1,
             "body": "interface StockCount {\n  id: number;\n}\ninterface Bill {\n  amount: number;\n}"}]},
    }
    monkeypatch.setattr(tr, "load_state", lambda _table, project: states[project])
    cands = [{"via": "declaración del campo `amount`", "path": "src/stock-count.entity.ts"}]
    found = tr.field_uses(None, ["api", "web"], "Rename the amount field of stock counts to units", cands)
    assert sorted(found["uses"]["web"]) == ["src/api/create.ts", "src/api/stock.ts"]
    assert sorted(found["check"]["web"]) == ["src/api/bills.ts", "src/api/mixed.ts"]


ROUTES = {"rutas": [
    {"verb": "GET", "route": "/coupons", "handlers": ["list"], "path": "src/coupons.controller.ts"},
    {"verb": "GET", "route": "/coupons/:id", "handlers": ["get"], "path": "src/coupons.controller.ts"}]}


@pytest.mark.parametrize("task", [
    "Change the coupons list from GET /coupons to GET /coupons/all",
    "The coupons must be served at GET /coupons/all instead of GET /coupons",
    "Cambia el listado de cupones de GET /coupons a GET /coupons/all",
])
def test_a_route_change_is_recognized_without_the_word_route(task):
    assert tr._named_route(ROUTES, task)["name"] == "list"
    assert tr.literal_routes(ROUTES, task) == [("GET", "/coupons")]


def test_a_route_that_is_only_mentioned_is_not_a_route_change():
    assert tr._named_route(ROUTES, "Add the discount to GET /coupons") is None
    assert tr.literal_routes(ROUTES, "Add the discount to GET /coupons") == [("GET", "/coupons")]


@pytest.mark.parametrize("task", [
    "Rename the stock field of products to availableUnits",
    "Renombra el campo stock de los productos a availableUnits",
])
def test_a_plain_lowercase_field_name_is_recognized(task):
    assert "stock" in tr._task_named_fields(task)


def test_a_word_after_field_is_only_a_field_when_an_entity_declares_it():
    state = {"codigo": [{"path": "src/product.entity.ts", "line": 1, "body": "stock!: number;"}],
             "bd": [{"kind": "DB_SCHEMA", "tables": ["products"], "path": "src/product.entity.ts"}]}
    task = "Show the colour field of products"
    assert not tr._field_declarations(state, task, tr.terminos(task), [])


def _plan(**kw):
    import implementation_plan as ip
    cands = [(90, "src/coupons.controller.ts:17", "list"), (40, "src/coupons.service.ts:27", "listCoupons")]
    return ip.plantilla("t", "api", "", "", [], "", "", "", ["web"], candidatos=cands,
                        file_candidates=[(0, "src/app-logger.ts:1", "app-logger.ts")], **kw)


def test_a_route_change_edits_its_callers_and_not_what_the_module_imports():
    plan = _plan(ruta=["src/coupons.controller.ts", "web/src/api/coupons.ts"])
    files = plan.split("**3.")[1].split("**4.")[0]
    assert files.index("coupons.controller.ts") < files.index("web/src/api/coupons.ts") < files.index("coupons.service.ts")
    assert "app-logger" not in files
    assert "app-logger" in _plan()


def test_the_bodies_say_whose_file_it_is_and_do_not_repeat_methods():
    import novus_mcp as nm
    cls = "class A {\n  one() {\n    return 1;\n  }\n}"
    out = nm._build_edit_set_bodies_section([
        ("web/src/a.ts", [("src/a.ts:1", cls), ("src/a.ts:2", "one() {\n    return 1;\n  }")]),
        ("src/b.ts", [("src/b.ts:1", "const b = 1;")])])
    assert "`src/a.ts:1` (web)\n" in out
    assert "src/a.ts:2" not in out
    assert "`src/b.ts:1`\n" in out


@pytest.mark.parametrize("task", [
    "Serve the coupons under /vouchers instead of /coupons.",
    "Sirve los cupones en /vouchers en lugar de /coupons",
    "Change the route prefix /coupons to /vouchers",
    "Move the coupons endpoints to /vouchers.",
])
def test_a_moved_prefix_brings_every_route_below_it(task):
    assert tr._named_route(ROUTES, task)["path"] == "src/coupons.controller.ts"
    assert tr.literal_routes(ROUTES, task) == [("GET", "/coupons"), ("GET", "/coupons/:id")]


def test_a_path_that_does_not_move_brings_no_routes():
    assert tr.literal_routes(ROUTES, "Show the coupons of /coupons in the panel") == []
    assert tr._named_route(ROUTES, "Use src/a.ts instead of /tmp/coupons") is None


SHOP = {"codigo": [
    {"path": "src/coupon.entity.ts", "line": 1, "body": "class Coupon {\n  percentage!: number;\n  reason!: string;\n}"},
    {"path": "src/refund.entity.ts", "line": 1, "body": "class Refund {\n  reason!: string;\n  coupon!: Coupon;\n}"}],
    "bd": [{"kind": "DB_SCHEMA", "tables": ["coupons"], "path": "src/coupon.entity.ts"},
           {"kind": "DB_SCHEMA", "tables": ["refunds"], "path": "src/refund.entity.ts"}]}


@pytest.mark.parametrize("task,path", [
    ("Rename coupon percentage to discount everywhere", "src/coupon.entity.ts"),
    ("Rename the percentage of coupons to discount", "src/coupon.entity.ts"),
    ("Remove the reason of refunds", "src/refund.entity.ts"),
    ("Make the reason of refunds optional", "src/refund.entity.ts"),
    ("Change the percentage of coupons from a number to a string", "src/coupon.entity.ts"),
    ("The percentage field of coupons is now called discount", "src/coupon.entity.ts"),
])
def test_a_field_is_recognized_without_the_word_field(task, path):
    found = tr._field_declarations(SHOP, task, tr.terminos(task), [])
    assert [c["path"] for c in found] == [path]
    assert tr._FIELD_ACTION_RE.search(task.lower())


@pytest.mark.parametrize("task", [
    "Delete the coupon of a refund",        # an entity, although Refund declares `coupon`
    "Change the percentage of coupons when the order is large",
    "Rename the percentage helper",         # no entity named
    "Show the reason of refunds",
    "In the coupon.used event, rename percentage to discount",
])
def test_other_words_are_not_taken_for_fields(task):
    assert tr._field_declarations(SHOP, task, tr.terminos(task), []) == []


def test_a_field_named_as_the_api_returns_it_finds_its_snake_case_declaration(monkeypatch):
    """The task says `favoritesCount`; the Python model declares `favorites_count`."""
    api = {"project": "api", "bd": [], "codigo": [
        {"path": "app/models/domain/articles.py", "line": 8, "body": "class Article(RWModel):\n    slug: str\n    favorites_count: int"},
        {"path": "app/db/repositories/articles.py", "line": 1, "body": "article.favorites_count = await self.count(slug)"}]}
    web = {"codigo": [{"path": "src/types/article.ts", "line": 1, "body": "export interface Article {\n  favoritesCount: number;\n}"}]}
    task = "Remove the favoritesCount field from articles in the API responses"
    cands = tr._field_declarations(api, task, tr.terminos(task), [])
    assert [(c["path"], c["via"]) for c in cands] == [
        ("app/models/domain/articles.py", "declaración del campo `favorites_count`")]
    monkeypatch.setattr(tr, "load_state", lambda _table, project: {"api": api, "web": web}[project])
    found = tr.field_uses(None, ["api", "web"], task, cands)
    assert found["uses"] == {"api": {"app/models/domain/articles.py": [10], "app/db/repositories/articles.py": [1]},
                             "web": {"src/types/article.ts": [2]}}


def test_a_laravel_field_is_found_in_its_model_and_in_what_the_api_returns():
    d = {"project": "api", "codigo": [
        {"path": "app/User.php", "line": 10, "body": "class User extends Authenticatable\n{\n    protected $fillable = [\n        'email', 'bio'\n    ];\n}"},
        {"path": "app/Transformers/UserTransformer.php", "line": 5, "body": "class UserTransformer extends Transformer\n{\n    return [\n        'bio'   => $data['bio'],"},
        {"path": "database/migrations/2014_10_12_000000_create_users_table.php", "line": 14, "body": "public function up()\n{\n    $table->string('bio')->nullable();"},
        {"path": "app/Http/Controllers/UserController.php", "line": 1, "body": "class UserController extends Controller\n{\n    $x = ['bio' => 1];"}],
        "bd": [{"kind": "DB_SCHEMA", "tables": ["users"], "raw": "", "path": "database/migrations/2014_10_12_000000_create_users_table.php"}]}
    task = "Rename the bio field of users to about, in the database too"
    cands = tr._field_declarations(d, task, tr.terminos(task), [])
    assert [c["path"] for c in cands] == ["app/User.php", "app/Transformers/UserTransformer.php"]
    entities, creates = tr.storage_change(d, task, cands)
    assert entities == [] and len(creates) == 1 and "`users`" in creates[0]


def test_an_entity_and_the_class_that_returns_it_have_the_same_name():
    assert tr._entity_stem("app/Transformers/ArticleTransformer.php") == tr._entity_stem("app/Article.php") == "article"
    assert tr._entity_stem("app/Http/Resources/OrderLineResource.php") == "order-line"
