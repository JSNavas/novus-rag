"""P11 — probes: the executable condition a ticket must pass before it is done."""
import asyncio

import pytest

import novus_config
import novus_probes as P


@pytest.fixture(autouse=True)
def _spanish_output(monkeypatch):
    """These assertions quote the tool's Spanish copy.

    CI runs with output.language=en; forcing it here keeps the check about the
    behaviour, not about the runner's configuration.
    """
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")


@pytest.fixture(autouse=True)
def _isolated_probes(tmp_path, monkeypatch):
    """Every test writes its probes under its own tmp dir, never under $HOME."""
    monkeypatch.setattr(P, "PROBES_ROOT", str(tmp_path / "probes"))
    return tmp_path / "probes"


def _check(kind, run="", expect="", **extra):
    return {"kind": kind, "run": run, "expect": expect, **extra}


# ---------------------------------------------------------------- storage

def test_save_load_record_attempts_roundtrip():
    probe = P.new_probe("proj", "P11-A", [_check("command", "true")],
                        title="Probe title", index_version="proj:main:2026-12-03")

    path = P.save_probe("proj", probe)

    assert path == P.probe_path("proj", "P11-A")
    assert path.endswith("probes/proj/P11-A.json")
    assert P.attempts("proj", "P11-A") == 0
    loaded = P.load_probe("proj", "P11-A")
    assert loaded["ticket"] == "P11-A"
    assert loaded["title"] == "Probe title"
    assert loaded["index_version"] == "proj:main:2026-12-03"
    assert loaded["checks"][0]["kind"] == "command"

    P.record_result("proj", "P11-A", {"passed": False, "evidence": [
        {"kind": "command", "ok": False, "reason": "exit 1"}]})

    assert P.attempts("proj", "P11-A") == 1
    after = P.load_probe("proj", "P11-A")
    assert after["last_result"]["passed"] is False
    assert after["last_result"]["attempt"] == 1
    assert after["last_result"]["evidence"][0]["reason"] == "exit 1"


def test_probe_path_sanitizes_traversal():
    path = P.probe_path("../evil", "../../ticket")
    assert ".." not in path
    assert path.startswith(P.PROBES_ROOT)


def test_load_missing_and_unknown_kind():
    assert P.load_probe("proj", "nope") is None
    with pytest.raises(ValueError):
        P.new_probe("proj", "P11-B", [_check("telepathy")])


# ---------------------------------------------------------------- run_probe kinds

def test_command_check_exit_and_expect():
    ok = P.run_probe("proj", {"checks": [_check("command", "printf 'hola mundo'", "hola")]})
    assert ok["passed"] is True
    assert ok["evidence"][0] == {"kind": "command", "ok": True, "reason": "exit 0 and expected marker"}

    bad_exit = P.run_probe("proj", {"checks": [_check("command", "exit 3")]})
    assert bad_exit["passed"] is False
    assert "exit 3" in bad_exit["evidence"][0]["reason"]

    missing = P.run_probe("proj", {"checks": [_check("command", "printf x", "marker-xyz")]})
    assert missing["passed"] is False
    assert "'marker-xyz'" in missing["evidence"][0]["reason"]


def test_command_check_runs_in_the_probe_workdir(tmp_path, monkeypatch):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / "marker.txt").write_text("AQUI", encoding="utf-8")
    monkeypatch.chdir(tmp_path)  # the MCP server's cwd is NOT the project

    probe = P.new_probe("proj", "P11-A", [_check("command", "cat marker.txt", "AQUI")],
                        workdir=str(checkout))
    ok = P.run_probe("proj", probe)
    assert ok["passed"] is True

    # A check may override the probe's workdir, relative to it.
    (checkout / "other").mkdir()
    (checkout / "other" / "marker.txt").write_text("OTRO", encoding="utf-8")
    override = P.new_probe("proj", "P11-A",
                           [_check("command", "cat marker.txt", "OTRO", cwd="other")],
                           workdir=str(checkout))
    assert P.run_probe("proj", override)["passed"] is True

    # A deleted worktree falls back to the caller's cwd instead of erroring.
    gone = P.new_probe("proj", "P11-A", [_check("command", "cat marker.txt", "AQUI")],
                       workdir=str(checkout / "deleted"))
    assert P.run_probe("proj", gone)["passed"] is False


