"""Internal calls must match the callee's signature.

A rename pass changed `_expand_context_parts(avisos=...)` to
`warnings=...` in the definition but left one caller passing `avisos=`.
Nothing failed until the tool was called against a real index, where the
Turbo wrapper swallowed the TypeError into a 600-char "Error Crítico".

This checks, statically, every call to a module-level function of
`novus_mcp.py`: keyword names must exist in the callee's signature.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _functions(tree: ast.Module) -> dict[str, ast.arguments]:
    out = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[node.name] = node.args
        elif isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out[f"{node.name}.{sub.name}"] = sub.args
    return out


def _accepted(args: ast.arguments) -> set[str] | None:
    if args.kwarg is not None:
        return None  # **kwargs accepts anything
    names = {a.arg for a in args.args + args.kwonlyargs}
    names |= {a.arg for a in args.posonlyargs}
    return names


def test_internal_calls_use_real_keyword_names():
    tree = ast.parse((ROOT / "novus_mcp.py").read_text(encoding="utf-8"))
    functions = _functions(tree)
    problems = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = None
        if isinstance(func, ast.Name):
            name = func.id
        elif isinstance(func, ast.Attribute):
            name = func.attr
        if name not in functions or not node.keywords:
            continue
        accepted = _accepted(functions[name])
        if accepted is None:
            continue
        for kw in node.keywords:
            if kw.arg and kw.arg not in accepted:
                problems.append(f"{name}() got unexpected {kw.arg}= at line {node.lineno}")
    assert not problems, "\n".join(problems)
