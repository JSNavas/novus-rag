"""P11 — probes: the executable condition a ticket must pass before it is done."""
import asyncio
import subprocess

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


def _new_git_repo(path, *, commit=False):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    if commit:
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
                        "--allow-empty", "-m", "init"], cwd=path, check=True)
    return path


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
    assert after["failures"] == 1  # every failed execution, cause included
    assert "baseline" not in after  # no per-check or per-kind coverage claim
    assert P.has_recorded_failure(after) is True


def test_probe_path_sanitizes_traversal():
    path = P.probe_path("../evil", "../../ticket")
    assert ".." not in path
    assert path.startswith(P.PROBES_ROOT)


def test_load_missing_and_unknown_kind():
    assert P.load_probe("proj", "nope") is None
    with pytest.raises(ValueError):
        P.new_probe("proj", "P11-B", [_check("telepathy")])


# ---------------------------------------------------------------- run_probe kinds

def test_command_check_exit_and_expect(tmp_path):
    checkout = str(tmp_path)
    ok = P.run_probe("proj", {"checks": [_check("command", "printf 'hola mundo'", "hola")],
                              "workdir": checkout, "workdir_source": P.WORKDIR_FROM_PLAN})
    assert ok["passed"] is True
    assert ok["evidence"][0] == {"kind": "command", "ok": True, "reason": "exit 0 and expected marker"}

    bad_exit = P.run_probe("proj", {"checks": [_check("command", "exit 3")],
                                    "workdir": checkout, "workdir_source": P.WORKDIR_FROM_PLAN})
    assert bad_exit["passed"] is False
    assert "exit 3" in bad_exit["evidence"][0]["reason"]

    missing_cmd = P.run_probe("proj", {"checks": [_check("command", "no-existe-este-comando-xyz")],
                                       "workdir": checkout, "workdir_source": P.WORKDIR_FROM_PLAN})
    assert missing_cmd["passed"] is False
    assert "exit " in missing_cmd["evidence"][0]["reason"]

    missing = P.run_probe("proj", {"checks": [_check("command", "printf x", "marker-xyz")],
                                   "workdir": checkout, "workdir_source": P.WORKDIR_FROM_PLAN})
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

    # A deleted workdir blocks the command; it never falls back to the server cwd.
    gone = P.new_probe("proj", "P11-A", [_check("command", "cat marker.txt", "AQUI")],
                       workdir=str(checkout / "deleted"))
    result = P.run_probe("proj", gone)
    assert result["passed"] is False
    assert "command blocked" in result["evidence"][0]["reason"]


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
def mcp(tmp_path, monkeypatch):
    import novus_mcp as M
    import orchestrator as O

    checkout = tmp_path / "plan-checkout"
    checkout.mkdir()
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_record_probe_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_probe_index_version", lambda *a, **k: "proj:main:2026-12-03")
    monkeypatch.setattr(O, "update_index", lambda *a, **k: {})
    # Every ticket here has an explicit workdir in its plan; the tests that
    # study a missing one replace this entry themselves.
    monkeypatch.setattr(O, "_input", lambda *a, **k: {"workdir": str(checkout)})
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


def test_verify_task_first_pass_warns_without_claiming_history(mcp):
    asyncio.run(mcp.verify_task(
        "P11-F1", checks=[_check("command", "true")], project="proj"))

    out = asyncio.run(mcp.verify_task("P11-F1", project="proj"))

    assert "no consta línea base fallida" in out
    assert "no falló antes" not in out  # history was never observed, not disproved
    assert "no afirma cobertura por comprobación ni por tipo" in out
    assert "El gate permite cerrar" in out
    assert "intento 1/" in out
    assert P.load_probe("proj", "P11-F1")["last_result"]["passed"] is True
    assert P.attempts("proj", "P11-F1") == 1
    # Non-breaking: a first-run PASS still satisfies the done gate.
    assert mcp._probe_done_gate("proj", "P11-F1", None) == ""


