"""review_change must detect project conventions and custom rules regardless of the git flow.

Integration tests use an isolated temporary git repository, a real `.novus.toml`
with a blocking and a warning custom rule, and a controlled index state for the
project conventions. Only the index table double, the compiler verifier and
telemetry/probes are replaced; `task_resolver.revisar`, `novus_mcp._changed_lines`
and `novus_mcp.review_change` run for real.
"""
from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

import pytest

import novus_config
import novus_mcp as M

NOVUS_TOML = """\
[review]

[[review.rules]]
id = "bloquea-marca"
pattern = "PROHIBIDO_BLOCK"
message = "marca prohibida por el proyecto"
level = "block"
files = "src/*"

[[review.rules]]
id = "avisa-marca"
pattern = "AVISO_WARN"
message = "marca que conviene revisar"
level = "warn"
files = "src/*"
"""

OFFENDER = (
    "export const valor: any = 1;\n"                         # line 1: any
    "console.log(\"debug\");\n"                              # line 2: console.*
    "export function borrarUsuario(id: string) { return id; }\n"  # line 3: naming
    "export const bloque = \"PROHIBIDO_BLOCK\";\n"           # line 4: custom block
    "export const aviso = \"AVISO_WARN\";\n"                 # line 5: custom warn
    "export const fin = 1;\n"                                # line 6: clean
)

CLEAN = "export const limpio = 2;\nthis.logger.info(\"limpio\");\n"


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

    def __getattr__(self, name):
        if name == "to_list":
            return self.list_to
        raise AttributeError(name)


class _FakeTable:
    """Just enough of the LanceDB table for task_resolver.load_state."""

    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return _Query(self._rows)


def _index_rows() -> list[dict]:
    branch = "main"
    stamp = "2026-01-01T00:00:00Z"
    rows: list[dict] = []

    code_files = (
        "src/uno.ts", "src/dos.ts", "src/tres.ts", "src/cuatro.ts",
        "src/limpio.ts", "src/infractor.ts", "src/viejo.ts",
        "src/ajeno.ts", "src/otro.ts",
    )
    for path in code_files:
        rows.append({
            "path": path,
            "type": "code",
            "text": "export const base = 1;\nthis.logger.info('base');\n",
            "branch": branch,
            "indexed_at": stamp,
        })

    # 10 Spanish, verb-first, camelCase methods: measured pattern is
    # lang=es, order=first, case=camelCase and delete -> `eliminar`.
    method_names = (
        "crearUsuario", "editarUsuario", "eliminarUsuario", "obtenerUsuario",
        "crearPedido", "editarPedido", "eliminarPedido", "obtenerPedido",
        "crearFactura", "editarFactura",
    )
    for i, name in enumerate(method_names):
        rows.append({
            "path": f"src/servicio{i}.ts",
            "type": "contract",
            "text": f"CONTRACT: Method {name}(id) -> void in Servicio [src/servicio{i}.ts]",
            "branch": branch,
            "indexed_at": stamp,
        })
    return rows


