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