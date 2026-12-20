import implementation_plan as ip

CTX = """## 📦 SNIPPETS
`src/fantasy-team/fantasy-team.controller.ts:40` `joinPrivateTournament`
```ts
joinPrivateTournament(@Body() dto) { return this.service.joinPrivateTournament(dto); }
```
`src/fantasy-team/fantasy-team.service.ts:120` `joinPrivateTournament`
```ts
async joinPrivateTournament(dto) {
  if (!t) throw new NotFoundException('INVALID_CODE');
}
```
`src/fantasy-team/fantasy-team.service.spec.ts:10` `joinPrivateTournament`
```ts
describe('joinPrivateTournament', () => {});
```
## CONVENCIONES
- Errores con NotFoundException y BadRequestException
- Logger de NestJS
"""


def test_layers():
    assert ip.route_layer("src/a/a.controller.ts").startswith("adapter-in")
    assert ip.route_layer("src/a/a.service.ts") == ip.DOMINIO
    assert ip.route_layer("src/a/dto/x.dto.ts") == "dto/contrato"
    assert ip.route_layer("src/infrastructure/repositories/x.repository.ts").startswith("adapter-out")
    assert ip.route_layer("src/a/a.service.spec.ts") == "test"
    assert ip.route_layer("assets/js/components/X.vue") == "ui (frontend)"


def test_service_beats_controller_and_test():
    top = ip.update_candidates(CTX, "unirse a torneo privado: joinPrivateTournament")[0]
    assert top[1] == "src/fantasy-team/fantasy-team.service.ts:120"
    assert top[2] == "joinPrivateTournament"


SWAGGER_CTX = """## 📦 SNIPPETS
`src/modules/api/v1/manage/swagger/withdrawal-update-status.decorator.ts:90` `WithdrawalRejectSwagger`
```ts
function WithdrawalRejectSwagger() {
  return applyDecorators(ApiOperation({ summary: 'Rechazar retiros' }));
}
```
`src/modules/withdrawals/manage/withdrawals-status.service.ts:42` `rejectWithdrawal`
```ts
async rejectWithdrawal(id) {
  throw new NotFoundException('INVALID_ID');
}
```
"""


def test_swagger_decorator_is_not_the_main_symbol_unless_task_names_swagger():
    cands = [
        (90, "src/modules/api/v1/manage/swagger/withdrawal-update-status.decorator.ts:90",
         "WithdrawalRejectSwagger"),
        (50, "src/modules/withdrawals/manage/withdrawals-status.service.ts:42",
         "rejectWithdrawal"),
    ]
    out = ip.plantilla("al rechazar un retiro no queda registrado el motivo", "ms",
                       SWAGGER_CTX, "", [], "", "", "", candidatos=cands)
    assert "**2. Símbolo principal a editar:** `rejectWithdrawal`" in out
    for task in ("documentar el swagger del rechazo",
                 "actualizar la documentación del rechazo",
                 "revisar docs del rechazo",
                 "añadir un test del rechazo"):
        out_doc_task = ip.plantilla(task, "ms", SWAGGER_CTX, "", [], "", "", "",
                                    candidatos=cands)
        assert "**2. Símbolo principal a editar:** `WithdrawalRejectSwagger`" in out_doc_task
    only_docs = [(90, cands[0][1], cands[0][2]),
                 (50, "src/withdrawals.test.ts:3", "rejectWithdrawal")]
    out_docs = ip.plantilla("al rechazar un retiro no queda registrado el motivo", "ms", "",
                            "", [], "", "", "", candidatos=only_docs)
    assert "**2. Símbolo principal a editar:** `WithdrawalRejectSwagger`" in out_docs


def test_doc_test_layer_paths():
    assert ip.is_doc_test_layer_path("src/swagger/reject.decorator.ts")
    assert ip.is_doc_test_layer_path("docs/reject.md")
    assert ip.is_doc_test_layer_path("src/reject.spec.ts")
    assert ip.is_doc_test_layer_path("src/reject.test.ts")
    assert ip.is_doc_test_layer_path("test/reject.ts")
    assert ip.is_doc_test_layer_path("config/routes.json")
    assert not ip.is_doc_test_layer_path("src/withdrawals/reject.service.ts")