def test_verify_task_recorded_failure_then_pass_is_not_certainty(mcp, tmp_path, monkeypatch):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    monkeypatch.setattr(mcp, "_probe_workdir", lambda *a, **k: str(checkout))
    asyncio.run(mcp.verify_task(
        "P11-F2", checks=[_check("command", "test -f done.txt")], project="proj"))

    first = asyncio.run(mcp.verify_task("P11-F2", project="proj"))
    assert "FAIL" in first
    (checkout / "done.txt").write_text("ok", encoding="utf-8")
    second = asyncio.run(mcp.verify_task("P11-F2", project="proj"))

    # A failure is on record, but it is not presented as a demonstrated symptom.
    assert "no consta línea base fallida" not in second
    assert "un FAIL previo registrado no prueba" in second
    assert "no prueba que el cambio funcionó" in second
    assert "no afirma cobertura por comprobación ni por tipo" in second
    assert "✅ **PASS** —" not in second
    assert "intento 2/" in second  # n counts every execution, not only failures
    assert P.attempts("proj", "P11-F2") == 2
    assert P.load_probe("proj", "P11-F2")["failures"] == 1
    assert mcp._probe_done_gate("proj", "P11-F2", None) == ""  # gate unchanged


def test_verify_task_first_run_pass_on_index_warns_too(mcp, monkeypatch):
    asyncio.run(mcp.verify_task(
        "P11-F3", checks=[_check("index", "where is X", "X.cs:1")], project="proj"))
    monkeypatch.setattr(mcp, "_probe_check_runner",
                        lambda project, loop: (lambda check: "src/X.cs:1"))

    out = asyncio.run(mcp.verify_task("P11-F3", project="proj"))

    assert "no consta línea base fallida" in out


def test_verify_task_pass_then_pass_without_a_failure_still_warns(mcp):
    asyncio.run(mcp.verify_task(
        "P11-F4", checks=[_check("command", "true")], project="proj"))
    asyncio.run(mcp.verify_task("P11-F4", project="proj"))

    out = asyncio.run(mcp.verify_task("P11-F4", project="proj"))

    assert "no consta línea base fallida" in out
    assert "✅ **PASS** —" not in out  # a later PASS is not baseline evidence
    assert "intento 2/" in out  # n counts every execution, not only failures
    assert P.attempts("proj", "P11-F4") == 2
    assert P.load_probe("proj", "P11-F4")["failures"] == 0


def test_verify_task_human_approval_pass_is_genuine_evidence(mcp, monkeypatch):
    asyncio.run(mcp.verify_task(
        "P11-F5", checks=[_check("approval", "visual")], project="proj"))
    monkeypatch.setattr(P, "run_probe", lambda project, probe, runner=None: {
        "passed": True,
        "evidence": [{"kind": "approval", "ok": True, "reason": "aprobado por una persona"}],
    })

    out = asyncio.run(mcp.verify_task("P11-F5", project="proj"))

    assert "PASS (aprobación humana)" in out
    assert "no consta línea base fallida" not in out
    assert "usa una sonda solo de `approval`" not in out
    assert mcp._probe_done_gate("proj", "P11-F5", None) == ""


def test_verify_task_mixed_approval_and_command_pass_does_not_hide_the_command(mcp, monkeypatch):
    asyncio.run(mcp.verify_task(
        "P11-F6", checks=[_check("command", "true"), _check("approval", "visual")],
        project="proj"))
    monkeypatch.setattr(P, "run_probe", lambda project, probe, runner=None: {
        "passed": True,
        "evidence": [
            {"kind": "command", "ok": True, "reason": "exit 0"},
            {"kind": "approval", "ok": True, "reason": "aprobado por una persona"},
        ],
    })

    out = asyncio.run(mcp.verify_task("P11-F6", project="proj"))

    # The human verdict is real, but it never turns the un-failed command into
    # a recorded failure, nor does it claim an approval-only PASS.
    assert "PASS (aprobación humana)" not in out
    assert "no sustituye la comprobación conductual" in out
    assert "no consta línea base fallida" in out
    assert mcp._probe_done_gate("proj", "P11-F6", None) == ""


