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


def test_capas():
    assert ip.capa_de_ruta("src/a/a.controller.ts").startswith("adapter-in")
    assert ip.capa_de_ruta("src/a/a.service.ts") == ip.DOMINIO
    assert ip.capa_de_ruta("src/a/dto/x.dto.ts") == "dto/contrato"
    assert ip.capa_de_ruta("src/infrastructure/repositories/x.repository.ts").startswith("adapter-out")
    assert ip.capa_de_ruta("src/a/a.service.spec.ts") == "test"
    assert ip.capa_de_ruta("assets/js/components/X.vue") == "ui (frontend)"


def test_servicio_gana_al_controlador_y_al_test():
    top = ip.candidatos_edicion(CTX, "unirse a torneo privado: joinPrivateTournament")[0]
    assert top[1] == "src/fantasy-team/fantasy-team.service.ts:120"
    assert top[2] == "joinPrivateTournament"


def test_plantilla_nueve_puntos_y_capa():
    out = ip.plantilla("joinPrivateTournament", "orders", CTX, "consumidores", [], "reuse", "casos",
                       "📂 orders:\n  • GET /x ← f()\n      ➜ atiende orders-cache-api: x.ts:1")
    for i in range(1, 10):
        assert f"**{i}." in out
    assert "dominio/aplicación" in out
    assert "NotFoundException" in out  # convención de errores real
    assert out.index("`orders-cache-api`") < out.index("`orders` — el cambio principal")


def test_sin_evidencia_no_inventa():
    out = ip.plantilla("algo inexistente", "p", "", "x", [], "", "", "")
    assert "NO_DATA" in out and "Probablemente sí" in out


def test_ambiguedad_se_declara():
    ctx = ("`a/users.service.ts:1` `saveUser`\n```ts\nsaveUser(){}\n```\n"
           "`b/admin.service.ts:1` `saveAdminUser`\n```ts\nsaveAdminUser(){}\n```\n")
    out = ip.plantilla("save", "p", ctx, "", [], "", "", "")
    assert "AMBIGÜEDAD" in out


def test_herramienta_registrada_y_helpers_no():
    import novus_mcp as n
    src = open(n.__file__).read()
    i = src.index("async def analyze_implementation_task(")
    assert "@mcp.tool()" in src[i - 90:i]
    j = src.index("def _norm_ruta_ip(")
    assert "@mcp.tool()" not in src[j - 40:j]


def test_contexto_de_guia_sin_codigo_del_modelo_y_con_tope():
    import novus_mcp as n
    bloque = ("⚠️ **[CÓDIGO DEL MODELO, NO DEL ÍNDICE — fragmento]**\n```ts\nfoo()\n```\n")
    ctx = ("## 🕸️ ARCHITECTURE\n### 🔗 FLUJO\n" + "x" * 9000 + "\n### 📦 SNIPPETS\n" + bloque
           + "`a.ts:1`\n```ts\nreal()\n```\n"
           + "⚠️ aviso: si no ves el bloque `📎 CUERPOS LITERALES` mira abajo\n"
           + "### 📎 CUERPOS LITERALES\ncuerpo\n")
    out = n._compact_implementation_context(ctx)
    assert "CÓDIGO DEL MODELO" not in out and "foo()" not in out
    assert "real()" in out                      # el código del índice se queda
    assert "recortada para la guía" in out      # el recorte se declara
    assert "cuerpo" not in out.split("aviso")[-1].split("\n", 1)[1]  # apéndice fuera
    assert "aviso" in out                       # y no se cortó en la mención del aviso
