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
    for name in ("eval_implementation_guide.py", "eval_local_cases.py"):
        (repo / "test" / name).write_text("")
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
    for name in ("eval_implementation_guide.py", "eval_local_cases.py"):
        (repo / "test" / name).write_text("")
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
