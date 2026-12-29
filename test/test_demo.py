"""Offline tests of `novus-rag demo` (no network, no keys, no real Ollama)."""
import argparse
import os

import novus_cli


def test_demo_wiring(monkeypatch, tmp_path):
    dest = tmp_path / "demo"
    llamadas = []

    def fake_call(cmd, *args, **kwargs):
        llamadas.append((list(cmd), kwargs.get("cwd")))
        return 0

    monkeypatch.setattr(novus_cli.subprocess, "call", fake_call)

    rc = novus_cli.cmd_demo(argparse.Namespace(dir=str(dest)))

    assert rc == 0
    texto = [" ".join(c[0]) for c in llamadas]
    assert any("novus_demo.py" in t and str(dest) in t for t in texto)
    syncs = [c for c in llamadas if "sync" in c[0]]
    assert len(syncs) == 2
    assert all(os.path.basename(c[1]) in ("bench-api", "bench-web") for c in syncs)
    tasks = [c for c in llamadas if "task" in c[0]]
    assert len(tasks) == 1
    assert tasks[0][1] == str(dest)
    assert any("bench-api,bench-web" in " ".join(c[0]) for c in tasks)
    reviews = [c for c in llamadas if "review" in c[0]]
    assert len(reviews) == 1
    assert reviews[0][1] == str(dest / "bench-api")
    assert any("user.email=bench@example.com" in " ".join(c[0]) for c in llamadas)


def test_demo_fails_when_indexing_fails(monkeypatch, tmp_path):
    dest = tmp_path / "demo"
    llamadas = []

    def fake_call(cmd, *args, **kwargs):
        llamadas.append(list(cmd))
        if "sync" in cmd:
            return 1
        return 0

    monkeypatch.setattr(novus_cli.subprocess, "call", fake_call)

    rc = novus_cli.cmd_demo(argparse.Namespace(dir=str(dest)))

    assert rc != 0
    assert not any("task" in c for c in llamadas)


def test_demo_fails_when_analysis_fails(monkeypatch, tmp_path):
    dest = tmp_path / "demo"
    llamadas = []

    def fake_call(cmd, *args, **kwargs):
        llamadas.append(list(cmd))
        if "task" in cmd:
            return 2
        return 0

    monkeypatch.setattr(novus_cli.subprocess, "call", fake_call)

    rc = novus_cli.cmd_demo(argparse.Namespace(dir=str(dest)))

    assert rc != 0


def test_demo_preserves_existing_directory_and_symlink(monkeypatch, tmp_path):
    dest = tmp_path / "existing"
    dest.mkdir()
    sentinel = dest / "keep.txt"
    sentinel.write_text("keep")
    alias = tmp_path / "alias"
    alias.symlink_to(dest, target_is_directory=True)
    calls = []
    monkeypatch.setattr(novus_cli.subprocess, "call", lambda *a, **kw: calls.append(a))
    for path in (dest, alias):
        assert novus_cli.cmd_demo(argparse.Namespace(dir=str(path))) == 1
        assert sentinel.read_text() == "keep"
    assert not calls


