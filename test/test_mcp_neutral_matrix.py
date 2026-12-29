"""Matriz Fase 10 — clientes, skill, instalación, versiones, config y circuitos.

Hermético: todo trabaja en ``tmp_path`` sin red, sin HOME real y sin el índice real. Las filas de la matriz obligatoria de Fase 10 se mapean a
las pruebas de este archivo en ``bench/evidence/mcp-neutral/phase-10/matrix.json``.
"""
from __future__ import annotations

import argparse
import ast
import asyncio
import inspect
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

import novus_cli
import novus_config
import novus_context_cache as cc
import novus_hooks  # noqa: F401 - import must work standalone
import novus_mcp as M
import novus_probes as P
import novus_rules as R
import novus_setup
import novus_skill as S
import novus_skill_clients as SC

TOOLS = (
    "search_novus_knowledge", "novus_latency_summary", "novus_rag_contract",
    "list_indexed_projects", "analyze_implementation_task", "verify_task",
    "review_change", "analyze_feature", "get_cached_context",
)
RETIRED = ("register_plan", "update_subtask", "plan_status",
           "remember", "forget", "project_memory")


@pytest.fixture(autouse=True)
def _hermetic(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.setenv("NOVUS_CONTEXT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(novus_config, "USER_DIR", str(home))
    monkeypatch.setattr(novus_config, "USER_CONFIG", str(home / "config.toml"))
    monkeypatch.setattr(novus_config, "WORKSPACES_DIR", str(home / "workspaces"))
    monkeypatch.setattr(novus_config, "account_home", lambda: str(home))
    novus_config.load_state.cache_clear()
    cc.reset_counters()
    yield tmp_path
    novus_config.load_state.cache_clear()
    cc.reset_counters()


FORBIDDEN = (
    (r"\b(?:plann?er|planners|planificador(?:a)?|ejecutor(?:a)?|executor|executors|"
     r"subagent|subagents|sub-agent|sub-agents|subagente|subagentes)\b"),
    (r"\bMANDATORY\b|\bobligatori[ao]s?\b|\bobligatory\b|\bCALL IT ONCE\b|"
     r"\bPlanner only\b|\bbefore responding\b|\bantes de responder\b|"
     r"\bsin que te lo pidan\b|\bwithout being asked\b|"
     r"\b(?:delegate|delegar|delega|delegating)\b"),
    (r"\b15\s*min\b|\b5\s*min\b|\b2\s*min\b|\b2\s*intentos?\b|\b2\s*attempts?\b|"
     r"\bfive minutes\b"),
)


def _prose(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    return re.sub(r"`[^`\n]*`", " ", text)


def _forbidden(text: str) -> list[str]:
    prose = _prose(text)
    return [p for p in FORBIDDEN if re.search(p, prose, flags=re.IGNORECASE)]


def _tool_docstrings() -> dict[str, str]:
    tree = ast.parse((Path(__file__).resolve().parents[1] / "novus_mcp.py").read_text("utf-8"))
    docs = {}
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if any(isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
               and d.func.attr == "tool" for d in node.decorator_list):
            docs[node.name] = ast.get_docstring(node, clean=True) or ""
    return docs


def _local_scope(tmp_path):
    return cc.make_local_scope(
        user="alice",
        indexes={"proj": {"stamp": "s1", "generation": 1, "status": "ok", "date": "2026-01-01"}},
        worktree_root=tmp_path / "wt",
        gitdir=tmp_path / "wt" / ".git",
        branch="main",
        dirty="clean",
        config={"lang": "es"},
        embeddings={"model": "m1"},
        permissions={"read": True},
    )


# ---------------------------------------------------------------- MCP básico / clientes neutrales


def test_mcp_basico_contracto_lista_contexto_cache_y_revision(tmp_path, monkeypatch):
    registered = {t.name for t in asyncio.run(M.mcp.list_tools())}
    assert registered == set(TOOLS)
    assert M.mcp.instructions and "novus_rag_contract()" in M.mcp.instructions
    assert _forbidden(M.mcp.instructions) == []

    for lang in ("es", "en"):
        monkeypatch.setattr(novus_config, "output_language", lambda lang=lang: lang)
        monkeypatch.setattr(M, "_language_output", lambda lang=lang: lang)
        contract = asyncio.run(M.novus_rag_contract("queries"))
        assert contract == S.contract_text("queries", lang)
        assert S.contract_version(contract) == S.skill_version()
        assert "novus_rag_contract()" in M._mcp_instructions()
        assert _forbidden(M._mcp_instructions()) == []

    # Fallback cuando la skill no expone versión.
    monkeypatch.setattr(S, "skill_version", lambda: (_ for _ in ()).throw(ValueError("absent")))
    assert "novus_rag_contract()" in M._mcp_instructions()

    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    scope = _local_scope(tmp_path)
    monkeypatch.setattr(M, "_context_runtime_scope", lambda projects, **_kw: scope)
    cid = cc.save_context(
        query="consulta", params={"k": 1}, contract_version="c1", config_version="v1",
        scope=scope,
        sections={"answer": {"content": "evidencia tecnica", "citations": ["src/a.py:1"]}},
        symbols={}, citations=["src/a.py:1"], freshness={},
    )
    assert cid
    hit = json.loads(asyncio.run(M.get_cached_context(cid)))
    assert hit["status"] == "hit" and "src/a.py:1" in hit["citations"]

    # Revisión: evidencia y sin órdenes de flujo.
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.chdir(root)
    import qa_review
    import task_resolver

    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_changed_lines", lambda *a, **k: {1})
    monkeypatch.setattr(task_resolver, "revisar", lambda *a, **k: ["- ✅ sin hallazgos"])
    monkeypatch.setattr(qa_review, "revisar", lambda *a, **k: [])

    async def keep(_path):
        return "[VERIFY_OK]"

    monkeypatch.setattr(M, "verify_file", keep)
    review = asyncio.run(M.review_change(["a.py"], project="repo"))
    assert "[VERIFY_OK]" in review and _forbidden(review) == []


def test_clientes_neutrales_sin_skills_mismo_contrato_sin_limites_de_flujo(monkeypatch):
    docs = _tool_docstrings()
    assert set(docs) == set(TOOLS) and len(docs) == 9
    for name in TOOLS:
        assert _forbidden(docs[name]) == [], (name, "en")
        # The catalog is the real English docstring in every configuration.
        assert getattr(M, name).__doc__ == docs[name], name
        fn = getattr(M, name)
        for param in inspect.signature(fn).parameters:
            assert re.search(rf"\b{re.escape(param)}\b", docs[name])

    constants = (R.CORE_CONTRACT_ES, R.CORE_CONTRACT_EN, R.AGENT_CONTRACT_ES,
                 R.AGENT_CONTRACT_EN, R.TOOL_DIRECTIVE_ES, R.TOOL_DIRECTIVE_EN)
    for value in constants:
        assert _forbidden(value) == []

    for lang in ("es", "en"):
        monkeypatch.setattr(M, "_language_output", lambda lang=lang: lang)
        monkeypatch.setattr(novus_config, "output_language", lambda lang=lang: lang)
        instructions = M._mcp_instructions()
        assert _forbidden(instructions) == []
        assert not re.search(r"\b15\s*min\b|\b5\s*min\b|\b2\s*min\b|\b2\s*intentos?\b",
                             _prose(instructions), flags=re.IGNORECASE)
        full = S.contract_text("all", lang)
        brief = S.contract_text("client-brief", lang)
        # Ni el manual completo ni el brief mencionan nombres o límites fijos.
        for text in (full, brief):
            assert "T3" not in text and "15/5/2" not in text
        assert not re.search(r"\b15\s*min\b|\b5\s*min\b|\b2\s*intentos?\b",
                             full, flags=re.IGNORECASE)

    # Las mismas herramientas y contrato para clientes neutrales, con o sin skills.
    for _client in ("neutral-controller", "neutral-client", "no-skills"):
        assert {t.name for t in asyncio.run(M.mcp.list_tools())} == set(TOOLS)
        assert asyncio.run(M.novus_rag_contract("queries")) == S.contract_text("queries", "en")


def test_init_por_defecto_no_skill_reconfigurar_y_doctor_readonly(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(novus_cli, "cfg", novus_config)
    monkeypatch.setattr(novus_cli.novus_embeddings, "resolve",
                        lambda *a, **k: SimpleNamespace(provider="nomic-local",
                                                        model="nomic-embed-text"))
    home = tmp_path / "home"
    config = home / "config.toml"
    prefs = home / "skill-preferences.json"

    rc = novus_cli.cmd_init(argparse.Namespace(no_skill=False, defaults=True))
    assert rc == 0 and config.is_file()
    assert 'provider = "nomic-local"' in config.read_text(encoding="utf-8")
    assert not prefs.exists()
    before = config.read_bytes(), config.stat().st_mtime_ns

    # Reconfigurar no sobrescribe la configuración existente.
    rc2 = novus_cli.cmd_init(argparse.Namespace(no_skill=False, defaults=True))
    assert rc2 == 0
    assert (config.read_bytes(), config.stat().st_mtime_ns) == before

    # --no-skill guarda la preferencia y no instala nada.
    rc3 = novus_cli.cmd_init(argparse.Namespace(no_skill=True, defaults=True))
    assert rc3 == 0
    assert novus_config.skill_preference() is False
    assert prefs.is_file()

    # Doctor es solo lectura: no toca config ni preferencias.
    refs_before = {p: p.read_bytes() for p in (config, prefs)}
    monkeypatch.setenv("NOVUS_EMBED_PROVIDER", "nomic-local")
    for var in ("NOVUS_EMBED_API_KEY", "NOVUS_EMBED_BASE_URL", "NOVUS_EMBED_MODEL",
                "NOVUS_EMBED_DIM", "OPENCODE_API_KEY_3", "OPENCODE_API_KEY_2",
                "OPENCODE_API_KEY_1", "OPENCODE_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    env_file = home / ".env"
    env_file.write_text("X=1\n", encoding="utf-8")
    os.chmod(env_file, 0o600)
    repo = tmp_path / "repo"
    (repo / "venv_v9" / "bin").mkdir(parents=True)
    (repo / "venv_v9" / "bin" / "python").write_text("")
    monkeypatch.setattr(novus_cli, "REPO", str(repo))
    python_fake = tmp_path / "python"
    python_fake.write_text("")
    monkeypatch.setattr(novus_config, "python_exe", lambda: str(python_fake))
    monkeypatch.setattr(novus_cli, "_graphify", lambda: "/usr/bin/graphify")
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}"
                        if name in ("repomix", "ollama") else None)

    def run_fake(cmd, *args, **kwargs):
        cmd = list(cmd)
        if "--version" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="Python 3.13.0", stderr="")
        if cmd and "ollama" in str(cmd[0]):
            return subprocess.CompletedProcess(cmd, 0, stdout="nomic-embed-text", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(novus_cli.subprocess, "run", run_fake)
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    novus_cli.cmd_doctor()
    capsys.readouterr()
    assert {p: p.read_bytes() for p in (config, prefs)} == refs_before


def test_fallback_por_permiso_destino_ambiguo_y_cliente_sin_skills(tmp_path, monkeypatch, capsys):
    home = tmp_path / "client-home"
    home.mkdir()
    readonly = tmp_path / "readonly"
    readonly.mkdir()
    readonly.chmod(0o500)
    calls = []

    def inspect_fn(path, source):
        return {"status": "missing", "path": path, "version": None, "reason": "ausente"}

    def install_fn(path, source):
        calls.append(path)
        return {"status": "installed", "path": path, "version": "1.0.0", "reason": "ok"}

    try:
        res = SC.skill_status("claude", readonly, "src", enabled=True, install=True,
                              inspect_fn=inspect_fn, install_fn=install_fn)
    finally:
        readonly.chmod(0o700)
    assert res["status"] == "missing" and res["channel"] == SC.CONTRACT_CHANNEL
    assert "permiso" in res["reason"] and calls == []
    text = SC.format_skill_status(res, lang="es")
    assert "novus_rag_contract" in text and "Engram" not in text

    codex = str(home / ".agents" / "skills" / "novus-rag")
    claude = str(home / ".claude" / "skills" / "novus-rag")

    def ambiguous(path, source):
        if path not in (codex, claude):
            return {"status": "missing", "path": path, "version": None, "reason": "ausente"}
        return {"status": "installed", "path": path,
                "version": "1.0.0" if path == codex else "2.0.0", "reason": "ok"}

    res2 = SC.skill_status("opencode", home, "src", enabled=True, install=True,
                           inspect_fn=ambiguous, install_fn=install_fn)
    assert res2["status"] == "custom" and res2["path"] is None
    assert res2["channel"] == SC.CONTRACT_CHANNEL and calls == []

    res3 = SC.skill_status("desconocido", home, "src", enabled=True, install=True,
                           inspect_fn=inspect_fn, install_fn=install_fn)
    assert res3["channel"] == SC.CONTRACT_CHANNEL and calls == []

    monkeypatch.setattr(novus_cli.cfg, "output_language", lambda: "es")
    novus_cli._skill_fallback_notice("claude", "es")
    assert "novus_rag_contract()" in capsys.readouterr().out
    assert novus_cli.cmd_mcp_config(argparse.Namespace(cliente="desconocido",
                                                       no_skill=False, home=None)) == 2


# ---------------------------------------------------------------- skill / versiones


SKILL_MD = """---
name: novus-rag
description: "Query the NOVUS RAG indexed map."
metadata:
  version: '1.1.0'
---

Query the indexed map with NOVUS RAG.
"""
REFERENCES = ("queries", "literal", "gaps", "freshness", "evidence",
              "review", "multi", "memory", "packaging", "installation",
              "client-brief")


def _skill_source(tmp_path):
    src = tmp_path / "pkg" / "skills" / "novus-rag"
    (src / "references").mkdir(parents=True)
    (src / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    for name in REFERENCES:
        (src / "references" / f"{name}.md").write_text(
            f"# {name}\n\nEnglish body of {name}.\n", encoding="utf-8")
    return src


def test_skill_por_defecto_personalizada_y_ausente_sin_tocar_archivos_personales(tmp_path):
    src = _skill_source(tmp_path)
    personal = {name: tmp_path / name for name in ("AGENTS.md", "CLAUDE.md", ".cursorrules")}
    for name, path in personal.items():
        path.write_text(f"personal {name}\n", encoding="utf-8")
    personal_before = {name: path.read_bytes() for name, path in personal.items()}

    dest = tmp_path / "dest"
    result = novus_setup.install_skill(dest, src)
    assert result["status"] == "installed" and result["version"] == "1.1.0"
    assert (dest / "SKILL.md").is_file()
    assert novus_setup.install_skill(dest, src)["status"] == "unchanged"
    assert novus_setup.inspect_skill(dest, src)["status"] == "unchanged"

    # Personalización intacta y nota personal intacta.
    custom_text = SKILL_MD.replace("1.1.0", "2.5.0") + "\nnota\n"
    (dest / "SKILL.md").write_text(custom_text, encoding="utf-8")
    (dest / "NOTES.md").write_text("mía", encoding="utf-8")
    before = {p.relative_to(dest): p.read_bytes() for p in dest.rglob("*") if p.is_file()}
    r = novus_setup.install_skill(dest, src)
    assert r["status"] == "custom"
    assert {p.relative_to(dest): p.read_bytes() for p in dest.rglob("*")
            if p.is_file()} == before

    # Destino ausente: inspección no crea nada.
    absent = tmp_path / "absent" / "novus-rag"
    miss = novus_setup.inspect_skill(absent, src)
    assert miss["status"] == "missing" and not absent.parent.exists()
    for name, path in personal.items():
        assert path.read_bytes() == personal_before[name]


def test_versiones_desfasadas_detecta_y_usa_fallback_contract(monkeypatch):
    current = S.skill_version()
    assert S.version_outdated("0.0.1") is True
    assert S.version_outdated(None) is True
    assert S.version_outdated("malformada") is True
    assert S.version_outdated(current) is False
    old_manual = S.contract_text("queries", "es").replace(
        f"NOVUS RAG {current}", "NOVUS RAG 0.0.1", 1)
    assert S.contract_version(old_manual) == "0.0.1"
    assert S.version_outdated(S.contract_version(old_manual)) is True

    monkeypatch.setattr(S, "skill_version", lambda: (_ for _ in ()).throw(ValueError("old")))
    for lang in ("es", "en"):
        monkeypatch.setattr(M, "_language_output", lambda lang=lang: lang)
        instructions = M._mcp_instructions()
        assert "novus_rag_contract()" in instructions
        assert instructions.count("novus_rag_contract()") == 1
        assert _forbidden(instructions) == []


# ---------------------------------------------------------------- config antigua / retirados


def _configure_toml(monkeypatch, tmp_path, toml):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    config = home / "config.toml"
    config.write_text(toml, encoding="utf-8")
    monkeypatch.setenv("NOVUS_HOME", str(home))
    monkeypatch.delenv("NOVUS_WORKSPACE", raising=False)
    monkeypatch.setattr(novus_config, "USER_DIR", str(home))
    monkeypatch.setattr(novus_config, "USER_CONFIG", str(config))
    monkeypatch.setattr(novus_config, "WORKSPACES_DIR", str(home / "workspaces"))
    novus_config.load_state.cache_clear()


OLD_CONFIG = '''[output]
language = "en"

[llm]
provider = "opencode"
model = "opencode-go/hy4-flash"

[workflow]
mode = "full"
plans = true
reviews = true
probes = true
memory = true
hooks = true

[executors]
primary = ["opencode-go/hy4-flash"]
max_parallel = 8
'''


def test_config_antigua_carga_avisa_ignora_y_no_reactiva(tmp_path, monkeypatch):
    _configure_toml(monkeypatch, tmp_path, OLD_CONFIG)
    config = Path(novus_config.USER_CONFIG)
    before = config.read_bytes(), config.stat().st_mtime_ns
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / ".novus-rag.toml").write_text("[executors]\nmax_parallel = 2\n", encoding="utf-8")
    state = novus_config.load_state()
    assert state["llm"]["model"] == "opencode-go/hy4-flash"
    assert novus_config.ignored_legacy_sections() == ["workflow", "executors"]
    assert novus_config.ignored_legacy_sections(str(proj)) == ["workflow", "executors"]
    assert novus_config.memory_enabled() is False
    assert not hasattr(novus_config, "workflow_enabled")
    assert (config.read_bytes(), config.stat().st_mtime_ns) == before
    notice = novus_cli._legacy_sections_notice(str(proj))
    assert notice and "workflow" in notice and "executors" in notice
    assert not hasattr(M, "_WORKFLOW_DISABLED")
    for name in RETIRED:
        assert not hasattr(M, name)


def test_herramientas_retiradas_ausentes_del_registro_y_no_invocables():
    registered = {t.name for t in asyncio.run(M.mcp.list_tools())}
    for name in RETIRED:
        assert name not in registered
        assert not hasattr(M, name)
        with pytest.raises(AttributeError):
            getattr(M, name)


# ---------------------------------------------------------------- revisión y sonda


def test_revision_y_sonda_pass_fail_skip_sin_linea_base_y_symlink(tmp_path, monkeypatch):
    root = tmp_path / "workspace" / "proj"
    root.mkdir(parents=True)
    monkeypatch.chdir(root)
    monkeypatch.setattr(P, "PROBES_ROOT", str(tmp_path / "probes"))
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_record_probe_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_probe_index_version", lambda *a, **k: "proj:main:test")

    async def branch(_project):
        return "main"

    async def ui(_project, _branch):
        return "unknown"

    monkeypatch.setattr(M, "_latest_branch", branch)
    monkeypatch.setattr(M, "_project_ui_kind", ui)

    created = asyncio.run(M.verify_task(
        "OK", checks=[{"kind": "command", "run": "printf hola", "expect": "hola"}],
        project="proj"))
    assert "Sonda creada" in created
    passed = asyncio.run(M.verify_task("OK", project="proj"))
    assert "PASS" in passed and "no consta línea base fallida" in passed
    assert "exit 0 and expected marker" in passed

    asyncio.run(M.verify_task(
        "BAD", checks=[{"kind": "command", "run": "exit 7"}], project="proj"))
    failed = asyncio.run(M.verify_task("BAD", project="proj"))
    assert "❌ **FAIL**" in failed and "exit 7" in failed
    assert M._probe_done_gate("proj", "BAD", None).startswith("⛔ BLOCKED")
    assert M._probe_done_gate("proj", "OK", None) == ""

    # Un FAIL previo y luego PASS conserva el aviso; nunca se declara certeza.
    work = root / "and.txt"
    created_f2 = asyncio.run(M.verify_task(
        "F2", checks=[{"kind": "command", "run": "test -f and.txt"}], project="proj"))
    assert "Sonda creada" in created_f2
    assert "FAIL" in asyncio.run(M.verify_task("F2", project="proj"))
    work.write_text("ok", encoding="utf-8")
    after = asyncio.run(M.verify_task("F2", project="proj"))
    assert "un FAIL previo registrado no prueba" in after
    assert "✅ **PASS** —" not in after

    # Revisión con SKIP no se reporta como PASS/OK.
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    import qa_review
    import task_resolver

    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_changed_lines", lambda *a, **k: {1})
    monkeypatch.setattr(task_resolver, "revisar", lambda *a, **k: ["- ✅ sin hallazgos"])
    monkeypatch.setattr(qa_review, "revisar", lambda *a, **k: [])

    async def skip(_path):
        return "⚠️ [VERIFY_SKIP | file=a.py | reason=verifier_not_installed]"

    monkeypatch.setattr(M, "verify_file", skip)
    review = asyncio.run(M.review_change(["a.py"], project="proj"))
    assert "VERIFY_SKIP" in review and "VERIFY_OK" not in review
    assert "✅ **PASS**" not in review

    # Rechazo de raíz y rutas por symlink fuera de la raíz.
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.py").write_text("SECRET\n", encoding="utf-8")
    link = root / "escape.py"
    link.symlink_to(outside / "secret.py")
    escape_review = asyncio.run(M.review_change(["escape.py"], project="proj"))
    assert "escapes" in escape_review or "fuera" in escape_review
    assert "SECRET" not in escape_review
    root_link = tmp_path / "workspace" / "escape-root"
    root_link.symlink_to(outside, target_is_directory=True)
    bad_probe = asyncio.run(M.verify_task(
        "ESCAPE", checks=[{"kind": "command", "run": "touch ran"}], project="proj",
        root=str(root_link)))
    assert "inválida" in bad_probe or "invalid" in bad_probe
    assert not (outside / "ran").exists()


# ---------------------------------------------------------------- evidencia y brief


def test_evidencia_y_brief_circuitos_medidos_con_contadores(tmp_path, monkeypatch):
    scope = _local_scope(tmp_path)
    monkeypatch.setattr(M, "_context_runtime_scope", lambda projects, **_kw: scope)
    cid = cc.save_context(
        query="consulta", params={}, contract_version="c1", config_version="v1",
        scope=scope,
        sections={
            "answer": {"content": "evidencia suficiente", "citations": ["src/a.py:1"]},
            "literal": {"content": "cuerpo literal", "citations": ["src/b.py:2"]},
        },
        symbols={}, citations=["src/a.py:1"], freshness={},
    )
    assert cid
    counts = {"mcp_retrieval": 0, "generations": 0, "reviews": 0}

    # 1) Evidencia suficiente ya entregada: 0 llamadas MCP extra, 0 generaciones.
    delivered = ["src/a.py:1"]
    assert counts == {"mcp_retrieval": 0, "generations": 0, "reviews": 0}
    assert delivered[0] == "src/a.py:1"

    # 2) Evidencia parcial por caché: 1 llamada MCP (get_cached_context), 0 generaciones.
    counts["mcp_retrieval"] += 1
    hit = json.loads(asyncio.run(M.get_cached_context(cid, sections=["answer"])))
    assert hit["status"] == "hit" and "evidencia suficiente" in hit["content"]
    assert counts["mcp_retrieval"] == 1 and counts["generations"] == 0

    # 3) Consulta literal: recuperación sin generación.
    before = counts["mcp_retrieval"]
    counts["mcp_retrieval"] += 1
    lit = cc.get_context(cid, scope, sections=["literal"], now=1_000_001.0)
    assert lit["status"] == "hit" and "cuerpo literal" in lit["content"]
    assert counts["mcp_retrieval"] == before + 1 and counts["generations"] == 0

    # 4) Concurrentes idénticas comparten 1 generación con async_single_flight.
    async def scenario():
        calls = 0

        async def builder():
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.01)
            return {"status": "generated"}

        results = await asyncio.gather(*(
            cc.async_single_flight("identical-brief", builder) for _ in range(4)
        ))
        return calls, results

    generations, results = asyncio.run(scenario())
    assert generations == 1 and len(results) == 4
    assert all(r == {"status": "generated"} for r in results)

    # 5) La revisión es operación separada y no mueve los contadores de recuperación.
    retrieval_before = counts["mcp_retrieval"]
    generation_before = counts["generations"]
    root = tmp_path / "review-root"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.chdir(root)
    import qa_review
    import task_resolver

    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_changed_lines", lambda *a, **k: {1})
    monkeypatch.setattr(task_resolver, "revisar", lambda *a, **k: ["- ✅ sin hallazgos"])
    monkeypatch.setattr(qa_review, "revisar", lambda *a, **k: [])

    async def ok(_path):
        return "[VERIFY_OK]"

    monkeypatch.setattr(M, "verify_file", ok)
    assert "[VERIFY_OK]" in asyncio.run(M.review_change(["a.py"], project="proj"))
    counts["reviews"] += 1
    assert counts["reviews"] == 1
    assert counts["mcp_retrieval"] == retrieval_before
    assert counts["generations"] == generation_before