@pytest.fixture
def env(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    monkeypatch.setenv("NOVUS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(novus_config, "output_language", lambda: "es")
    novus_config.load_state.cache_clear()

    import novus_probes as P
    import qa_review
    import task_resolver

    def git(*args):
        import subprocess
        return subprocess.run(
            ["git", *args], cwd=workspace, check=True,
            capture_output=True, text=True,
        )

    git("init", "-q")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")

    (workspace / ".novus.toml").write_text(NOVUS_TOML, encoding="utf-8")

    table = _FakeTable(_index_rows())
    monkeypatch.setattr(M, "_get_table", lambda: table)
    monkeypatch.setattr(M, "_record_telemetry", lambda *_a, **_k: None)
    monkeypatch.setattr(P, "PROBES_ROOT", str(tmp_path / "probes"))

    async def verify_ok(path, *_a, **_k):
        return "[VERIFY_OK]"

    monkeypatch.setattr(M, "verify_file", verify_ok)
    task_resolver._CACHE.clear()

    def write(rel: str, content: str):
        target = workspace / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    def commit(message: str):
        git("add", "-A")
        git("commit", "-q", "-m", message)

    yield SimpleNamespace(
        tmp=tmp_path, workspace=workspace, git=git, write=write, commit=commit,
        task_resolver=task_resolver, qa_review=qa_review, M=M,
    )
    task_resolver._CACHE.clear()


def _assert_offender_findings(out: str, rel: str):
    for line_no, needle in (
        (1, "any"),
        (2, "console"),
        (3, "borrarUsuario"),
        (4, "bloquea-marca"),
        (5, "avisa-marca"),
    ):
        assert f"`{rel}:{line_no}`" in out, (rel, line_no, out)
        assert needle in out, (rel, line_no, needle, out)
    assert "- ❌" in out and "bloquea-marca" in out
    assert "- ⚠️" in out and "avisa-marca" in out
    assert "Sin hallazgos" not in out


@pytest.mark.parametrize("flow", ["unstaged", "staged", "new"])
def test_conventions_and_custom_rules_detected_in_every_flow(env, flow):
    env.write("src/limpio.ts", CLEAN)
    env.write("src/infractor.ts", "export const infractor = 0;\n")
    env.write("src/otro.ts", "export const otro = 0;\n")
    env.commit("base")

    if flow == "unstaged":
        rel = "src/infractor.ts"
        env.write(rel, OFFENDER)
    elif flow == "staged":
        rel = "src/infractor.ts"
        env.write(rel, OFFENDER)
        env.git("add", rel)
    else:
        rel = "src/nuevo.ts"
        env.write(rel, OFFENDER)

    out = asyncio.run(M.review_change([rel], project="proj", root=str(env.workspace)))
    _assert_offender_findings(out, rel)

    # A clean change in the same flow must not produce findings.
    clean_rel = "src/limpio.ts"
    env.write(clean_rel, CLEAN + "export const extra = 1;\n")
    if flow == "staged":
        env.git("add", clean_rel)
    clean_out = asyncio.run(M.review_change([clean_rel], project="proj", root=str(env.workspace)))
    assert "Sin hallazgos" in clean_out
    assert "`src/limpio.ts:" not in clean_out


def test_old_foreign_violations_are_excluded(env):
    old = (
        "export const legado: any = 1;\n"
        "console.log(\"viejo\");\n"
        "export const bloque = \"PROHIBIDO_BLOCK\";\n"
        "export const base = 1;\n"
    )
    env.write("src/viejo.ts", old)
    env.write("src/ajeno.ts", "export const ajeno: any = 1;\n")
    env.write("src/otro.ts", "export const otro = 0;\n")
    env.commit("base")

    # Same file: old lines 1-3 stay untouched; only new line 5 is an offender.
    env.write(
        "src/viejo.ts",
        old + "console.warn(\"nuevo\");\n" + "export const final = 1;\n",
    )
    out = asyncio.run(M.review_change(["src/viejo.ts"], project="proj", root=str(env.workspace)))
    assert "`src/viejo.ts:5`" in out and "console" in out, out
    for old_line in (1, 2, 3):
        assert f"`src/viejo.ts:{old_line}`" not in out, (old_line, out)
    assert "bloquea-marca" not in out, out

    # Untouched old file: its committed violation is not part of this change.
    untouched = asyncio.run(
        M.review_change(["src/ajeno.ts"], project="proj", root=str(env.workspace))
    )
    assert "Sin hallazgos" in untouched, untouched
    assert "`src/ajeno.ts:1`" not in untouched, untouched


def test_pre_push_multiple_commits_detects_penultimate_violation(env):
    env.write("src/infractor.ts", "export const infractor = 0;\n")
    env.write("src/otro.ts", "export const otro = 0;\n")
    env.commit("base")

    # Penultimate commit introduces the violation in src/infractor.ts.
    env.write("src/infractor.ts", OFFENDER)
    env.commit("penultimo: introduce infracciones")

    # Last commit modifies only another file.
    env.write("src/otro.ts", "export const otro = 2;\n")
    env.commit("ultimo: toca otro fichero")

    out = asyncio.run(
        M.review_change(["src/infractor.ts"], project="proj", root=str(env.workspace))
    )
    expected = [
        "`src/infractor.ts:1`",
        "`src/infractor.ts:2`",
        "`src/infractor.ts:3`",
        "`src/infractor.ts:4`",
        "`src/infractor.ts:5`",
        "bloquea-marca",
        "avisa-marca",
    ]
    missing = [item for item in expected if item not in out]
    assert not missing, (
        "HUECO: review_change no detecta convenciones/reglas propias de un commit "
        "anterior al último cuando la última modificación fue en otro fichero. "
        f"Faltan {missing} en la salida:\n{out}\n"
        "Reproducción: repo git temporal con commit base limpio; commit 2 escribe "
        "OFFENDER (any, console.*, borrarUsuario, PROHIBIDO_BLOCK, AVISO_WARN) en "
        "src/infractor.ts; commit 3 modifica solo src/otro.ts; luego "
        "review_change(['src/infractor.ts']) con el árbol limpio."
    )


def test_upstream_range_covers_same_file_across_commits_without_foreign_debt(env):
    env.write("src/infractor.ts", "export const infractor = 0;\n")
    env.write("src/ajeno.ts", "export const ajeno: any = 1;\n")
    env.write("src/otro.ts", "export const otro = 0;\n")
    env.commit("base")
    env.git("branch", "upstream-base")

    # Penultimate commit introduces the violations in src/infractor.ts.
    env.write("src/infractor.ts", OFFENDER)
    env.commit("penultimo: introduce infracciones")

    # Last commit edits the same file with an innocuous line only.
    env.write("src/infractor.ts", OFFENDER + "export const inocua = 1;\n")
    env.commit("ultimo: linea inocua en el mismo fichero")
    env.git("branch", "--set-upstream-to=upstream-base")

    out = asyncio.run(
        M.review_change(["src/infractor.ts"], project="proj", root=str(env.workspace))
    )
    _assert_offender_findings(out, "src/infractor.ts")
    assert "`src/infractor.ts:7`" not in out, out

    # An untouched file with historical debt outside the upstream range stays clean.
    untouched = asyncio.run(
        M.review_change(["src/ajeno.ts"], project="proj", root=str(env.workspace))
    )
    assert "Sin hallazgos" in untouched, untouched
    assert "`src/ajeno.ts:" not in untouched, untouched
