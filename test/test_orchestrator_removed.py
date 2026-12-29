"""The orchestrator module and its plan/subtask tools are retired from the product."""
from __future__ import annotations

import ast
import asyncio
import importlib
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PRODUCT_FILES = (
    "novus_mcp.py",
    "novus_config.py",
    "novus_cli.py",
    "novus_setup.py",
    "novus_hooks.py",
    "task_resolver.py",
)
RETIRED_TOOLS = ("register_plan", "update_subtask", "plan_status",
                 "remember", "forget", "project_memory")
ACTIVE_TOOLS = {
    "search_novus_knowledge",
    "novus_latency_summary",
    "novus_rag_contract",
    "list_indexed_projects",
    "analyze_implementation_task",
    "verify_task",
    "review_change",
    "analyze_feature",
    "get_cached_context",
}


@pytest.fixture(autouse=True)
def _hermetic_config(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("NOVUS_HOME", str(home))
    import novus_config

    monkeypatch.setattr(novus_config, "USER_CONFIG", str(home / "config.toml"))
    monkeypatch.setattr(novus_config, "WORKSPACES_DIR", str(home / "workspaces"))
    novus_config.load_state.cache_clear()
    yield
    novus_config.load_state.cache_clear()


def test_orchestrator_module_and_file_are_gone():
    assert not (ROOT / "orchestrator.py").exists()
    assert importlib.util.find_spec("orchestrator") is None
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("orchestrator")


def test_retired_tools_are_absent_from_module_and_mcp_registry():
    import novus_mcp as M

    assert not hasattr(M, "_WORKFLOW_DISABLED")
    for name in RETIRED_TOOLS:
        assert not hasattr(M, name), name
        with pytest.raises(AttributeError):
            getattr(M, name)
        with pytest.raises(AttributeError):
            getattr(M, name)("p", "t", [])  # never callable, never in the module
    registered = {tool.name for tool in asyncio.run(M.mcp.list_tools())}
    assert registered == ACTIVE_TOOLS
    assert not (registered & set(RETIRED_TOOLS))


def test_no_product_source_imports_orchestrator():
    offenders = []
    for name in PRODUCT_FILES:
        path = ROOT / name
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "orchestrator" or alias.name.startswith("orchestrator."):
                        offenders.append((name, node.lineno, alias.name))
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module == "orchestrator" or module.startswith("orchestrator."):
                    offenders.append((name, node.lineno, module))
    assert offenders == []


def test_pyproject_does_not_package_orchestrator():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"orchestrator"' not in pyproject and "'orchestrator'" not in pyproject
    module_list = pyproject.split("py-modules = [", 1)[1].split("]", 1)[0]
    assert "orchestrator" not in module_list


def test_retired_tool_calls_fail_instead_of_running():
    import novus_mcp as M

    with pytest.raises(AttributeError):
        asyncio.run(M.register_plan("p", "t", []))
    with pytest.raises(AttributeError):
        asyncio.run(M.update_subtask("ticket", status="done"))
    with pytest.raises(AttributeError):
        asyncio.run(M.plan_status("p"))
