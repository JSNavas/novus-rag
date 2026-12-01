"""Example test for the modular stack extractors (ST4).

Shows the small, documented interface: each stack lives in its own module
``extractors/<stack>.py`` and exposes a single ``EXTRACTOR`` instance. The
indexer aggregates them in ``extractors.STACKS``.
"""
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root

import extractors
from extractors import base


def test_registry_lists_all_stacks():
    stacks = extractors.list_stacks()
    assert "generic" in stacks
    assert "laravel" in stacks
    assert "nestjs" in stacks
    assert len(stacks) >= 10


def test_get_extractor_returns_stack_extractor():
    ex = extractors.get("python")
    assert ex is not None
    assert isinstance(ex, base.StackExtractor)
    assert ex.name == "python"
    assert ex.conventions_files == [".py"]
    assert ex.graph_prompt  # non-empty


def test_each_module_exposes_extractor():
    for name in extractors.list_stacks():
        modname = name.replace("-", "_")
        mod = __import__("extractors." + modname, fromlist=["EXTRACTOR"])
        assert hasattr(mod, "EXTRACTOR")
        assert mod.EXTRACTOR.name == name
        # module-level aliases for convenience
        assert mod.GRAPH_PROMPT == mod.EXTRACTOR.graph_prompt
        assert mod.CONVENTIONS_PROMPT == mod.EXTRACTOR.conventions_prompt
        assert mod.CONVENTIONS_FILES == mod.EXTRACTOR.conventions_files


def test_legacy_dicts_match_index_project():
    # Behavior must stay identical to before the extraction.
    import index_project as ip
    assert extractors.STACK_GRAPH_PROMPTS == ip.STACK_GRAPH_PROMPTS
    assert extractors.STACK_CONVENTIONS_PROMPTS == ip.STACK_CONVENTIONS_PROMPTS
    assert extractors.STACK_CONVENTIONS_FILES == ip.STACK_CONVENTIONS_FILES


def test_matches_helper():
    ex = extractors.get("nestjs")
    assert ex.matches("foo.service.ts") is True
    assert ex.matches("foo.php") is False


def test_alias_names():
    assert extractors.get_extractor("generic") is extractors.get("generic")
    assert extractors.Extractor is base.StackExtractor
    assert extractors.Stack is base.StackExtractor
