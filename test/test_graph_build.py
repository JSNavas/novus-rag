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
    assert llamadas == [("--graph-only",)]
    with open(estampa, encoding="utf-8") as fh:
        assert fh.read() == novus_cli._hash_grafo()

    # Segundo pase con el mismo grafo: ya no hay nada que reindexar.
    assert novus_cli._refrescar_grafo("proyecto", "main") == 0
    assert llamadas == [("--graph-only",)]


def test_cmd_update_refresca_el_grafo_antes_del_smart_all(monkeypatch, tmp_path):
    import novus_hooks

    llamadas = _preparar_grafo(monkeypatch, tmp_path)
    monkeypatch.setattr(novus_cli, "_proveedores_listos", lambda: None)
    monkeypatch.setattr(novus_cli, "_exigir_rama", lambda: "main")
    monkeypatch.setattr(novus_hooks, "global_instalado", lambda: False)

    assert novus_cli.cmd_update(None) == 0
    # El proyecto es la carpeta actual (tmp_path, sin graph.json previo).
    assert llamadas == [("--graph-only",), ("--smart-all",)]


def test_cmd_update_indexes_code_even_when_graph_refresh_fails(monkeypatch, tmp_path):
    _preparar_grafo(monkeypatch, tmp_path)
    monkeypatch.setattr(novus_cli, "_proveedores_listos", lambda: None)
    monkeypatch.setattr(novus_cli, "_exigir_rama", lambda: "main")

    def falla(*args):
        return 3

    monkeypatch.setattr(novus_cli, "_indexer", falla)

    assert novus_cli.cmd_update(None) == 3


def test_graph_refresh_reuses_unchanged_sources_and_rebuilds_on_edit(monkeypatch, tmp_path):
    _preparar_grafo(monkeypatch, tmp_path)
    sources = [("src/service.py", "value = 1")]
    monkeypatch.setattr(novus_cli.pack, "pack_files", lambda _: sources)
    builds = []
    original = novus_cli.cmd_graph_build

    def build():
        builds.append(True)
        return original()

    monkeypatch.setattr(novus_cli, "cmd_graph_build", build)
    assert novus_cli._refrescar_grafo("sample", "main") == 0
    assert novus_cli._refrescar_grafo("sample", "main") == 0
    assert len(builds) == 1
    sources[0] = ("src/service.py", "value = 2")
    assert novus_cli._refrescar_grafo("sample", "main") == 0
    assert len(builds) == 2


def test_graph_build_failure_does_not_save_source_stamp(monkeypatch, tmp_path):
    _preparar_grafo(monkeypatch, tmp_path)
    monkeypatch.setattr(novus_cli, "cmd_graph_build", lambda: 1)
    assert novus_cli._refrescar_grafo("sample", "main") == 1
    from pathlib import Path
    assert not Path(novus_cli._estampa_grafo("sample", "main") + ".sources").exists()



def test_test_only_change_invalidates_graph_source_stamp(monkeypatch, tmp_path):
    _preparar_grafo(monkeypatch, tmp_path)
    (tmp_path / "test").mkdir()
    test_file = tmp_path / "test" / "test_feature.py"
    test_file.write_text("def test_feature(): assert True\n")
    builds = []
    monkeypatch.setattr(novus_cli, "cmd_graph_build", lambda: builds.append(True) or 0)
    assert novus_cli._refrescar_grafo("sample", "main") == 0
    test_file.write_text("def test_feature(): assert 1 == 1\n")
    assert novus_cli._refrescar_grafo("sample", "main") == 0
    assert len(builds) == 2


def test_missing_graphify_does_not_stamp_stale_graph(monkeypatch, tmp_path):
    from pathlib import Path

    _preparar_grafo(monkeypatch, tmp_path)
    monkeypatch.setattr(novus_cli, "_graphify", lambda: None)
    monkeypatch.setattr(novus_cli, "cmd_graph_build", lambda: 2)
    assert novus_cli._refrescar_grafo("sample", "main") == 0
    stamp = Path(novus_cli._estampa_grafo("sample", "main") + ".sources")
    assert not stamp.exists()
    builds = []
    monkeypatch.setattr(novus_cli, "cmd_graph_build", lambda: builds.append(True) or 0)
    assert novus_cli._refrescar_grafo("sample", "main") == 0
    assert builds == [True]