def test_section3_drops_swagger_path_in_favor_of_code():
    cands = [
        (90, "src/modules/api/v1/manage/swagger/reject.decorator.ts:1", "RejectSwagger"),
        (80, "src/modules/withdrawals/reject.service.ts:2", "rejectWithdrawal"),
    ]
    file_candidates = [
        (70, "src/modules/api/v1/manage/swagger/reject.decorator.ts:1", "RejectSwagger"),
        (60, "src/modules/api/v1/manage/controllers/reject.controller.ts:3", "reject"),
    ]
    out = ip.plantilla("al rechazar un retiro no queda registrado el motivo", "ms", "",
                       "", [], "", "", "", candidatos=cands,
                       file_candidates=file_candidates)
    assert _section3_paths(out) == [
        "src/modules/withdrawals/reject.service.ts",
        "src/modules/api/v1/manage/controllers/reject.controller.ts",
    ]


def test_related_code_precedes_support_only_primary_routes():
    cands = [(50, "src/orders/order.service.ts:1", "handleOrder")]
    file_candidates = [
        (0, "src/orders/order.dto.ts:1", "OrderDto"),
        (0, "src/orders/extra.dto.ts:1", "ExtraDto"),
        (40, "web/src/OrderView.vue:1", "OrderView.vue"),
    ]
    out = ip.plantilla("orders", "orders-api", "", "", [], "", "", "",
                       related=["web"], candidatos=cands,
                       file_candidates=file_candidates)
    paths = _section3_paths(out)
    assert paths.index("web/src/OrderView.vue") < paths.index("src/orders/order.dto.ts")


SAMPLE_CTX = """## 📦 SNIPPETS
`apps/api/src/sample/sample-domain.service.ts:329` `lineOf`
```ts
function lineOf(row) { return row.line ?? 2.5; }
```
`apps/web/src/views/SampleView.vue:1459` `v6Records`
```ts
const v6Records = computed(() => recalculate(rows));
```
`apps/web/src/views/SampleView.vue:1460` `lineOf`
```ts
function lineOf(pick) { return pick.line ?? DEFAULT_LINE; }
```
"""


def test_task_file_hint_beats_the_domain_bonus():
    """flask: the task named SampleView.vue and the plan sent the agent to the
    homonymous domain service (sample-domain.service.ts) because it is DOMINIO."""
    task = ("La tabla de calibración de v6 se repinta: v6Records (SampleView.vue) no lee "
            "sample_track y lineOf() cae a DEFAULT_LINE.")
    top = ip.update_candidates(SAMPLE_CTX, task)[0]
    assert top[1].startswith("apps/web/src/views/SampleView.vue:")
    assert top[2] == "v6Records"


def test_domain_superset_beats_the_dto_rich_controller():
    """flask: the wallet-checkout controller outscored the item purchase service
    because of its route and DTO, although the service covered the extra term."""
    cands = [(62, "src/modules/payment/payment.controller.ts:77", "createWalletCheckout"),
             (42, "src/modules/items/services/items.service.ts:29",
              "purchaseItemWithFunds")]
    hits = {"createWalletCheckout": {"compra", "comprar", "creditos", "usuario"},
            "purchaseItemWithFunds": {"compra", "comprar", "consumible", "creditos", "usuario"}}
    assert ip.prefer_domain_superset(cands, hits)[0][2] == "purchaseItemWithFunds"
    # a domain candidate that does not cover the top's terms stays behind
    cands2 = [(90, "app/routes/x.tsx:1", "PaymentsList"),
              (80, "src/domain/export.service.ts:2", "exportCsv")]
    assert ip.prefer_domain_superset(cands2, {"PaymentsList": {"csv", "listado"},
                                               "exportCsv": {"csv"}})[0][2] == "PaymentsList"


def test_template_has_nine_points_and_the_layer():
    out = ip.plantilla("joinPrivateTournament", "orders", CTX, "consumidores", [], "reuse", "casos",
                       "📂 orders:\n  • GET /x ← f()\n      ➜ atiende orders-cache-api: x.ts:1")
    for i in range(1, 10):
        assert f"**{i}." in out
    assert "dominio/aplicación" in out
    assert "NotFoundException" in out  # actual error convention
    assert out.index("`orders-cache-api`") < out.index("`orders` — el cambio principal")


