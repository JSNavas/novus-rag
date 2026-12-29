"""FQ.2 — classify occurrences as declarations, calls, keywords or text.

The Q.1 evidence (bench/reproductions/q1-2026-12-07, case Q1A-01) shows that
`print(...)` calls and `except:` handlers were promoted to "símbolo principal a
editar". Both are real evidence about the code, but neither is a *declaration*:
they must stay in the map (as calls/keywords) and must never be recommended as
an edit symbol.

This module is deliberately small and dependency-free. It reuses Python's
stdlib `ast` for `.py` (the same distinction the frozen Q.1 fixture probes
measure) and conservative declaration patterns for the other stacks. It only
*classifies*: it does not remove occurrences from the answer's map and does not
render anything.
"""
from __future__ import annotations

import ast
import re

# Keywords and control-flow words that can never be a declared symbol in the
# stacks Novus Rag indexes. A dotted class.method keeps its method's name checked.
_PY_NON_SYMBOLS = {
    "except", "try", "raise", "finally", "import", "from", "return", "pass",
    "yield", "assert", "with", "as", "if", "elif", "else", "for", "while",
    "def", "class", "lambda", "global", "nonlocal", "del", "in", "is", "not",
    "and", "or", "break", "continue", "async", "await", "match", "case",
}
# Python builtins that are calls, not definitions, unless the snippet really
# declares them (a user `def print(...)` is a declaration and stays eligible).
_PY_BUILTIN_CALLS = {
    "print", "len", "str", "int", "float", "list", "dict", "set", "tuple",
    "open", "range", "enumerate", "zip", "sum", "min", "max", "sorted",
    "isinstance", "type", "getattr", "setattr", "hasattr", "super", "object",
}
_JS_NON_SYMBOLS = {
    "if", "else", "for", "while", "switch", "case", "try", "catch", "finally",
    "return", "throw", "new", "await", "async", "yield", "const", "let", "var",
    "function", "class", "import", "export", "default", "from", "of", "in",
    "typeof", "instanceof", "void", "delete", "this", "super", "constructor",
}
_JS_BUILTIN_CALLS = {
    "console", "fetch", "require", "parseInt", "parseFloat", "JSON", "Math",
    "Number", "String", "Boolean", "Array", "Object", "Date", "Promise",
    "Error", "setTimeout", "setInterval", "useState", "useEffect", "useMemo",
    "useCallback", "useRef", "map", "filter", "reduce", "forEach", "join",
    "push", "split", "slice", "find", "some", "every", "sort", "concat",
    "includes", "indexOf", "trim", "replace", "toString", "valueOf", "keys",
    "values", "entries", "assign", "from", "isArray", "now", "stringify",
    "send", "log", "error", "warn", "then", "resolve", "get", "all",
}

_RE_PY_DEF = re.compile(
    r"^\s*(?:@[^\n]*\n\s*)*(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)\b")
_RE_JS_DECL = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:function|class|interface|type|enum)\s+([A-Za-z_$][\w$]*)\b")
_RE_JS_VALUE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:const|let|var)\s+"
    r"([A-Za-z_$][\w$]*)\s*(?:=|:)")
# The original single-line pattern is kept verbatim as a fast path: any
# signature it accepted before the multiline change stays a declaration,
# including default values whose strings contain parentheses.
_RE_JS_METHOD = re.compile(
    r"^\s*(?:(?:public|private|protected|static|async|readonly)\s+)*"
    r"([A-Za-z_$][\w$]*)\s*(?:<[^>]*>\s*)?\([^\n]*\)\s*(?::[^\n{]*)?\{")
_RE_JS_METHOD_HEAD = re.compile(
    r"^\s*(?:(?:public|private|protected|static|async|readonly)\s+)*"
    r"([A-Za-z_$][\w$]*)\s*(?:<[^>]*>\s*)?\(")
_RE_JS_METHOD_TAIL = re.compile(r"\s*(?::[^;{}]*?)?\{")
_RE_PHP_DECL = re.compile(
    r"(?m)^\s*(?:(?:public|protected|private|static|final|abstract)\s+)*"
    r"(?:function|class|interface|trait)\s+&?([A-Za-z_]\w*)\b")
