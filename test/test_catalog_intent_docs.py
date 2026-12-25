"""Contract for the tool catalog clients actually receive, in EN and ES.

``_doc_language`` swaps ``__doc__`` at import time, so the local ``__doc__`` is
not what the client sees: read FastMCP's tool manager instead. This pins the
documented facts only (intent-only filters and the map inventory example),
not any agent behaviour or routing decision.
"""
import inspect
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import novus_mcp as M

_CODE = (
    "import json, novus_mcp as m;"
    "t=[x for x in m.mcp._tool_manager.list_tools()"
    " if x.name=='search_novus_knowledge'][0];"
    "print(json.dumps({'description': t.description}))"
)


def _client_catalog(language: str) -> str:
    env = os.environ.copy()
    env["NOVUS_NO_EXTRAS"] = "1"
    env["NOVUS_OUTPUT_LANGUAGE"] = language
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    run = subprocess.run(
        [sys.executable, "-c", _CODE],
        capture_output=True, text=True, env=env, cwd=ROOT, check=True,
    )
    return json.loads(run.stdout)["description"]


# Concrete resolved types and the literal route still apply, so no catalog may
# claim a universal single-section or all-types-bundle answer. Pin that absence
# coherently in both languages instead of mirroring one outdated phrase.
_FORBIDDEN_OVERCLAIMS = {
    "en": ("FORCES one section", "synthesized bundle over all types"),
    "es": ("solo fuerzan una sección", "bundle sintetizado sobre todos los tipos"),
}


@pytest.mark.parametrize("language,intent_token", [
    ("en", "intent-only"),
    ("es", "intent-only"),
])
def test_client_catalog_lists_intent_filters_and_map_example(language, intent_token):
    description = _client_catalog(language)
    assert "urls, tables, gaps" in description
    assert intent_token in description
    for overclaims in _FORBIDDEN_OVERCLAIMS.values():
        for overclaim in overclaims:
            assert overclaim not in description, overclaim
    for token in ('mode="map"', 'sections=["urls", "tables"]',
                  "feature_name=", "projects="):
        assert token in description, token


def test_client_catalog_is_the_same_english_source_for_both_languages():
    assert _client_catalog("es") == _client_catalog("en")


def test_map_example_uses_real_argument_names():
    description = _client_catalog("en")
    example = re.search(r"analyze_feature\((.*?)\)", description, re.DOTALL)
    assert example, "map inventory example missing from the client catalog"
    given = set(re.findall(r"(\w+)=", example.group(1)))
    real = set(inspect.signature(M.analyze_feature).parameters)
    assert given <= real, f"invalid argument names: {given - real}"
