"""Regression tests for the CLI audit fixes (one test per audit point)."""
import argparse
from types import SimpleNamespace

import pytest

import i18n
import novus_cli


def _isolate(monkeypatch, tmp_path):
    """No real home/config/index: every test runs in its own temp workspace."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NOVUS_HOME", str(home / ".novus-rag"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "es")


# 1. ask: provider/embedding failure gives a clear message, never a traceback.
def test_ask_provider_failure_is_clear_and_hides_provider_body(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    import llm

    async def preflight_ok():
        return None

    async def boom(*_a, **_k):
        raise ConnectionError("refused http://secret.internal/v1 key=sk-secret")

    monkeypatch.setattr(llm, "preflight", preflight_ok)
    monkeypatch.setattr(novus_cli, "_answer_question", boom)

    rc = novus_cli.cmd_ask(SimpleNamespace(task="pregunta", projects="proj"))
    err = capsys.readouterr().err
    assert rc == 1
    assert "No se pudo responder" in err
    assert "novus-rag init" in err and "novus-rag doctor" in err
    assert "Traceback" not in err
    assert "secret.internal" not in err and "sk-secret" not in err

    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "en")
    rc = novus_cli.cmd_ask(SimpleNamespace(task="question", projects="proj"))
    err = capsys.readouterr().err
    assert rc == 1
    assert "Could not answer" in err
    assert "No se pudo responder" not in err


# 2. task: without a model it still shows the local structural guide and says what was skipped.
def test_task_without_model_shows_local_guide_and_warning(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    import llm
    import novus_mcp

    async def no_model(*_a, **_k):
        raise llm.LLMUnavailableError("no key sk-secret")

    async def guide(*_a, **_k):
        return "GUÍA LOCAL"

    monkeypatch.setattr(llm, "preflight", no_model)
    monkeypatch.setattr(novus_mcp, "_read_guide_cache", lambda _key: None)
    monkeypatch.setattr(novus_mcp, "analyze_implementation_task", guide)

    rc = novus_cli.cmd_task(SimpleNamespace(task="haz algo", projects="proj"))
    out = capsys.readouterr().out
    assert rc == 0
    assert "GUÍA LOCAL" in out
    assert "Sin modelo: se muestra la guía estructural local" in out
    assert "se omitieron los resúmenes" in out
    assert "LLMUnavailableError" not in out and "sk-secret" not in out
    assert "Traceback" not in out

    async def broken(*_a, **_k):
        raise ValueError("embed refused sk-secret")

    monkeypatch.setattr(novus_mcp, "analyze_implementation_task", broken)
    rc = novus_cli.cmd_task(SimpleNamespace(task="haz algo", projects="proj"))
    err = capsys.readouterr().err
    assert rc == 1
    assert "No se pudo generar la guía" in err
    assert "novus-rag init" in err and "novus-rag doctor" in err
    assert "Traceback" not in err and "sk-secret" not in err


# 3. config set: unknown section.key is rejected before writing, with a suggestion.
def test_config_set_rejects_unknown_key(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    import novus_setup

    writes = []
    monkeypatch.setattr(novus_setup, "config_set", lambda *a: writes.append(a))
    monkeypatch.setattr(novus_setup, "config_get", lambda _k: "en")

    rc = novus_cli.cmd_config(argparse.Namespace(
        accion="set", clave="output.languag", valor="en", exclude=None, remove=None))
    err = capsys.readouterr().err
    assert rc == 2
    assert not writes
    assert "Clave desconocida: output.languag" in err
    assert "output.language" in err
    assert "config show" in err and "novus-rag init" in err

    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "en")
    rc = novus_cli.cmd_config(argparse.Namespace(
        accion="set", clave="bogus.key", valor="1", exclude=None, remove=None))
    err = capsys.readouterr().err
    assert rc == 2
    assert "Unknown key: bogus.key" in err
    assert "config show" in err

    rc = novus_cli.cmd_config(argparse.Namespace(
        accion="set", clave="output.language", valor="en", exclude=None, remove=None))
    assert rc == 0 and writes == [("output.language", "en")]


# 4. review: no changes prints a clear message instead of empty output.
def test_review_no_changes_prints_message(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(novus_cli, "_review_repo", lambda: (str(tmp_path), "proj", "main"))
    monkeypatch.setattr(novus_cli, "_added_lines", lambda *_a: {})
    monkeypatch.setattr(novus_cli, "_deleted_paths", lambda *_a: [])

    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=[], base=None))
    out = capsys.readouterr().out
    assert rc == 0
    assert "No hay cambios que revisar." in out

    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "en")
    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=[], base=None))
    out = capsys.readouterr().out
    assert rc == 0
    assert "No changes to review." in out
    assert "No hay cambios" not in out


# 5. sync/update: git branch error prints alone, without the providers notice.
def test_sync_and_update_git_error_omits_providers_notice(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    import novus_banner
    import novus_hooks

    monkeypatch.setattr(novus_banner, "display", lambda *_a, **_k: None)
    monkeypatch.setattr(novus_hooks, "global_instalado", lambda: False)
    monkeypatch.setattr(novus_cli, "_current_branch", lambda: None)
    monkeypatch.setattr(novus_cli, "_proveedores_listos", lambda: "AVISO-PROVEEDOR")

    with pytest.raises(SystemExit) as exc:
        novus_cli.cmd_sync(SimpleNamespace(proyecto=None, force=False, wait=False, no_hints=True))
    out = capsys.readouterr().out
    assert exc.value.code == 1
    assert "No se pudo detectar la rama" in out
    assert "AVISO-PROVEEDOR" not in out

    with pytest.raises(SystemExit) as exc:
        novus_cli._run_update(None)
    out = capsys.readouterr().out
    assert exc.value.code == 1
    assert "No se pudo detectar la rama" in out
    assert "AVISO-PROVEEDOR" not in out


# 6. relang: unsupported extension and unindexed project fail cleanly, no traceback.
def test_relang_validates_extension_and_handles_unindexed(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(novus_cli.cfg, "hashes_path", lambda: str(tmp_path / "missing-hashes.json"))
    monkeypatch.setattr(novus_cli.cfg, "storage_uri", lambda: f"file://{tmp_path / 'db'}")

    def must_not_index(*_a):
        raise AssertionError("_indexer must not run")

    monkeypatch.setattr(novus_cli, "_indexer", must_not_index)

    rc = novus_cli.cmd_relang(SimpleNamespace(ext=["zz"]))
    out = capsys.readouterr().out
    assert rc == 2
    assert "Extensión no soportada: zz" in out
    assert ".py" in out and ".ts" in out

    monkeypatch.setattr(novus_cli, "_current_branch", lambda: None)
    rc = novus_cli.cmd_relang(SimpleNamespace(ext=["py"]))
    out = capsys.readouterr().out
    assert rc == 1
    assert "No se pudo detectar la rama" in out
    assert "Traceback" not in out

    monkeypatch.setattr(novus_cli, "_current_branch", lambda: "main")
    rc = novus_cli.cmd_relang(SimpleNamespace(ext=["py"]))
    out = capsys.readouterr().out
    assert rc == 0
    assert "No hay nada que reprocesar" in out
    assert "novus-rag sync" in out

    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "en")
    rc = novus_cli.cmd_relang(SimpleNamespace(ext=["zz"]))
    out = capsys.readouterr().out
    assert rc == 2
    assert "Unsupported extension: zz" in out
    assert "Extensión no soportada" not in out


# 7. graph-build: missing graphify exits 1 and tells how to install it.
def test_graph_build_missing_graphify_exits_one_with_install_help(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(novus_cli, "_graphify", lambda: None)

    rc = novus_cli.cmd_graph_build()
    out = capsys.readouterr().out
    assert rc == 1
    assert "graphify no está instalado: no se puede construir el grafo." in out
    assert "uv tool install graphifyy" in out
    assert "pipx install graphifyy" in out
    assert "indexa sin comunidades" not in out

    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "en")
    rc = novus_cli.cmd_graph_build()
    out = capsys.readouterr().out
    assert rc == 1
    assert "graphify is not installed: the graph cannot be built." in out
    assert "Install it with: uv tool install graphifyy" in out
    assert "graphify no está instalado" not in out


# 8. pack schema/migrations and telemetry-cleared messages are translated.
def test_pack_schema_and_telemetry_messages_translate(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    import novus_pack

    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "en")
    monkeypatch.setattr(novus_cli.telemetry, "reset", lambda: None)

    rc = novus_cli.cmd_telemetry(SimpleNamespace(accion="reset"))
    out = capsys.readouterr().out
    assert rc == 0
    assert "Telemetry cleared." in out
    assert "Telemetría borrada" not in out

    novus_pack.print("🗄️ Esquema y migraciones fuera de la plantilla del stack:")
    out = capsys.readouterr().out
    assert "Schema and migrations outside the stack template:" in out
    assert "Esquema y migraciones" not in out

    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "es")
    rc = novus_cli.cmd_telemetry(SimpleNamespace(accion="reset"))
    out = capsys.readouterr().out
    assert rc == 0 and "Telemetría borrada." in out


# 9. route-consumer message (novus_mcp) has its English pair.
def test_route_consumer_message_translates(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    msg = "Ningún otro repositorio indexado llama a las rutas eliminadas."
    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "en")
    assert i18n.cli(msg) == "No other indexed repository calls the removed routes."
    assert i18n.traducir(msg, "en") == "No other indexed repository calls the removed routes."
    assert i18n.traducir(msg, "es") == msg


# 10. review: VERIFY_SKIP is shown as one human line, not the agent block.
def test_review_verify_skip_is_one_human_line(monkeypatch, tmp_path, capsys):
    _isolate(monkeypatch, tmp_path)
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    import novus_mcp
    import qa_review
    import task_resolver as tr

    monkeypatch.setattr(novus_cli, "_review_repo", lambda: (str(tmp_path), "proj", "main"))
    monkeypatch.setattr(novus_cli, "_added_lines", lambda *_a: {"a.py": {1}})
    monkeypatch.setattr(novus_cli, "_deleted_paths", lambda *_a: [])
    monkeypatch.setattr(novus_cli, "_route_consumer_findings", lambda *_a: [])
    monkeypatch.setattr(novus_cli, "_table", lambda: object())
    monkeypatch.setattr(novus_cli.cfg, "field_value", lambda *_a, **_k: "block")
    monkeypatch.setattr(tr, "revisar", lambda *_a, **_k: [])
    monkeypatch.setattr(qa_review, "revisar", lambda *_a, **_k: [])

    skip = (
        "⚠️ [VERIFY_SKIP | file=a.py | reason=verifier_not_installed]\n"
        "Ni 'ruff' ni 'mypy' están en el PATH del proceso MCP. Se resuelven con shutil.which, "
        "así que instalarlos en el venv del proyecto NO basta: hacen falta globales "
        "(brew/pipx install ruff).\n"
        "Hint: brew install ruff (macOS) o pipx install ruff (Linux) — GLOBAL, no en el venv\n"
        "⛔ ESTO ES UN FALSO VERDE: la extensión SÍ es verificable, pero la herramienta no está. "
        "NO sustituir por py_compile / tests / lectura manual — no detectan lo mismo. Instalar y reintentar.\n"
        "El cambio NO fue verificado. Declarar este SKIP al usuario."
    )

    async def verify(_path):
        return skip

    monkeypatch.setattr(novus_mcp, "verify_file", verify)

    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=["a.py"], base=None))
    out = capsys.readouterr().out
    assert rc == 0
    assert "VERIFY_SKIP" in out and "reason=verifier_not_installed" in out
    assert "no se comprobaron los tipos ni el linter." in out
    assert "Instala: brew install ruff" in out
    assert "FALSO VERDE" not in out and "Declarar este SKIP" not in out
    assert "SIN VERIFICAR" in out
    skip_line = next(line for line in out.splitlines() if line.startswith("⚠️ VERIFY_SKIP"))
    assert "file=a.py" in skip_line and "reason=verifier_not_installed" in skip_line

    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "en")
    rc = novus_cli.cmd_review(SimpleNamespace(staged=False, paths=["a.py"], base=None))
    out = capsys.readouterr().out
    assert rc == 0
    assert "types and linter were not checked." in out
    assert "Install: brew install ruff" in out
    assert "FALSE GREEN" not in out and "Report this SKIP" not in out
    assert "NOT VERIFIED" in out
    assert "no se comprobaron" not in out


def test_compiler_errors_of_another_file_are_not_blamed_on_this_one():
    out = ("🔴 [VERIFY_FAILED | tool=tsc | rc=2]\n\n"
           "src/orders.service.ts(59,16): error TS2339: Property 'x' does not exist.\n"
           "src/orders.controller.ts(12,3): error TS2304: Cannot find name 'y'.\n")
    own, others = novus_cli._errors_elsewhere(out, "src/orders.controller.ts")
    assert novus_cli._error_lines(own) == {12}
    assert others == {"src/orders.service.ts": 1}
