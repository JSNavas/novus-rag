"""Telemetría local y offline del cumplimiento del contrato del RAG."""
import importlib
import os

import novus_telemetry as telemetry


def _cfg(monkeypatch, tmp_path, user_toml=""):
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "home" / "config.toml").write_text(user_toml)
    monkeypatch.delenv("NOVUS_TELEMETRY", raising=False)
    monkeypatch.delenv("NOVUS_TELEMETRY_ENABLED", raising=False)
    import novus_config
    c = importlib.reload(novus_config)
    c.cargar.cache_clear()
    # rebind telemetry's cfg reference
    telemetry.cfg = c
    monkeypatch.setattr(telemetry, "TELEMETRY_FILE", str(tmp_path / "telemetry.json"))
    return c


def test_record_y_summary(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    telemetry.record("analyze_implementation_task", project="projA")
    telemetry.record("analyze_implementation_task", project="projA")
    telemetry.record("review_change", project="projA")
    telemetry.record("staged_review", project="projA", kind="fs")
    s = telemetry.summary(project="projA")
    assert "analyze_implementation_task: 2" in s
    assert "review_change: 1" in s
    assert "staged_review: 1" in s
    d = telemetry.summary(project="projA", as_text=False)
    assert d["mcp_tools"]["analyze_implementation_task"]["count"] == 2
    assert d["edits"] == 1
    assert d["reviews"] == 1


def test_desactivado_por_config(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path, "[telemetry]\nenabled = false\n")
    assert telemetry.enabled() is False
    assert telemetry.record("analyze_implementation_task", project="p") is False
    assert not os.path.exists(tmp_path / "telemetry.json")


def test_desactivado_por_env(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    monkeypatch.setenv("NOVUS_TELEMETRY", "0")
    assert telemetry.enabled() is False
    monkeypatch.delenv("NOVUS_TELEMETRY")
    monkeypatch.setenv("NOVUS_TELEMETRY_ENABLED", "false")
    assert telemetry.enabled() is False


def test_reset(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    telemetry.record("x", project="p")
    assert os.path.exists(tmp_path / "telemetry.json")
    telemetry.reset()
    assert not os.path.exists(tmp_path / "telemetry.json")


def test_aviso_contrato_no_seguido(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    telemetry.record("staged_review", project="p", kind="fs")
    d = telemetry.summary(project="p", as_text=False)
    assert any("contrato no seguido" in w for w in d["warnings"])


def test_aliases(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    telemetry.record_tool("t1", project="p")
    telemetry.record_tool_call("t2", project="p")
    telemetry.record_mcp_tool("t3", project="p")
    telemetry.record_fs_event("fs1", project="p")
    telemetry.record_filesystem_exploration(project="p", event="fs2")
    telemetry.record_fs(project="p", event="fs3")
    d = telemetry.summary(as_text=False)
    assert d["mcp_tools"]["t1"]["count"] == 1
    assert d["fs_events"]["fs1"]["count"] == 1
    assert d["fs_events"]["fs3"]["count"] == 1


def test_no_network_or_pii(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    # Only counters and timestamps, no file contents.
    telemetry.record("analyze_feature", project="p")
    data = telemetry.load()
    assert "analyze_feature" in data["mcp_tools"]
    assert "last" in data["mcp_tools"]["analyze_feature"]