"""Public regression checks for review_change and verify_task.

Covers review_change distinguishing VERIFY_OK, VERIFY_FAILED and
VERIFY_SKIP per file (SKIP is not an approval, and VERIFY_OK does not
coexist with FAILED/SKIP in the same result), and verify_task creating
and running a probe, preserving the no-failed-baseline notice when
there is no baseline, and distinguishing PASS from FAIL.
"""
from __future__ import annotations

import asyncio


def test_revision_skip_no_es_pass_y_sonda_preserva_aviso_sin_linea_base(
    tmp_path, monkeypatch
):
    import novus_config
    import novus_mcp as M
    import novus_probes as P

    root = tmp_path / "workspace" / "synth-alpha"
    root.mkdir(parents=True)
    (root / "webhook.ts").write_text("export const ok = true;\n", encoding="utf-8")
    monkeypatch.chdir(root)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "novus"))
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    monkeypatch.setattr(M, "_language_output", lambda: "es")
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_record_probe_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_probe_index_version", lambda *a, **k: "synth-alpha:main:test")
    monkeypatch.setattr(P, "PROBES_ROOT", str(tmp_path / "probes"))
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_changed_lines", lambda *a, **k: {1})

    async def branch(_project):
        return "main"

    async def ui(_project, _branch):
        return "unknown"

    monkeypatch.setattr(M, "_latest_branch", branch)
    monkeypatch.setattr(M, "_project_ui_kind", ui)
    import qa_review
    import task_resolver

    monkeypatch.setattr(task_resolver, "revisar", lambda *a, **k: ["- ✅ sin hallazgos"])
    monkeypatch.setattr(qa_review, "revisar", lambda *a, **k: [])

    # Estado OK: el verificador aprueba el fichero.
    async def verify_ok(_path):
        return "[VERIFY_OK]"

    monkeypatch.setattr(M, "verify_file", verify_ok)
    ok_review = asyncio.run(M.review_change(["webhook.ts"], project="synth-alpha"))
    assert "[VERIFY_OK]" in ok_review
    assert "VERIFY_FAILED" not in ok_review
    assert "VERIFY_SKIP" not in ok_review

    # Estado FAILED: el verificador reporta errores y no puede aprobar.
    async def verify_failed(_path):
        return ("🔴 [VERIFY_FAILED | stack=local | file=webhook.ts | "
                "tool=pytest | rc=1]\n\nboom")

    monkeypatch.setattr(M, "verify_file", verify_failed)
    failed_review = asyncio.run(M.review_change(["webhook.ts"], project="synth-alpha"))
    assert "VERIFY_FAILED" in failed_review
    assert "[VERIFY_OK]" not in failed_review

    # Estado SKIP: sin verificador disponible no hay aprobación.
    async def verify_skip(_path):
        return "⚠️ [VERIFY_SKIP | file=webhook.ts | reason=verifier_not_installed]"

    monkeypatch.setattr(M, "verify_file", verify_skip)
    skip_review = asyncio.run(M.review_change(["webhook.ts"], project="synth-alpha"))
    assert "VERIFY_SKIP" in skip_review
    assert "VERIFY_OK" not in skip_review

    # Sonda real con comando inocuo autocontenido: creación, PASS con aviso
    # sin línea base y evidencia del check, y FAIL con exit distinto de cero.
    checks = [{"kind": "command",
               "run": "python3 -c \"print('PROBE_OK')\"",
               "expect": "PROBE_OK"}]
    created = asyncio.run(M.verify_task(
        "BENCH-SONDA-INOCUA", checks=checks, project="synth-alpha"))
    assert "Sonda creada" in created
    report = asyncio.run(M.verify_task("BENCH-SONDA-INOCUA", project="synth-alpha"))
    assert "PASS" in report
    assert "no consta línea base fallida" in report
    assert "exit 0 and expected marker" in report

    failed = asyncio.run(M.verify_task(
        "BENCH-SONDA-FAIL", checks=[{"kind": "command", "run": "exit 3",
                                     "expect": "PROBE_OK"}],
        project="synth-alpha"))
    assert "Sonda creada" in failed
    failed_report = asyncio.run(M.verify_task("BENCH-SONDA-FAIL", project="synth-alpha"))
    assert "FAIL" in failed_report
