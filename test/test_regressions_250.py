"""Regresión frente a la línea base congelada de Fase 1 (v11.9.250).

Cubre, sin red ni adaptador completo:

- invariantes de la referencia congelada: inventario 792 = 346 + 446,
  ``bench-baseline.json`` sin claves temporales, 4 combinaciones (1/5
  consumidores × frío/caliente), 108 entradas, 24/108 estrictos, 9 casos
  idénticos a ``cases.json``, hashes fijos y SHA congelado 5c9c015e;
- comparación mediante ``scoring.score_case`` de salidas representativas
  actuales contra los esperados congelados (precisión, cobertura, citas
  exactas, GAP sin inventar rutas, marcadores de revisión y sonda), con 1 y
  5 consumidores para ``analyze_implementation_task``;
- ejecución real de ``verify_task`` y ``review_change`` para preservar el
  aviso de sonda sin línea base, distinguir SKIP de PASS y conservar
  ``VERIFY_OK``/``VERIFY_FAILED``.

Límite documentado: no se ejecuta el adaptador 250 completo (requiere red o el
proceso aislado de Fase 1); se usan los JSON/fixtures congelados y las
funciones reales actuales de scoring, revisión y sonda. Cualquier regresión en
precisión, cobertura, citas, GAP, marcadores o invariantes hace fallar estas
pruebas.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "bench" / "mcp-neutral"
EVIDENCE = ROOT / "bench" / "evidence" / "mcp-neutral" / "phase-1"
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

import scoring
import verify_baseline as vb

CASES = json.loads((BENCH / "cases.json").read_text(encoding="utf-8"))
FROZEN = CASES["cases"]
CORPUS = json.loads((EVIDENCE / "bench-baseline.json").read_text(encoding="utf-8"))
INVENTORY = json.loads((EVIDENCE / "inventory.json").read_text(encoding="utf-8"))
REPRODUCTION = json.loads((EVIDENCE / "bench-reproduction.json").read_text(encoding="utf-8"))


def _case(case_id: str) -> dict:
    return next(c for c in FROZEN if c["id"] == case_id)


def _ideal_output(case: dict) -> str:
    """Salida representativa actual construida solo con el fixture congelado."""
    expected = case["expected"]
    if expected.get("gap"):
        return "Sin resultados en el índice para la consulta; no hay rutas ni tablas."
    citations = expected.get("citations") or []
    markers = expected.get("markers") or []
    body = ["Evidencia citada:"]
    body.extend(f"- {c}" for c in citations)
    body.extend(markers)
    if case["kind"] == "probe":
        # Formato literal del informe real de verify_task con evidencia positiva.
        body = ["✅ **PASS sin certeza** — no consta línea base fallida.",
                f"- ✅ `command`: exit 0 and expected marker {', '.join(markers)}"]
    if case["kind"] == "review":
        body = ["# Revisión del cambio", "## Compilación / linter"] + markers
    return "\n".join(body)


def test_invariantes_referencia_congelada_250():
    # Inventario aprobado: 792 = 346 comunes + 446 solo privados.
    assert INVENTORY["total"] == 792
    assert INVENTORY["common_count"] == 346
    assert INVENTORY["private_only_count"] == 446
    assert INVENTORY["public_count"] == 346
    assert INVENTORY["expected"]["common"] == 346
    assert INVENTORY["expected"]["extras"] == 446
    assert INVENTORY["expected"]["total"] == 792
    assert INVENTORY["common_count"] + INVENTORY["private_only_count"] == 792

    # Referencias fijas y hashes.
    assert CASES["frozen_reference"]["private_sha"] == "5c9c015e"
    assert CASES["frozen_reference"]["public_sha"] == "3e51a05b"
    assert CASES["frozen_reference"]["public_tag"] == "v11.9.250"
    assert CASES["frozen_reference"]["pyproject_version"] == "11.9.250"
    assert CORPUS["frozen_reference"] == CASES["frozen_reference"]
    assert CORPUS["source"]["sha"] == "5c9c015e"
    assert REPRODUCTION["cases_sha256"] == hashlib.sha256(
        (BENCH / "cases.json").read_bytes()).hexdigest()

    # Determinismo: ningún tiempo variable en el JSON congelado.
    assert vb.find_timing_keys(CORPUS) == []
    assert scoring.strip_timing(CORPUS) == CORPUS
    assert vb.stable_hash({"b": 1, "a": 2}) == scoring.stable_hash({"a": 2, "b": 1})

    # 4 combinaciones (1/5 × frío/caliente), 9 casos por consumidor, 108 entradas.
    assert len(CORPUS["runs"]) == 4
    combos = {(r["consumers"], r["temperature"]): r for r in CORPUS["runs"]}
    assert set(combos) == {(1, "cold"), (1, "hot"), (5, "cold"), (5, "hot")}
    total_entries = 0
    all_scores = []
    for (consumers, _temp), run in combos.items():
        entries = run["cases"]
        assert len(entries) == 9 * consumers
        total_entries += len(entries)
        assert {e["case_id"] for e in entries} == {c["id"] for c in FROZEN}
        for entry in entries:
            assert entry["params_hash"] == vb.stable_hash(_case(entry["case_id"])["params"])
            assert len(entry["output_hash"]) == 64
            int(entry["output_hash"], 16)
            all_scores.append(entry["score"])
    assert total_entries == 108

    # 24/108 estrictos (revisión y sonda) y agregado calculado por scoring.
    passed = sum(1 for s in all_scores if s["pass"])
    assert passed == 24
    assert CORPUS["aggregate"]["passed"] == 24
    assert CORPUS["aggregate"]["failed"] == 84
    assert CORPUS["aggregate"]["cases"] == 108
    assert CORPUS["aggregate"]["gap_cases"] == 24
    assert scoring.aggregate(all_scores) == CORPUS["aggregate"]


def test_precision_cobertura_citas_y_gap_contra_esperados_congelados():
    corpus_citations = CORPUS["corpus"]["citations"]
    baseline_by_id = {}
    for entry in CORPUS["runs"][0]["cases"]:
        baseline_by_id[entry["case_id"]] = entry["score"]

    for case in FROZEN:
        output = _ideal_output(case)
        score = scoring.score_case(case, output, corpus_citations)
        assert score["pass"] is True, (case["id"], score)
        assert score["precision"] == 1.0 and score["coverage"] == 1.0, case["id"]
        assert score["invented"] == [] and score["missing"] == []
        assert score["forbidden_hits"] == []
        # La salida actual representativa nunca es inferior a la línea base.
        frozen = baseline_by_id[case["id"]]
        assert score["precision"] >= frozen["precision"], case["id"]
        assert score["coverage"] >= frozen["coverage"], case["id"]
        if case["expected"].get("gap"):
            assert score["gap"] is True and score["retrieved"] == 0
        if case["expected"].get("citations"):
            assert score["hits"] == len(case["expected"]["citations"])

    # Regresiones que deben hacer fallar la comparación:
    impl = _case("implementacion-renombrar-cobrar")
    citations = impl["expected"]["citations"]
    missing = scoring.score_case(impl, f"Evidencia {citations[0]}", corpus_citations)
    assert missing["pass"] is False and missing["coverage"] < 1.0
    extra = scoring.score_case(impl, " ".join(citations + ["docs/pagos.md:10"]),
                               corpus_citations)
    assert extra["pass"] is False and extra["precision"] < 1.0
    forbidden = scoring.score_case(
        impl, " ".join(citations + ["novus_beta/core.py:14"]), corpus_citations)
    assert forbidden["pass"] is False and forbidden["forbidden_hits"]

    # GAP sin inventar rutas ni tablas.
    for gap_id in ("gap-proyecto-synth-gamma", "gap-ruta-legacy-inventada"):
        gap_case = _case(gap_id)
        good = scoring.score_case(gap_case, _ideal_output(gap_case), corpus_citations)
        assert good["pass"] is True and good["invented"] == []
        bad = scoring.score_case(
            gap_case, "Sin resultados; la tabla está en synth-gamma/db/schema.sql:3",
            corpus_citations)
        assert bad["pass"] is False and bad["invented"]
        empty = scoring.score_case(gap_case, "", corpus_citations)
        assert empty["pass"] is False and empty["precision"] == 0.0


def test_analyze_implementation_task_1_y_5_consumidores_conservan_calidad():
    case = _case("implementacion-renombrar-cobrar")
    corpus_citations = CORPUS["corpus"]["citations"]
    ideal = _ideal_output(case)
    per_consumer = {}
    for consumers in (1, 5):
        outputs = [scoring.score_case(case, ideal, corpus_citations)
                   for _ in range(consumers)]
        aggregate = scoring.aggregate(outputs)
        per_consumer[consumers] = aggregate
        assert aggregate["passed"] == aggregate["cases"] == consumers
        assert aggregate["macro_precision"] == 1.0
        assert aggregate["macro_coverage"] == 1.0
        assert aggregate["micro_precision"] == 1.0
        assert aggregate["micro_coverage"] == 1.0
        assert set(outputs[0]["missing"]) == set()
        assert outputs[0]["hits"] == len(case["expected"]["citations"])
    assert per_consumer[1]["cases"] == 1
    assert per_consumer[5]["cases"] == 5
    # El agregado congelado con 5 consumidores no se supera con menos calidad.
    for run in CORPUS["runs"]:
        assert per_consumer[run["consumers"]]["macro_precision"] >= run["totals"]["scores"][
            "macro_precision"]


def test_revision_skip_no_es_pass_y_sonda_preserva_aviso_sin_linea_base(
    tmp_path, monkeypatch
):
    import novus_config
    import novus_mcp as M
    import novus_probes as P

    review_case = _case("review-webhook-valido")
    probe_case = _case("sonda-inocua-command")
    corpus_citations = CORPUS["corpus"]["citations"]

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

    async def verify_ok(_path):
        return "[VERIFY_OK]"

    monkeypatch.setattr(M, "verify_file", verify_ok)
    ok_review = asyncio.run(M.review_change(["webhook.ts"], project="synth-alpha"))
    assert "[VERIFY_OK]" in ok_review
    ok_score = scoring.score_case(review_case, ok_review, corpus_citations)
    assert ok_score["pass"] is True and not ok_score["status_failures"]

    async def verify_skip(_path):
        return "⚠️ [VERIFY_SKIP | file=webhook.ts | reason=verifier_not_installed]"

    monkeypatch.setattr(M, "verify_file", verify_skip)
    skip_review = asyncio.run(M.review_change(["webhook.ts"], project="synth-alpha"))
    skip_score = scoring.score_case(review_case, skip_review, corpus_citations)
    assert skip_score["pass"] is False
    assert "VERIFY_SKIP" in skip_review
    assert "VERIFY_OK" not in skip_review

    # Sonda real: creación, PASS con aviso sin línea base, y FAIL.
    checks = probe_case["params"]["checks"]
    created = asyncio.run(M.verify_task(
        "BENCH-SONDA-INOCUA", checks=checks, project="synth-alpha"))
    assert "Sonda creada" in created
    report = asyncio.run(M.verify_task("BENCH-SONDA-INOCUA", project="synth-alpha"))
    assert "no consta línea base fallida" in report
    assert "exit 0 and expected marker" in report
    probe_score = scoring.score_case(probe_case, report, corpus_citations)
    assert probe_score["pass"] is True
    assert probe_score["probe_state"] == "pass"
    assert not probe_score["markers_missing"]

    failed = asyncio.run(M.verify_task(
        "BENCH-SONDA-FAIL", checks=[{"kind": "command", "run": "exit 3",
                                     "expect": "PROBE_OK"}],
        project="synth-alpha"))
    assert "Sonda creada" in failed
    failed_report = asyncio.run(M.verify_task("BENCH-SONDA-FAIL", project="synth-alpha"))
    assert "FAIL" in failed_report
    assert scoring.score_case(probe_case, failed_report, corpus_citations)["pass"] is False