def _section3_paths(out):
    section = out.split("**3. Archivos a modificar:**", 1)[1]
    section = section.split("**4. Archivos a crear:**", 1)[0]
    return [line.split("`")[1] for line in section.splitlines()
            if line.strip().startswith("- `")]


def test_section3_reserves_quota_for_related_projects():
    cands = [(50 - i, f"src/orders/order{i}.service.ts:{i + 1}",
              f"handleOrder{i}") for i in range(10)]
    file_candidates = [
        (95, "web/src/views/OrderView.vue:1", "OrderView.vue"),
        (94, "web/src/api/orders.ts:1", "orders.ts"),
        (93, "web/src/api/extra.ts:1", "extra.ts"),
        (92, "gateway/config/routes.json:1", "routes.json"),
        (91, "gateway/config/extra.json:1", "extra.json"),
    ]
    out = ip.plantilla("orders", "orders-api", "", "", [], "", "", "",
                       related=["web", "gateway"], candidatos=cands,
                       file_candidates=file_candidates)
    paths = _section3_paths(out)
    assert len(paths) == 10
    assert len(set(paths)) == 10
    assert any(path.startswith("web/") for path in paths)
    assert any(path.startswith("gateway/") for path in paths)
    assert paths[:6] == [f"src/orders/order{i}.service.ts" for i in range(6)]
    assert paths[6:8] == ["web/src/views/OrderView.vue", "web/src/api/orders.ts"]
    assert paths[8:] == ["gateway/config/routes.json", "gateway/config/extra.json"]


def test_section3_without_related_keeps_old_order():
    cands = [(50 - i, f"src/orders/order{i}.service.ts:{i + 1}",
              f"handleOrder{i}") for i in range(10)]
    file_candidates = [
        (95, "web/src/views/OrderView.vue:1", "OrderView.vue"),
        (92, "gateway/config/routes.json:1", "routes.json"),
    ]
    out = ip.plantilla("orders", "orders-api", "", "", [], "", "", "",
                       candidatos=cands, file_candidates=file_candidates)
    paths = _section3_paths(out)
    assert paths == [f"src/orders/order{i}.service.ts" for i in range(10)]


def test_without_evidence_it_does_not_invent():
    out = ip.plantilla("algo inexistente", "p", "", "x", [], "", "", "")
    assert "NO_DATA" in out and "Probablemente sí" in out


def test_ambiguity_is_declared():
    ctx = ("`a/users.service.ts:1` `saveUser`\n```ts\nsaveUser(){}\n```\n"
           "`b/admin.service.ts:1` `saveAdminUser`\n```ts\nsaveAdminUser(){}\n```\n")
    out = ip.plantilla("save", "p", ctx, "", [], "", "", "")
    assert "AMBIGÜEDAD" in out


def test_tool_is_registered_and_helpers_are_not():
    import novus_mcp as n
    with open(n.__file__) as source:
        src = source.read()
    i = src.index("async def analyze_implementation_task(")
    assert "@mcp.tool(" in src[i - 160:i]
    j = src.index("def _normalize_ip_path(")
    assert "@mcp.tool()" not in src[j - 40:j]


def test_guide_context_drops_model_code_and_is_capped():
    import novus_mcp as n
    block = ("⚠️ **[CÓDIGO DEL MODELO, NO DEL ÍNDICE — fragmento]**\n```ts\nfoo()\n```\n")
    ctx = ("## 🕸️ ARCHITECTURE\n### 🔗 FLUJO\n" + "x" * 9000 + "\n### 📦 SNIPPETS\n" + block
           + "`a.ts:1`\n```ts\nreal()\n```\n"
           + "⚠️ aviso: si no ves el bloque `📎 CUERPOS LITERALES` mira abajo\n"
           + "### 📎 CUERPOS LITERALES\ncuerpo\n")
    out = n._compact_implementation_context(ctx)
    assert "CÓDIGO DEL MODELO" not in out and "foo()" not in out
    assert "real()" in out                      # index code stays
    assert "recortada para la guía" in out      # the cut is declared
    assert "cuerpo" not in out.split("aviso")[-1].split("\n", 1)[1]  # appendix out
    assert "aviso" in out                       # and it did not cut at the warning mention
