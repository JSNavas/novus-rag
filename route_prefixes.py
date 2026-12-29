"""Full path of the routes a project serves when the prefix is written in another file.

FastAPI (`include_router(users.router, prefix="/user")`), Flask (`register_blueprint`), Express
(`app.use('/users', router)`) and Fastify (`register(routes, { prefix })`) declare a route in one
file and its prefix in another one. Without joining them, the client that calls `/user` matches
nothing. Reads text only: it never imports or runs the project.
"""
from __future__ import annotations

import ast
import os
import re
from collections.abc import Iterator
from typing import NamedTuple

_PY = (".py",)
_JS = (".ts", ".js", ".mts", ".cts", ".mjs", ".cjs", ".tsx", ".jsx")
_SKIP = frozenset({"node_modules", "dist", "build", "out", "venv", "env", "site-packages", "vendor", "coverage",
                   "__pycache__", "graphify-out", "migrations", "tests", "test", "__tests__", "public"})
_PY_MOUNT = re.compile(r"\b(?:include_router|register_blueprint)\s*\(")
_JS_MOUNT = re.compile(r"([A-Za-z_$][\w$]*)\s*\.\s*(use|register|route)\s*\(")
_VERBS = frozenset({"get", "post", "put", "patch", "delete"})
_ROUTER_NAME = re.compile(r"(?:^|_)(?:router|app|api|application|bp|blueprint|routes?)(?:$|_)|router$|blueprint$", re.I)
_ANY = "*"

Node = tuple[str, str]                       # (file, name of the router variable)


class Mount(NamedTuple):
    parent: Node
    prefix: str
    where: str                               # `file:line` of the call that sets it


class Route(NamedTuple):
    line: int
    verb: str
    path: str
    handler: str
    where: str                               # where the prefix is written, "" if there is none


def join(*parts: str) -> str:
    return "/" + "/".join(x for p in parts for x in (p or "").split("/") if x)


