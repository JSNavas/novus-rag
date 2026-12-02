"""`novus-rag sync` con graphify: modo solo-AST por defecto y fallo visible.

El sync por defecto no debe pedir claves: si graphify solo anuncia `--no-semantic`,
se usa ese flag y nunca se cae al backend `claude`. Y si graphify falla, el sync
tiene que decirlo en vez de marcar el grafo como hecho.
"""
import subprocess

import novus_cli


def _sin_target(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(novus_cli, "_graphify", lambda: "/fake/graphify")


def run_fake(stdout):
    def run(cmd, *args, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")
    return run


def test_graphify_no_semantic_is_used_when_code_only_is_missing(monkeypatch, tmp_path):
    _sin_target(monkeypatch, tmp_path)
    monkeypatch.delenv("GRAPHIFY_NO_SEMANTIC", raising=False)
    monkeypatch.setattr(novus_cli.subprocess, "run", run_fake(
        "Usage: graphify extract <path> [--backend gemini|kimi|claude|openai] "
        "[--no-cluster] [--no-semantic]"))

    llamadas = []
    monkeypatch.setattr(novus_cli.subprocess, "call",
                        lambda cmd, **kw: llamadas.append(list(cmd)) or 0)

    assert novus_cli.cmd_graph_build() == 0
    assert llamadas and llamadas[-1][-1] == "--no-semantic"
    assert "--backend" not in llamadas[-1]


def test_graphify_update_is_preferred_over_llm_extract(monkeypatch, tmp_path):
    _sin_target(monkeypatch, tmp_path)
    monkeypatch.delenv("GRAPHIFY_NO_SEMANTIC", raising=False)
    monkeypatch.setattr(novus_cli.subprocess, "run", run_fake(
        "Commands:\n  update <path>           re-extract code files (no LLM needed)\n"
        "Usage: graphify extract <path> [--backend claude] [--no-semantic]"))

    llamadas = []
    monkeypatch.setattr(novus_cli.subprocess, "call",
                        lambda cmd, **kw: llamadas.append(list(cmd)) or 0)

    assert novus_cli.cmd_graph_build() == 0
    assert llamadas[-1] == ["/fake/graphify", "update", "."]


def test_graphify_failure_is_not_reported_as_done(monkeypatch, tmp_path, capsys):
    _sin_target(monkeypatch, tmp_path)
    monkeypatch.delenv("GRAPHIFY_NO_SEMANTIC", raising=False)
    monkeypatch.setattr(novus_cli.subprocess, "run", run_fake(
        "Usage: graphify extract <path> [--no-semantic]"))
    monkeypatch.setattr(novus_cli.subprocess, "call", lambda cmd, **kw: 2)

    rc = novus_cli.cmd_graph_build()

    assert rc != 0
    salida = capsys.readouterr().out
    assert "el grafo no se actualizó" in salida
    assert "sin comunidades" in salida  # no hay graph.json previo


def test_no_ast_mode_available_does_not_call_the_llm_backend(monkeypatch, tmp_path):
    _sin_target(monkeypatch, tmp_path)
    monkeypatch.delenv("GRAPHIFY_NO_SEMANTIC", raising=False)
    monkeypatch.setattr(novus_cli.subprocess, "run", run_fake("Usage: graphify extract <path>"))

    llamadas = []
    monkeypatch.setattr(novus_cli.subprocess, "call",
                        lambda cmd, **kw: llamadas.append(list(cmd)) or 0)

    assert novus_cli.cmd_graph_build() != 0
    assert llamadas == []
