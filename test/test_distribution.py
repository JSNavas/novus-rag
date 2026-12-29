"""Phase 9 distribution checks: real sdist/wheel build, contents and clean install.

The build is offline and hermetic: artifacts are created under pytest's temporary
directory, the wheel is extracted to an isolated directory and every installed
check runs from a temporary working directory with isolated HOME/NOVUS_HOME and
the installed wheel first on sys.path (never the checkout).

Technical search limitation: the clean install has no real indexed corpus, so
the offline check exercises the bundled contract tool, a controlled CACHE_MISS
for an unknown context id, and list_indexed_projects against a controlled empty
database. Full search_novus_knowledge over a real index is covered elsewhere.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path, PurePosixPath

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
EXPECTED_VERSION = "11.9.253"
EXPECTED_SKILL_VERSION = "1.2.1"
SKILL_REFERENCES = (
    "queries",
    "literal",
    "gaps",
    "freshness",
    "evidence",
    "review",
    "multi",
    "memory",
    "packaging",
    "installation",
    "client-brief",
)
SKILL_MARKDOWN = {
    "SKILL.md",
    *(f"references/{name}.md" for name in SKILL_REFERENCES),
}
SKILL_LINK_RE = re.compile(r"\]\((references/[^)]+)\)")


def _is_orchestrator_module(name: str) -> bool:
    parts = PurePosixPath(name).parts
    if any(part == "orchestrator" for part in parts[:-1]):
        return True
    return parts[-1] in {"orchestrator.py", "orchestrator.pyc", "orchestrator.so"}


def _skill_tree_bytes(root: Path) -> dict[str, bytes]:
    """Exact bytes of every skill markdown file under ``root``."""
    tree = {}
    for rel in sorted(SKILL_MARKDOWN):
        path = root.joinpath(*rel.split("/"))
        assert path.is_file(), f"missing skill file: {path}"
        tree[rel] = path.read_bytes()
    return tree


@pytest.fixture(scope="module")
def dist_artifacts(tmp_path_factory):
    """Build the real sdist and wheel offline into a temporary directory."""
    out = tmp_path_factory.mktemp("dist")
    uv = shutil.which("uv")
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "PYTHONHOME"}}
    if uv:
        cmd = [uv, "build", "--offline", "--out-dir", str(out)]
        env["UV_OFFLINE"] = "1"
    else:
        cmd = [sys.executable, "-m", "build", "--no-isolation", "--outdir", str(out)]
    proc = subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert proc.returncode == 0, (
        f"offline build failed ({' '.join(cmd)}):\n{proc.stdout}\n{proc.stderr}"
    )
    sdists = sorted(out.glob("*.tar.gz"))
    wheels = sorted(out.glob("*.whl"))
    assert len(sdists) == 1, f"expected one sdist, got {sdists}"
    assert len(wheels) == 1, f"expected one wheel, got {wheels}"
    return sdists[0], wheels[0]


@pytest.fixture(scope="module")
def installed_wheel(dist_artifacts, tmp_path_factory):
    """Extract the freshly built wheel into an isolated temporary site directory."""
    _sdist, wheel = dist_artifacts
    site = tmp_path_factory.mktemp("installed-wheel")
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(site)
    return site


def _run_installed(site: Path, tmp_path: Path, code: str, *, lang: str = "en"):
    home = tmp_path / "home"
    novus_home = tmp_path / "novus-home"
    home.mkdir(exist_ok=True)
    novus_home.mkdir(exist_ok=True)
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("NOVUS_")
        and k not in {"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"}
    }
    env.update(
        {
            "HOME": str(home),
            "NOVUS_HOME": str(novus_home),
            "NOVUS_CONTEXT_CACHE_DIR": str(tmp_path / "context-cache"),
            "NOVUS_RAG_DB": str(tmp_path / "db"),
            "NOVUS_OUTPUT_LANGUAGE": lang,
            "NOVUS_NO_EXTRAS": "1",
            "NOVUS_TEST_TMP": str(tmp_path),
            "NOVUS_TEST_SITE": str(site),
            "PYTHONNOUSERSITE": "1",
        }
    )
    script = (
        "import os, sys\n"
        "from pathlib import Path\n"
        f"sys.path.insert(0, {str(site)!r})\n" + code
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-c", script],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert proc.returncode == 0, (
        f"installed check failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return proc


def test_pyproject_version_is_unchanged():
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["name"] == "novus-rag"
    assert data["project"]["version"] == EXPECTED_VERSION
    assert data["project"]["scripts"]["novus-rag"] == "novus_cli:main"


def test_sdist_and_wheel_contents_version_and_entry_point(dist_artifacts):
    sdist, wheel = dist_artifacts
    assert sdist.name == f"novus_rag-{EXPECTED_VERSION}.tar.gz"
    assert wheel.name == f"novus_rag-{EXPECTED_VERSION}-py3-none-any.whl"

    with tarfile.open(sdist, "r:gz") as archive:
        sdist_names = [m.name for m in archive.getmembers() if m.isfile()]
        prefix = f"novus_rag-{EXPECTED_VERSION}/"
        relative = {name[len(prefix):] for name in sdist_names if name.startswith(prefix)}
        assert "skills/novus-rag/SKILL.md" in relative
        assert "skills/novus-rag/__init__.py" in relative
        sdist_skill_docs = {
            name.split("skills/novus-rag/", 1)[1]
            for name in relative
            if name.startswith("skills/novus-rag/") and name.endswith(".md")
        }
        assert sdist_skill_docs == SKILL_MARKDOWN
        assert len(sdist_skill_docs) == 12
        assert not any(_is_orchestrator_module(name) for name in relative)
        sdist_bytes = {
            rel: archive.extractfile(f"{prefix}skills/novus-rag/{rel}").read()
            for rel in SKILL_MARKDOWN
        }
        checkout_bytes = _skill_tree_bytes(REPO_ROOT / "skills" / "novus-rag")
        assert sdist_bytes == checkout_bytes
        setup_member = archive.extractfile(f"{prefix}setup.py")
        assert setup_member is not None
        setup_text = setup_member.read().decode("utf-8").lower()
        assert "postinstall" not in setup_text
        assert "install_skill" not in setup_text

    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        assert "novus_rag_skill/SKILL.md" in names
        assert "novus_rag_skill/__init__.py" in names
        wheel_skill_docs = {
            name.split("novus_rag_skill/", 1)[1]
            for name in names
            if name.startswith("novus_rag_skill/") and name.endswith(".md")
        }
        assert wheel_skill_docs == SKILL_MARKDOWN
        assert len(wheel_skill_docs) == 12
        wheel_bytes = {
            rel: archive.read(f"novus_rag_skill/{rel}") for rel in SKILL_MARKDOWN
        }
        assert wheel_bytes == checkout_bytes
        assert not any(_is_orchestrator_module(name) for name in names)

        dist_info = f"novus_rag-{EXPECTED_VERSION}.dist-info"
        metadata = archive.read(f"{dist_info}/METADATA").decode("utf-8")
        assert f"Version: {EXPECTED_VERSION}" in metadata
        assert "Name: novus-rag" in metadata
        entry_points = archive.read(f"{dist_info}/entry_points.txt").decode("utf-8")
        entries = [line.strip() for line in entry_points.splitlines() if line.strip()]
        assert entries == ["[console_scripts]", "novus-rag = novus_cli:main"]
        assert "postinstall" not in entry_points.lower()
        top_level = archive.read(f"{dist_info}/top_level.txt").decode("utf-8").split()
        assert "orchestrator" not in top_level
        assert {"novus_cli", "novus_mcp", "novus_skill", "novus_rag_skill"} <= set(top_level)


def test_clean_install_imports_skill_setup_and_config(installed_wheel, tmp_path):
    site = installed_wheel
    _run_installed(
        site,
        tmp_path,
        """
