"""Regressions for indexed operation and expiry evidence."""
import novus_mcp as mcp
import task_resolver as resolve_symbol


def test_operation_evidence_uses_the_implementing_project_and_indexed_expiry():
    path = "src/membership.ts"
    candidates = {
        "rutas": [],
        "cands": [
            {"name": "createMembership", "path": path, "score": 5, "cls": "Membership"},
            {"name": "joinMembership", "path": path, "score": 4, "cls": "Membership"},
        ],
    }
    result = {
        "orden": ["schema", "backend"],
        "terms": {"membership": ["membership"]},
        "por_project": {"schema": {"rutas": [], "cands": []}, "backend": candidates},
    }
    data = {
        "schema": {},
        "backend": {
            "codigo": [{"path": path, "line": 20, "body": (
                "async createMembership() {\n  if (!league.allowed) throw new Error();\n"
                "  await redis.expireat(key, membership.endDate);\n}"
            )}, {"path": "src/membership.entity.ts", "line": 30, "body": "endDate: Date;"}],
            "bd": [{"kind": "DB_IMPACT", "method": "createMembership",
                    "path": path, "ops": "INSERT", "tables": ["memberships"]}],
        },
    }
    entries, ttl = resolve_symbol._operation_evidence(result, data, "Set a membership TTL")
    assert "`backend` · `Membership.createMembership`" in entries
    assert "INSERT → memberships" in entries
    assert "`schema`" not in entries
    assert 'snippet of Membership.joinMembership in src/membership.ts' in entries
    assert '[CUERPO NO INDEXADO]' in entries
    assert "league.allowed" in entries
    assert "`src/membership.ts:22`" in ttl and "membership.endDate" in ttl
    assert "`src/membership.entity.ts:30`" in ttl


def test_convention_follow_up_and_read_before_edit():
    out = mcp._implementation_gap_queries("backend")
    assert 'type_filter="conventions", projects=["backend"]' in out
    assert "`path:line`" in out


def test_cache_named_http_setting_is_attributed_to_http(monkeypatch):
    monkeypatch.setattr(resolve_symbol, "load_state", lambda table, project: {"codigo": [
        {"path": "src/redis.ts", "line": 1,
         "body": "const redis = new Redis(process.env.REDIS_URL);"},
        {"path": "src/catalog.ts", "line": 8,
         "body": "constructor(http: HttpService) {\nconst raw = process.env.CACHE_API_URI;"},
    ]})
    rows = resolve_symbol.tecnica(None, ["backend"], "ajustar redis")
    http_row = next(row for row in rows if "CACHE_API_URI" in row)
    assert "cliente HTTP" in http_row and "src/catalog.ts:9" in http_row
    redis_row = next(row for row in rows if "REDIS_URL" in row)
    assert "CACHE_API_URI" not in redis_row