def test_verify_task_mixed_approval_fail_then_command_pass_claims_no_check_coverage(mcp, monkeypatch):
    asyncio.run(mcp.verify_task(
        "P11-F8", checks=[_check("command", "true"), _check("approval", "visual")],
        project="proj"))

    # Real first run: the command passes, the human has not approved yet.
    first = asyncio.run(mcp.verify_task("P11-F8", project="proj"))
    assert "FAIL" in first
    probe = P.load_probe("proj", "P11-F8")
    assert probe["failures"] == 1  # the pending approval is a failed execution
    assert P.has_recorded_failure(probe) is True
    assert "baseline" not in probe  # no claim that the command itself failed

    monkeypatch.setattr(P, "run_probe", lambda project, probe, runner=None: {
        "passed": True,
        "evidence": [
            {"kind": "command", "ok": True, "reason": "exit 0"},
            {"kind": "approval", "ok": True, "reason": "aprobado por una persona"},
        ],
    })
    out = asyncio.run(mcp.verify_task("P11-F8", project="proj"))
    assert "un FAIL previo registrado no prueba" in out
    assert "no afirma cobertura por comprobación ni por tipo" in out
    assert "no sustituye la comprobación conductual" in out
    assert "✅ **PASS** —" not in out
    assert P.attempts("proj", "P11-F8") == 2
    assert mcp._probe_done_gate("proj", "P11-F8", None) == ""


def test_verify_task_infra_failure_then_pass_is_not_certainty(mcp, monkeypatch):
    asyncio.run(mcp.verify_task(
        "P11-F9", checks=[_check("command", "true")], project="proj"))
    monkeypatch.setattr(P, "run_probe", lambda project, probe, runner=None: {
        "passed": False,
        "evidence": [{"kind": "command", "ok": False, "reason": "timeout after 120s"}],
    })
    assert "FAIL" in asyncio.run(mcp.verify_task("P11-F9", project="proj"))

    monkeypatch.setattr(P, "run_probe", lambda project, probe, runner=None: {
        "passed": True,
        "evidence": [{"kind": "command", "ok": True, "reason": "exit 0"}],
    })
    out = asyncio.run(mcp.verify_task("P11-F9", project="proj"))

    probe = P.load_probe("proj", "P11-F9")
    assert probe["failures"] == 1  # an execution failed
    assert P.has_recorded_failure(probe) is True
    assert "baseline" not in probe
    assert "no consta línea base fallida" not in out
    assert "un FAIL previo registrado no prueba" in out
    assert "✅ **PASS** —" not in out


def test_verify_task_approval_only_needs_real_approval_evidence(mcp, monkeypatch):
    asyncio.run(mcp.verify_task(
        "P11-F10", checks=[_check("approval", "visual")], project="proj"))
    # A PASS reported without an actual approval check is not a human verdict:
    # configuring `approval` is not an automatic substitute for the test.
    monkeypatch.setattr(P, "run_probe", lambda project, probe, runner=None: {
        "passed": True, "evidence": [],
    })

    out = asyncio.run(mcp.verify_task("P11-F10", project="proj"))

    assert "PASS (aprobación humana)" not in out
    assert "no consta línea base fallida" in out


def test_verify_task_legacy_probe_reports_unknown_history(mcp, tmp_path):
    probe = P.new_probe("proj", "P11-F7", [_check("command", "true")],
                        index_version="proj:main:2026-12-03", workdir=str(tmp_path))
    probe.pop("failures")  # saved before failure tracking existed
    P.save_probe("proj", probe)
    P.record_result("proj", "P11-F7", {"passed": True, "evidence": [
        {"kind": "command", "ok": True, "reason": "exit 0"}]})

    out = asyncio.run(mcp.verify_task("P11-F7", project="proj"))

    # Unknown history cannot claim either "a failure is on record" or "none is".
    assert "no consta línea base fallida" not in out
    assert "hay un fallo registrado" not in out
    assert "no puede inferirse" in out
    assert "no se inventa" in out
    assert P.load_probe("proj", "P11-F7")["failures"] is None