class Routers:
    """Routers of one project and where each one is mounted.

    `overlay` replaces the content of some files (None: the file did not exist), to read the
    project as it was before a change.
    """

    def __init__(self, root: str | None = None, overlay: dict[str, str | None] | None = None):
        self.root, self.overlay = root, overlay or {}
        self._mounts: dict[Node, list[Mount]] | None = None
        self._py: dict[str, _PyModule | None] = {}
        self._js: dict[str, _JsModule | None] = {}

    # ── files ────────────────────────────────────────────────────────────────

    def _text(self, rel: str) -> str | None:
        if rel in self.overlay:
            return self.overlay[rel]
        if self.root is None:
            return None
        full = os.path.join(self.root, rel)
        try:
            if os.path.getsize(full) > 1_000_000:
                return None
            with open(full, encoding="utf-8", errors="ignore") as handle:
                return handle.read()
        except OSError:
            return None

    def _files(self) -> Iterator[str]:
        seen = set()
        if self.root is not None:
            for folder, dirs, names in os.walk(self.root):
                dirs[:] = [d for d in dirs if d not in _SKIP and not d.startswith(".")]
                for name in names:
                    if name.endswith(_PY + _JS) and not re.search(r"\.(?:spec|test|d)\.\w+$|^test_", name):
                        rel = os.path.relpath(os.path.join(folder, name), self.root).replace(os.sep, "/")
                        seen.add(rel)
                        yield rel
        yield from (rel for rel in self.overlay if rel not in seen)

    def py(self, rel: str, content: str | None = None) -> _PyModule | None:
        if content is not None or rel not in self._py:
            text = content if content is not None else self._text(rel)
            self._py[rel] = _PyModule.read(rel, text) if text is not None else None
        return self._py[rel]

    def js(self, rel: str, content: str | None = None) -> _JsModule | None:
        if content is not None or rel not in self._js:
            text = content if content is not None else self._text(rel)
            self._js[rel] = _JsModule(rel, text) if text is not None else None
        return self._js[rel]

    def _exists(self, rel: str) -> bool:
        if rel in self.overlay:
            return self.overlay[rel] is not None
        return self.root is not None and os.path.isfile(os.path.join(self.root, rel))

    # ── prefixes ─────────────────────────────────────────────────────────────

    def mounts(self) -> dict[Node, list[Mount]]:
        if self._mounts is None:
            self._mounts = {}
            for rel in self._files():
                text = self._text(rel)
                if not text:
                    continue
                if rel.endswith(_PY):
                    found = self._py_mounts(rel) if _PY_MOUNT.search(text) else ()
                else:
                    found = self._js_mounts(rel) if _JS_MOUNT.search(text) else ()
                for child, mount in found:
                    if child != mount.parent:
                        self._mounts.setdefault(child, []).append(mount)
        return self._mounts

    def prefixes(self, node: Node, _open: tuple[Node, ...] = ()) -> list[tuple[str, str]]:
        """(prefix, where it is written) of every place the router is mounted; [("", "")] if none."""
        if node in _open or len(_open) > 8:
            return []
        own = self._own_prefix(node)
        out: list[tuple[str, str]] = []
        mounts = self.mounts()
        for mount in mounts.get(node) or mounts.get((node[0], _ANY)) or ():
            for outer, where in self.prefixes(mount.parent, (*_open, node)):
                item = join(outer, mount.prefix, own[0]), (mount.where if mount.prefix else own[1] or where)
                if item not in out and len(out) < 6:
                    out.append(item)
        return out or [(join(own[0]) if own[0] else "", own[1])]

    def _own_prefix(self, node: Node) -> tuple[str, str]:
        module = self.py(node[0]) if node[0].endswith(_PY) else None
        prefix, line = module.routers.get(node[1], ("", 0)) if module else ("", 0)
        return (prefix, f"{node[0]}:{line}") if prefix else ("", "")

    def mounted_from(self, changed: set[str]) -> set[str]:
        """Files whose routes hang from a router of `changed`, which may be the same bytes as before."""
        out: set[str] = set()
        grew = True
        while grew:
            grew = False
            for child, mounts in self.mounts().items():
                if child[0] not in out and any(
                        m.where.rpartition(":")[0] in changed or m.parent[0] in out for m in mounts):
                    out.add(child[0])
                    grew = True
        return out - changed

    # ── Python ───────────────────────────────────────────────────────────────

    def python_routes(self, rel: str, content: str) -> list[Route] | None:
        """Routes of a FastAPI or Flask file with their full path; None if the file cannot be parsed."""
        module = self.py(rel, content)
        if module is None:
            return None
        out = []
        for line, verb, path, handler, router in module.routes:
            for prefix, where in self.prefixes((rel, router)):
                out.append(Route(line, verb, join(prefix, path), handler, where))
        return out

    def _py_file(self, rel: str, level: int, module: str) -> str | None:
        """File of `from <dots><module> import …`, seen from `rel`."""
        parts = module.split(".") if module else []
        if level:
            folder = rel.split("/")[:-1]
            bases = [folder[:len(folder) - (level - 1)]]
        else:
            # Absolute imports start at the source root, which may be any parent folder.
            folder = rel.split("/")[:-1]
            bases = [folder[:i] for i in range(len(folder), -1, -1)]
        for base in bases:
            stem = "/".join([*base, *parts])
            for candidate in ((f"{stem}.py", f"{stem}/__init__.py") if stem else ("__init__.py",)):
                if self._exists(candidate):
                    return candidate
        return None

    def _py_node(self, rel: str, names: list[str], depth: int = 0) -> Node | None:
        """The router `a.b.router` stands for, seen from `rel`."""
        module = self.py(rel)
        if module is None or not names or depth > 6:
            return None
        head, rest = names[0], names[1:]
        if head in module.imports:
            level, source, attribute = module.imports[head]
            if attribute is None:                                   # import a.b as head
                target = self._py_file(rel, level, source)
                while target is None and rest:                      # import a.b; a.b.router
                    source, rest = f"{source}.{rest[0]}", rest[1:]
                    target = self._py_file(rel, level, source)
                return self._py_node(target, rest, depth + 1) if target and rest else None
            inner = self._py_file(rel, level, f"{source}.{attribute}" if source else attribute)
            if inner and rest:                                      # from routes import users; users.router
                return self._py_node(inner, rest, depth + 1)
            target = self._py_file(rel, level, source)
            if target and target != rel:                            # from routes.users import router as users
                return self._py_node(target, [attribute, *rest], depth + 1)
            return None
        return (rel, head) if not rest else None

    def _py_mounts(self, rel: str) -> Iterator[tuple[Node, Mount]]:
        module = self.py(rel)
        for parent, child, prefix, line in (module.mounts if module else ()):
            node = self._py_node(rel, child)
            if node:
                yield node, Mount(self._py_node(rel, parent) or (rel, ".".join(parent)),
                                  self._py_prefix(rel, prefix), f"{rel}:{line}")

    def _py_prefix(self, rel: str, value: ast.expr | None) -> str:
        """Text of a prefix. What cannot be read is left out: matching accepts a longer path."""
        module = self.py(rel)
        if isinstance(value, ast.Constant):
            return value.value if isinstance(value.value, str) else ""
        if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):
            return self._py_prefix(rel, value.left) + self._py_prefix(rel, value.right)
        if isinstance(value, ast.JoinedStr):
            return "".join(self._py_prefix(rel, v.value if isinstance(v, ast.FormattedValue) else v)
                           for v in value.values)
        if isinstance(value, ast.Name) and module:
            if value.id in module.constants:
                return module.constants[value.id]
            if value.id in module.imports:
                level, source, attribute = module.imports[value.id]
                target = self._py_file(rel, level, source) if attribute else None
                other = self.py(target) if target else None
                return other.constants.get(attribute, "") if other and attribute else ""
        return ""

    # ── JavaScript ───────────────────────────────────────────────────────────

    def script_prefixes(self, rel: str, content: str, receiver: str) -> list[tuple[str, str]]:
        """(prefix, where) for a route declared on `receiver` in `rel`; [("", "")] if it has none."""
        if rel not in self.overlay and self.root is None:
            self.overlay[rel] = content
        self.js(rel, content)
        return self.prefixes((rel, receiver))

    def _js_file(self, rel: str, source: str) -> str | None:
        folder = os.path.dirname(rel)
        if source.startswith("."):
            bases = [os.path.normpath(os.path.join(folder, source)).replace(os.sep, "/")]
        elif source[:2] in ("@/", "~/"):
            bases = [f"src/{source[2:]}", source[2:]]
        else:
            bases = [source, f"src/{source}"]
        for base in bases:
            if base.startswith(".."):
                continue
            base = "" if base == "." else base
            stem = re.sub(r"\.[mc]?js$", "", base)
            options = [base] if base.endswith(_JS) else []
            options += [stem + e for e in _JS] + [f"{base}/index{e}".lstrip("/") for e in _JS]
            found = next((o for o in options if self._exists(o)), None)
            if found:
                return found
        return None

    def _js_node(self, rel: str, name: str, depth: int = 0) -> Node | None:
        module = self.js(rel)
        if module is None or depth > 6:
            return None
        if name in module.imports:
            source, exported = module.imports[name]
            target = self._js_file(rel, source)
            return self._js_export(target, exported, depth) if target else None
        return (rel, name) if name in module.names else None

    def _js_export(self, rel: str, exported: str, depth: int = 0) -> Node | None:
        module = self.js(rel)
        if module is None:
            return None
        local = module.exports.get(exported)
        if local is None:
            return rel, _ANY
        return self._js_node(rel, local, depth + 1) or (rel, _ANY)

    def _js_mounts(self, rel: str) -> Iterator[tuple[Node, Mount]]:
        module = self.js(rel)
        for parent, prefix, children, line in (module.mounts if module else ()):
            outer = self._js_node(rel, parent) or (rel, parent)
            for child in children:
                if child.startswith("require:"):
                    target = self._js_file(rel, child[8:])
                    node = self._js_export(target, "default") if target else None
                else:
                    node = self._js_node(rel, child)
                if node:
                    yield node, Mount(outer, prefix, f"{rel}:{line}")


