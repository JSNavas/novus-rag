"""Offline tests of `novus-rag doctor` (no network, no keys, no real Ollama)."""
import importlib
import json
import os
import shutil
import subprocess
import urllib.request

import novus_cli
import novus_config


def _prepare(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("NOVUS_HOME", str(home))
    reloaded = importlib.reload(novus_config)
    reloaded.load_state.cache_clear()
    novus_cli.cfg = reloaded
    return home


def test_doctor_fails_invalid_venv_python(monkeypatch, tmp_path, capsys):
    _prepare(monkeypatch, tmp_path)
    # Venv Python is invalid: it does not exist.
    monkeypatch.setattr(novus_cli.cfg, "python_exe", lambda: str(tmp_path / "python-inexistente"))
    monkeypatch.setattr(novus_cli, "_graphify", lambda: None)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(novus_cli.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0] if a else [], 1, stdout="", stderr=""))
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("sin red")))

    rc = novus_cli.cmd_doctor()

    output = capsys.readouterr().out
    assert rc == 1
    assert "run ./install.sh  (it installs and pins the right Python with uv)" in output


def test_doctor_ok(monkeypatch, tmp_path, capsys):
    home = _prepare(monkeypatch, tmp_path)
    monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "nomic-local")
    for _v in ("NOVUS_EMBED_API_KEY", "NOVUS_EMBED_BASE_URL", "NOVUS_EMBED_MODEL",
               "NOVUS_EMBED_DIM", "OPENCODE_API_KEY_3", "OPENCODE_API_KEY_2",
               "OPENCODE_API_KEY_1", "OPENCODE_API_KEY"):
        monkeypatch.delenv(_v, raising=False)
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
            return subprocess.CompletedProcess(cmd, 0, stdout="Python 3.13.0", stderr="")
        if cmd and "ollama" in str(cmd[0]):
            return subprocess.CompletedProcess(cmd, 0, stdout="nomic-embed-text", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(novus_cli.subprocess, "run", run_fake)

    rc = novus_cli.cmd_doctor()

    output = capsys.readouterr().out
    assert rc == 0
    assert "❌" not in output
    assert "✅" in output

def test_doctor_packaged_environment_without_repo(monkeypatch, capsys):
    """P7 — PyPI/uvx install: there is no install.sh layout; the repo venv does
    not apply and doctor must report it, not fail."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setattr(novus_cli, "REPO", tmp)
        novus_cli.cmd_doctor(None)
        output = capsys.readouterr().out
    assert "Packaged install" in output
    assert "Main venv not found" not in output


def _packaged_doctor(monkeypatch, tmp_path, version="Python 3.15.2", graphify="/usr/bin/graphify"):
    """A uv-tool install: no repo venv, an OpenCode key and a fake interpreter."""
    _prepare(monkeypatch, tmp_path)
    monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "opencode")
    monkeypatch.setenv("OPENCODE_API_KEY_3", "test-key")
    for name in ("NOVUS_EMBED_API_KEY", "NOVUS_EMBED_BASE_URL", "NOVUS_EMBED_MODEL",
                 "NOVUS_EMBED_DIM", "OPENCODE_API_KEY_2", "OPENCODE_API_KEY_1",
                 "OPENCODE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "home" / "config.toml").write_text("")
    env_file = tmp_path / "home" / ".env"
    env_file.write_text("OPENCODE_API_KEY_3=test-key\n")
    os.chmod(env_file, 0o600)

    repo = tmp_path / "packaged"
    repo.mkdir()
    monkeypatch.setattr(novus_cli, "REPO", str(repo))
    python_fake = tmp_path / "python"
    python_fake.write_text("")
    monkeypatch.setattr(novus_cli.cfg, "python_exe", lambda: str(python_fake))
    monkeypatch.setattr(novus_cli, "_graphify", lambda: graphify)

    def run_fake(cmd, *args, **kwargs):
        cmd = list(cmd)
        if "--version" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=version, stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(novus_cli.subprocess, "run", run_fake)


def test_doctor_accepts_python_315(monkeypatch, tmp_path, capsys):
    """uv tool install may pick the machine's 3.15 interpreter; deps and suite
    support it, so doctor must not reject an install that uv considers valid."""
    _packaged_doctor(monkeypatch, tmp_path, version="Python 3.15.2")

    rc = novus_cli.cmd_doctor()

    output = capsys.readouterr().out
    assert rc == 0
    assert "Venv Python" in output and "Python 3.15.2" in output
    assert "❌" not in output


def test_doctor_missing_graphify_is_optional_warning(monkeypatch, tmp_path, capsys):
    """Graphify is not a PyPI dependency (different tree-sitter): its absence
    must be a visible capability warning, never a failed install."""
    _packaged_doctor(monkeypatch, tmp_path, graphify=None)

    rc = novus_cli.cmd_doctor()

    output = capsys.readouterr().out
    assert rc == 0
    assert "graphify: not installed — optional" in output
    assert "graph communities are unavailable" in output
    assert "uv tool install graphifyy" in output
    assert "❌" not in output


def test_supported_python_matches_package_metadata():
    """Doctor's accepted minors and requires-python must not drift apart."""
    import tomllib
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    with open(root / "pyproject.toml", "rb") as fh:
        requires = tomllib.load(fh)["project"]["requires-python"]
    assert requires == ">=3.12,<3.16"
    assert novus_cli.SUPPORTED_PYTHON_MINORS == ("3.12", "3.13", "3.14", "3.15")


def test_doctor_packaged_invalid_python_has_packaged_fix(monkeypatch, tmp_path, capsys):
    """A uv install has no ./install.sh: the fix must be a supported reinstall,
    and it must not need --force."""
    _packaged_doctor(monkeypatch, tmp_path, version="Python 3.16.0")
    monkeypatch.setattr(novus_cli.cfg, "python_exe", lambda: str(tmp_path / "missing-python"))

    rc = novus_cli.cmd_doctor()

    output = capsys.readouterr().out
    assert rc == 1
    assert "uv tool uninstall novus-rag && uv tool install --python 3.15 novus-rag" in output
    assert "run ./install.sh" not in output
    assert "--force novus-rag" not in output
    assert "no --force needed" in output


def _memory_doctor_env(monkeypatch, tmp_path, *, enabled, engram_present, lang="en"):
    _packaged_doctor(monkeypatch, tmp_path)
    config = tmp_path / "home" / "config.toml"
    config.write_text("[memory]\nenabled = true\n" if enabled else "")
    novus_cli.cfg.load_state.cache_clear()
    monkeypatch.setenv("NOVUS_OUTPUT_LANGUAGE", lang)
    monkeypatch.setattr(novus_cli.cfg, "account_home",
                        lambda: str(tmp_path / "account"))

    def which(name):
        if name == "engram" and engram_present:
            return "/usr/bin/engram"
        return None

    monkeypatch.setattr(shutil, "which", which)


def test_doctor_memory_enabled_without_engram_fails(monkeypatch, tmp_path, capsys):
    _memory_doctor_env(monkeypatch, tmp_path, enabled=True, engram_present=False)

    rc = novus_cli.cmd_doctor()

    output = capsys.readouterr().out
    assert rc == 1
    assert "❌" in output
    assert "engram" in output.lower()
    assert "novus-rag config set memory.enabled false" in output
    assert "Environment ready" not in output


def test_doctor_memory_enabled_with_engram_is_ok(monkeypatch, tmp_path, capsys):
    _memory_doctor_env(monkeypatch, tmp_path, enabled=True, engram_present=True)

    rc = novus_cli.cmd_doctor()

    output = capsys.readouterr().out
    assert rc == 0
    assert "✅ Engram memory: enabled" in output
    assert "❌" not in output


def test_doctor_memory_disabled_is_informational(monkeypatch, tmp_path, capsys):
    _memory_doctor_env(monkeypatch, tmp_path, enabled=False, engram_present=False)

    rc = novus_cli.cmd_doctor()

    output = capsys.readouterr().out
    assert rc == 0
    assert "Engram memory: disabled" in output
    assert "❌" not in output


def test_status_memory_enabled_without_engram_warns_es(monkeypatch, tmp_path, capsys):
    _memory_doctor_env(monkeypatch, tmp_path, enabled=True, engram_present=False, lang="es")
    novus_cli._print_status()
    out = capsys.readouterr().out
    assert ("memoria       activada (Engram; [memory] enabled = true; "
            "⚠️ binario engram no encontrado)") in out


def test_status_memory_enabled_without_engram_warns_en(monkeypatch, tmp_path, capsys):
    _memory_doctor_env(monkeypatch, tmp_path, enabled=True, engram_present=False, lang="en")
    novus_cli._print_status()
    out = capsys.readouterr().out
    assert ("memory        enabled (Engram; [memory] enabled = true; "
            "⚠️ engram binary not found)") in out


def test_status_memory_enabled_with_engram_has_no_warning(monkeypatch, tmp_path, capsys):
    _memory_doctor_env(monkeypatch, tmp_path, enabled=True, engram_present=True, lang="en")
    novus_cli._print_status()
    out = capsys.readouterr().out
    assert "memory        enabled (Engram; [memory] enabled = true)" in out
    assert "not found" not in out


def _ollama_doctor_env(monkeypatch, tmp_path, *, model=None, tags=(),
                       ollama_bin=True, http_models=None):
    _packaged_doctor(monkeypatch, tmp_path)
    monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "nomic-local")
    for name in ("NOVUS_EMBED_API_KEY", "NOVUS_EMBED_BASE_URL", "NOVUS_EMBED_MODEL",
                 "NOVUS_EMBED_DIM", "NOVUS_EMBED_MODEL_OVERRIDE", "NOVUS_EMBED_DIM_OVERRIDE"):
        monkeypatch.delenv(name, raising=False)
    if model is not None:
        monkeypatch.setenv("NOVUS_EMBED_MODEL", model)

    if ollama_bin:
        monkeypatch.setattr(shutil, "which",
                            lambda name: "/usr/bin/ollama" if name == "ollama" else None)
        monkeypatch.setattr(urllib.request, "urlopen",
                            lambda *a, **k: (_ for _ in ()).throw(OSError("sin red")))
    else:
        monkeypatch.setattr(shutil, "which", lambda name: None)
        payload = {"models": [{"name": name} for name in (http_models or [])]}

        class _Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(payload).encode("utf-8")

        monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: _Response())

    def run_fake(cmd, *args, **kwargs):
        cmd = list(cmd)
        if "--version" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="Python 3.15.2", stderr="")
        if cmd and str(cmd[0]).endswith("ollama") and cmd[1:] == ["list"]:
            lines = ["NAME ID SIZE MODIFIED"]
            lines.extend(f"{name} abc 1 GB now" for name in tags)
            return subprocess.CompletedProcess(cmd, 0, stdout="\n".join(lines), stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(novus_cli.subprocess, "run", run_fake)


def test_doctor_ollama_bge_m3_present(monkeypatch, tmp_path, capsys):
    _ollama_doctor_env(monkeypatch, tmp_path, model="bge-m3", tags=["bge-m3:latest"])

    rc = novus_cli.cmd_doctor()

    out = capsys.readouterr().out
    assert rc == 0
    assert "Ollama + bge-m3: ready" in out
    assert "❌" not in out


def test_doctor_ollama_bge_m3_missing_recommends_configured_pull(monkeypatch, tmp_path, capsys):
    _ollama_doctor_env(monkeypatch, tmp_path, model="bge-m3", tags=["nomic-embed-text:latest"])

    rc = novus_cli.cmd_doctor()

    out = capsys.readouterr().out
    assert rc == 0
    assert "Ollama is running but bge-m3 is missing" in out
    assert "ollama pull bge-m3" in out
    assert "ollama pull nomic-embed-text" not in out
    assert "Ollama + bge-m3: ready" not in out


def test_doctor_ollama_similar_model_names_do_not_match(monkeypatch, tmp_path, capsys):
    _ollama_doctor_env(monkeypatch, tmp_path, model="bge-m3",
                       tags=["bge-m3-extra:latest", "my-bge-m3:latest", "bge-m3:567m"])

    rc = novus_cli.cmd_doctor()

    out = capsys.readouterr().out
    assert rc == 0
    assert "Ollama is running but bge-m3 is missing" in out
    assert "ollama pull bge-m3" in out
    assert "Ollama + bge-m3: ready" not in out


def test_doctor_ollama_default_model_accepts_latest_tag(monkeypatch, tmp_path, capsys):
    _ollama_doctor_env(monkeypatch, tmp_path, tags=["nomic-embed-text:latest"])

    rc = novus_cli.cmd_doctor()

    out = capsys.readouterr().out
    assert rc == 0
    assert "Ollama + nomic-embed-text: ready" in out
    assert "❌" not in out


def test_doctor_ollama_similar_default_names_do_not_match(monkeypatch, tmp_path, capsys):
    _ollama_doctor_env(monkeypatch, tmp_path,
                       tags=["nomic-embed-text-v2:latest", "nomic-embed-text2:latest"])

    rc = novus_cli.cmd_doctor()

    out = capsys.readouterr().out
    assert rc == 0
    assert "Ollama is running but nomic-embed-text is missing" in out
    assert "ollama pull nomic-embed-text" in out
    assert "Ollama + nomic-embed-text: ready" not in out


def test_doctor_ollama_http_fallback_checks_configured_model(monkeypatch, tmp_path, capsys):
    _ollama_doctor_env(monkeypatch, tmp_path, model="bge-m3", ollama_bin=False,
                       http_models=["bge-m3:latest"])

    rc = novus_cli.cmd_doctor()

    out = capsys.readouterr().out
    assert rc == 0
    assert "Ollama + bge-m3: ready" in out
    assert "❌" not in out


def test_doctor_ollama_http_fallback_rejects_similar_and_recommends(monkeypatch, tmp_path, capsys):
    _ollama_doctor_env(monkeypatch, tmp_path, model="bge-m3", ollama_bin=False,
                       http_models=["bge-m3-extra:latest", "bge-m3:567m"])

    rc = novus_cli.cmd_doctor()

    out = capsys.readouterr().out
    assert rc == 0
    assert "Ollama is running but bge-m3 is missing" in out
    assert "ollama pull bge-m3" in out
    assert "Ollama + bge-m3: ready" not in out


def test_doctor_ollama_resolve_failure_uses_default_model(monkeypatch, tmp_path, capsys):
    _ollama_doctor_env(monkeypatch, tmp_path, tags=["nomic-embed-text:latest"])
    monkeypatch.setattr(novus_cli.novus_embeddings, "resolve",
                        lambda *a, **k: (_ for _ in ()).throw(ValueError("bad config")))

    rc = novus_cli.cmd_doctor()

    out = capsys.readouterr().out
    assert rc == 0
    assert "Ollama + nomic-embed-text: ready" in out
    assert "❌" not in out
