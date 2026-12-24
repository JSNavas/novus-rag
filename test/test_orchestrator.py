"""Planner and executors: roles, the user's executors, plans with tickets, the review limit."""
import re
import sqlite3

import pytest

import memory
import orchestrator


@pytest.fixture
def engram(tmp_path, monkeypatch):
    import novus_config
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

    # `engram save --topic` upserts by topic: emulate it on the same table
    def store_entry(project, kind, title, detail="", replace=False, _limpiar=True, **fields):
        lines = [f"{k.upper()}: {v}" for k, v in fields.items() if v]
        content = "\n".join(lines) + (f"\n\n{detail}" if detail else "")
        proj = project.lower()
        topic = f"novus/{proj}/{kind}/{memory.slug(title)}"
        cur = con.execute("UPDATE observations SET content=?, updated_at=datetime('now') WHERE topic_key=?",
                          (content, topic))
        if not cur.rowcount:
            con.execute("INSERT INTO observations (type,title,content,project,topic_key,updated_at) "
                        "VALUES (?,?,?,?,?,datetime('now'))", (kind, title, content, proj, topic))
        con.commit()
        memory._CACHE.clear()
        return "#1"
    monkeypatch.setattr(memory, "save", store_entry)
    monkeypatch.setattr(orchestrator, "_INTENTOS", str(tmp_path / "attempts.json"))
    try:
        yield con
    finally:
        con.close()
        memory._CACHE.clear()
        novus_config.load_state.cache_clear()


def test_role_from_the_text_and_explicit():
    assert orchestrator.rol("¿Cómo podemos exportar las notas a PDF?") == "planner"
    assert orchestrator.rol("Planifica la migración de pagos") == "planner"
    assert orchestrator.rol("Trabaja SOLO dentro de /x. Tarea: añade Y. Crea una rama, implementa…") == "executor"
    assert orchestrator.rol("Eres el ejecutor de la subtarea P3-B") == "executor"
    assert orchestrator.rol("¿Cómo lo hago?", explicito="executor") == "executor"
    # WITHOUT an explicit role, a ticket means executor (the safe side).
    assert orchestrator.rol("P2-A: implementa la ruta") == "executor"
    # The explicit role wins: a planner that mentions a ticket while planning is still the
    # planner (measured: role="planner" on a P10-A/P10-B plan came back as executor).
    assert orchestrator.rol("P2-A: cómo hago la ruta?", explicito="planner") == "planner"
    assert orchestrator.rol("P2-A: implementa la ruta", explicito="executor") == "executor"
    assert orchestrator.rol("Añadir un botón al gestor") == "executor"          # doubt: the safe side


def test_executor_never_gets_the_rules_to_launch_agents(monkeypatch):
    import novus_config as cfg
    monkeypatch.setattr(cfg, "load_state", lambda *a, **k: {})          # no mode set: the chain decides
    monkeypatch.setattr(orchestrator, "ejecutores", lambda: {"max_parallel": 3, "primary": ["a/x"], "fallback": []})
    executor_policy = orchestrator.politica("executor", "ticket P4-C")
    assert "P4-C" in executor_policy and "register_plan" not in executor_policy and (
        "No lances" in executor_policy or "Never launch" in executor_policy)
    planner_policy = orchestrator.politica("planner")
    # the whole playbook, not a summary: memory, what exists, approval, copies, brief as is, diff, merge, close
    # WHAT it takes, not one way to do it: the hands are the agent's
    for step in ("register_plan", "`a/x`", "**3**", "plan_status", "review_change", "update_subtask"):
        assert step in planner_policy, step
    assert ("TAL CUAL" in planner_policy or "AS IS" in planner_policy) and (
        "aprobación" in planner_policy or "approval" in planner_policy)


def test_the_user_asks_for_a_plan_in_plain_words():
    assert orchestrator.rol("usa el rag para crear o implementar un plan") == "planner"
    assert orchestrator.rol("make a plan to add PDF export") == "planner"


def test_solo_mode_by_config_or_by_request(monkeypatch):
    import novus_config as cfg
    monkeypatch.setattr(orchestrator, "ejecutores", lambda: {"max_parallel": 3, "primary": ["a/x"], "fallback": []})
    monkeypatch.setattr(cfg, "load_state", lambda *a, **k: {"executors": {"mode": "solo"}})
    solo = orchestrator.politica("planner", "crea un plan")
    assert ("aislado" not in solo and "isolated" not in solo) and "register_plan" in solo and "update_subtask" in solo
    # the request wins over the configuration, both ways
    assert ("aislado" in (x := orchestrator.politica("planner", "crea un plan con subagentes")) or "isolated" in x)
    monkeypatch.setattr(cfg, "load_state", lambda *a, **k: {"executors": {"mode": "multi"}})
    assert "isolated" not in (x := orchestrator.politica("planner", "crea un plan sin subagentes")) and "aislado" not in x


