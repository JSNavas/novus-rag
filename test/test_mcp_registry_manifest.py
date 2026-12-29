"""Offline regression checks for the MCP registry manifest (server.json)."""
import ast
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

from _version import NOVUS_RAG_VERSION

ROOT = Path(__file__).resolve().parent.parent
MCP_NAME_RE = re.compile(r"<!--\s*mcp-name:\s*(\S+)\s*-->")
WORKFLOW = ROOT / ".github" / "workflows" / "publish.yml"
MCP_PUBLISHER_URL = (
    "https://github.com/modelcontextprotocol/registry/releases/download/"
    "v1.8.45/mcp-publisher_linux_amd64.tar.gz"
)
MCP_PUBLISHER_SHA256 = (
    "bc5788bfe84a5766eaed844a17116c12dc4ea1e90d840fa2fa723f7561d05a83"
)


def _project_version() -> str:
    with (ROOT / "pyproject.toml").open("rb") as fh:
        return tomllib.load(fh)["project"]["version"]


def _manifest() -> dict:
    return json.loads((ROOT / "server.json").read_text(encoding="utf-8"))


def _readme_mcp_name() -> str:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    match = MCP_NAME_RE.search(readme)
    assert match is not None, "README.md is missing the mcp-name marker"
    return match.group(1)


def test_manifest_versions_match_project_version():
    version = _project_version()
    manifest = _manifest()
    assert NOVUS_RAG_VERSION == "V" + version
    assert manifest["version"] == version


def test_manifest_package_pypi_version_and_transport():
    version = _project_version()
    packages = _manifest()["packages"]
    assert len(packages) == 1
    package = packages[0]
    assert package["registryType"] == "pypi"
    assert package["identifier"] == "novus-rag"
    assert package["version"] == version
    assert package["transport"] == {"type": "stdio"}


def test_manifest_arguments_start_the_server():
    """What a registry client runs must answer the MCP handshake, not print the help."""
    arguments = [a["value"] for a in _manifest()["packages"][0]["packageArguments"]]
    hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"}}}
    done = subprocess.run([sys.executable, str(ROOT / "novus_cli.py"), *arguments],
                          input=json.dumps(hello) + "\n", capture_output=True, text=True,
                          check=True, timeout=120)
    first = json.loads(done.stdout.splitlines()[0])
    assert first["id"] == 1 and "tools" in first["result"]["capabilities"], done.stderr[-500:]


def test_every_tool_writes_its_four_hints_in_the_source():
    """Directories read the hints from the source, without running it."""
    tree = ast.parse((ROOT / "novus_mcp.py").read_text(encoding="utf-8"))
    tools = [d for f in ast.walk(tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
             for d in f.decorator_list if isinstance(d, ast.Call) and ast.unparse(d.func) == "mcp.tool"]
    assert tools
    for tool in tools:
        hints = {k.arg: k.value for k in tool.keywords[0].value.keywords}
        assert set(hints) == {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}
        assert all(isinstance(v, ast.Constant) for v in hints.values())


def test_manifest_name_matches_readme_mcp_name():
    manifest = _manifest()
    assert manifest["name"] == _readme_mcp_name()
    assert manifest["name"] == "io.github.JSNavas/novus-rag"


def _workflow_text() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def _job_block(name: str) -> str:
    lines = _workflow_text().splitlines()
    header = f"  {name}:"
    try:
        start = lines.index(header)
    except ValueError:
        raise AssertionError(f"publish.yml is missing job {name!r}") from None
    end = len(lines)
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if line.lstrip().startswith("#"):
            continue
        if re.match(r"^(?:  \S|\S)", line):
            end = index
            break
    return "\n".join(lines[start:end])


def _job_permissions(job: str) -> dict[str, str]:
    lines = job.splitlines()
    start = next(
        index for index, line in enumerate(lines)
        if line.strip() == "permissions:"
    )
    base_indent = len(lines[start]) - len(lines[start].lstrip())
    permissions: dict[str, str] = {}
    for line in lines[start + 1:]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if indent <= base_indent:
            break
        key, separator, value = line.strip().partition(":")
        assert separator, line
        permissions[key.strip()] = value.split("#", 1)[0].strip()
    return permissions


def test_registry_job_depends_on_pypi_and_has_same_repo_guard():
    job = _job_block("mcp-registry")
    lines = {line.strip() for line in job.splitlines()}
    assert "needs: test-and-publish" in lines
    assert "if: github.repository == 'JSNavas/novus-rag'" in lines
    assert "Publish to PyPI" in _job_block("test-and-publish")


def test_registry_job_has_minimal_permissions_and_no_secrets():
    job = _job_block("mcp-registry")
    assert _job_permissions(job) == {
        "id-token": "write",
        "contents": "read",
    }
    assert "secrets." not in job


def test_registry_job_pins_publisher_and_verifies_hash_before_extract():
    job = _job_block("mcp-registry")
    assert MCP_PUBLISHER_URL in job
    assert MCP_PUBLISHER_SHA256 in job
    assert "releases/latest" not in job
    assert (
        job.index(MCP_PUBLISHER_SHA256)
        < job.index("sha256sum -c -")
        < job.index("tar -xzf")
    )


def test_registry_job_validates_manifest_versions_before_login():
    job = _job_block("mcp-registry")
    login = job.index("./mcp-publisher login github-oidc")
    pre_login = job[:login]
    assert "server.json" in pre_login
    assert "pyproject.toml" in pre_login
    validation = pre_login[pre_login.index("Validate server.json versions"):]
    assert "packages" in validation
    assert validation.count("!= project_version") >= 2


def test_registry_job_logs_in_before_publish():
    job = _job_block("mcp-registry")
    assert (
        job.index("./mcp-publisher login github-oidc")
        < job.index("./mcp-publisher publish")
    )


def test_registry_job_is_idempotent_and_only_404_means_unpublished():
    job = _job_block("mcp-registry")
    assert "https://registry.modelcontextprotocol.io/v0.1/servers/" in job
    assert "/versions/" in job
    assert "published=true" in job
    assert "published=false" in job
    case_block = job[job.index('case "$STATUS" in'):job.index("esac")]
    assert "200)" in case_block
    assert "404)" in case_block
    assert "exit 1" in case_block
    assert job.count("if: steps.registry.outputs.published != 'true'") >= 4


def test_registry_job_waits_for_pypi_with_bounded_deadline():
    job = _job_block("mcp-registry")
    assert "https://pypi.org/pypi/novus-rag/${VERSION}/json" in job
    assert "timeout 10m" in job
    assert "sleep 10" in job
    assert 'if [ "$STATUS" = "200" ]' in job
    assert job.count("set -euo pipefail") >= 6
