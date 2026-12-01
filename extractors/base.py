"""Base interface for stack extractors.

A stack extractor bundles the framework-specific knowledge the indexer needs:
the graph summary prompt, the conventions prompt and the file extensions that
represent the stack. The interface is deliberately small so that adding a new
stack takes about 30 minutes: copy an existing module, fill the three fields
and register it in ``extractors/__init__.py``.
"""
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class StackExtractor:
    """Small, documented interface for a stack.

    Attributes:
        name: stack identifier used throughout the index (e.g. "nestjs").
        graph_prompt: prompt used to summarize a module's responsibility.
        conventions_prompt: prompt used to extract project conventions.
        conventions_files: file suffixes representative of the stack.
        detect: optional callable (cwd) -> bool indicating whether a project
            uses this stack.
    """

    name: str
    graph_prompt: str = ""
    conventions_prompt: str = ""
    conventions_files: list[str] = field(default_factory=list)
    detect: Callable[[str], bool] | None = None

    def matches(self, path: str) -> bool:
        """Whether ``path`` is representative of this stack."""
        return any(path.endswith(ext) for ext in self.conventions_files)


# Backwards-friendly aliases.
Extractor = StackExtractor
Stack = StackExtractor