class _PyModule:
    def __init__(self, tree: ast.Module):
        self.imports: dict[str, tuple[int, str, str | None]] = {}
        self.constants: dict[str, str] = {}
        self.routers: dict[str, tuple[str, int]] = {}
        self.mounts: list[tuple[list[str], list[str], ast.expr | None, int]] = []
        self.routes: list[tuple[int, str, str, str, str]] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    self.imports[alias.asname or alias.name] = (node.level, node.module or "", alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    name = alias.asname or alias.name.split(".")[0]
                    self.imports[name] = (0, alias.name if alias.asname else name, None)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                self._assign(node)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for decorator in node.decorator_list:
                    if isinstance(decorator, ast.Call):
                        self._route(decorator, node.name)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in ("include_router", "register_blueprint"):
                    parent, child = _dotted(node.func.value), _dotted(node.args[0]) if node.args else []
                    if parent and child:
                        prefix = _keyword(node, "prefix", "url_prefix")
                        self.mounts.append((parent, child, prefix, node.lineno))
                elif node.func.attr in ("add_api_route", "add_url_rule"):
                    handler = next((".".join(n) for a in reversed(node.args[1:]) if (n := _dotted(a))), "")
                    self._route(node, handler, "route")
        self.routes.sort(key=lambda r: r[0])

    @classmethod
    def read(cls, rel: str, content: str) -> _PyModule | None:
        try:
            return cls(ast.parse(content))
        except (SyntaxError, ValueError, RecursionError):
            return None

    def _assign(self, node: ast.Assign | ast.AnnAssign) -> None:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        names = [t.id for t in targets if isinstance(t, ast.Name)]
        value = node.value
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            self.constants.update(dict.fromkeys(names, value.value))
        elif isinstance(value, ast.Call):
            kind = (_dotted(value.func) or [""])[-1]
            if kind in ("FastAPI", "Flask", "NinjaAPI") or kind.endswith(("Router", "Blueprint")):
                prefix = _keyword(value, "prefix", "url_prefix")
                text = prefix.value if isinstance(prefix, ast.Constant) and isinstance(prefix.value, str) else ""
                if isinstance(prefix, ast.Name):
                    text = self.constants.get(prefix.id, "")
                self.routers.update(dict.fromkeys(names, (text, node.lineno)))

    def _route(self, call: ast.Call, handler: str, kind: str | None = None) -> None:
        if not isinstance(call.func, ast.Attribute):
            return
        kind = kind or call.func.attr
        router = _dotted(call.func.value)
        if kind not in _VERBS | {"route", "api_route"} or not router:
            return
        if router[-1] not in self.routers and not _ROUTER_NAME.search(router[-1]):
            return
        path = call.args[0] if call.args else _keyword(call, "path", "rule")
        if not (isinstance(path, ast.Constant) and isinstance(path.value, str)):
            return
        if path.value and not path.value.startswith("/"):
            return
        verbs = [kind.upper()]
        if kind not in _VERBS:
            methods = _keyword(call, "methods")
            verbs = [e.value.upper() for e in getattr(methods, "elts", [])
                     if isinstance(e, ast.Constant) and isinstance(e.value, str)] or ["GET"]
        for verb in verbs:
            if verb.lower() in _VERBS:
                self.routes.append((call.lineno, verb, path.value, handler, ".".join(router)))


def _dotted(node: ast.expr | None) -> list[str]:
    """['a', 'b'] for `a.b`; [] for anything else."""
    names: list[str] = []
    while isinstance(node, ast.Attribute):
        names.append(node.attr)
        node = node.value
    return [node.id, *reversed(names)] if isinstance(node, ast.Name) else []


def _keyword(call: ast.Call, *names: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg in names), None)


