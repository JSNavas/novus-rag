from novus_mcp import (
    _compact_cross_project_section,
    _compact_implementation_context,
    _cross_call_matches_focus,
    _cross_project_relationship_summary,
    _detect_intent,
    _implementation_project_role,
    _implementation_reuse_notes,
    _implementation_test_plan,
    _owner_project_relationships,
    _resolve_intent,
    _unindexed_upstream_names,
)


def test_identifier_substrings_do_not_override_location_intent():
    assert _detect_intent("where is analyze_feature defined") == "urls"
    assert _detect_intent("where is mapUsers defined") == "urls"
    assert _detect_intent(
        "where are tests for CatalogService getTeams paths files"
    ) == "urls"


def test_explicit_code_filter_overrides_identifier_keyword_collision():
    intent, _ = _resolve_intent(
        "where is analyze_feature defined",
        "code",
    )

    assert intent == "snippets"


def test_implementation_test_plan_uses_literal_exceptions_branches_and_writes():
    context = """## 📦 SNIPPETS
`src/team.service.ts:10`
```ts
if (!query.league) {
  throw new BadRequestException('league is required');
}
if (query.search) {
  return this.repository.save(query);
}
```

## 🔍 ARCHIVOS
`src/team.controller.ts:40`
```ts
if (!id) {
  throw new NotFoundException('missing id');
}
```"""

    plan = _implementation_test_plan(context)

    assert "BadRequestException" in plan
    assert "query.search" in plan
    assert "NotFoundException" not in plan
    assert "persistencia" in plan.lower()


def test_implementation_context_drops_duplicate_literal_body_tail():
    context = """## 📦 SNIPPETS
`src/team.service.ts:10`
```ts
return this.repository.save(team);
```
### 🧩 CUERPOS DE LOS FICHEROS DE LA MATRIZ (literal del índice)
`src/team.service.ts:10`
```ts
return this.repository.save(team);
```
### 📎 CUERPOS LITERALES (literal del índice)
duplicate body
"""

    compacted = _compact_implementation_context(context)

    assert "`src/team.service.ts:10`" in compacted
    assert "return this.repository.save(team);" in compacted
    assert "duplicate body" not in compacted


def test_cross_project_focus_keeps_user_roles_and_drops_unrelated_customer_routes():
    assert _cross_call_matches_focus(
        "GET",
        "/users/api/v1/manage/roles",
        "getRoles",
        "ms-admin-user-manage",
        "Change the user management roles response contract",
    )
    assert not _cross_call_matches_focus(
        "POST",
        "/customer/api/v1/manage/list",
        "getCustomers",
        "customer-service",
        "Change the user management roles response contract",
    )
    path_qualified_task = (
        "Change getRoles response in "
        "app/domain/services/user-manage.api.server.ts"
    )
    assert _cross_call_matches_focus(
        "GET",
        "/users/api/v1/manage/roles",
        "getRoles",
        "ms-admin-user-manage",
        path_qualified_task,
    )
    assert not _cross_call_matches_focus(
        "POST",
        "/products/api/v1/manage/list",
        "products.api.server.ts",
        "internal-service",
        path_qualified_task,
    )


def test_project_role_summary_and_unindexed_upstream_are_explicit():
    impact = (
        "15 llamadas a 2 servicios fuera de esta consulta: "
        "ms-admin-user-manage (9), ms-admin-user-dashboard (6)"
    )

    assert "frontend" in _implementation_project_role(
        "admin-frontend", impact
    ).lower()
    assert _unindexed_upstream_names(
        impact,
        {"admin-frontend", "api-gateway"},
    ) == ["ms-admin-user-dashboard", "ms-admin-user-manage"]
    # Sin datos escritos a mano del propietario: el rol no inventa arquitectura.
    orders = _implementation_project_role("orders-api", "orders-cache-api")
    assert "hexagonal" not in orders.lower() and "propietario" not in orders.lower()


def test_implementation_reuse_notes_only_list_helpers_called_by_target_snippet():
    context = """## 📦 SNIPPETS
`src/catalog/catalog.service.ts:225`
```ts
const normalized = this.normalizeText(query.search);
return this.teamModel.find({ name: normalized }).exec();
```
## 🔍 ARCHIVOS
`src/catalog/catalog.controller.ts:78`
```ts
return this.catalogService.getLeagueByIds(ids);
```"""

    notes = _implementation_reuse_notes(context)

    assert "normalizeText" in notes
    assert "teamModel" in notes
    assert "getLeagueByIds" not in notes


def test_multi_project_summary_distinguishes_no_edge_from_confirmed_edge():
    projects = ["orders-api", "admin-frontend"]
    disconnected = _cross_project_relationship_summary(projects, 0)
    connected = _cross_project_relationship_summary(projects, 1)

    assert "no se detectó comunicación http" in disconnected.lower()
    assert all(project in disconnected for project in projects)
    assert "conexión http indexada" in connected.lower()


def test_sin_relaciones_estaticas_del_propietario():
    # Las relaciones de producto las dice el usuario al agente; el RAG no las guarda.
    projects = ["admin-monolith", "admin-frontend"]
    assert _owner_project_relationships(projects) == []
    summary = _cross_project_relationship_summary(projects, 0)
    assert "no se detectó comunicación http" in summary.lower()


def test_cross_project_context_keeps_confirmed_edges_and_external_service_summary():
    section = """\
🌉 CROSS-PROJECT CALLS
📂 admin-monolith:
  • GET /econtrol/one ← first()
      ✗ ningún proyecto consultado declara esta ruta
  • GET /econtrol/two ← second()
      ✗ ningún proyecto consultado declara esta ruta
  • POST /payments/findone ← show()
      ➜ atiende api-gateway: config/settings/payouts_manage.json:20
  • PATCH /profiles/{id} ← editProfile()
      ➜ atiende api-gateway: config/settings/payouts_manage.json:396
  … 9 llamadas a 2 servicios fuera de esta consulta: ms-marketing (6), ms-main-ally (3)
"""

    compacted = _compact_cross_project_section(
        section,
        max_confirmed_edges=1,
        max_unmatched_edges=1,
    )

    assert "/payments/findone" in compacted
    assert "payouts_manage.json:20" in compacted
    assert "ms-marketing (6)" in compacted
    assert "/econtrol/two" not in compacted
    assert "/profiles/{id}" not in compacted