_RE_GO_DECL = re.compile(r"(?m)^\s*func\s+(?:\([^\n)]*\)\s*)?([A-Za-z_]\w*)\s*\(")
_RE_CALL = re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*\(")


def _python_definitions(body: str) -> set[str]:
    """Names actually declared by an AST-parseable Python body."""
    try:
        tree = ast.parse(body)
    except (SyntaxError, ValueError, TypeError):
        return set()
    return {
        node.name for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }


def _name(symbol: str) -> str:
    return (symbol or "").strip().strip("`").split(".")[-1]


def _is_python(path_or_lang: str) -> bool:
    return path_or_lang.lower().endswith(".py") or path_or_lang.lower() == "python"


def _js_ts_method_name(body: str) -> str | None:
    """Name of a JS/TS method declared at the head of `body`, if any.

    The signature may span lines. Balance parentheses from the first `(` so a
    decorator or nested call in the parameters cannot close it early; only the
    body brace after the matching `)` makes this a declaration, not a call.
    Parentheses inside strings, template literals and comments are not syntax
    and are skipped, so a `(` in a default value cannot break the balance.
    """
    # Fast path: the pre-change single-line pattern, verbatim. It preserves
    # every signature the base accepted (e.g. `value: string = "("`) and avoids
    # reclassifying it as a call.
    fast = _RE_JS_METHOD.match(body)
    if fast:
        return fast.group(1)

    head = _RE_JS_METHOD_HEAD.match(body)
    if not head:
        return None

    depth = 1
    quote = ""
    escaped = False
    line_comment = False
    block_comment = False
    pos = head.end()
    end = len(body)
    while pos < end:
        char = body[pos]
        nxt = body[pos + 1] if pos + 1 < end else ""

        if line_comment:
            if char == "\n":
                line_comment = False
            pos += 1
            continue
        if block_comment:
            if char == "*" and nxt == "/":
                block_comment = False
                pos += 2
            else:
                pos += 1
            continue
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            pos += 1
            continue

        if char == "/" and nxt == "/":
            line_comment = True
            pos += 2
            continue
        if char == "/" and nxt == "*":
            block_comment = True
            pos += 2
            continue
        if char in ("'", '"', "`"):
            quote = char
            pos += 1
            continue

        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                if not _RE_JS_METHOD_TAIL.match(body, pos + 1):
                    return None
                return head.group(1)
        pos += 1
    return None


def classify_symbol_occurrence(body: str, symbol: str, path_or_lang: str) -> str:
    """Classify one occurrence: `declaration`, `call`, `keyword`, or `text`.

    `declaration` means an editable definition exists in this snippet. A call,
    a keyword (e.g. `except:`), or a word appearing only inside prose/strings
    is reported by its own kind so the map can keep it — it is just not a
    declaration and therefore not eligible as an edit symbol.
    """
    name = _name(symbol)
    if not name:
        return "text"
    body = body or ""
    lang = path_or_lang or ""

    if _is_python(lang):
        defs = _python_definitions(body)
        if name in defs:
            return "declaration"
        if name in _PY_NON_SYMBOLS:
            return "keyword"
        # Snippet bodies are often truncated to the signature line, which is
        # not ast-parseable on its own (`def f(x):` with no body). Recognise
        # that literal declaration shape before treating the `(` as a call.
        if _RE_PY_DEF.match(body) and _RE_PY_DEF.match(body).group(1) == name:
            return "declaration"
        # A call in real code: `print("...")`, `logger.warning(...)`.
        if any(m.group(1) == name for m in _RE_CALL.finditer(body)):
            return "call"
        if name in _PY_BUILTIN_CALLS:
            return "call"
        return "text"

    if lang.lower().endswith(".php") and any(m.group(1) == name for m in _RE_PHP_DECL.finditer(body)):
        return "declaration"
    if lang.lower().endswith(".go") and any(m.group(1) == name for m in _RE_GO_DECL.finditer(body)):
        return "declaration"
    if name in _JS_NON_SYMBOLS:
        return "keyword"
    for pattern in (_RE_JS_DECL, _RE_JS_VALUE):
        if any(m.group(1) == name for m in pattern.finditer(body)):
            return "declaration"
    if _js_ts_method_name(body) == name:
        return "declaration"
    if any(m.group(1) == name for m in _RE_CALL.finditer(body)):
        return "call"
    if name in _JS_BUILTIN_CALLS:
        return "call"
    return "text"


def is_editable_declaration(body: str, symbol: str, path_or_lang: str) -> bool:
    """True only when the occurrence is a real declaration in this snippet."""
    return classify_symbol_occurrence(body, symbol, path_or_lang) == "declaration"
