"""Modular stack extractors for NOVUS RAG.

Each supported stack lives in its own module ``extractors/<stack>.py`` and
exposes a single ``EXTRACTOR`` instance implementing :class:`StackExtractor`.
The registry below aggregates them so the indexer can look them up by name.

Adding a new stack: see CONTRIBUTING.md ("Adding a stack").
"""
from . import (
    angular,
    django,
    generic,
    go,
    laravel,
    nestjs,
    nextjs,
    nextjs_app,
    node,
    python,
    react,
    react_router,
    remix,
)
from .base import Extractor, Stack, StackExtractor

_MODULES = [angular, django, generic, go, laravel, nestjs, nextjs, nextjs_app, node, python, react, react_router, remix]
STACKS = {m.EXTRACTOR.name: m.EXTRACTOR for m in _MODULES}


def get(name: str):
    """Return the extractor for ``name`` (or None)."""
    return STACKS.get(name)


def get_extractor(name: str):
    """Alias of :func:`get`."""
    return get(name)


def list_stacks():
    """List the registered stack names."""
    return list(STACKS.keys())


# Module-level convenience: expose prompts as dicts for callers that still
# expect the legacy shape.
STACK_GRAPH_PROMPTS = {name: ex.graph_prompt for name, ex in STACKS.items()}
STACK_CONVENTIONS_PROMPTS = {name: ex.conventions_prompt for name, ex in STACKS.items()}
STACK_CONVENTIONS_FILES = {name: list(ex.conventions_files) for name, ex in STACKS.items()}

__all__ = [
    "STACKS",
    "STACK_CONVENTIONS_FILES",
    "STACK_CONVENTIONS_PROMPTS",
    "STACK_GRAPH_PROMPTS",
    "Extractor",
    "Stack",
    "StackExtractor",
    "get",
    "get_extractor",
    "list_stacks",
]