def test_no_chain_and_no_mode_means_solo(monkeypatch):
    import novus_config as cfg
    monkeypatch.setattr(cfg, "load_state", lambda *a, **k: {})
    monkeypatch.setattr(orchestrator, "ejecutores", lambda: {"max_parallel": 0, "primary": [], "fallback": []})
    assert orchestrator.modo("crea un plan") == ("solo", "config")


def test_plan_tickets_states_and_summary(engram):
    r = orchestrator.register_plan("notas", "Actividad y PDF", "Registro de actividad + exportar a PDF", [
        {"title": "Tabla de actividad", "files": ["src/db.ts"]},
        {"title": "Endpoint de actividad", "files": ["src/activity.routes.ts"], "depends_on": ["P1-A"]},
        {"title": "Exportar a PDF", "files": ["src/pdf.ts"]}])
    assert r["plan"] == "P1" and [t["ticket"] for t in r["tickets"]] == ["P1-A", "P1-B", "P1-C"]
    orchestrator.update_index("notas", "P1-A", status="in_progress", thread="t3://a", model="opencode-go/beam-free")
    orchestrator.update_index("notas", "P1-A", status="done", commit="abc123")
    orchestrator.update_index("notas", "P1-C", status="blocked")
    out = orchestrator.plan_state("notas", "P1")
    assert "1 de 3 subtareas hechas" in out or "1 of 3" in out
    assert "opencode-go/beam-free" in out and "abc123" in out and "t3://a" in out
    assert "P1-B: Endpoint de actividad" in out and "🧱" in out
    # the next plan gets the next number
    assert orchestrator.register_plan("notas", "Otro", "x", [{"title": "y"}])["plan"] == "P2"


def test_a_task_title_that_looks_like_a_plan_does_not_bump_the_number(engram):
    """A remembered task called "P10 — Prueba…" made the next real plan P11."""
    memory.save("notas", "task", "P10 — Prueba de agentes", "no es un plan")
    r = orchestrator.register_plan("notas", "Primero", "x", [{"title": "y"}])
    assert r["plan"] == "P1"


def test_plan_remaps_depends_on_to_its_own_tickets(engram):
    """The planner writes depends_on with the ids it drafted ("P10-A"); the saved tickets are
    P1-A… and the brief told the executor to wait for a ticket that would never exist."""
    r = orchestrator.register_plan("remap", "Limpiar filtros", "x", [
        {"title": "Componente", "files": ["a.tsx"]},
        {"title": "Integración", "files": ["b.tsx"], "depends_on": ["P10-A"]},
        {"title": "Pruebas", "files": ["c.tsx"], "depends_on": ["2"]}])
    assert "P1-A" in r["tickets"][1]["brief"] and "P10-A" not in r["tickets"][1]["brief"]
    assert "P1-B" in r["tickets"][2]["brief"]
    # the memory records the same remapped dependency
    e = orchestrator._input("remap", "P1-B")
    assert "P1-A" in (e.get("why") or "") and "P10-A" not in (e.get("why") or "")
    # an explicit id the planner hands over is also mapped
    r2 = orchestrator.register_plan("remap2", "Otra", "x", [
        {"title": "Base", "id": "P9-BASE"},
        {"title": "Resto", "depends_on": ["P9-BASE"]}])
    assert "P1-A" in r2["tickets"][1]["brief"] and "P9-BASE" not in r2["tickets"][1]["brief"]


def test_review_attempts_limit_and_reset(engram):
    assert [orchestrator.count_attempt("p:P1-A", True) for _ in range(3)] == [1, 2, 3]
    assert orchestrator.count_attempt("p:P1-A", False) == 0
    assert orchestrator.count_attempt("p:P1-A", True) == 1


