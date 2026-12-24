"""Opt-in memory: only [memory] enabled = true activates Engram writes and reads."""
import os
import sqlite3
import sys

import novus_config
import novus_memory


def _configure(monkeypatch, tmp_path, config_toml):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    config = home / "config.toml"
    config.write_text(config_toml, encoding="utf-8")
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.delenv("NOVUS_WORKSPACE", raising=False)
    monkeypatch.setattr(novus_config, "USER_CONFIG", str(config))
    monkeypatch.setattr(novus_config, "WORKSPACES_DIR", str(home / "workspaces"))
    novus_config.load_state.cache_clear()
    novus_memory._CACHE.clear()


def test_opt_in_enables_engram_operations(tmp_path, monkeypatch):
    _configure(monkeypatch, tmp_path, "[memory]\nenabled = true\n")
    data_dir = tmp_path / "engram-data"
    data_dir.mkdir()
    db = data_dir / "engram.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE observations (id INTEGER PRIMARY KEY, type TEXT, title TEXT, content TEXT, "
                "project TEXT, topic_key TEXT, updated_at TEXT, deleted_at TEXT)")
    con.commit()
    con.close()
    monkeypatch.setenv("ENGRAM_DATA_DIR", str(data_dir))
    monkeypatch.delenv("NOVUS_ENGRAM_DB", raising=False)

    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "engram.log"
    monkeypatch.setenv("FAKE_ENGRAM_LOG", str(log))
    fake = bindir / "engram"
    fake.write_text(f"""#!{sys.executable}
import os, sqlite3, sys
a = sys.argv[1:]
assert a[0] == "save", a
title, content = a[1], a[2]
def opt(name):
    return a[a.index(name) + 1]
kind, project, topic = opt("--type"), opt("--project"), opt("--topic")
db = os.path.join(os.environ["ENGRAM_DATA_DIR"], "engram.db")
con = sqlite3.connect(db)
row = con.execute("SELECT id FROM observations WHERE project = ? AND topic_key = ? "
                  "AND deleted_at IS NULL", (project, topic)).fetchone()
if row:
    con.execute("UPDATE observations SET title = ?, content = ?, updated_at = datetime('now') WHERE id = ?",
                (title, content, row[0]))
    oid = row[0]
else:
    cur = con.execute("INSERT INTO observations (type,title,content,project,topic_key,updated_at,deleted_at) "
                      "VALUES (?,?,?,?,?,datetime('now'),NULL)",
                      (kind, title, content, project, topic))
    oid = cur.lastrowid
con.commit()
con.close()
with open(os.environ["FAKE_ENGRAM_LOG"], "a", encoding="utf-8") as fh:
    fh.write(f"save {{kind}} {{title}}\\n")
print(f"Memory saved: #{{oid}}")
""", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")

    try:
        assert novus_config.memory_enabled() is True
        assert novus_memory.available() is True

        statuses = ["pending", "in_progress", "done", "postponed", "cancelled"]
        for st in statuses:
            ref = novus_memory.save("shop-api", "task", f"Tarea {st}", status=st,
                                    plan="plan de prueba", why="motivo", until="2099-12-01")
            assert ref.startswith("#")
        novus_memory.save("shop-api", "decision", "Los pagos no reintentan", "El proveedor cobra doble",
                          until="2099-01-01", files="src/payments/")
        novus_memory.save("shop-api", "convention", "Código nuevo en inglés", rule="lang=en; case=camelCase")
        novus_memory.save("shop-api", "relation", "shop-web es el front", role="front",
                          **{"with": "shop-web"})
        assert log.exists() and len(log.read_text(encoding="utf-8").splitlines()) == 8

        linked = novus_memory.files_warning("shop-api", ["src/payments/charge.service.ts"])
        assert linked and "Los pagos no reintentan" in linked[0]
        assert novus_memory.from_files("shop-api", ["src/other.ts"]) == []

        entries = novus_memory.read("shop-api")
        by_title = {e["title"]: e for e in entries}
        assert len(entries) == 8
        for st in statuses:
            assert by_title[f"Tarea {st}"]["status"] == st
            assert by_title[f"Tarea {st}"]["plan"] == "plan de prueba"

        # Update in place keeps one entry per topic.
        novus_memory.save("shop-api", "task", "Tarea pending", status="in_progress", replace=True)
        entries = novus_memory.read("shop-api")
        by_title = {e["title"]: e for e in entries}
        assert len(entries) == 8
        assert by_title["Tarea pending"]["status"] == "in_progress"
        assert by_title["Los pagos no reintentan"]["kind"] == "decision"
        assert by_title["Los pagos no reintentan"]["until"] == "2099-01-01"
        assert by_title["shop-web es el front"]["with"] == "shop-web"

        assert novus_memory.user_rules("shop-api") == {"lang": "en", "case": "camelCase"}
        assert len(novus_memory.conventions("shop-api")) == 1
        assert novus_memory.candidates("shop-api")
        assert all(e.get("status") != "done" for e in novus_memory.candidates("shop-api"))
        warning = novus_memory.task_warning("shop-api", "vamos a ejecutar la tarea postponed")
        assert "APLAZADA" in warning and "2099-12-01" in warning
        text = novus_memory.state("shop-api")
        assert "Tareas" in text and "Decisiones" in text and "Convenciones" in text
        assert "Relaciones entre proyectos" in text and "shop-web" in text

        assert novus_memory.forget("shop-api", "convention", "Código nuevo en inglés") == 1
        assert novus_memory.user_rules("shop-api") == {}
        assert all(e["title"] != "Código nuevo en inglés" for e in novus_memory.read("shop-api"))
        assert novus_memory.forget("shop-api", "convention", "no existe") == 0
    finally:
        novus_memory._CACHE.clear()
        novus_config.load_state.cache_clear()


def test_mcp_and_cli_memory_operate_when_opt_in_enabled(tmp_path, monkeypatch, capsys):
    import argparse
    import asyncio
    import io

    import novus_cli
    import novus_config
    import novus_mcp as M

    _configure(monkeypatch, tmp_path, "[memory]\nenabled = true\n")
    data_dir = tmp_path / "engram-data"
    data_dir.mkdir()
    db = data_dir / "engram.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE observations (id INTEGER PRIMARY KEY, type TEXT, title TEXT, content TEXT, "
                "project TEXT, topic_key TEXT, updated_at TEXT, deleted_at TEXT)")
    con.commit()
    con.close()
    monkeypatch.setenv("ENGRAM_DATA_DIR", str(data_dir))
    monkeypatch.delenv("NOVUS_ENGRAM_DB", raising=False)
    bindir = tmp_path / "bin-optin"
    bindir.mkdir()
    log = tmp_path / "engram-optin.log"
    monkeypatch.setenv("FAKE_ENGRAM_LOG", str(log))
    fake = bindir / "engram"
    fake.write_text(f"""#!{sys.executable}
import os, sqlite3, sys
a = sys.argv[1:]
assert a[0] == "save", a
title, content = a[1], a[2]
def opt(name):
    return a[a.index(name) + 1]
kind, project, topic = opt("--type"), opt("--project"), opt("--topic")
db = os.path.join(os.environ["ENGRAM_DATA_DIR"], "engram.db")
con = sqlite3.connect(db)
row = con.execute("SELECT id FROM observations WHERE project = ? AND topic_key = ? "
                  "AND deleted_at IS NULL", (project, topic)).fetchone()
if row:
    con.execute("UPDATE observations SET title = ?, content = ?, updated_at = datetime('now') WHERE id = ?",
                (title, content, row[0]))
    oid = row[0]
else:
    cur = con.execute("INSERT INTO observations (type,title,content,project,topic_key,updated_at,deleted_at) "
                      "VALUES (?,?,?,?,?,datetime('now'),NULL)",
                      (kind, title, content, project, topic))
    oid = cur.lastrowid
con.commit()
con.close()
with open(os.environ["FAKE_ENGRAM_LOG"], "a", encoding="utf-8") as fh:
    fh.write(f"save {{kind}} {{title}}\\n")
print(f"Memory saved: #{{oid}}")
""", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    monkeypatch.setattr(M, "_language_output", lambda: "en")
    monkeypatch.setattr(M, "_project_purpose", lambda project: "")
    monkeypatch.setattr(novus_cli, "cfg", novus_config)
    monkeypatch.setattr(novus_cli, "_repo", lambda: None)

    try:
        for st in ("pending", "in_progress", "done", "postponed", "cancelled"):
            out = asyncio.run(M.remember("task", f"MCP {st}", project="shop-api",
                                         status=st, why="motivo", until="2099-12-01"))
            assert "Saved" in out, out
        out = asyncio.run(M.project_memory("shop-api"))
        assert "MCP pending" in out and "MCP cancelled" in out
        out = asyncio.run(M.forget("task", "MCP pending", project="shop-api"))
        assert "Forgotten" in out, out
        assert log.exists() and len(log.read_text().splitlines()) == 5

        a = argparse.Namespace(accion="add", resto=["task", "CLI task"], project="shop-api",
                               status=None, until=None, why=None, rule=None, detail=None,
                               files=None, replace=False)
        assert novus_cli.cmd_memory(a) == 0
        assert "saved" in capsys.readouterr().out.lower()
        a.accion, a.resto = "done", ["task", "CLI task"]
        assert novus_cli.cmd_memory(a) == 0
        assert "saved" in capsys.readouterr().out.lower()
        a.accion, a.resto = "show", []
        assert novus_cli.cmd_memory(a) == 0
        assert "CLI task" in capsys.readouterr().out
        a.accion, a.resto = "forget", ["task", "CLI task"]
        assert novus_cli.cmd_memory(a) == 0
        assert "forgotten" in capsys.readouterr().out.lower()
        a.accion, a.resto = "close-merged", []
        assert novus_cli.cmd_memory(a) == 0
        a.accion, a.resto = "push-state", []
        monkeypatch.setattr(sys, "stdin", io.StringIO(""))
        assert novus_cli.cmd_memory(a) == 0
    finally:
        novus_memory._CACHE.clear()
        novus_config.load_state.cache_clear()