def test_has_recorded_failure_distinguishes_recorded_from_unknown():
    record = P.new_probe("proj", "P11-U", [_check("command", "true")])
    assert P.has_recorded_failure(record) is False
    record.pop("failures")
    assert P.has_recorded_failure(record) is None
    P.save_probe("proj", record)
    P.record_result("proj", "P11-U", {"passed": False, "evidence": [
        {"kind": "command", "ok": False, "reason": "exit 1 (expected 0)"}]})
    assert P.has_recorded_failure(P.load_probe("proj", "P11-U")) is True


def test_two_command_checks_record_one_failure_without_check_coverage(mcp, monkeypatch):
    asyncio.run(mcp.verify_task(
        "P11-TWO",
        checks=[_check("command", "true"), _check("command", "exit 1")],
        project="proj"))

    first = asyncio.run(mcp.verify_task("P11-TWO", project="proj"))
    assert "FAIL" in first
    probe = P.load_probe("proj", "P11-TWO")
    assert probe["failures"] == 1
    assert P.has_recorded_failure(probe) is True
    assert "baseline" not in probe  # neither command gets individual credit

    monkeypatch.setattr(P, "run_probe", lambda project, probe, runner=None: {
        "passed": True,
        "evidence": [
            {"kind": "command", "ok": True, "reason": "exit 0"},
            {"kind": "command", "ok": True, "reason": "exit 0"},
        ],
    })
    out = asyncio.run(mcp.verify_task("P11-TWO", project="proj"))
    assert "no consta línea base fallida" not in out
    assert "un FAIL previo registrado no prueba" in out
    assert "no afirma cobertura por comprobación ni por tipo" in out
    assert "✅ **PASS** —" not in out
    assert mcp._probe_done_gate("proj", "P11-TWO", None) == ""


def test_nonexistent_or_erroring_command_is_a_plain_failed_execution(mcp):
    for i, run in enumerate(("no-existe-este-comando-xyz", "exit 7", "false")):
        ticket = f"P11-CMD-{i}"
        asyncio.run(mcp.verify_task(
            ticket, checks=[_check("command", run)], project="proj"))
        out = asyncio.run(mcp.verify_task(ticket, project="proj"))

        assert "FAIL" in out
        probe = P.load_probe("proj", ticket)
        assert probe["failures"] == 1
        assert P.has_recorded_failure(probe) is True
        assert "baseline" not in probe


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
    assert probe["failures"] == 0  # redefining checks resets the failure record
    assert "baseline" not in probe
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


def _assert_command_blocked(mcp, monkeypatch, ticket, cwd, command, marker_path):
    import orchestrator as O

    monkeypatch.chdir(cwd)
    monkeypatch.setattr(O, "_input", lambda *a, **k: {})
    asyncio.run(mcp.verify_task(
        ticket, checks=[_check("command", command)], project="proj"))
    out = asyncio.run(mcp.verify_task(ticket, project="proj"))

    assert "command blocked" in out
    assert "NOT executed" in out
    assert P.load_probe("proj", ticket)["workdir"] == ""
    assert not marker_path.exists()


def test_command_probe_ignores_a_foreign_repo(mcp, tmp_path, monkeypatch):
    # The server's own cwd is a different product's checkout.
    foreign = _new_git_repo(tmp_path / "other-product")
    _assert_command_blocked(mcp, monkeypatch, "P11-S1", foreign,
                            "touch foreign-ran.txt", foreign / "foreign-ran.txt")


def test_command_probe_ignores_a_homonymous_repo(mcp, tmp_path, monkeypatch):
    # A checkout named after the project is not the project's checkout.
    homonym = _new_git_repo(tmp_path / "proj")
    _assert_command_blocked(mcp, monkeypatch, "P11-S2", homonym,
                            "touch homonym-ran.txt", homonym / "homonym-ran.txt")