def test_index_check_uses_the_raw_answer_from_the_runner():
    seen = []

    def runner(check):
        seen.append(check["run"])
        return "### Resultado\nsrc/payments/charge.service.ts:42"

    result = P.run_probe("proj", {"checks": [
        _check("index", "where is charge", "charge.service.ts:42")]}, runner)

    assert result["passed"] is True
    assert seen == ["where is charge"]

    missing = P.run_probe("proj", {"checks": [
        _check("index", "where is charge", "charge.service.ts:99")]}, lambda _c: "line 42")
    assert missing["passed"] is False
    assert "charge.service.ts:99" in missing["evidence"][0]["reason"]


def test_answer_check_rejects_model_code_size_and_missing_marker():
    good = P.run_probe("proj", {"checks": [
        _check("answer", "pagos", "ok")]}, lambda _c: "respuesta ok")
    assert good["passed"] is True

    model_code = P.run_probe("proj", {"checks": [
        _check("answer", "pagos")]}, lambda _c: "CÓDIGO DEL MODELO: function x() {}")
    assert model_code["passed"] is False
    assert "CÓDIGO DEL MODELO" in model_code["evidence"][0]["reason"]

    critical = P.run_probe("proj", {"checks": [
        _check("answer", "pagos")]}, lambda _c: "Error Crítico: índice roto")
    assert critical["passed"] is False

    too_big = P.run_probe("proj", {"checks": [
        _check("answer", "pagos")]}, lambda _c: "a" * (P.ANSWER_MAX_BYTES + 1))
    assert too_big["passed"] is False
    assert "bytes" in too_big["evidence"][0]["reason"]

    missing = P.run_probe("proj", {"checks": [
        _check("answer", "pagos", "marcador")]}, lambda _c: "respuesta limpia")
    assert missing["passed"] is False
    assert "marcador" in missing["evidence"][0]["reason"]


def test_approval_never_passes():
    result = P.run_probe("proj", {"checks": [_check("approval", "deploy")]})
    assert result["passed"] is False
    assert result["evidence"][0]["reason"] == "requires human approval"


def test_run_probe_stops_at_first_failure():
    calls = []

    def runner(check):
        calls.append(check["kind"])
        return "nothing useful"

    result = P.run_probe("proj", {"checks": [
        _check("index", "q1", "one"), _check("index", "q2", "two")]}, runner)
    assert result["passed"] is False
    assert calls == ["index"]
    assert len(result["evidence"]) == 1


# ---------------------------------------------------------------- verify_task

@pytest.fixture
def mcp(monkeypatch):
    import novus_mcp as M
    import orchestrator as O

    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_record_probe_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_probe_index_version", lambda *a, **k: "proj:main:2026-12-03")
    monkeypatch.setattr(O, "update_index", lambda *a, **k: {})
    return M


def test_verify_task_creates_the_baseline_without_failing(mcp):
    out = asyncio.run(mcp.verify_task(
        "P11-A", checks=[_check("index", "where is X", "X.cs:1")], project="proj"))

    assert "Sonda creada" in out
    assert "FALLAR" in out
    probe = P.load_probe("proj", "P11-A")
    assert probe is not None
    assert probe["attempts"] == 0
    assert probe["index_version"] == "proj:main:2026-12-03"


def test_verify_task_redefining_checks_resets_a_broken_probe(mcp, monkeypatch):
    import orchestrator as O

    monkeypatch.setattr(O, "MAX_INTENTOS", 1)
    asyncio.run(mcp.verify_task(
        "P11-R", checks=[_check("command", "exit 1")], project="proj"))
    asyncio.run(mcp.verify_task("P11-R", project="proj"))
    assert P.load_probe("proj", "P11-R")["last_result"]["blocked"] is True

    out = asyncio.run(mcp.verify_task(
        "P11-R", checks=[_check("command", "true")], project="proj"))

    assert "Sonda creada" in out
    probe = P.load_probe("proj", "P11-R")
    assert probe["attempts"] == 0
    assert probe["checks"][0]["run"] == "true"
    assert "PASS" in asyncio.run(mcp.verify_task("P11-R", project="proj"))


def test_verify_task_runs_the_probe_and_counts_attempts(mcp, monkeypatch):
    asyncio.run(mcp.verify_task(
        "P11-A", checks=[_check("index", "where is X", "expected-marker")], project="proj"))
    monkeypatch.setattr(mcp, "_probe_check_runner",
                        lambda project, loop: (lambda check: "nada que ver"))

    out = asyncio.run(mcp.verify_task("P11-A", project="proj"))

    assert "FAIL" in out
    assert "expected-marker" in out
    assert P.attempts("proj", "P11-A") == 1
    assert P.load_probe("proj", "P11-A")["last_result"]["passed"] is False


