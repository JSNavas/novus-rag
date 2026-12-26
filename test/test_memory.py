"""Project memory in Engram: tasks, decisions, the user's conventions and relations."""
import os
import sqlite3

import pytest

import memory
import naming
import novus_config
import task_resolver


@pytest.fixture
def engram(tmp_path, monkeypatch):
    # Engram is opt-in: enable [memory] in a temporary config for the active tests.
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    config = home / "config.toml"
    config.write_text("[memory]\nenabled = true\n", encoding="utf-8")
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.setattr(novus_config, "USER_CONFIG", str(config))
    monkeypatch.setattr(novus_config, "WORKSPACES_DIR", str(home / "workspaces"))
    novus_config.load_state.cache_clear()
    db = tmp_path / "engram.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE observations (id INTEGER PRIMARY KEY, type TEXT, title TEXT, content TEXT, "
                "project TEXT, topic_key TEXT, updated_at TEXT, deleted_at TEXT)")
    con.commit()
    monkeypatch.setenv("NOVUS_ENGRAM_DB", str(db))
    memory._CACHE.clear()

    def add(kind, title, content, project="shop-api", deleted=None, fecha="2026-11-27 10:00:00"):
        con.execute("INSERT INTO observations (type,title,content,project,topic_key,updated_at,deleted_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (kind, title, content, project, f"novus/{project}/{kind}/{memory.slug(title)}", fecha, deleted))
        con.commit()
        memory._CACHE.clear()
    try:
        yield add
    finally:
        con.close()
        memory._CACHE.clear()
        novus_config.load_state.cache_clear()


def test_postponed_task_stops_the_agent(engram):
    engram("task", "Primera parte del plan de exportación",
           "STATUS: postponed\nPLAN: plan de exportación\nUNTIL: 2099-12-01\nWHY: esperar la cuota del CI\nDATE: 2026-11-27")
    warning = memory.task_warning("shop-api", "vamos a implementar la primera parte del plan de exportación")
    assert "APLAZADA" in warning and "2099-12-01" in warning and "esperar la cuota del CI" in warning
    assert "¿seguro que se hace ya?" in warning


def test_done_task_is_reported_and_unrelated_task_is_silent(engram):
    engram("task", "Exportar facturas a CSV", "STATUS: done\nDATE: 2026-11-20")
    assert "ya está HECHA" in memory.task_warning("shop-api", "¿hicimos exportar facturas a CSV?")
    assert memory.task_warning("shop-api", "cambiar el logo del login") == ""


def test_deleted_entries_and_other_projects_do_not_leak(engram):
    engram("task", "Exportar facturas", "STATUS: pending", deleted="2026-11-27")
    engram("task", "Exportar facturas", "STATUS: done", project="otro")
    assert memory.read("shop-api") == []


def test_status_groups_tasks_by_status(engram):
    engram("task", "Tarea A", "STATUS: done")
    engram("task", "Tarea B", "STATUS: pending")
    engram("relation", "shop-web es el front", "ROLE: front\nWITH: shop-web")
    out = memory.state("shop-api")
    assert out.index("🟡 Pendiente") < out.index("✅ Hecho")
    assert "Relaciones entre proyectos" in out and "con shop-web" in out


def test_status_puts_status_first_and_trims_done_items(engram):
    engram("task", "📌 Estado al último push", "lo subido al repo")
    for i in range(7):
        engram("task", f"Hecha {i}", "STATUS: done", fecha=f"2026-11-27 10:0{i}:00")
    engram("task", "Abierta", "STATUS: pending")
    out = memory.state("shop-api")
    assert out.index("📡") < out.index("🟡 Pendiente")          # the status goes first
    assert "Hecha 6" in out and "Hecha 0" not in out           # the done archive is trimmed to the last 5


def test_state_shows_task_continuation_detail(engram):
    engram("task", "Plan A · S1: setup",
           "STATUS: done\nPLAN: Plan A\nDATE: 2026-11-27\n\n"
           "PUNTO DE CONTINUACIÓN\n- Objetivo: plan A\n- Siguiente paso: S2")
    engram("task", "Plan A · S2: endpoint",
           "STATUS: in_progress\nPLAN: Plan A\nDATE: 2026-11-27\n\n"
           "PUNTO DE CONTINUACIÓN\n- Hecho: esquema listo")
    engram("task", "Plan A · S3: tests", "STATUS: pending\nPLAN: Plan A\nDATE: 2026-11-27")
    out = memory.state("shop-api")
    assert "PUNTO DE CONTINUACIÓN - Objetivo: plan A - Siguiente paso: S2" in out
    assert "PUNTO DE CONTINUACIÓN - Hecho: esquema listo" in out
    assert "Plan A · S3: tests" in out
    assert out.count("↳") == 2
    lines = out.splitlines()
    idx = next(i for i, line in enumerate(lines) if "Plan A · S3: tests" in line)
    assert "↳" not in lines[idx]
    assert idx + 1 >= len(lines) or "↳" not in lines[idx + 1]


def test_state_truncates_long_task_detail_with_ellipsis(engram):
    long_detail = "PUNTO DE CONTINUACIÓN " + ("- paso " * 300)
    engram("task", "Tarea larga", f"STATUS: pending\nDATE: 2026-11-27\n\n{long_detail}")
    out = memory.state("shop-api")
    assert "PUNTO DE CONTINUACIÓN" in out and "…" in out
    assert long_detail not in out
    detail_lines = [line for line in out.splitlines() if "↳" in line]
    assert len(detail_lines) == 1
    shown = detail_lines[0].split("↳", 1)[1].strip()
    assert len(shown) <= 800 and shown.endswith("…")


def test_warns_about_regression_when_done_work_fails(engram):
    engram("task", "Reordenar tareas arrastrando",
           "STATUS: done\nCOMMIT: 7c77f3d50fde84dc66fa803176572dbf5e6dcdf2\n"
           "FILES: src/client/components/NoteTaskList.tsx, src/server/notes.repo.ts")
    text = "La opción de reordenar las tareas arrastrándolas falla: no guarda el orden"
    out = memory.task_warning("shop-api", text)
    assert "POSIBLE REGRESIÓN" in out and "7c77f3d5" in out and "git log 7c77f3d5..HEAD" in out
    # Without failure words and without every title token (arrastrando/arrastrándolas):
    # the DONE task is only a weak hint, not an alarm and not a stop.
    out2 = memory.task_warning("shop-api", "quiero cambiar el reordenar tareas a otro estilo")
    assert "POSIBLE REGRESIÓN" not in out2
    assert "Posible relación: **`Reordenar tareas arrastrando`**" in out2


    # The LOOSE case (matches by meaning alone, e.g. subtasks in another language): with a
    # failure + commit it also trips the alarm; without a failure it is still the soft hint.
    # ids_extra is what the caller (the guide, with its LLM pass) passes as meaning matches.
    engram("task", "P12-A: Servidor — endpoint PUT /api/notes/:id/tasks/order",
           "STATUS: done\nCOMMIT: 7c77f3d50fde84dc66fa803176572dbf5e6dcdf2\nFILES: src/server/notes.repo.ts")
    p12a = next(e for e in memory.read("shop-api") if e["title"].startswith("P12-A"))
    out3 = memory.task_warning("shop-api", "arrastrar las tareas para ordenarlas falla: no guarda nada",
                               ids_extra={p12a["id"]})
    assert "POSIBLE REGRESIÓN" in out3 and "7c77f3d5..HEAD" in out3


    # The PLAN case (the matching title is the plan, with no commit): the alarm inherits the
    # commit from its done subtasks.
    engram("task", "P12: Reordenar las tareas de una nota arrastrándolas", "STATUS: done\nPLAN: P12")
    out4 = memory.task_warning("shop-api", "el reordenar las tareas arrastrándolas falla: no guarda el orden")
    assert "POSIBLE REGRESIÓN" in out4 and "7c77f3d5..HEAD" in out4


def test_state_on_push_records_what_was_pushed(tmp_path, monkeypatch, engram):
    import json as _json
    import subprocess as _sp

    def git(*a):
        return _sp.run(["git", *a], cwd=tmp_path, capture_output=True, text=True, check=False)
    git("init", "-q"); git("config", "user.email", "t@t"); git("config", "user.name", "t")
    (tmp_path / "a.txt").write_text("a"); git("add", "-A"); git("commit", "-qm", "feat: base")
    base = git("rev-parse", "HEAD").stdout.strip()
    (tmp_path / "b.txt").write_text("b"); git("add", "-A"); git("commit", "-qm", "feat: reorder persist")
    (tmp_path / "c.txt").write_text("c"); git("add", "-A"); git("commit", "-qm", "feat: drag and drop UI")
    head = git("rev-parse", "HEAD").stdout.strip()
    engram("task", "Tarea pendiente", "STATUS: pending")
    hashes = tmp_path / "hashes.json"
    hashes.write_text(_json.dumps({"shop-api::main": {}}))
    monkeypatch.setattr(novus_config, "hashes_path", lambda: str(hashes))
    saved = {}
    monkeypatch.setattr(memory, "save", lambda *a, **k: saved.update(title=a[2], detail=a[3]) or "#9")
    memory.state_on_push(f"refs/heads/main {head} refs/heads/main {base}\n", str(tmp_path), proyecto="shop-api")
    assert saved["title"] == "📌 Estado al último push"
    assert "`main` (realidad compartida): feat: drag and drop UI; feat: reorder persist" in saved["detail"]
    assert "PENDIENTE: Tarea pendiente" in saved["detail"]


def test_state_on_push_first_push_zero_remote_reads_bounded_history(tmp_path, monkeypatch, engram):
    import json as _json
    import subprocess as _sp

    def git(*a):
        return _sp.run(["git", *a], cwd=tmp_path, capture_output=True, text=True, check=False)
    git("init", "-q"); git("config", "user.email", "t@t"); git("config", "user.name", "t")
    for i in range(8):
        (tmp_path / f"f{i}.txt").write_text(str(i))
        git("add", "-A"); git("commit", "-qm", f"feat: commit {i}")
    head = git("rev-parse", "HEAD").stdout.strip()
    hashes = tmp_path / "hashes.json"
    hashes.write_text(_json.dumps({"shop-api::main": {}}))
    monkeypatch.setattr(novus_config, "hashes_path", lambda: str(hashes))
    saved = {}
    monkeypatch.setattr(memory, "save", lambda *a, **k: saved.update(title=a[2], detail=a[3]) or "#9")
    calls = []
    real_run = _sp.run

    def spy(cmd, *a, **k):
        calls.append(list(cmd))
        return real_run(cmd, *a, **k)
    monkeypatch.setattr(memory.subprocess, "run", spy)
    detail = memory.state_on_push(f"refs/heads/main {head} refs/heads/main {'0' * 40}\n",
                                  str(tmp_path), proyecto="shop-api")
    log_calls = [c for c in calls if "log" in c]
    assert len(log_calls) == 1
    assert "--max-count=6" in log_calls[0]
    assert not any("0" * 40 in arg and ".." in arg for arg in log_calls[0])
    assert saved["title"] == "📌 Estado al último push"
    assert "`main` (realidad compartida): feat: commit 7" in detail
    assert "feat: commit 2" in detail and "feat: commit 1" not in detail


def test_state_on_push_skips_exact_deletion_and_keeps_nonzero_prefix(tmp_path, monkeypatch, engram):
    saved = {}
    monkeypatch.setattr(memory, "save", lambda *a, **k: saved.update(title=a[2], detail=a[3]) or "#9")
    calls = []

    class R:
        stdout = "abc1234 feat: real commit\n"
        returncode = 0

    def run_fake(cmd, *a, **k):
        calls.append(list(cmd))
        return R()
    monkeypatch.setattr(memory.subprocess, "run", run_fake)
    # Exact deletion: all-zero local SHA is skipped without running git or saving.
    assert memory.state_on_push(f"refs/heads/main {'0' * 40} refs/heads/main {'1' * 40}\n",
                                str(tmp_path), proyecto="shop-api") == ""
    assert calls == [] and saved == {}
    # A real SHA that merely starts with 0000 is not a deletion.
    local = "0000" + "a" * 36
    base = "1" * 40
    detail = memory.state_on_push(f"refs/heads/main {local} refs/heads/main {base}\n",
                                  str(tmp_path), proyecto="shop-api")
    assert len(calls) == 1 and f"{base}..{local}" in calls[0]
    assert "`main`" in detail and "feat: real commit" in detail


def test_user_convention_wins_over_measured_pattern(engram):
    # A Spanish project migrating to English: the user says new code goes in English.
    engram("convention", "Código nuevo en inglés", "RULE: lang=en; verb.delete=remove")
    d = {"project": "shop-api", "metodos": [{"name": n, "path": "src/a.ts"} for n in
                                             ["editarUsuario", "crearUsuario", "listarUsuarios", "eliminarCliente",
                                              "obtenerPedido", "actualizarPedido", "crearPedido", "eliminarPedido",
                                              "validarPago", "enviarCorreo"]]}
    pat = task_resolver.project_patterns(d)["metodos"]["TypeScript/JavaScript"]
    assert naming.review_name("removeUser", pat) == []
    failure = naming.review_name("eliminarUsuario", pat)[0]
    assert "convención del usuario" in failure and "→ `removeUser`" in failure
    assert any("convención del usuario" in x for x in task_resolver._names(d))


def test_without_engram_everything_is_empty(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    config = home / "config.toml"
    config.write_text("[memory]\nenabled = true\n", encoding="utf-8")
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.setattr(novus_config, "USER_CONFIG", str(config))
    monkeypatch.setattr(novus_config, "WORKSPACES_DIR", str(home / "workspaces"))
    novus_config.load_state.cache_clear()
    monkeypatch.setenv("NOVUS_ENGRAM_DB", str(tmp_path / "missing.db"))
    memory._CACHE.clear()
    try:
        assert memory.read("x") == [] and memory.task_warning("x", "algo") == ""
    finally:
        novus_config.load_state.cache_clear()


def test_available_with_installed_engram_and_missing_db_does_not_create_it(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    config = home / "config.toml"
    config.write_text("[memory]\nenabled = true\n", encoding="utf-8")
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.setattr(novus_config, "USER_CONFIG", str(config))
    monkeypatch.setattr(novus_config, "WORKSPACES_DIR", str(home / "workspaces"))
    novus_config.load_state.cache_clear()
    monkeypatch.delenv("NOVUS_ENGRAM_DB", raising=False)
    data_dir = tmp_path / "engram-data"
    monkeypatch.setenv("ENGRAM_DATA_DIR", str(data_dir))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "engram"
    fake.write_text("#!/bin/sh\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    memory._CACHE.clear()
    try:
        assert memory.available() is True
        assert memory.state("shop-api").startswith("_Sin memoria")
        assert not (data_dir / "engram.db").exists()
    finally:
        memory._CACHE.clear()
        novus_config.load_state.cache_clear()


def test_forget_removes_the_entry(engram):
    engram("convention", "Código nuevo en inglés", "RULE: lang=en")
    assert memory.user_rules("shop-api") == {"lang": "en"}
    assert memory.forget("shop-api", "convention", "codigo nuevo en ingles") == 1
    assert memory.user_rules("shop-api") == {} and memory.read("shop-api") == []
    assert memory.forget("shop-api", "convention", "nada parecido") == 0


def test_contradicting_rule_is_refused_until_replace(engram, monkeypatch):
    engram("convention", "Código en español", "RULE: lang=es; case=camelCase")
    saved, forgotten = [], []
    monkeypatch.setattr(memory.shutil, "which", lambda x: "/bin/engram")

    class R:
        returncode, stdout, stderr = 0, "Memory saved: #9", ""
    monkeypatch.setattr(memory.subprocess, "run", lambda args, **k: saved.append(args) or R())
    with pytest.raises(memory.Contradiccion, match="lang=en"):
        memory.save("shop-api", "convention", "Código nuevo en inglés", rule="lang=en")
    assert saved == []
    monkeypatch.setattr(memory, "forget", lambda *a: forgotten.append(a) or 1)
    memory.save("shop-api", "convention", "Código nuevo en inglés", replace=True, rule="lang=en")
    # the old entry keeps case=camelCase and loses lang=es; then the new one is written
    assert "RULE: case=camelCase" in saved[0][3] and "RULE: lang=en" in saved[1][3]


def test_near_duplicate_title_is_refused(engram):
    engram("task", "Exportar facturas a CSV", "STATUS: pending")
    assert memory.conflictos("shop-api", "task", "Exportar las facturas a CSV")
    assert memory.conflictos("shop-api", "task", "Exportar facturas a CSV") == []   # same entry: update
    assert memory.conflictos("shop-api", "task", "Cambiar el logo") == []


def test_entries_linked_to_files_show_up_when_those_files_are_touched(engram):
    engram("decision", "Los pagos no reintentan", "FILES: src/payments/, **/*.gateway.ts\nDATE: 2026-11-27\n\nEl proveedor cobra doble.")
    engram("task", "Migrar facturas", "STATUS: done\nFILES: src/invoices/")
    warnings = memory.files_warning("shop-api", ["src/payments/charge.service.ts", "src/invoices/a.ts",
                                                 "src/x/stripe.gateway.ts"])
    assert len(warnings) == 1 and "Los pagos no reintentan" in warnings[0]
    assert "`src/payments/charge.service.ts`" in warnings[0] and "`src/x/stripe.gateway.ts`" in warnings[0]
    assert memory.files_warning("shop-api", ["src/orders/a.ts"]) == []


def test_task_in_another_language_is_matched_by_meaning(engram, monkeypatch):
    import asyncio

    import novus_mcp
    engram("task", "Compartir notas con enlace público", "STATUS: postponed\nUNTIL: 2099-02-01")

    class R:
        text = "1"

    async def fake_complete(prompt, **k):
        assert "Compartir notas con enlace público" in prompt
        return R()
    monkeypatch.setattr(novus_mcp.llm, "complete", fake_complete)
    warning = asyncio.run(novus_mcp._task_memory(["shop-api"], "Add a public read-only link to share a note"))
    assert "APLAZADA" in warning
    R.text = "NONE"
    assert asyncio.run(novus_mcp._task_memory(["shop-api"], "Sort notes by priority")) == ""


def test_guide_cache_keeps_memory_fresh_and_changes_with_the_index(monkeypatch, tmp_path):
    import novus_mcp
    monkeypatch.setattr(novus_mcp, "_GUIDE_CACHE_DIR", str(tmp_path / "guides"))
    monkeypatch.setattr(novus_mcp, "_index_stamp", lambda ps: "idx-1")
    k1 = novus_mcp._guide_cache_key("Añadir X", ["notas"])
    assert k1 == novus_mcp._guide_cache_key("Añadir X", ["notas"])
    novus_mcp._save_guide_cache(k1, {"cuerpo": "A\n<<NOVUS_MEMORIA>>B **Preparación:** <<NOVUS_ESTADO>>.", "estado": "LISTO", "rutas": []})
    hit = novus_mcp._read_guide_cache(k1)
    assert novus_mcp._build_guide(hit["cuerpo"], hit["estado"], "") == "A\nB **Preparación:** LISTO."
    postponed = novus_mcp._build_guide(hit["cuerpo"], hit["estado"], "- ⛔ aplazada\n", "⚡ caché\n\n")
    assert postponed.startswith("⚡ caché") and "⛔ CONFIRMAR CON EL USUARIO" in postponed and "- ⛔ aplazada" in postponed
    monkeypatch.setattr(novus_mcp, "_index_stamp", lambda ps: "idx-2")      # a merge re-indexed
    assert novus_mcp._guide_cache_key("Añadir X", ["notas"]) != k1
    assert novus_mcp._guide_cache_key("Añadir Y", ["notas"]) != novus_mcp._guide_cache_key("Añadir X", ["notas"])


def test_done_task_sharing_only_detail_words_is_a_hint_not_a_stop(engram):
    import novus_mcp
    engram("task", "P1-C: Imprimir una nota",
           "STATUS: done\n\nEn NoteCard añade un botón Imprimir en la tarjeta de la nota.")
    engram("task", "Botón Copiar en la tarjeta de la nota", "STATUS: done")
    t = "Un botón para copiar el contenido de la tarjeta de una nota al portapapeles"
    warning = memory.task_warning("shop-api", t)
    # the same feature still stops; the neighbour that only shares words is a hint
    assert "`Botón Copiar en la tarjeta de la nota` ya está HECHA" in warning
    assert "Posible relación: **`P1-C: Imprimir una nota`**" in warning
    engram("task", "P1-C: Imprimir una nota", "STATUS: done\n\nEn NoteCard añade un botón Imprimir en la tarjeta "
           "de la nota.", project="otra")
    only_hint = memory.task_warning("otra", t)
    assert "CONFIRMAR" not in novus_mcp._build_guide("<<NOVUS_MEMORIA>><<NOVUS_ESTADO>>", "LISTO", only_hint)
