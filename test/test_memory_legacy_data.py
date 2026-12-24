"""Legacy Engram data survives disabled reads/indexing and is visible after opt-in."""
import sqlite3

import novus_config
import novus_memory
import task_resolver


def test_legacy_data_intact_when_disabled_and_readable_after_opt_in(tmp_path, monkeypatch):
    db = tmp_path / "legacy" / "engram.db"
    db.parent.mkdir()
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE observations (id INTEGER PRIMARY KEY, type TEXT, title TEXT, content TEXT, "
                "project TEXT, topic_key TEXT, updated_at TEXT, deleted_at TEXT)")
    rows = [
        ("task", "Migrar facturas", ("STATUS: postponed\nPLAN: F4\nUNTIL: 2099-12-01\nWHY: esperar cuota\n"
                                     "DATE: 2026-10-01"), "shop-api",
         "novus/shop-api/task/migrar-facturas", "2026-10-01 10:00:00"),
        ("decision", "Los pagos no reintentan", ("UNTIL: 2099-01-01\nFILES: src/payments/\n\n"
                                                 "El proveedor cobra doble."), "shop-api",
         "novus/shop-api/decision/los-pagos-no-reintentan", "2026-10-02 10:00:00"),
        ("convention", "Código nuevo en inglés", "RULE: lang=en; case=camelCase\nDATE: 2026-10-03",
         "shop-api", "novus/shop-api/convention/codigo-nuevo-en-ingles", "2026-10-03 10:00:00"),
        ("relation", "shop-web es el front", "ROLE: front\nWITH: shop-web\nDATE: 2026-10-04",
         "shop-api", "novus/shop-api/relation/shop-web-es-el-front", "2026-10-04 10:00:00"),
    ]
    con.executemany("INSERT INTO observations (type,title,content,project,topic_key,updated_at,deleted_at) "
                    "VALUES (?,?,?,?,?,?,NULL)", rows)
    con.commit()
    before_rows = con.execute("SELECT id,type,title,content,project,topic_key,updated_at,deleted_at "
                              "FROM observations ORDER BY id").fetchall()
    con.close()
    before_bytes = db.read_bytes()
    before_mtime = db.stat().st_mtime_ns

    home = tmp_path / "home"
    home.mkdir()
    config = home / "config.toml"
    config.write_text("[workflow]\nmemory = true\n", encoding="utf-8")
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.delenv("NOVUS_WORKSPACE", raising=False)
    monkeypatch.setattr(novus_config, "USER_CONFIG", str(config))
    monkeypatch.setattr(novus_config, "WORKSPACES_DIR", str(home / "workspaces"))
    monkeypatch.setenv("NOVUS_ENGRAM_DB", str(db))
    novus_config.load_state.cache_clear()
    novus_memory._CACHE.clear()

    try:
        # Disabled (legacy workflow flag included): reads, writes and simulated indexing do nothing.
        assert novus_config.memory_enabled() is False
        assert novus_memory.read("shop-api") == []
        assert novus_memory.state("shop-api").startswith("_Memoria desactivada")
        assert novus_memory.forget("shop-api", "task", "Migrar facturas") == 0
        try:
            novus_memory.save("shop-api", "task", "Migrar facturas", status="done", replace=True)
        except RuntimeError:
            pass
        else:
            raise AssertionError("save must refuse while memory is disabled")
        fake_state = {"project": "shop-api", "metodos": [{"name": "crearUsuario", "path": "src/a.ts"}],
                      "codigo": [], "bd": [], "rutas": [], "tests": {}, "cruces": [], "eventos": []}
        monkeypatch.setattr(task_resolver, "load_state", lambda table, project: fake_state)
        task_resolver.project_patterns(fake_state)
        task_resolver.revisar(None, "shop-api", {})
        assert db.read_bytes() == before_bytes
        assert db.stat().st_mtime_ns == before_mtime
        con = sqlite3.connect(db)
        assert con.execute("SELECT id,type,title,content,project,topic_key,updated_at,deleted_at "
                           "FROM observations ORDER BY id").fetchall() == before_rows
        con.close()

        # Opt-in: every legacy entry is read back complete, still without mutating the file.
        config.write_text("[memory]\nenabled = true\n", encoding="utf-8")
        novus_config.load_state.cache_clear()
        novus_memory._CACHE.clear()
        assert novus_config.memory_enabled() is True
        entries = novus_memory.read("shop-api")
        by_title = {e["title"]: e for e in entries}
        assert set(by_title) == {r[1] for r in rows}
        assert by_title["Migrar facturas"]["status"] == "postponed"
        assert by_title["Migrar facturas"]["until"] == "2099-12-01"
        assert by_title["Migrar facturas"]["plan"] == "F4"
        assert by_title["Los pagos no reintentan"]["until"] == "2099-01-01"
        assert by_title["Los pagos no reintentan"]["detail"] == "El proveedor cobra doble."
        assert by_title["Código nuevo en inglés"]["rule"] == "lang=en; case=camelCase"
        assert by_title["shop-web es el front"]["with"] == "shop-web"
        assert novus_memory.user_rules("shop-api") == {"lang": "en", "case": "camelCase"}
        assert "APLAZADA" in novus_memory.task_warning("shop-api", "Migrar facturas")
        state_text = novus_memory.state("shop-api")
        assert "⛔ Aplazado" in state_text and "Migrar facturas" in state_text
        assert db.read_bytes() == before_bytes
        assert db.stat().st_mtime_ns == before_mtime
        con = sqlite3.connect(db)
        assert con.execute("SELECT id,type,title,content,project,topic_key,updated_at,deleted_at "
                           "FROM observations ORDER BY id").fetchall() == before_rows
        con.close()
    finally:
        novus_memory._CACHE.clear()
        novus_config.load_state.cache_clear()
