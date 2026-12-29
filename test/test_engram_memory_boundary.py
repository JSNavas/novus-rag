"""Memory belongs to Engram: Novus Rag never writes to it, runs it or exposes its own memory tools.

Hermetic: temp dirs only, no real index, no Engram install and no network.
"""
from __future__ import annotations

import asyncio
import io
import re
import tomllib
from pathlib import Path

import novus_cli
import novus_config
import novus_mcp as M
import task_resolver

ROOT = Path(__file__).resolve().parents[1]


def _packaged_python_files() -> list[Path]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    tool = data["tool"]["setuptools"]
    files = [ROOT / f"{name}.py" for name in tool["py-modules"]]
    for package in tool.get("packages", []):
        files.extend(sorted((ROOT / package).rglob("*.py")))
    return [path for path in files if path.is_file()]


def test_packaged_modules_never_run_or_write_engram():
    offenders = []
    patterns = (
        re.compile(r"\bimport\s+novus_memory\b"),
        re.compile(r"\bfrom\s+novus_memory\b"),
        re.compile(r'"engram"', re.IGNORECASE),
        re.compile(r"\b_run_engram\b"),
        re.compile(r"\bENGRAM_BIN\b"),
    )
    for path in _packaged_python_files():
        text = path.read_text(encoding="utf-8")
        for rx in patterns:
            if rx.search(text):
                offenders.append(f"{path.relative_to(ROOT)}: {rx.pattern}")
    assert offenders == []
    # One module reads it, through a read-only connection and without any write statement.
    readers = [p.name for p in _packaged_python_files() if "engram.db" in p.read_text(encoding="utf-8")]
    assert readers == ["novus_engram.py"]
    reader = (ROOT / "novus_engram.py").read_text(encoding="utf-8")
    assert "?mode=ro" in reader and reader.count("sqlite3.connect(") == 1
    assert not re.search(r"\b(INSERT|UPDATE \w+ SET|DELETE FROM|CREATE TABLE|DROP)\b", reader)
    assert not (ROOT / "novus_memory.py").exists()
    assert not (ROOT / "memory.py").exists()


def _run_cli(monkeypatch, capsys, args, stdin=""):
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    rc = novus_cli.main(["memory", *args])
    return rc, capsys.readouterr().out


def test_hidden_memory_hook_commands_are_silent_and_exit_zero(monkeypatch, capsys):
    monkeypatch.setattr(novus_config, "output_language", lambda: "en")
    for args, stdin in ((["push-state"], "{\"task\": \"x\"}\n"), (["close-merged"], "")):
        rc, out = _run_cli(monkeypatch, capsys, args, stdin)
        assert rc == 0
        assert out == ""


def test_memory_compat_message_is_one_line_and_never_writes(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    for lang, needle in (("en", "Engram"), ("es", "Engram")):
        monkeypatch.setattr(novus_config, "output_language", lambda lang=lang: lang)
        for args, expected in (([], 0), (["show"], 0), (["add", "algo"], 2),
                               (["done", "algo"], 2), (["forget", "algo"], 2)):
            rc, out = _run_cli(monkeypatch, capsys, args)
            assert rc == expected
            lines = [line for line in out.splitlines() if line.strip()]
            assert len(lines) == 1, out
            assert needle in lines[0]
            assert "`engram`" in lines[0] or "MCP" in lines[0]
    assert not any((tmp_path / "home").rglob("*.db")) if (tmp_path / "home").exists() else True


class _Query:
    def __init__(self, rows):
        self._rows = rows

    def where(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def select(self, *_a, **_k):
        return self

    def list_to(self):
        return list(self._rows)

    to_list = list_to


class _FakeTable:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return _Query(self._rows)


def test_conventions_rules_win_over_the_measured_pattern(monkeypatch, tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    (project / ".novus-rag.toml").write_text(
        '[conventions]\nrules = "lang=en; case=camelCase; verb.delete=remove"\n',
        encoding="utf-8")
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("NOVUS_WORKSPACE", "")
    novus_config.load_state.cache_clear()

    rows = []
    for i, name in enumerate((
            "crearUsuario", "editarUsuario", "eliminarUsuario", "obtenerUsuario",
            "crearPedido", "editarPedido", "eliminarPedido", "obtenerPedido",
            "crearFactura", "editarFactura")):
        rows.append({
            "path": f"src/servicio{i}.ts", "type": "contract",
            "text": f"CONTRACT: Method {name}(id) -> void in Servicio [src/servicio{i}.ts]",
            "branch": "main", "indexed_at": "2026-01-01T00:00:00Z",
        })
        rows.append({
            "path": f"src/servicio{i}.ts", "type": "code",
            "text": "export const base = 1;\n", "branch": "main",
            "indexed_at": "2026-01-01T00:00:00Z",
        })
    task_resolver._CACHE.clear()
    findings = task_resolver.revisar(
        _FakeTable(rows), "proj",
        {"src/nuevo.ts": "export function borrarCuenta(id: string) { return id; }\n"},
        project_dir=str(project))
    task_resolver._CACHE.clear()
    text = "\n".join(findings)
    assert "src/nuevo.ts:1" in text
    assert "remove" in text.lower()


def test_mcp_tool_list_has_no_memory_tools():
    registered = {tool.name for tool in asyncio.run(M.mcp.list_tools())}
    for retired in ("remember", "forget", "project_memory"):
        assert retired not in registered
        assert not hasattr(M, retired)