def test_verify_task_blocks_over_the_attempt_limit(mcp, monkeypatch):
    import orchestrator as O
    monkeypatch.setattr(O, "MAX_INTENTOS", 1)
    asyncio.run(mcp.verify_task(
        "P11-A", checks=[_check("command", "exit 1")], project="proj"))

    out = asyncio.run(mcp.verify_task("P11-A", project="proj"))

    assert "BLOCKED" in out
    assert "planificador" in out
    assert P.load_probe("proj", "P11-A")["last_result"]["blocked"] is True


def test_verify_task_marks_an_index_probe_stale(mcp, monkeypatch):
    asyncio.run(mcp.verify_task(
        "P11-A", checks=[_check("index", "where is X", "X.cs:1")], project="proj"))
    monkeypatch.setattr(mcp, "_probe_index_version", lambda *a, **k: "proj:main:2027-01-01")

    out = asyncio.run(mcp.verify_task("P11-A", project="proj"))

    assert "OBSOLETA" in out
    assert "BLOCKED" in out
    assert P.attempts("proj", "P11-A") == 0  # a stale probe is not run, not another failure


def test_command_probe_survives_a_reindex(mcp, monkeypatch):
    asyncio.run(mcp.verify_task(
        "P11-B", checks=[_check("command", "true")], project="proj"))
    monkeypatch.setattr(mcp, "_probe_index_version", lambda *a, **k: "proj:main:2027-01-01")

    out = asyncio.run(mcp.verify_task("P11-B", project="proj"))

    assert "PASS" in out
    assert "OBSOLETA" not in out
    assert P.attempts("proj", "P11-B") == 1


def test_verify_task_saves_the_subtask_workdir(mcp, tmp_path, monkeypatch):
    import orchestrator as O

    monkeypatch.setattr(O, "_input", lambda *a, **k: {"workdir": str(tmp_path)})
    asyncio.run(mcp.verify_task(
        "P11-C", checks=[_check("command", "true")], project="proj"))

    assert P.load_probe("proj", "P11-C")["workdir"] == str(tmp_path)


def test_blocked_probe_does_not_spend_another_attempt(mcp, monkeypatch):
    import orchestrator as O

    monkeypatch.setattr(O, "MAX_INTENTOS", 1)
    asyncio.run(mcp.verify_task(
        "P11-D", checks=[_check("command", "exit 1")], project="proj"))
    asyncio.run(mcp.verify_task("P11-D", project="proj"))

    out = asyncio.run(mcp.verify_task("P11-D", project="proj"))

    assert "BLOCKED" in out
    assert "otro intento" in out
    assert P.attempts("proj", "P11-D") == 1


def test_verify_task_without_probe_explains_how_to_create_one(mcp):
    out = asyncio.run(mcp.verify_task("P11-Z", project="proj"))
    assert "no tiene sonda" in out
    assert "checks" in out


# ---------------------------------------------------------------- P66: done gate

def _recorded_probe(ticket, passed, project="proj"):
    P.save_probe(project, P.new_probe(project, ticket, [_check("command", "true")],
                                     index_version="proj:main:2026-12-03"))
    P.record_result(project, ticket, {
        "passed": passed,
        "blocked": not passed,
        "evidence": [{"kind": "command", "ok": passed,
                      "reason": "exit 0" if passed else "exit 1 (expected 0)"}],
    })


def test_update_subtask_done_with_passing_probe(mcp, monkeypatch):
    import orchestrator as O
    calls = []
    monkeypatch.setattr(O, "update_index", lambda *a, **k: calls.append((a, k)) or {})
    _recorded_probe("P66-A", True)

    out = asyncio.run(mcp.update_subtask("P66-A", status="done", commit="abc123", project="proj"))

    assert "actualizada" in out
    assert calls and calls[0][1]["status"] == "done"


def test_update_subtask_done_with_failing_probe_is_blocked(mcp, monkeypatch):
    import orchestrator as O
    calls = []
    monkeypatch.setattr(O, "update_index", lambda *a, **k: calls.append((a, k)) or {})
    _recorded_probe("P66-B", False)

    out = asyncio.run(mcp.update_subtask("P66-B", status="done", commit="abc123", project="proj"))

    assert "BLOCKED" in out
    assert "exit 1 (expected 0)" in out
    assert 'verify_task("P66-B"' in out
    assert calls == []