_IMPORT = re.compile(r"\bimport\s+(?:type\s+)?(?:([A-Za-z_$][\w$]*)\s*,?\s*)?(?:\{([^}]*)\}|\*\s+as\s+([\w$]+))?\s*"
                     r"from\s*['\"]([^'\"]+)['\"]")
_REQUIRE = re.compile(r"\b(?:const|let|var)\s+(?:([A-Za-z_$][\w$]*)|\{([^}]*)\})\s*(?::[^=\n]+)?=\s*"
                      r"require\s*\(\s*['\"]([^'\"]+)['\"]\s*\)(?:\s*\.\s*([\w$]+))?")
_NAME = re.compile(r"\b(?:const|let|var|function)\s+([A-Za-z_$][\w$]*)")
_EXPORTS = (re.compile(r"\bmodule\.exports\s*=\s*(?P<v>[A-Za-z_$][\w$]*)\s*(?:;|\n|$)"),
            re.compile(r"\bexport\s+default\s+(?P<v>[A-Za-z_$][\w$]*)\s*(?:;|\n|$)"),
            re.compile(r"\b(?:module\.)?exports\.(?P<n>[\w$]+)\s*=\s*(?P<v>[A-Za-z_$][\w$]*)\s*(?:;|\n|$)"),
            re.compile(r"\bexport\s+(?:const|let|var|(?:async\s+)?function)\s+(?P<n>(?P<v>[A-Za-z_$][\w$]*))"))
_EXPORT_LIST = re.compile(r"\b(?:export|module\.exports\s*=)\s*\{([^}]*)\}(?!\s*from)")
_STRING = re.compile(r"\s*(['\"`])((?:(?!\1).)*)\1\s*(?=[,)]|$)", re.S)