import asyncio
import json
import tomllib
import novus_cli
import novus_config as cfg
import novus_context_cache as cc
import novus_mcp
import novus_setup
import novus_skill

site = Path(os.environ["NOVUS_TEST_SITE"]).resolve()
tmp = Path(os.environ["NOVUS_TEST_TMP"]).resolve()
for module in (novus_cli, cfg, cc, novus_mcp, novus_setup, novus_skill):
    assert Path(module.__file__).resolve().is_relative_to(site), (
        module.__name__, module.__file__)

# MCP instructions: minimal, neutral, versioned, pointing to novus_rag_contract().
instructions = novus_mcp.mcp.instructions
assert instructions and len(instructions) <= 700
assert "NOVUS RAG" in instructions
assert "novus_rag_contract()" in instructions
assert novus_skill.skill_version() in instructions

# Skill resources come from the installed wheel package, not the checkout.
root = Path(str(novus_skill.skill_root())).resolve()
assert root == (site / "novus_rag_skill").resolve(), root
assert (root / "SKILL.md").is_file()
assert novus_skill.skill_version() == "1.2.1"
full = novus_skill.contract_text("all", "es")
english = novus_skill.contract_text("all", "en")
# The user-facing ES language never rewrites the English technical contract.
assert full == english
assert full.startswith("NOVUS RAG 1.2.1")
assert novus_skill.contract_text("client-brief", "es") == novus_skill.contract_text(
    "client-brief", "en")
