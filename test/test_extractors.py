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


def test_nextjs_app_conventions_cover_route_files_and_client_boundaries():
    app = extractors.get("nextjs-app")
    assert app is not None
    assert app.matches("app/api/products/route.ts")
    assert app.matches("app/layout.tsx")
    assert app.graph_prompt != extractors.get("nextjs").graph_prompt
    for marker in ("route.ts", "use client", "loading.tsx", "error.tsx", "not-found.tsx"):
        assert marker in app.conventions_prompt


def test_app_router_indexes_named_handlers_in_structure_only_mode(tmp_path, monkeypatch):
    import asyncio

    import index_project as ip
    import novus_routes

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ip, "_FAST_PHASE", True)
    source = """// export async function DELETE() {}
export type { PATCH } from './types';
export { type DELETE, read as GET, POST } from './handlers';
export const PUT = async () => new Response();
export async function PATCH() { return new Response(); }
const DELETE = "export function DELETE() {}";
"""

    def contracts(path, stack="nextjs-app", content=source):
        records = []
        asyncio.run(ip.process_file(path, content, "demo", "main", None, {}, stack, records_sink=records))
        assert any(r.type == "code" for r in records)
        return [r.text for r in records if r.text.startswith("ROUTES:")]

    path = "src/app/(shop)/api/products/[id]/route.ts"
    text, = contracts(path)
    assert {method for method, _, file in novus_routes.parse_routes(text) if file == path} == {
        "GET", "POST", "PUT", "PATCH"
    }
    assert f"GET /api/products/[id] en {path}:3" in text
    assert f"PUT /api/products/[id] en {path}:4" in text
    assert f"PATCH /api/products/[id] en {path}:5" in text
    assert not contracts(path, "nextjs")
    assert not contracts("app/page.tsx")
    assert not contracts("app/_private/route.ts")
    assert not contracts("lib/route.ts")
    assert not contracts("app/demo/route.ts", content="export default function GET() {}")
    assert not contracts("app/demo/route.ts", content="export type { GET } from './types';")
    text, = contracts("app/api/auth/[...auth]/route.js", content="export const { GET, POST } = handlers;")
    assert "GET /api/auth/[...auth]" in text and "POST /api/auth/[...auth]" in text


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
