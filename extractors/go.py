
"""Stack extractor for Go and Gin projects."""

from .base import StackExtractor

NAME = "go"

GRAPH_PROMPT = """
Summarize the responsibility of this Go module in 2-3
technical sentences. Identify its package role, main
functions, dependencies and interactions with other
packages. For Gin modules, identify routing and handlers.
Do not invent information.
"""

CONVENTIONS_PROMPT = """
Analyze these Go project files and extract only observed
project conventions.

Respond in this format:

PACKAGE_LAYOUT:
ROUTING: [Gin router setup and route organization]
HANDLERS: [handler organization and signatures]
MIDDLEWARE: [middleware registration and usage]
MODELS: [struct and model organization]
ERROR_HANDLING: [error handling patterns]
DEPENDENCY_INJECTION: [dependency initialization and sharing]
NAMING: [package, function, struct and file naming]
TESTS: [testing framework and test organization]
PROPOSED_STRUCTURE: [actual observed directory structure]
PURPOSE: [actual project purpose]

Use only evidence from the supplied code.
Never invent conventions.
"""

CONVENTIONS_FILES = [".go", "go.mod", "go.sum"]

EXTRACTOR = StackExtractor(
    name=NAME,
    graph_prompt=GRAPH_PROMPT,
    conventions_prompt=CONVENTIONS_PROMPT,
    conventions_files=CONVENTIONS_FILES,
)