try:
    novus_skill.contract_text("all", "fr")
except ValueError:
    pass
else:
    raise AssertionError("unsupported contract language must raise ValueError")
assert all(f"## {name}" in full for name in novus_skill.SECTIONS)
assert novus_skill.version_outdated("0.0.1") is True
assert novus_skill.version_outdated(novus_skill.skill_version()) is False

# Local context cache: basic functions and unknown-id CACHE_MISS.
assert cc.estimate_tokens("") == 0
assert cc.estimate_tokens("abcd") == 1
assert Path(cc.cache_dir()).resolve() == (tmp / "context-cache").resolve()
miss = cc.get_context("ctx_" + "0" * 64, {})
assert miss["status"] == "CACHE_MISS" and miss["reason"] == "UNKNOWN_CONTEXT"

# inspect_skill / install_skill against a temporary destination.
dest = tmp / "installed-skill"
source = novus_skill.skill_root()
assert novus_setup.inspect_skill(dest, source)["status"] == "missing"
installed = novus_setup.install_skill(dest, source)
assert installed["status"] == "installed"
assert installed["version"] == "1.2.1"
expected_files = {"SKILL.md"} | {
    f"references/{name}.md" for name in (
        "queries", "literal", "gaps", "freshness", "evidence", "review",
        "multi", "memory", "packaging", "installation", "client-brief")
}
actual_files = {
    p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()
}
assert actual_files == expected_files, actual_files
inspected = novus_setup.inspect_skill(dest, source)
assert inspected["status"] == "unchanged" and inspected["version"] == "1.2.1"
assert novus_setup.install_skill(dest, source)["status"] == "unchanged"
# Simulated customization in its own copy: ``dest`` must stay pristine for the
# byte-exact checkout/wheel/install parity asserted after this script.
custom_dest = tmp / "custom-skill"
assert novus_setup.install_skill(custom_dest, source)["status"] == "installed"
(custom_dest / "SKILL.md").write_text("---\\nname: novus-rag\\nmetadata:\\n  version: '9.9.9'\\n---\\ncustom\\n", encoding="utf-8")
assert novus_setup.inspect_skill(custom_dest, source)["status"] == "custom"

# Config defaults/template: reading Engram is off, conventions rules supported.
cfg.load_state.cache_clear()
assert cfg.DEFAULTS["memory"] == {"enabled": False}
assert cfg.memory_enabled() is False
assert "[memory]\\nenabled = false" in novus_cli._TEMPLATE
assert "[conventions]" in novus_cli._TEMPLATE
assert callable(cfg.conventions_rules)
for legacy in ("[workflow]", "[executors]"):
    assert legacy not in novus_cli._TEMPLATE
assert Path(cfg.USER_CONFIG).resolve().is_relative_to(tmp), cfg.USER_CONFIG
novus_setup.assistant(interactivo=False, salida=lambda *a: None)
config_text = Path(cfg.USER_CONFIG).read_text(encoding="utf-8")
config_data = tomllib.loads(config_text)
assert config_data.get("memory", {}).get("enabled", False) is False
assert "workflow" not in config_data and "executors" not in config_data
assert "[workflow]" not in config_text and "[executors]" not in config_text
cfg.load_state.cache_clear()
assert cfg.ignored_legacy_sections() == []