def test_brief_is_written_by_the_rag(engram, tmp_path, monkeypatch):
    # CI has no [executors] config: the model step (and its wording) must not depend on it.
    monkeypatch.setattr(orchestrator, "ejecutores",
                        lambda: {"max_parallel": 3, "primary": ["a/x"], "fallback": []})
    import subprocess
    repo = tmp_path / "wt"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for i in range(6):
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                        "--allow-empty", "-m", f"feat: add thing {i}"], check=True)
    r = orchestrator.register_plan("notas", "Racha", "Racha de escritura", [
        {"title": "Racha de escritura", "detail": "Racha actual y mejor.", "files": ["src/server/stats.repo.ts"],
         "workdir": str(repo), "branch": "feat/writing-streak"}])
    t = r["tickets"][0]
    b = t["brief"]
    # its OWN guide question (not the planner's), the ticket in the review, the workdir and the measured style
    assert t["query"].startswith("P1-A: Racha de escritura.") and "stats.repo.ts" in t["query"]
    assert f'analyze_implementation_task("{t["query"]}"' in b and 'role="executor"' in b
    assert 'ticket="P1-A"' in b and str(repo) in b and "feat/writing-streak" in b
    assert "Conventional Commits" in b and ("inglés" in b or "English" in b)
    assert orchestrator.rol(t["query"]) == "executor"
    # the brief is for the EXECUTOR: the planner is the one who launches it, not the reverse
    assert "Lánzame" not in b and "Launch me" not in b
    assert ("El planificador te lanzó" in b) or ("The planner launched you" in b)


def test_rag_call_does_not_wrap_a_call_twice():
    call = 'search_novus_knowledge("body of filterNotes", type_filter="code")'
    assert orchestrator._rag_call(call) == call
    assert orchestrator._rag_call({"query": "body of filterNotes", "type_filter": "code"}) == call
    assert orchestrator._rag_call("body of filterNotes") == 'search_novus_knowledge("body of filterNotes")'


def test_commit_style_without_history_is_generic(tmp_path):
    assert "Conventional" not in orchestrator.estilo_commits(str(tmp_path), "en")


def test_update_reads_fresh_and_done_needs_commit_or_reason(engram):
    orchestrator.register_plan("notas", "X", "x", [{"title": "Uno", "workdir": "/tmp/wt-uno"},
                                                {"title": "Dos"}])
    orchestrator.update_index("notas", "P1-A", status="in_progress", thread="t3:a", model="m/x")
    # another process wrote it: a stale cache must not drop the planner's thread and model
    memory._CACHE["notas"] = (9e18, [dict(e, thread="", model="") for e in memory.leer("notas")])
    orchestrator.update_index("notas", "P1-A", status="done", commit="abc")
    e = orchestrator._input("notas", "P1-A")
    assert (e["thread"], e["model"], e["commit"], e["workdir"]) == ("t3:a", "m/x", "abc", "/tmp/wt-uno")
    with pytest.raises(ValueError):
        orchestrator.update_index("notas", "P1-B", status="done")
    orchestrator.update_index("notas", "P1-B", status="done", reason="ya existía")
    assert "— (ya existía)" in orchestrator.plan_state("notas", "P1")


def test_brief_asks_for_absolute_paths(engram):
    b = orchestrator.register_plan("notas", "X", "x", [{"title": "Uno"}])["tickets"][0]["brief"]
    assert "ABSOLUTAS" in b or "ABSOLUTE" in b
    assert "reason=" in b


def test_generic_ui_words_reach_the_code_names():
    import task_resolver as t
    r = t.terminos("copiar al portapapeles, cuántas notas tiene cada libreta, mover a la papelera las archivadas")
    assert "notebook" in r["libreta"] and "clipboard" in r["portapapeles"] and "trash" in r["papelera"]
    assert "archived" in r["archivadas"] and "move" in r["mover"]
    assert "content" in t.terminos("el contenido")["contenido"]           # not "count" by prefix


def test_the_plan_closes_when_its_last_subtask_does(engram):
    orchestrator.register_plan("notas", "Dos cosas", "x", [{"title": "Una"}, {"title": "Otra"}])
    header = lambda: next(e for e in memory.leer("notas") if e["title"].startswith("P1:"))
    orchestrator.update_index("notas", "P1-A", status="done", commit="a1")
    assert header().get("status") != "done"
    orchestrator.update_index("notas", "P1-B", status="cancelled")
    assert header().get("status") == "done"


def test_a_title_with_its_own_prefix_is_not_doubled(engram):
    orchestrator.register_plan("notas", "P1: Algo", "x", [{"title": "P1-A: Una"}])
    titles = [e["title"] for e in memory.leer("notas")]
    assert "P1: Algo" in titles and "P1-A: Una" in titles