def test_demo_isolates_all_child_data_and_never_polls_other_processes(monkeypatch, tmp_path):
    from pathlib import Path

    original_env = dict(os.environ)
    monkeypatch.setenv("NOVUS_RAG_DB", str(tmp_path / "production-db"))
    monkeypatch.setenv("NOVUS_RAG_HASHES", str(tmp_path / "production-hashes.json"))
    calls = []

    def call(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return 0

    def run_unexpected(*args, **kwargs):
        raise AssertionError("demo must not poll global processes")

    monkeypatch.setattr(novus_cli.subprocess, "call", call)
    monkeypatch.setattr(novus_cli.subprocess, "run", run_unexpected)
    dest = tmp_path / "demo"
    assert novus_cli.cmd_demo(argparse.Namespace(dir=str(dest))) == 0
    for _cmd, kwargs in calls:
        env = kwargs["env"]
        for key in ("NOVUS_HOME", "NOVUS_RAG_DB", "NOVUS_RAG_HASHES",
                    "NOVUS_EMBED_CACHE", "NOVUS_SUMMARIZER_CACHE",
                    "NOVUS_MCP_LOG"):
            assert Path(env[key]).is_relative_to(dest)
        assert "NOVUS_ENGRAM_DB" not in env and "ENGRAM_DATA_DIR" not in env
    syncs = [cmd for cmd, _ in calls if "sync" in cmd]
    assert all("--wait" in cmd for cmd in syncs)
    assert os.environ["NOVUS_RAG_DB"] == str(tmp_path / "production-db")
    assert not (tmp_path / "production-db").exists()
    assert os.environ.get("NOVUS_HOME") == original_env.get("NOVUS_HOME")



def test_demo_copies_selected_workspace_with_private_permissions(monkeypatch, tmp_path):
    import stat

    config = tmp_path / "config.toml"
    config.write_text('[workspace]\nname = "team"\n')
    workspaces = tmp_path / "workspaces"
    workspaces.mkdir()
    workspace = workspaces / "team.toml"
    workspace.write_text('[llm]\nmodel = "workspace-model"\n')
    monkeypatch.setattr(novus_cli.cfg, "USER_CONFIG", str(config))
    monkeypatch.setattr(novus_cli.cfg, "WORKSPACES_DIR", str(workspaces))
    monkeypatch.setattr(novus_cli.cfg, "workspace", lambda: "team")
    calls = []
    monkeypatch.setattr(novus_cli.subprocess, "call",
                        lambda cmd, **kwargs: calls.append(kwargs) or 0)
    dest = tmp_path / "demo"
    assert novus_cli.cmd_demo(argparse.Namespace(dir=str(dest))) == 0
    copied = dest / ".novus-rag" / "workspaces" / "team.toml"
    assert copied.read_text() == workspace.read_text()
    assert stat.S_IMODE(copied.stat().st_mode) == 0o600
    assert all(call["env"]["NOVUS_WORKSPACE"] == "team" for call in calls)


def test_demo_reports_config_copy_error_without_starting_children(monkeypatch, tmp_path):
    import shutil

    config = tmp_path / "config.toml"
    config.write_text("[llm]\n")
    monkeypatch.setattr(novus_cli.cfg, "USER_CONFIG", str(config))
    monkeypatch.setattr(novus_cli.cfg, "workspace", lambda: "default")

    def raise_permission_error(*args, **kwargs):
        raise PermissionError("config unreadable")

    monkeypatch.setattr(shutil, "copyfile", raise_permission_error)
    calls = []
    monkeypatch.setattr(novus_cli.subprocess, "call", lambda *a, **kw: calls.append(a))
    assert novus_cli.cmd_demo(argparse.Namespace(dir=str(tmp_path / "demo"))) == 1
    assert not calls


PRIVATE_PROJECT = "private-project"
PRIVATE_HOME = "/Users/example"


def _fake_child_private_output(capsys, monkeypatch, tmp_path):
    """Child emits private names, paths and a traceback on both streams."""
    dest = tmp_path / "demo"

    def call(cmd, *args, **kwargs):
        out = kwargs.get("stdout")
        err = kwargs.get("stderr")
        if out is not None:
            out.write(f"Indexing {PRIVATE_PROJECT} at {PRIVATE_HOME}/Projects/{PRIVATE_PROJECT}\n")
            out.write(f"Loaded index {PRIVATE_HOME}/.novus-rag/db/{PRIVATE_PROJECT}.db\n")
            out.write("src/app.py:42: ok\n")
        if err is not None:
            err.write(f"Traceback (most recent call last):\n"
                      f'  File "{PRIVATE_HOME}/Projects/{PRIVATE_PROJECT}/src/app.py", line 42, in main\n'
                      f"ValueError: bad data in {PRIVATE_PROJECT}\n")
        # A failing task preserves its exit code.
        return 7 if "task" in cmd else 0

    monkeypatch.setattr(novus_cli.cfg, "workspace", lambda: PRIVATE_PROJECT)
    monkeypatch.setattr(novus_cli.subprocess, "call", call)
    return dest


def test_demo_output_hides_private_project_paths_and_tracebacks(monkeypatch, tmp_path, capsys):
    dest = _fake_child_private_output(capsys, monkeypatch, tmp_path)

    rc = novus_cli.cmd_demo(argparse.Namespace(dir=str(dest)))

    assert rc == 7
    captured = capsys.readouterr()
    all_output = captured.out + captured.err
    assert PRIVATE_PROJECT not in all_output
    assert PRIVATE_HOME not in all_output
    assert str(dest) not in all_output
    assert "<demo>" in captured.out
    assert "src/app.py:42" in all_output  # useful relative citation preserved
    assert "Traceback" in all_output  # failure context preserved, sanitized
    assert "<home>" in all_output


def test_sanitize_demo_output_keeps_relative_citations_and_demo_projects():
    text = ("/Users/example/Projects/private-project/src/app.py:42 "
            "bench-api bench-web src/util.py:7")
    safe = novus_cli._sanitize_demo_output(text, "/Users/example/Projects/private-project")
    assert "private-project" not in safe
    assert "/Users/example" not in safe
    assert "src/app.py:42" in safe
    assert "src/util.py:7" in safe
    assert "bench-api" in safe and "bench-web" in safe
    assert "<demo>" in safe


def test_sanitize_demo_output_keeps_src_citation_when_repo_is_src(monkeypatch):
    repo = "/tmp/private-checkout/src"
    monkeypatch.setattr(novus_cli, "REPO", repo)
    monkeypatch.setattr(novus_cli.cfg, "workspace", lambda: PRIVATE_PROJECT)
    text = (
        f"Traceback (most recent call last):\n"
        f'  File "{repo}/src/app.py", line 42, in main\n'
        f"{PRIVATE_PROJECT} at {PRIVATE_HOME}/Projects/{PRIVATE_PROJECT}\n"
        "src/app.py:42\n"
    )
    safe = novus_cli._sanitize_demo_output(text, "/tmp/private-demo")
    assert "src/app.py:42" in safe
    assert repo not in safe and "/tmp/" not in safe
    assert PRIVATE_HOME not in safe
    assert PRIVATE_PROJECT not in safe
    assert "Traceback" in safe
    assert "<novus>" in safe and "<home>" in safe


def test_demo_real_child_hides_home_and_installed_checkout_name(monkeypatch, capsys):
    import sys

    monkeypatch.setattr(novus_cli, "REPO", "/Users/example/private-engine")
    script = ("import sys; print('PRIVATE-ENGINE /Users/example/work/file.py:8'); "
              "print('bench-api src/app.py:42'); "
              "print(r'C:\\Users\\example\\private-file.py', file=sys.stderr); sys.exit(7)")
    assert novus_cli._run_demo([sys.executable, "-c", script], "/tmp/demo-fixture") == 7
    output = capsys.readouterr().out
    assert "PRIVATE-ENGINE" not in output
    assert "/Users/example" not in output
    assert "C:\\Users" not in output
    assert "bench-api src/app.py:42" in output


def test_demo_spawn_failure_is_sanitized(monkeypatch, capsys):
    monkeypatch.setattr(novus_cli, "REPO", "/Users/example/private-engine")

    def fail(*args, **kwargs):
        raise FileNotFoundError(2, "No such file", "/Users/example/private-engine/python")

    monkeypatch.setattr(novus_cli.subprocess, "call", fail)
    assert novus_cli._run_demo(["missing-python"], "/tmp/demo-fixture") == 1
    output = capsys.readouterr().out
    assert "Could not start demo step" in output
    assert "/Users/example" not in output and "private-engine" not in output


def test_demo_review_exit_one_is_expected_and_not_a_demo_failure(monkeypatch, tmp_path):
    dest = tmp_path / "demo"

    def fake_call(cmd, *args, **kwargs):
        if "review" in cmd:
            return 1
        return 0

    monkeypatch.setattr(novus_cli.subprocess, "call", fake_call)

    assert novus_cli.cmd_demo(argparse.Namespace(dir=str(dest))) == 0


def test_demo_never_uses_the_providers_of_the_user(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "en")
    monkeypatch.setattr(novus_cli, "_proveedores_listos", lambda: None)   # providers are ready
    runs = []
    monkeypatch.setattr(novus_cli, "_run_demo",
                        lambda cmd, *a, **k: runs.append((cmd, k["env"])) or 0)
    monkeypatch.setattr(novus_cli, "_ensure_demo_git", lambda *a: 0)
    monkeypatch.setattr(novus_cli, "_apply_demo_fault", lambda *a: None)
    assert novus_cli.cmd_demo(argparse.Namespace(dir=str(tmp_path / "demo"))) == 0
    assert "no keys and no model calls" in capsys.readouterr().out
    assert all(env["NOVUS_STRUCTURE_ONLY"] == "1" for _cmd, env in runs)
    syncs = [cmd for cmd, _env in runs if "sync" in cmd]
    assert syncs and all("--structure-only" in cmd for cmd in syncs)


def test_demo_fault_method_is_sql_injected_and_flagged(tmp_path):
    service = tmp_path / "bench-api" / "src" / "modules" / "orders" / "orders.service.ts"
    service.parent.mkdir(parents=True)
    service.write_text("export class OrdersService {\n  async getOrder(id: number) { return id; }\n}\n",
                       encoding="utf-8")
    assert novus_cli._apply_demo_fault(str(tmp_path)) is True
    text = service.read_text(encoding="utf-8")
    assert "buscarPedidos(status: any)" in text
    assert "SELECT * FROM orders WHERE status = '${status}'" in text
    assert text.rstrip().endswith("}")
    import qa_review
    findings = qa_review.revisar(str(tmp_path), {"src/modules/orders/orders.service.ts": text}, rama=True)
    assert any("SQL con valores pegados" in h for h in findings)