# Importing the package or config never installs the skill or starts the MCP.
client_home = Path(os.environ["HOME"])
for rel in (".claude/skills/novus-rag", ".agents/skills/novus-rag",
            ".config/opencode/skills/novus-rag"):
    assert not (client_home / rel).exists()
""",
        lang="en",
    )

    # Byte-exact parity: checkout == wheel == real install_skill copy in tmp_path.
    dest = tmp_path / "installed-skill"
    checkout_tree = _skill_tree_bytes(REPO_ROOT / "skills" / "novus-rag")
    assert _skill_tree_bytes(site / "novus_rag_skill") == checkout_tree
    assert _skill_tree_bytes(dest) == checkout_tree

    # Every link of the installed guide resolves to an installed file.
    skill_text = (dest / "SKILL.md").read_text(encoding="utf-8")
    links = SKILL_LINK_RE.findall(skill_text)
    expected_links = {
        f"references/{name}.md" for name in SKILL_REFERENCES
    }
    assert len(links) == len(expected_links), links
    assert set(links) == expected_links
    assert not any(link.endswith(".es.md") for link in links)
    for link in links:
        assert (dest / link).is_file(), link

    mcp_source = (site / "novus_mcp.py").read_text(encoding="utf-8")
    assert "install_skill" not in mcp_source
    assert "postinstall" not in mcp_source.lower()


def test_clean_install_contract_default_overview(installed_wheel, tmp_path):
    site = installed_wheel
    _run_installed(
        site,
        tmp_path,
        """
import novus_skill

assert novus_skill.contract_text() == novus_skill.contract_text("overview")
assert novus_skill.contract_text().startswith("NOVUS RAG 1.2.1")
assert "Query the indexed map with NOVUS RAG" in novus_skill.contract_text()
""",
        lang="en",
    )


def test_installed_cli_entry_point_skill_install(installed_wheel, tmp_path):
    site = installed_wheel
    _run_installed(
        site,
        tmp_path,
        """
import contextlib
import importlib.metadata as metadata
import io
import novus_cli

site = Path(os.environ["NOVUS_TEST_SITE"]).resolve()
tmp = Path(os.environ["NOVUS_TEST_TMP"]).resolve()
assert Path(novus_cli.__file__).resolve().is_relative_to(site)

dist = metadata.distribution("novus-rag")
assert dist.version == "11.9.253", dist.version
entries = [
    (ep.name, ep.value)
    for ep in dist.entry_points
    if ep.group == "console_scripts" and ep.name == "novus-rag"
]
assert entries == [("novus-rag", "novus_cli:main")], entries

dest = tmp / "cli-skill"
out = io.StringIO()
with contextlib.redirect_stdout(out):
    rc = novus_cli.main(["skill", "install", "--to", str(dest)])
assert rc == 0, (rc, out.getvalue())
assert (dest / "SKILL.md").is_file()
assert len(list((dest / "references").glob("*.md"))) == 11
assert not (dest / "novus-rag").exists()
out2 = io.StringIO()
with contextlib.redirect_stdout(out2):
    rc2 = novus_cli.main(["skill", "install", "--to", str(dest)])
assert rc2 == 0
""",
        lang="en",
    )


def test_installed_client_installs_skill_respects_custom_and_falls_back(
    installed_wheel, tmp_path
):
    site = installed_wheel
    _run_installed(
        site,
        tmp_path,
        """
import contextlib
import io
import novus_cli
import novus_config as cfg

tmp = Path(os.environ["NOVUS_TEST_TMP"]).resolve()
client_home = tmp / "client-home"
client_home.mkdir()
account_home = tmp / "account-home"
account_home.mkdir()
cfg.account_home = lambda: str(account_home)

markers = {}
for name in ("AGENTS.md", "CLAUDE.md", ".cursorrules"):
    marker = client_home / name
    marker.write_text(f"keep {name}\\n", encoding="utf-8")
    markers[name] = marker.read_bytes()
personal = client_home / "personal-skill" / "SKILL.md"
personal.parent.mkdir(parents=True, exist_ok=True)
personal.write_text("# personal\\n", encoding="utf-8")

def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = novus_cli.main(argv)
    return rc, out.getvalue(), err.getvalue()