def test_the_playbook_says_nothing_is_written_before_approval():
    for lang in ("es", "en"):
        txt = " ".join(x if isinstance(x, str) else " ".join(x) for x in orchestrator._T[lang]["inicio"])
        assert "remember" in txt and "register_plan" in txt


def test_the_mode_is_not_asked(monkeypatch):
    import novus_config as cfg
    monkeypatch.setattr(cfg, "load_state", lambda *a, **k: {"executors": {"mode": "multi"}})
    monkeypatch.setattr(orchestrator, "ejecutores", lambda: {"max_parallel": 3, "primary": ["a/x"], "fallback": []})
    txt = orchestrator.politica("planner", "Usa el RAG para crear un plan para X")
    assert "no lo preguntes" in txt or "do not ask" in txt


def test_the_brief_carries_the_planners_queries(engram):
    r = orchestrator.register_plan("notas", "Avatar", "x", [
        {"title": "Servidor", "queries": ["show me the snippet of auth.routes.ts",
                                          {"query": "tables reads of users", "type_filter": "db_impact"}]},
        {"title": "Cliente"}])
    b0, b1 = r["tickets"][0]["brief"], r["tickets"][1]["brief"]
    assert 'search_novus_knowledge("show me the snippet of auth.routes.ts")' in b0
    assert 'type_filter="db_impact"' in b0 and ("SOLO si" in b0 or "ONLY if" in b0)
    assert "search_novus_knowledge(" not in b1
    assert len(r["tickets"][0]["queries"]) == 2
    # The brief must tell the sub-agent that a different string misses the cache.
    assert ("carácter por carácter" in b0 or "character for character" in b0)
    _b0 = b0.casefold()
    assert ("no las reescribas" in _b0 or "do not reword" in _b0 or "exact same text" in _b0)


def test_brief_includes_first_model_of_chain(engram, monkeypatch):
    monkeypatch.setattr(orchestrator, "ejecutores", lambda: {"max_parallel": 3, "primary": ["opencode-go/beam-free"], "fallback": ["b/y"]})
    r = orchestrator.register_plan("notas", "Avatar", "x", [{"title": "Servidor"}])
    b = r["tickets"][0]["brief"]
    assert "opencode-go/beam-free" in b
    assert ("el primero de la cadena" in b or "first in the configured chain" in b)
    assert ("El planificador te lanzó" in b) or ("The planner launched you" in b)


def test_brief_has_no_model_step_when_there_is_no_chain(engram, monkeypatch):
    monkeypatch.setattr(orchestrator, "ejecutores", lambda: {"max_parallel": 0, "primary": [], "fallback": []})
    r = orchestrator.register_plan("notas", "Avatar", "x", [{"title": "Servidor"}])
    b = r["tickets"][0]["brief"]
    assert "te lanzó con el modelo" not in b and "launched you with model" not in b


def test_the_launch_step_sets_the_first_model(monkeypatch):
    import novus_config as cfg
    monkeypatch.setattr(cfg, "load_state", lambda *a, **k: {"executors": {"mode": "multi"}})
    monkeypatch.setattr(orchestrator, "ejecutores", lambda: {"max_parallel": 3, "primary": ["a/x"], "fallback": ["b/y"]})
    txt = orchestrator.politica("planner", "Usa el RAG para crear un plan para X")
    assert "hereda tu modelo" in txt or "inherits your model" in txt


def test_planner_policy_warns_about_model_chain(monkeypatch):
    import novus_config as cfg
    monkeypatch.setattr(cfg, "load_state", lambda *a, **k: {"executors": {"mode": "multi"}})
    monkeypatch.setattr(orchestrator, "ejecutores", lambda: {"max_parallel": 3, "primary": ["a/x"], "fallback": ["b/y"]})
    txt = orchestrator.politica("planner", "Usa el RAG para crear un plan para X")
    # the formatted text has `**primer**` / `**first**` around the adjective
    assert re.search(r"primer\*\* modelo de la cadena|first\*\* model of the chain", txt)
    assert "hereda tu modelo" in txt or "inherits your model" in txt


def test_chain_planner_mode_does_not_send_a_custom_chain(monkeypatch):
    monkeypatch.setattr(orchestrator, "ejecutores", lambda: {
        "max_parallel": 3, "primary": ["a/x"], "fallback": [], "chain": "planner"})
    txt = orchestrator.politica("planner", "Usa el RAG para crear un plan para X")
    assert "`a/x`" not in txt
    assert "Cadena de modelos" not in txt and "Model chain" not in txt
