"""Workflow parts can be switched off without changing the default behaviour."""
import asyncio

import novus_config
import novus_mcp as M
import novus_setup


def test_default_keeps_every_workflow_part_enabled():
    for feature in ("plans", "reviews", "probes", "memory", "hooks"):
        assert novus_config.workflow_enabled(feature) is True


def test_evidence_mode_disables_every_workflow_part(monkeypatch):
    monkeypatch.setattr(novus_config, "load_state", lambda *a, **k: {
        "workflow": {"mode": "evidence", "plans": False, "reviews": False,
                     "probes": False, "memory": False, "hooks": False}})
    for feature in ("plans", "reviews", "probes", "memory", "hooks"):
        assert novus_config.workflow_enabled(feature) is False


def test_disabled_tools_return_a_clear_message(monkeypatch, tmp_path):
    from pathlib import Path

    import novus_probes as P

    monkeypatch.setattr(novus_config, "load_state", lambda *a, **k: {
        "workflow": {"mode": "evidence"}})
    out = asyncio.run(M.remember("task", "algo"))
    assert "desactiv" in out or "disabled" in out
    out = asyncio.run(M.review_change(["x.py"]))
    assert "desactiv" in out or "disabled" in out
    # verify_task is voluntary and independent of the probes workflow toggle.
    project_root = tmp_path / "proj"
    project_root.mkdir()
    monkeypatch.chdir(project_root)
    monkeypatch.setattr(P, "PROBES_ROOT", str(Path(tmp_path) / "probes"))
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    out = asyncio.run(M.verify_task("ticket"))
    assert "desactiv" not in out and "disabled" not in out
    assert "sonda" in out.lower()


def test_setup_can_choose_evidence_only():
    data = {}
    answers = iter(["3"])
    novus_setup._workflow_choice(lambda *_a: next(answers), lambda _x: None,
                                 novus_setup.T["en"], {}, data)
    assert data["workflow"]["mode"] == "evidence"
    assert data["workflow"]["plans"] is False
    assert data["workflow"]["memory"] is False


def test_wizard_explains_each_toggle_and_the_result():
    out = []
    answers = iter(["1"])
    novus_setup._workflow_choice(lambda *_a: next(answers), out.append,
                                 novus_setup.T["en"], {}, {})
    joined = "\n".join(out)
    assert "register_plan" in joined
    assert "review_change" in joined
    assert "verify_task" in joined
    assert "Active workflow:" in joined
    assert "plans, reviews, probes, memory, hooks" in joined


def test_evidence_mode_summary_is_empty():
    out = []
    answers = iter(["3"])
    novus_setup._workflow_choice(lambda *_a: next(answers), out.append,
                                 novus_setup.T["en"], {}, {})
    assert "Active workflow: -" in "\n".join(out)


def test_existing_choice_is_kept():
    previous = {"workflow": {"mode": "custom", "reviews": False}}
    data = {}
    novus_setup._workflow_choice(lambda *_a: "1", lambda _x: None,
                                 novus_setup.T["en"], previous, data)
    assert data["workflow"] == previous["workflow"]
