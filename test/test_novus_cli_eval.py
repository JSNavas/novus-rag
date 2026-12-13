"""`novus-rag eval` preflight: a wheel install gets a diagnostic, not a traceback."""
import subprocess


def test_eval_without_checkout_emits_diagnostic(monkeypatch, tmp_path, capsys):
    import novus_cli

    monkeypatch.setattr(novus_cli, "REPO", str(tmp_path / "no-checkout"))

    assert novus_cli.cmd_eval(None) == 2
    out = capsys.readouterr().out
    assert "checkout" in out
    assert "wheel" in out
    assert "Traceback" not in out


def test_eval_without_pytest_emits_diagnostic(monkeypatch, tmp_path, capsys):
    import novus_cli

    repo = tmp_path / "checkout"
    (repo / "test").mkdir(parents=True)
    (repo / "test" / "eval_local_cases.py").write_text("")
    monkeypatch.setattr(novus_cli, "REPO", str(repo))
    monkeypatch.setattr(novus_cli.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", ""))

    assert novus_cli.cmd_eval(None) == 2
    out = capsys.readouterr().out
    assert "pytest" in out
    assert "extra dev" in out
    assert "Traceback" not in out


def _set_language(monkeypatch, lang):
    import novus_config
    monkeypatch.setattr(novus_config, "output_language", lambda: lang)


def test_eval_checkout_diagnostic_respects_output_language(monkeypatch, tmp_path, capsys):
    """Both ES and EN get the preflight in their own language, no traceback."""
    import novus_cli

    monkeypatch.setattr(novus_cli, "REPO", str(tmp_path / "no-checkout"))

    _set_language(monkeypatch, "es")
    assert novus_cli.cmd_eval(None) == 2
    es = capsys.readouterr().out
    assert "necesita un checkout con las fuentes" in es
    assert "Ejecútalo desde un checkout con las fuentes" in es
    assert "needs a source checkout" not in es
    assert "Traceback" not in es

    _set_language(monkeypatch, "en")
    assert novus_cli.cmd_eval(None) == 2
    en = capsys.readouterr().out
    assert "needs a source checkout" in en
    assert "Run it from a source checkout" in en
    assert "necesita un checkout" not in en
    assert "Traceback" not in en


def test_eval_pytest_diagnostic_respects_output_language(monkeypatch, tmp_path, capsys):
    """The pytest-missing preflight is translated too; commands stay intact."""
    import novus_cli

    repo = tmp_path / "checkout"
    (repo / "test").mkdir(parents=True)
    (repo / "test" / "eval_local_cases.py").write_text("")
    monkeypatch.setattr(novus_cli, "REPO", str(repo))
    monkeypatch.setattr(novus_cli.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", ""))

    _set_language(monkeypatch, "es")
    assert novus_cli.cmd_eval(None) == 2
    es = capsys.readouterr().out
    assert "necesita pytest" in es
    assert "no es dependencia de release" in es
    assert "needs pytest" not in es
    assert "uv sync --extra dev" in es
    assert "Traceback" not in es

    _set_language(monkeypatch, "en")
    assert novus_cli.cmd_eval(None) == 2
    en = capsys.readouterr().out
    assert "needs pytest" in en
    assert "not a release dependency" in en
    assert "necesita pytest" not in en
    assert "uv sync --extra dev" in en
    assert "Traceback" not in en


def test_eval_runs_pytest_and_local_cases_without_guide(monkeypatch, tmp_path, capsys):
    """A source checkout with only eval_local_cases.py still runs the suite."""
    import novus_cli

    repo = tmp_path / "checkout"
    (repo / "test").mkdir(parents=True)
    (repo / "test" / "eval_local_cases.py").write_text("")
    monkeypatch.setattr(novus_cli, "REPO", str(repo))
    monkeypatch.setattr(novus_cli.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "", ""))
    calls = []
    monkeypatch.setattr(novus_cli.subprocess, "call",
                        lambda cmd, **kw: calls.append(cmd) or 0)

    assert novus_cli.cmd_eval(None) == 0
    assert not any("eval_implementation_guide" in part for cmd in calls for part in cmd)
    assert any("pytest" in cmd and "-q" in cmd for cmd in calls)
    assert any("eval_local_cases.py" in part for cmd in calls for part in cmd)
    out = capsys.readouterr().out
    assert "checkout" not in out
    assert "Traceback" not in out
