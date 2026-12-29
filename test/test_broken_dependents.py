"""A change that breaks files it did not touch blocks the review."""
import os
import shutil
import subprocess

import pytest

import novus_mcp


@pytest.fixture
def project(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "package.json").write_text("{}")
    (tmp_path / "tsconfig.json").write_text('{"compilerOptions": {"strict": true}, "include": ["src"]}')
    (tmp_path / "src/order.ts").write_text("export class Order { isPaid!: boolean; }\n")
    (tmp_path / "src/service.ts").write_text(
        "import { Order } from './order';\nexport const paid = (o: Order) => o.isPaid;\nexport const old: number = 'x';\n")
    (tmp_path / "src/other.ts").write_text("export const n: number = 'old error';\n")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    return tmp_path


def _fake_tsc(project, output):
    """A stand-in compiler: records the files it was given and prints `output`."""
    path = project / "node_modules/.bin/tsc"
    path.parent.mkdir(parents=True)
    path.write_text(f"#!/bin/sh\ncat \"$2\" > '{project}/asked.json'\ncat <<'EOF'\n{output}\nEOF\nexit 2\n")
    path.chmod(0o755)


OLD = {"src/order.ts": "export class Order { isPaid!: boolean; }\n"}
NEW = {"src/order.ts": "export class Order { isSettled!: boolean; }\n"}


def test_only_errors_that_name_what_the_change_removed_count(project):
    _fake_tsc(project, "src/service.ts(2,42): error TS2339: Property 'isPaid' does not exist on type 'Order'.\n"
                       "src/service.ts(3,14): error TS2322: Type 'string' is not assignable to type 'number'.")
    found = novus_mcp.broken_dependents(OLD, NEW, str(project))
    assert len(found) == 1 and found[0].startswith("- ❌ `src/service.ts:2`") and "isPaid" in found[0]
    asked = (project / "asked.json").read_text()
    assert "service.ts" in asked and "other.ts" not in asked
    assert not [f for f in os.listdir(project / "node_modules") if f.startswith(".novus-verify-")]


def test_nothing_removed_does_not_run_the_compiler(project):
    _fake_tsc(project, "src/service.ts(2,42): error TS2339: Property 'isPaid' does not exist on type 'Order'.")
    assert novus_mcp.broken_dependents(OLD, {"src/order.ts": OLD["src/order.ts"] + "// note\n"}, str(project)) == []
    assert not (project / "asked.json").exists()


def test_without_a_compiler_it_says_nothing(project, monkeypatch):
    monkeypatch.setattr(novus_mcp, "_tsc_global_es_typescript", lambda *_: False)
    assert novus_mcp.broken_dependents(OLD, NEW, str(project)) == []


@pytest.mark.skipif(not shutil.which("git"), reason="git")
def test_a_caller_fixed_in_the_same_change_is_left_to_its_own_check(project):
    _fake_tsc(project, "")
    new = {**NEW, "src/service.ts": "import { Order } from './order';\nexport const paid = (o: Order) => o.isSettled;\n"}
    assert novus_mcp.broken_dependents(OLD, new, str(project)) == []
    assert not (project / "asked.json").exists()