def test_update_subtask_done_without_probe_needs_a_reason(mcp, monkeypatch):
    import orchestrator as O
    calls = []
    monkeypatch.setattr(O, "update_index", lambda *a, **k: calls.append((a, k)) or {})

    out = asyncio.run(mcp.update_subtask("P66-C", status="done", commit="abc123", project="proj"))

    assert "BLOCKED" in out
    assert "sin sonda" in out
    assert "reason" in out
    assert calls == []


def test_update_subtask_done_without_probe_and_with_reason_is_allowed(mcp, monkeypatch):
    import orchestrator as O
    calls = []
    monkeypatch.setattr(O, "update_index", lambda *a, **k: calls.append((a, k)) or {})

    out = asyncio.run(mcp.update_subtask("P66-D", status="done", reason="no verifiable",
                                        project="proj"))

    assert "actualizada" in out
    assert calls and calls[0][1]["reason"] == "no verifiable"


def test_update_subtask_other_statuses_do_not_need_a_probe(mcp, monkeypatch):
    import orchestrator as O
    calls = []
    monkeypatch.setattr(O, "update_index", lambda *a, **k: calls.append((a, k)) or {})

    out = asyncio.run(mcp.update_subtask("P66-E", status="in_progress", project="proj"))

    assert "actualizada" in out
    assert calls and calls[0][1]["status"] == "in_progress"


# ---------------------------------------------------------------- P68: telemetry

def test_verify_task_records_probe_run_and_probe_block(monkeypatch):
    from pathlib import Path

    import novus_mcp as M
    import novus_telemetry as T
    import orchestrator as O

    tmp = Path(P.PROBES_ROOT).parent
    monkeypatch.setenv("NOVUS_TELEMETRY", "1")
    monkeypatch.setattr(T, "TELEMETRY_FILE", str(tmp / "telemetry.json"))
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_probe_index_version", lambda *a, **k: "proj:main:2026-12-03")
    monkeypatch.setattr(O, "update_index", lambda *a, **k: {})
    monkeypatch.setattr(O, "MAX_INTENTOS", 1)

    asyncio.run(M.verify_task("P68-A", checks=[_check("command", "true")], project="proj"))
    asyncio.run(M.verify_task("P68-A", project="proj"))

    data = T.load()
    assert data["mcp_tools"]["probe_run"]["last_detail"] == "P68-A: passed"
    assert "probe_block" not in data["mcp_tools"]

    asyncio.run(M.verify_task("P68-B", checks=[_check("command", "exit 1")], project="proj"))
    asyncio.run(M.verify_task("P68-B", project="proj"))

    data = T.load()
    assert data["mcp_tools"]["probe_run"]["last_detail"] == "P68-B: blocked"
    assert data["mcp_tools"]["probe_block"]["last_detail"] == "P68-B: blocked"


# ---------------------------------------------------------------- review_change

@pytest.fixture
def review_env(tmp_path, monkeypatch):
    import novus_mcp as M
    import orchestrator as O
    import qa_review
    import task_resolver

    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_changed_lines", lambda *a, **k: {1})
    monkeypatch.setattr(task_resolver, "revisar", lambda *a, **k: ["- ✅ sin hallazgos"])
    monkeypatch.setattr(qa_review, "revisar", lambda *a, **k: [])

    async def _ok(_path):
        return "[VERIFY_OK]"

    monkeypatch.setattr(M, "verify_file", _ok)
    monkeypatch.setattr(O, "_input", lambda *a, **k: None)
    monkeypatch.setattr(O, "count_attempt", lambda *a, **k: 1)
    monkeypatch.setattr(O, "update_index", lambda *a, **k: {})
    return M


def test_review_change_appends_and_blocks_a_failing_probe(review_env, monkeypatch):
    import orchestrator as O
    monkeypatch.setattr(O, "MAX_INTENTOS", 1)
    monkeypatch.setattr(review_env, "_probe_index_version", lambda *a, **k: "proj:main:x")
    P.save_probe("proj", P.new_probe(
        "proj", "P11-A", [_check("index", "q", "expected-marker")],
        index_version="proj:main:x"))
    monkeypatch.setattr(review_env, "_probe_check_runner",
                        lambda project, loop: (lambda check: "nada"))

    out = asyncio.run(review_env.review_change(["a.py"], project="proj", ticket="P11-A"))

    assert "SONDA FALLIDA" in out
    assert "expected-marker" in out
    assert "no puede darse por terminada" in out
    assert "Límite de intentos" in out
    assert P.attempts("proj", "P11-A") == 1


