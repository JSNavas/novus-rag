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
    assert ip.capa_de_ruta("src/a/a.controller.ts").startswith("adapter-in")
    assert ip.capa_de_ruta("src/a/a.service.ts") == ip.DOMINIO
    assert ip.capa_de_ruta("src/a/dto/x.dto.ts") == "dto/contrato"
    assert ip.capa_de_ruta("src/infrastructure/repositories/x.repository.ts").startswith("adapter-out")
    assert ip.capa_de_ruta("src/a/a.service.spec.ts") == "test"
    assert ip.capa_de_ruta("assets/js/components/X.vue") == "ui (frontend)"


def test_service_beats_controller_and_test():
    top = ip.candidatos_edicion(CTX, "unirse a torneo privado: joinPrivateTournament")[0]
    assert top[1] == "src/fantasy-team/fantasy-team.service.ts:120"
    assert top[2] == "joinPrivateTournament"


VIGIA_CTX = """## 📦 SNIPPETS
`apps/orchestrator/src/sports/mlb/forward-test/under-track.service.ts:329` `lineaDe`
```ts
function lineaDe(row) { return row.hcap ?? 2.5; }
```
`apps/web/src/views/ForwardTestView.vue:1460` `lineaDe`
```ts
function lineaDe(pick) { return pick.linea ?? LINEA_POR_DEFECTO; }
```
`apps/web/src/views/ForwardTestView.vue:1467` `v6MarketRecords`
```ts
const v6MarketRecords = computed(() => recalificar(rows));
```
"""


def test_task_file_hint_beats_the_domain_bonus():
    """VIGIA: the task named ForwardTestView.vue and the plan sent the agent to the
    homonymous domain service (under-track.service.ts) because it is DOMINIO."""
    task = ("La tabla de calibración de V6 se repinta: v6MarketRecords (ForwardTestView.vue) no lee "
            "mlb_v6_track y lineaDe() cae a LINEA_POR_DEFECTO.")
    top = ip.candidatos_edicion(VIGIA_CTX, task)[0]
    assert top[1].startswith("apps/web/src/views/ForwardTestView.vue:")
    assert top[2] == "v6MarketRecords"


def test_domain_superset_beats_the_dto_rich_controller():
    """Conluc: the credits-checkout controller outscored the consumable purchase service
    because of its route and DTO, although the service covered the extra term."""
    cands = [(62, "src/modules/payment/payment.controller.ts:77", "createCreditsCheckout"),
             (42, "src/modules/consumables/services/consumables.service.ts:29",
              "purchaseConsumableWithCredits")]
    hits = {"createCreditsCheckout": {"compra", "comprar", "creditos", "usuario"},
            "purchaseConsumableWithCredits": {"compra", "comprar", "consumible", "creditos", "usuario"}}
    assert ip.prefer_domain_superset(cands, hits)[0][2] == "purchaseConsumableWithCredits"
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
    src = open(n.__file__).read()
    i = src.index("async def analyze_implementation_task(")
    assert "@mcp.tool()" in src[i - 90:i]
    j = src.index("def _norm_ruta_ip(")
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