class _JsModule:
    def __init__(self, rel: str, content: str):
        text = re.sub(r"/\*.*?\*/|(?<![:'\"`\\])//[^\n]*",
                      lambda m: re.sub(r"[^\n]", " ", m.group(0)), content, flags=re.S)
        self.imports: dict[str, tuple[str, str]] = {}
        self.exports: dict[str, str] = {}
        self.mounts: list[tuple[str, str, list[str], int]] = []
        for m in _IMPORT.finditer(text):
            for name in (m.group(1), m.group(3)):
                if name:
                    self.imports[name] = (m.group(4), "default")
            for name, local in _pairs(m.group(2), r"\s+as\s+"):
                self.imports[local] = (m.group(4), name)
        for m in _REQUIRE.finditer(text):
            if m.group(1):
                self.imports[m.group(1)] = (m.group(3), m.group(4) or "default")
            for name, local in _pairs(m.group(2), r"\s*:\s*"):
                self.imports[local] = (m.group(3), name)
        self.names = {m.group(1) for m in _NAME.finditer(text)} - set(self.imports)
        for pattern in _EXPORTS:
            for m in pattern.finditer(text):
                self.exports[m.groupdict().get("n") or "default"] = m.group("v")
        for m in _EXPORT_LIST.finditer(text):
            for local, name in _pairs(m.group(1), r"\s+as\s+|\s*:\s*"):
                self.exports[name] = local
        for m in _JS_MOUNT.finditer(text):
            self._mount(text, m)

    def _mount(self, text: str, m: re.Match[str]) -> None:
        arguments = _arguments(text, m.end())
        if not arguments:
            return
        listed = re.fullmatch(r"\s*(\w+)\.(\w+)\s*", arguments[0]) if len(arguments) == 2 else None
        if listed and (value := re.fullmatch(rf"\s*{listed.group(1)}\.(\w+)\s*", arguments[1])):
            # `routes.forEach((r) => router.use(r.path, r.route))` over a list of objects.
            line = text.count("\n", 0, m.start()) + 1
            for item in re.finditer(rf"\b{listed.group(2)}\s*:\s*(['\"`])((?:(?!\1).)*)\1\s*,\s*"
                                    rf"{value.group(1)}\s*:\s*([A-Za-z_$][\w$]*)", text):
                self.mounts.append((m.group(1), item.group(2), [item.group(3)], line))
            return
        prefix = ""
        first = _STRING.fullmatch(arguments[0])
        if m.group(2) == "register":
            option = re.search(r"\bprefix\s*:\s*(['\"`])((?:(?!\1).)*)\1", ",".join(arguments[1:]))
            prefix, candidates = option.group(2) if option else "", arguments[:1]
        elif first:
            prefix, candidates = first.group(2), arguments[1:]
        elif m.group(2) == "route" or len(arguments) > 1 and not re.search(r"router|routes", arguments[0], re.I):
            # `app.use(API_PREFIX, router)`: the prefix is not a literal.
            constant = re.search(rf"\b{re.escape(arguments[0].strip())}\s*=\s*(['\"])([^'\"]*)\1", text)
            prefix, candidates = constant.group(2) if constant else "", arguments[1:]
        else:
            candidates = arguments
        children = []
        for argument in candidates:
            required = re.match(r"\s*require\s*\(\s*['\"]([^'\"]+)['\"]\s*\)", argument)
            named = re.fullmatch(r"\s*([A-Za-z_$][\w$]*)(?:\.(?:default|router|routes\(\)))?\s*", argument)
            if required:
                children.append("require:" + required.group(1))
            elif named and named.group(1) != m.group(1):
                children.append(named.group(1))
        if children:
            prefix = re.sub(r"\$\{[^}]*\}", "", prefix)
            self.mounts.append((m.group(1), prefix, children, text.count("\n", 0, m.start()) + 1))


def chained_routes(text: str) -> Iterator[tuple[int, str, str, str]]:
    """(offset, router, verb, path) of `router.route('/x').get(list).post(create)`."""
    for m in re.finditer(r"\b([A-Za-z_$][\w$]*)\s*\.\s*route\s*\(\s*(['\"`])(/(?:(?!\2)[^\n])*)\2\s*\)", text):
        at = m.end()
        while verb := re.compile(r"\s*\.\s*(get|post|put|patch|delete|all)\s*\(").match(text, at):
            yield verb.start(1), m.group(1), verb.group(1), m.group(3)
            arguments = _arguments(text, verb.end())
            if not arguments:
                break
            at = verb.end() + sum(map(len, arguments)) + len(arguments)


def _pairs(body: str | None, separator: str) -> Iterator[tuple[str, str]]:
    for item in (body or "").split(","):
        parts = [p for p in re.split(separator, item.strip()) if p]
        if parts and all(re.fullmatch(r"[A-Za-z_$][\w$]*", p) for p in parts):
            yield parts[0], parts[-1]


def _arguments(text: str, start: int) -> list[str]:
    """Top-level arguments of the call whose `(` ends at `start`; [] if it does not close nearby."""
    depth, quote, out, begin = 0, "", [], start
    i, end = start, min(len(text), start + 3000)
    while i < end:
        c = text[i]
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = ""
        elif c in "'\"`":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                out.append(text[begin:i])
                return out if len(out) > 1 or out[0].strip() else []
            depth -= 1
        elif c == "," and depth == 0:
            out.append(text[begin:i])
            begin = i + 1
        i += 1
    return []