def test_update_still_indexes_code_when_graphify_fails(monkeypatch, tmp_path):
    import novus_hooks

    _preparar_grafo(monkeypatch, tmp_path)
    monkeypatch.setattr(novus_cli, "_proveedores_listos", lambda: None)
    monkeypatch.setattr(novus_cli, "_exigir_rama", lambda: "main")
    monkeypatch.setattr(novus_hooks, "global_instalado", lambda: False)
    monkeypatch.setattr(novus_cli, "cmd_graph_build", lambda: 1)
    calls = []
    monkeypatch.setattr(novus_cli, "_indexer", lambda *args: calls.append(args) or 0)
    assert novus_cli.cmd_update(None) == 1
    assert calls == [("--smart-all",)]



def test_graph_from_another_branch_cannot_reuse_source_stamp(monkeypatch, tmp_path):
    _preparar_grafo(monkeypatch, tmp_path)
    builds = []
    monkeypatch.setattr(novus_cli, "cmd_graph_build", lambda: builds.append(True) or 0)
    assert novus_cli._refrescar_grafo("sample", "main") == 0
    (tmp_path / "graph.json").write_text('{"branch": "feature"}')
    assert novus_cli._refrescar_grafo("sample", "main") == 0
    assert len(builds) == 2


def test_mts_source_changes_invalidate_graph(monkeypatch, tmp_path):
    _preparar_grafo(monkeypatch, tmp_path)
    sources = [("src/service.mts", "export const value = 1")]
    monkeypatch.setattr(novus_cli.pack, "pack_files", lambda _: sources)
    builds = []
    monkeypatch.setattr(novus_cli, "cmd_graph_build", lambda: builds.append(True) or 0)
    assert novus_cli._refrescar_grafo("sample", "main") == 0
    sources[0] = ("src/service.mts", "export const value = 2")
    assert novus_cli._refrescar_grafo("sample", "main") == 0
    assert len(builds) == 2


def test_sync_graph_provenance_survives_root_copy_cleanup(monkeypatch, tmp_path):
    import asyncio
    import json
    from pathlib import Path

    import index_project as ip
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cfg, 'USER_DIR', str(tmp_path / 'user'))
    monkeypatch.setattr(novus_cli, '_current_branch', lambda: 'main')
    monkeypatch.setattr(novus_cli, '_graphify', lambda: '/fake/graphify')
    monkeypatch.setattr(novus_cli.subprocess, 'run', run_fake('update <path>'))
    monkeypatch.setenv('NOVUS_COMMUNITY_LLM_MAX', '0')
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src/a.py').write_text('def a(): return 1\n')
    graph = {'nodes': [{'id': str(i), 'label': f'fn{i}', 'community': 1} for i in range(3)], 'links': []}
    builds = []

    def call(command, **kwargs):
        if command[0] == '/fake/graphify':
            builds.append(command)
            destination = tmp_path / 'src/graphify-out/graph.json'
            destination.parent.mkdir(exist_ok=True)
            destination.write_text(json.dumps(graph))
        else:
            assert command[0] == 'cp'
            Path(command[2]).write_bytes(Path(command[1]).read_bytes())
        return 0

    async def embed(text):
        return [0.1] * ip.EMBED_DIM

    monkeypatch.setattr(novus_cli.subprocess, 'call', call)
    monkeypatch.setattr(ip, 'get_embedding_async', embed)
    project = tmp_path.name
    assert novus_cli.cmd_graph_build() == 0
    stamp = Path(novus_cli._estampa_grafo(project, 'main'))
    assert Path(str(stamp) + '.built').exists()
    assert not Path(str(stamp) + '.sources').exists()  # extraction is not publication
    records = asyncio.run(ip.index_graph_semantically(project, None, 'main'))
    assert records
    ip._mark_graph_indexed(project, 'main')  # caller has published the records
    assert Path(str(stamp) + '.sources').exists()
    (tmp_path / 'graph.json').unlink()  # sync --wait removes the exposed copy
    monkeypatch.setattr(novus_cli, '_indexer', lambda *args: (_ for _ in ()).throw(
        AssertionError('unchanged graph must not be indexed again')))
    assert novus_cli._refrescar_grafo(project, 'main') == 0
    assert len(builds) == 1
    assert ip._graph_json_path() == 'src/graphify-out/graph.json'


def test_changed_graph_is_not_stamped_as_the_consumed_graph(monkeypatch, tmp_path):
    import index_project as ip
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cfg, 'USER_DIR', str(tmp_path / 'user'))
    (tmp_path / 'graph.json').write_text('{"nodes": []}')
    monkeypatch.setattr(ip, '_GRAPH_READ_HASHES', {('project', 'main'): 'old-consumed-hash'})
    ip._mark_graph_indexed('project', 'main')
    from pathlib import Path
    assert not Path(novus_cli._estampa_grafo('project', 'main')).exists()