# Compatible client: installs the skill by default.
rc, out, _err = run(["mcp-config", "claude", "--home", str(client_home)])
assert rc == 0
assert "state=installed" in out, out
dest = client_home / ".claude" / "skills" / "novus-rag"
assert (dest / "SKILL.md").is_file()
refs = sorted(p.name for p in (dest / "references").glob("*.md"))
assert len(refs) == 11
assert "client-brief.md" in refs
assert not any(name.endswith(".es.md") for name in refs)
for name, content in markers.items():
    assert (client_home / name).read_bytes() == content
assert personal.read_text(encoding="utf-8") == "# personal\\n"

# Idempotent second run.
rc, out, _err = run(["mcp-config", "claude", "--home", str(client_home)])
assert rc == 0 and "state=unchanged" in out, out

# A customized skill is reported as custom and never overwritten.
(dest / "SKILL.md").write_text(
    "---\\nname: novus-rag\\nmetadata:\\n  version: '9.9.9'\\n---\\nmine\\n",
    encoding="utf-8",
)
custom_tree = {
    p.relative_to(dest).as_posix(): p.read_bytes()
    for p in sorted(dest.rglob("*")) if p.is_file()
}
rc, out, _err = run(["mcp-config", "claude", "--home", str(client_home)])
assert rc == 0 and "state=custom" in out, out
assert {
    p.relative_to(dest).as_posix(): p.read_bytes()
    for p in sorted(dest.rglob("*")) if p.is_file()
} == custom_tree
for name, content in markers.items():
    assert (client_home / name).read_bytes() == content
assert personal.read_text(encoding="utf-8") == "# personal\\n"

# Client without skill support keeps the novus_rag_contract() fallback notice.
import json
rc, out, err = run(["mcp-config", "cursor", "--home", str(client_home)])
assert rc == 0
assert "novus_rag_contract" in err, err
repo_dir = os.path.dirname(os.path.abspath(novus_cli.__file__))
expected = {
    "mcpServers": {
        "novus-rag": {
            "command": cfg.python_exe(),
            "args": ["-u", os.path.join(repo_dir, "novus_mcp.py")],
            "env": {"HOME": str(account_home)},
        }
    }
}
assert json.loads(out) == expected, out
assert not (client_home / ".cursor").exists()
""",
        lang="en",
    )


def test_installed_technical_search_without_network(installed_wheel, tmp_path):
    site = installed_wheel
    _run_installed(
        site,
        tmp_path,
        """
import asyncio
import json
import novus_context_cache as cc
import novus_mcp as M

tmp = Path(os.environ["NOVUS_TEST_TMP"]).resolve()
cache = Path(cc.cache_dir()).resolve()
assert cache == (tmp / "context-cache").resolve()

def boom(*args, **kwargs):
    raise AssertionError("external work must not be called")

# Sentinels: no model, embeddings, index read or subprocess during cache miss.
original_table = M._get_table
M.llm.complete = boom
M.get_embedding_async = boom
M.get_all_scores = boom
M.subprocess.run = boom
M._get_table = boom

full = asyncio.run(M.novus_rag_contract("all"))
assert full.startswith("NOVUS RAG 1.2.1")
assert "## memory" in full and "## installation" in full

miss = json.loads(asyncio.run(M.get_cached_context("ctx_" + "0" * 64)))
assert miss["status"] == "CACHE_MISS"
assert miss["reason"] == "UNKNOWN_CONTEXT"
assert miss["context_id"] == "ctx_" + "0" * 64

# Controlled empty index: the documented empty state, without network.
M._get_table = original_table
listed = asyncio.run(M.list_indexed_projects())
assert "No projects indexed yet" in listed, listed
assert not (tmp / "context-cache").exists() or not any(
    (tmp / "context-cache").iterdir()
)
""",
        lang="en",
    )


def test_installed_technical_search_default_contract_overview(
    installed_wheel, tmp_path
):
    site = installed_wheel
    _run_installed(
        site,
        tmp_path,
        """
import asyncio
import novus_mcp as M

contract = asyncio.run(M.novus_rag_contract())
assert contract.startswith("NOVUS RAG 1.2.1")
assert "Query the indexed map with NOVUS RAG" in contract
assert "## memory" not in contract
""",
        lang="en",
    )
