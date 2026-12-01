"""Tests offline de `novus-rag doctor` (sin red, sin claves, sin Ollama real)."""
import importlib
import os
import shutil
import subprocess
import urllib.request

import novus_cli
import novus_config


def _preparar(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("NOVUS_HOME", str(home))
    recargado = importlib.reload(novus_config)
    recargado.cargar.cache_clear()
    novus_cli.cfg = recargado
    return home


def test_doctor_fails_invalid_venv_python(monkeypatch, tmp_path, capsys):
    _preparar(monkeypatch, tmp_path)
    # Python del venv inválido: no existe.
    monkeypatch.setattr(novus_cli.cfg, "python_exe", lambda: str(tmp_path / "python-inexistente"))
    monkeypatch.setattr(novus_cli, "_graphify", lambda: None)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(novus_cli.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0] if a else [], 1, stdout="", stderr=""))
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("sin red")))

    rc = novus_cli.cmd_doctor()

    salida = capsys.readouterr().out
    assert rc == 1
    assert "run ./install.sh  (it installs and pins the right Python with uv)" in salida


def test_doctor_ok(monkeypatch, tmp_path, capsys):
    home = _preparar(monkeypatch, tmp_path)
    (home / "config.toml").write_text("")
    env_file = home / ".env"
    env_file.write_text("X=1\n")
    os.chmod(env_file, 0o600)

    repo = tmp_path / "repo"
    (repo / "venv_v9" / "bin").mkdir(parents=True)
    (repo / "venv_v9" / "bin" / "python").write_text("")
    novus_cli.REPO = str(repo)

    python_fake = tmp_path / "python"
    python_fake.write_text("")
    monkeypatch.setattr(novus_cli.cfg, "python_exe", lambda: str(python_fake))
    monkeypatch.setattr(novus_cli, "_graphify", lambda: "/usr/bin/graphify")

    def which(name):
        if name in ("repomix", "ollama"):
            return "/usr/bin/" + name
        return None

    monkeypatch.setattr(shutil, "which", which)

    def run_fake(cmd, *args, **kwargs):
        cmd = list(cmd)
        if str(python_fake) in cmd and "--version" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="Python 3.11.0", stderr="")
        if cmd and "ollama" in str(cmd[0]):
            return subprocess.CompletedProcess(cmd, 0, stdout="nomic-embed-text", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(novus_cli.subprocess, "run", run_fake)

    rc = novus_cli.cmd_doctor()

    salida = capsys.readouterr().out
    assert rc == 0
    assert "❌" not in salida
    assert "✅" in salida

def test_doctor_entorno_empaquetado_sin_repo(monkeypatch, capsys):
    """P7 — instalación por PyPI/uvx: no hay layout de install.sh; el venv del
    repo no aplica y doctor debe informarlo, no fallar."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setattr(novus_cli, "REPO", tmp)
        novus_cli.cmd_doctor(None)
        salida = capsys.readouterr().out
    assert "Packaged install" in salida
    assert "Main venv not found" not in salida