def test_review_change_without_probe_keeps_static_review(review_env):
    out = asyncio.run(review_env.review_change(["a.py"], project="proj", ticket="P11-A"))

    assert "sin sonda" in out
    assert "SONDA FALLIDA" not in out
    assert "Límite de intentos" not in out


# ---------------------------------------------------------------- P67: pre-commit gate

@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import novus_cli as C
    import novus_mcp as M
    import novus_memory
    import novus_telemetry as T
    import qa_review
    import task_resolver

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(T, "TELEMETRY_FILE", str(tmp_path / "telemetry.json"))
    monkeypatch.setattr(C, "_repo", lambda: (str(tmp_path), "proj", "main"))
    monkeypatch.setattr(C, "_added_lines", lambda *a, **k: {"a.py": {1}})
    monkeypatch.setattr(C, "_table", lambda: None)
    monkeypatch.setattr(C, "_staged_paths", lambda raiz: ["a.py"])
    monkeypatch.setattr(task_resolver, "revisar", lambda *a, **k: ["- ✅ sin hallazgos"])
    monkeypatch.setattr(qa_review, "revisar", lambda *a, **k: [])

    async def _ok(_path):
        return "[VERIFY_OK]"

    monkeypatch.setattr(M, "verify_file", _ok)
    monkeypatch.setattr(novus_memory, "from_files",
                        lambda project, paths: [(TASK, ["a.py"])] if TASK else [])
    return SimpleNamespace(cli=C, novus_memory=novus_memory)


TASK = {"kind": "task", "title": "P67-A: probe gate", "files": "a.py", "status": "pending"}


def _run_review(env):
    from types import SimpleNamespace
    return env.cli.cmd_review(SimpleNamespace(staged=True, paths=[]))


def _set_task(env, monkeypatch, task):
    monkeypatch.setattr(env.novus_memory, "from_files",
                        lambda project, paths: [(task, ["a.py"])] if task else [])


def test_staged_file_of_a_task_with_failing_probe_blocks(cli_env, monkeypatch, capsys):
    _set_task(cli_env, monkeypatch, TASK)
    P.save_probe("proj", P.new_probe("proj", "P67-A", [_check("command", "true")],
                                     index_version="proj:main:x"))
    P.record_result("proj", "P67-A", {"passed": False, "evidence": [
        {"kind": "command", "ok": False, "reason": "exit 1"}]})

    code = _run_review(cli_env)
    out = capsys.readouterr().out

    assert code == 1
    assert "Falta verify de la sonda 'P67-A: probe gate'" in out
    assert "última: FAIL" in out


def test_staged_file_of_a_task_with_passing_probe_does_not_block(cli_env, monkeypatch, capsys):
    _set_task(cli_env, monkeypatch, TASK)
    P.save_probe("proj", P.new_probe("proj", "P67-A", [_check("command", "true")],
                                     index_version="proj:main:x"))
    P.record_result("proj", "P67-A", {"passed": True, "evidence": [
        {"kind": "command", "ok": True, "reason": "exit 0"}]})

    code = _run_review(cli_env)
    out = capsys.readouterr().out

    assert code == 0
    assert "Falta verify" not in out


def test_unrelated_staged_file_does_not_block(cli_env, monkeypatch, capsys):
    _set_task(cli_env, monkeypatch, None)

    code = _run_review(cli_env)
    out = capsys.readouterr().out

    assert code == 0
    assert "Falta verify" not in out


def test_verify_skip_is_not_reported_as_ok(cli_env, monkeypatch, capsys):
    from pathlib import Path

    import novus_mcp as M

    Path("a.py").write_text("x = 1\n")
    _set_task(cli_env, monkeypatch, None)

    async def _skip(_path):
        return "⚠️ [VERIFY_SKIP | file=a.py | reason=verifier_not_installed]\n"

    monkeypatch.setattr(M, "verify_file", _skip)

    code = _run_review(cli_env)
    out = capsys.readouterr().out

    assert code == 0  # a skip warns, it does not block the commit
    assert "SIN VERIFICAR" in out or "NOT VERIFIED" in out
    assert "✅ OK" not in out
