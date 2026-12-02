"""`novus-rag sync` con graphify: modo solo-AST por defecto y fallo visible.

El sync por defecto no debe pedir claves: si graphify solo anuncia `--no-semantic`,
se usa ese flag y nunca se cae al backend `claude`. Y si graphify falla, el sync
tiene que decirlo en vez de marcar el grafo como hecho.
"""
import subprocess

import novus_cli
import novus_config as cfg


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


# ── `_refrescar_grafo`: el update reindexa las comunidades si el grafo cambió ──

def _preparar_grafo(monkeypatch, tmp_path, contenido=b'{"nodes": []}'):
    """Proyecto con graph.json y un USER_DIR temporal: nunca el estado real."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "graph.json").write_bytes(contenido)
    monkeypatch.setattr(cfg, "USER_DIR", str(tmp_path / "user"))
    monkeypatch.setattr(novus_cli, "cmd_graph_build", lambda *a, **kw: 0)
    llamadas = []
    monkeypatch.setattr(novus_cli, "_indexer",
                        lambda *args: llamadas.append(args) or 0)
    return llamadas


def test_refrescar_grafo_no_reindexa_si_el_hash_es_el_mismo(monkeypatch, tmp_path):
    llamadas = _preparar_grafo(monkeypatch, tmp_path)
    estampa = novus_cli._estampa_grafo("proyecto", "main")
    (tmp_path / "user" / "state").mkdir(parents=True)
    with open(estampa, "w", encoding="utf-8") as fh:
        fh.write(novus_cli._hash_grafo())

    assert novus_cli._refrescar_grafo("proyecto", "main") == 0
    assert llamadas == []


def test_refrescar_grafo_reindexa_y_estampa_si_el_hash_cambia(monkeypatch, tmp_path):
    llamadas = _preparar_grafo(monkeypatch, tmp_path)
    estampa = novus_cli._estampa_grafo("proyecto", "main")
    (tmp_path / "user" / "state").mkdir(parents=True)
    with open(estampa, "w", encoding="utf-8") as fh:
        fh.write("hash-viejo")

    assert novus_cli._refrescar_grafo("proyecto", "main") == 0
    assert llamadas == [("proyecto", "--graph-only")]
    with open(estampa, encoding="utf-8") as fh:
        assert fh.read() == novus_cli._hash_grafo()

    # Segundo pase con el mismo grafo: ya no hay nada que reindexar.
    assert novus_cli._refrescar_grafo("proyecto", "main") == 0
    assert llamadas == [("proyecto", "--graph-only")]


def test_cmd_update_refresca_el_grafo_antes_del_smart_all(monkeypatch, tmp_path):
    import novus_hooks

    llamadas = _preparar_grafo(monkeypatch, tmp_path)
    monkeypatch.setattr(novus_cli, "_proveedores_listos", lambda: None)
    monkeypatch.setattr(novus_cli, "_exigir_rama", lambda: "main")
    monkeypatch.setattr(novus_hooks, "global_instalado", lambda: False)

    assert novus_cli.cmd_update(None) == 0
    # El proyecto es la carpeta actual (tmp_path, sin graph.json previo).
    assert llamadas == [(tmp_path.name, "--graph-only"), ("--smart-all",)]


def test_cmd_update_se_para_si_falla_la_reindexacion_del_grafo(monkeypatch, tmp_path):
    _preparar_grafo(monkeypatch, tmp_path)
    monkeypatch.setattr(novus_cli, "_proveedores_listos", lambda: None)
    monkeypatch.setattr(novus_cli, "_exigir_rama", lambda: "main")

    def falla(*args):
        return 3

    monkeypatch.setattr(novus_cli, "_indexer", falla)

    assert novus_cli.cmd_update(None) == 3