def test_command_probe_ignores_a_subdirectory_of_a_repo(mcp, tmp_path, monkeypatch):
    # A git root found from a subdirectory is still the server's checkout.
    root = _new_git_repo(tmp_path / "proj", commit=True)
    nested = root / "nested" / "deep"
    nested.mkdir(parents=True)
    _assert_command_blocked(mcp, monkeypatch, "P11-S3", nested,
                            "touch sub-ran.txt", nested / "sub-ran.txt")
    assert not (root / "sub-ran.txt").exists()


def test_command_probe_ignores_a_linked_worktree(mcp, tmp_path, monkeypatch):
    # A worktree named after the thread proves no project identity.
    origin = _new_git_repo(tmp_path / "origin", commit=True)
    worktree = tmp_path / "t3-thread-checkout"
    subprocess.run(["git", "worktree", "add", "-q", "-b", "agent", str(worktree)],
                   cwd=origin, check=True)
    _assert_command_blocked(mcp, monkeypatch, "P11-S4", worktree,
                            "touch worktree-ran.txt", worktree / "worktree-ran.txt")


def test_command_probe_runs_in_the_plans_explicit_workdir(mcp, tmp_path, monkeypatch):
    import orchestrator as O

    checkout = tmp_path / "t3-thread-checkout"
    checkout.mkdir()
    (checkout / "marker.txt").write_text("AQUI", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(O, "_input", lambda *a, **k: {"workdir": str(checkout)})

    asyncio.run(mcp.verify_task(
        "P11-S5", checks=[_check("command", "cat marker.txt", "AQUI")], project="proj"))
    out = asyncio.run(mcp.verify_task("P11-S5", project="proj"))

    probe = P.load_probe("proj", "P11-S5")
    assert probe["workdir"] == str(checkout)
    assert probe["workdir_source"] == P.WORKDIR_FROM_PLAN
    assert probe["last_result"]["passed"] is True
    assert "command blocked" not in out


# ---------------------------------------------------------------- untrusted check cwd

@pytest.mark.parametrize("kind", ["relative", "absolute"])
def test_check_cwd_missing_fails_closed_with_a_real_marker(mcp, tmp_path, monkeypatch, kind):
    work = tmp_path / "cwd-checkout"
    work.mkdir()
    server = tmp_path / "server"
    server.mkdir()
    monkeypatch.chdir(server)  # the MCP server cwd is NOT the project

    missing = "gone" if kind == "relative" else str(work / "gone")
    probe = P.new_probe("proj", f"P11-CWD-{kind}",
                        [_check("command", "touch ran.txt", cwd=missing)],
                        workdir=str(work))
    result = P.run_probe("proj", probe)

    assert result["passed"] is False
    reason = result["evidence"][0]["reason"]
    assert "command blocked" in reason
    assert "NOT executed" in reason
    assert "no fallback to the server cwd" in reason
    assert repr(str(work / "gone")) in reason  # names the resolved path, not just the input
    # Real marker: `touch` would have created ran.txt in the resolved cwd, or on
    # the old fallback in the server cwd. Neither file exists.
    assert not (work / "ran.txt").exists()
    assert not (server / "ran.txt").exists()


@pytest.mark.parametrize("kind", ["relative", "absolute"])
def test_check_cwd_valid_runs_in_the_resolved_directory(mcp, tmp_path, monkeypatch, kind):
    work = tmp_path / "cwd-checkout"
    work.mkdir()
    nested = work / "nested"
    nested.mkdir()
    server = tmp_path / "server"
    server.mkdir()
    monkeypatch.chdir(server)

    cwd = "nested" if kind == "relative" else str(nested)
    probe = P.new_probe("proj", f"P11-CWD-OK-{kind}",
                        [_check("command", "touch ran.txt", cwd=cwd)],
                        workdir=str(work))
    result = P.run_probe("proj", probe)

    assert result["passed"] is True
    assert (nested / "ran.txt").exists()
    assert not (work / "ran.txt").exists()
    assert not (server / "ran.txt").exists()


def test_non_command_checks_ignore_an_invalid_check_cwd():
    invalid = {"cwd": "gone"}
    index = P.run_probe("proj", {"checks": [
        dict(_check("index", "where is X", "X.cs:1"), **invalid)]},
        lambda _c: "src/X.cs:1")
    assert index["passed"] is True

    answer = P.run_probe("proj", {"checks": [
        dict(_check("answer", "pagos", "ok"), **invalid)]},
        lambda _c: "respuesta ok")
    assert answer["passed"] is True

    approval = P.run_probe("proj", {"checks": [dict(_check("approval", "visual"), **invalid)]})
    assert approval["passed"] is False
    assert approval["evidence"][0]["reason"] == "requires human approval"


def test_verify_task_reports_blocked_check_cwd_without_running_it(mcp, tmp_path, monkeypatch):
    work = tmp_path / "cwd-checkout"
    work.mkdir()
    server = tmp_path / "server"
    server.mkdir()
    monkeypatch.chdir(server)
    probe = P.new_probe("proj", "P11-CWD-E2E",
                        [_check("command", "touch e2e-ran.txt", cwd="gone")],
                        workdir=str(work))
    P.save_probe("proj", probe)

    out = asyncio.run(mcp.verify_task("P11-CWD-E2E", project="proj"))

    assert "command blocked" in out
    assert "NOT executed" in out
    assert not (server / "e2e-ran.txt").exists()
    assert not (work / "e2e-ran.txt").exists()


def test_legacy_probe_with_check_cwd_is_not_accredited(mcp, tmp_path, monkeypatch):
    server = tmp_path / "server"
    server.mkdir()
    real = tmp_path / "real-checkout"
    real.mkdir()
    monkeypatch.chdir(server)
    probe = P.new_probe("proj", "P11-CWD-LEGACY",
                        [_check("command", "touch legacy-ran.txt", cwd=str(real))])
    probe.pop("workdir")  # saved before the workdir field existed
    P.save_probe("proj", probe)

    out = asyncio.run(mcp.verify_task("P11-CWD-LEGACY", project="proj"))

    assert "command blocked" in out
    assert "no accredited workdir" in out
    assert not (real / "legacy-ran.txt").exists()
    assert not (server / "legacy-ran.txt").exists()


# ---------------------------------------------------------------- workdir provenance

def test_run_probe_blocks_a_legacy_saved_workdir(tmp_path, monkeypatch):
    work = tmp_path / "inferred-checkout"
    work.mkdir()
    server = tmp_path / "server"
    server.mkdir()
    monkeypatch.chdir(server)  # the MCP server cwd is NOT the project
    probe = P.new_probe("proj", "P11-W1",
                        [_check("command", "touch legacy-ran.txt")],
                        workdir=str(work))
    probe.pop("workdir_source")  # saved by a version that inferred the workdir

    result = P.run_probe("proj", probe)

    assert result["passed"] is False
    reason = result["evidence"][0]["reason"]
    assert "no explicit plan provenance" in reason
    assert "legacy or inferred" in reason
    assert "NOT executed" in reason
    assert "checks" in reason  # recovery: redefine so the plan accredits the workdir
    # Real marker: `touch` would have created the file in the inferred checkout
    # or under the old cwd fallback. Neither happened.
    assert not (work / "legacy-ran.txt").exists()
    assert not (server / "legacy-ran.txt").exists()


def test_verify_task_blocks_a_legacy_saved_workdir_and_explains_recovery(
        mcp, tmp_path, monkeypatch):
    work = tmp_path / "inferred-checkout"
    work.mkdir()
    server = tmp_path / "server"
    server.mkdir()
    monkeypatch.chdir(server)
    probe = P.new_probe("proj", "P11-W2",
                        [_check("command", "touch e2e-ran.txt")],
                        workdir=str(work))
    probe.pop("workdir_source")
    P.save_probe("proj", probe)

    out = asyncio.run(mcp.verify_task("P11-W2", project="proj"))

    assert "command blocked" in out
    assert "no explicit plan provenance" in out
    assert "legacy or inferred" in out
    assert "NOT executed" in out
    assert P.load_probe("proj", "P11-W2")["workdir_source"] == ""
    assert not (work / "e2e-ran.txt").exists()
    assert not (server / "e2e-ran.txt").exists()


def test_non_command_checks_ignore_a_legacy_saved_workdir():
    probe = {"checks": [_check("index", "where is X", "X.cs:1")],
             "workdir": "/not/a/real/checkout", "workdir_source": ""}
    index = P.run_probe("proj", probe, lambda _c: "src/X.cs:1")
    assert index["passed"] is True

    probe["checks"] = [_check("answer", "pagos", "ok")]
    answer = P.run_probe("proj", probe, lambda _c: "respuesta ok")
    assert answer["passed"] is True

    probe["checks"] = [_check("approval", "visual")]
    approval = P.run_probe("proj", probe)
    assert approval["passed"] is False
    assert approval["evidence"][0]["reason"] == "requires human approval"


def test_non_command_checks_run_without_a_workdir(mcp, monkeypatch):
    import orchestrator as O

    monkeypatch.setattr(O, "_input", lambda *a, **k: {})
    monkeypatch.setattr(mcp, "_probe_check_runner",
                        lambda project, loop: (lambda check: "src/X.cs:1"))
    asyncio.run(mcp.verify_task(
        "P11-S6", checks=[_check("index", "where is X", "X.cs:1")], project="proj"))
    out = asyncio.run(mcp.verify_task("P11-S6", project="proj"))

    assert P.load_probe("proj", "P11-S6")["last_result"]["passed"] is True
    assert "command blocked" not in out


def test_legacy_command_probe_without_workdir_is_blocked(mcp, tmp_path, monkeypatch):
    import orchestrator as O

    server_cwd = tmp_path / "server"
    server_cwd.mkdir()
    monkeypatch.chdir(server_cwd)
    monkeypatch.setattr(O, "_input", lambda *a, **k: {})
    probe = P.new_probe("proj", "P11-S7", [_check("command", "touch legacy-ran.txt")])
    probe.pop("workdir")  # saved before the workdir field existed
    P.save_probe("proj", probe)

    out = asyncio.run(mcp.verify_task("P11-S7", project="proj"))

    assert "command blocked" in out
    assert "NOT executed" in out
    assert not (server_cwd / "legacy-ran.txt").exists()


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


def test_update_subtask_accredits_existing_plan_workdir(mcp, monkeypatch):
    import orchestrator as O
    calls = []
    monkeypatch.setattr(O, "update_index", lambda *a, **k: calls.append((a, k)) or {})

    out = asyncio.run(mcp.update_subtask(
        "P66-F", status="in_progress", workdir="/checkout/p66", branch="feat/p66",
        project="proj"))

    assert "actualizada" in out
    assert calls and calls[0][1]["workdir"] == "/checkout/p66"
    assert calls[0][1]["branch"] == "feat/p66"


def test_update_subtask_does_not_erase_saved_checkout(mcp, monkeypatch):
    import orchestrator as O
    calls = []
    monkeypatch.setattr(O, "update_index", lambda *a, **k: calls.append((a, k)) or {})

    asyncio.run(mcp.update_subtask("P66-G", status="in_progress", project="proj"))

    assert calls and calls[0][1]["workdir"] == ""
    assert calls[0][1]["branch"] == ""


# ---------------------------------------------------------------- P68: telemetry

def test_verify_task_records_probe_run_and_probe_block(tmp_path, monkeypatch):
    from pathlib import Path

    import novus_mcp as M
    import novus_telemetry as T
    import orchestrator as O

    tmp = Path(P.PROBES_ROOT).parent
    checkout = tmp_path / "plan-checkout"
    checkout.mkdir()
    monkeypatch.setenv("NOVUS_TELEMETRY", "1")
    monkeypatch.setattr(T, "TELEMETRY_FILE", str(tmp / "telemetry.json"))
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_probe_index_version", lambda *a, **k: "proj:main:2026-12-03")
    monkeypatch.setattr(O, "update_index", lambda *a, **k: {})
    monkeypatch.setattr(O, "_input", lambda *a, **k: {"workdir": str(checkout)})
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
