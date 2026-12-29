"""Outbound HTTP calls of JavaScript, TypeScript and Vue files, whatever the project calls its client.

Projects rarely call `fetch` or `axios` where the route is written: they go through a wrapper of
their own (`ApiService.post("articles", …)`, `request({ url, method })`, `this.api.get(…)`).
Recognising names does not scale, so this module follows the call: from the place where the path is
written, through imports, classes and wrapper functions, until it reaches a real HTTP client. A call
that does not reach one is not reported.

It is a small symbolic reader, not an interpreter. What it cannot resolve becomes a placeholder, and
a path whose first segment is unknown is dropped: a missing link is better than an invented one.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Iterator
from typing import Any, NamedTuple

_VERBS = {"get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "delete": "DELETE",
          "del": "DELETE", "head": "HEAD", "options": "OPTIONS"}
_HTTP_VERBS = frozenset(_VERBS.values())
# `client`: callable and with verbs (axios). `fetch`: (url, options).
_PACKAGES = {"axios": "client", "ky": "client", "got": "client", "superagent": "client", "wretch": "client",
             "ofetch": "fetch", "node-fetch": "fetch", "cross-fetch": "fetch", "isomorphic-fetch": "fetch",
             "undici": "fetch", "@nuxtjs/axios": "client"}
_GLOBALS = {"fetch": "fetch", "$fetch": "fetch", "useFetch": "fetch", "useLazyFetch": "fetch",
            "ofetch": "fetch", "axios": "client", "$http": "client", "$axios": "client"}
_CLIENT_TYPES = frozenset({"HttpClient", "HttpService", "AxiosInstance", "AxiosStatic", "Axios",
                           "KyInstance", "Got", "NuxtAxiosInstance"})
_FACTORIES = frozenset({"create", "extend", "defaults", "instance"})
_WORTH = re.compile(r"fetch|axios|https?\b|HttpClient|\b(?:ky|got|superagent)\b"
                    r"|\b(?:get|post|put|patch|delete|del|query|update|request)\b|\burl\s*:|['\"`]/\w", re.I)
_EXTERNAL = re.compile(r"[`'\"]https?://(?!localhost|127\.|0\.0|\$)", re.I)
_BASE_NAME = re.compile(r"url|base|host|origin|domain|server|endpoint|root|env\b|api|prefix|gateway|backend", re.I)
_FUNCTIONS = frozenset({"function_declaration", "function_expression", "function", "arrow_function",
                        "method_definition", "generator_function_declaration", "generator_function"})
_OWN_THIS = _FUNCTIONS - {"arrow_function"}
_WRAPPED = frozenset({"parenthesized_expression", "as_expression", "satisfies_expression",
                      "non_null_expression", "await_expression", "type_assertion"})
_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".mts", ".vue")
_MAX_DEPTH = 5  # wrappers around wrappers
_MAX_NAMES = 14  # imports, re-exports and aliases followed to find what a name is
_MAX_ALTERNATIVES = 6
_MAX_STEPS = 60_000


class Prim(NamedTuple):
    """A real HTTP client."""
    kind: str
    base: Any = None  # Node of the configured base URL
    module: Any = None


class Fn(NamedTuple):
    module: Any
    node: Any


class Obj(NamedTuple):
    module: Any
    node: Any


class Cls(NamedTuple):
    module: Any
    node: Any


class Space(NamedTuple):
    module: Any


class Bound(NamedTuple):
    """An argument: evaluated where it was written, not where it is used."""
    node: Any
    module: Any
    env: Any


ABSENT = object()


class _Budget(Exception):
    pass


class _Module:
    def __init__(self, path: str, src: bytes, root: Any):
        self.path, self.src, self.root = path, src, root
        self.defs: dict[str, Any] = {}
        self.imports: dict[str, tuple[str, str]] = {}
        self.exports: dict[str, Any] = {}
        self.stars: list[str] = []
        self.serial = 0
        self._scan()

    def text(self, node: Any) -> str:
        return self.src[node.start_byte:node.end_byte].decode("utf8", "ignore") if node is not None else ""

    def _scan(self) -> None:
        for node in self.root.named_children:
            if node.type == "import_statement":
                self._import(node)
            elif node.type == "export_statement":
                self._export(node)
            else:
                self._declare(node)
        # CommonJS: `module.exports = x` and `exports.x = …`.
        for node in self.root.named_children:
            inner = node.named_children[0] if node.type == "expression_statement" and node.named_children else None
            if inner is None or inner.type != "assignment_expression":
                continue
            left, right = self.text(inner.child_by_field_name("left")), inner.child_by_field_name("right")
            if left == "module.exports":
                self.exports["default"] = right
            elif match := re.fullmatch(r"(?:module\.)?exports\.([\w$]+)", left):
                self.exports[match.group(1)] = right

    def _source(self, node: Any) -> str:
        return self.text(node.child_by_field_name("source")).strip("'\"`")

    def _import(self, node: Any) -> None:
        source = self._source(node)
        for clause in node.named_children:
            if clause.type != "import_clause":
                continue
            for part in clause.named_children:
                if part.type == "identifier":
                    self.imports[self.text(part)] = (source, "default")
                elif part.type == "namespace_import" and part.named_children:
                    self.imports[self.text(part.named_children[-1])] = (source, "*")
                elif part.type == "named_imports":
                    for item in part.named_children:
                        name = self.text(item.child_by_field_name("name"))
                        alias = self.text(item.child_by_field_name("alias")) or name
                        if name:
                            self.imports[alias] = (source, name)

    def _declare(self, node: Any) -> list[str]:
        names: list[str] = []
        if node.type in ("lexical_declaration", "variable_declaration"):
            for item in node.named_children:
                name, value = item.child_by_field_name("name"), item.child_by_field_name("value")
                if item.type != "variable_declarator" or name is None:
                    continue
                if name.type == "identifier":
                    match = re.fullmatch(r"require\(\s*['\"]([^'\"]+)['\"]\s*\)(?:\.([\w$]+))?", self.text(value).strip())
                    if match:
                        self.imports[self.text(name)] = (match.group(1), match.group(2) or "default")
                    else:
                        self.defs[self.text(name)] = item
                    names.append(self.text(name))
        elif node.type in ("function_declaration", "generator_function_declaration", "class_declaration",
                           "abstract_class_declaration"):
            name = self.text(node.child_by_field_name("name"))
            if name:
                self.defs[name] = node
                names.append(name)
        return names

    def _export(self, node: Any) -> None:
        source = self._source(node)
        declaration = node.child_by_field_name("declaration")
        default = any(child.type == "default" for child in node.children)
        if declaration is not None:
            for name in self._declare(declaration):
                self.exports[name] = name
                if default:
                    self.exports["default"] = name
            if default and "default" not in self.exports:
                self.exports["default"] = declaration
        value = node.child_by_field_name("value")
        if value is not None and default:
            self.exports["default"] = value
        for clause in node.named_children:
            if clause.type != "export_clause":
                continue
            for item in clause.named_children:
                name = self.text(item.child_by_field_name("name"))
                alias = self.text(item.child_by_field_name("alias")) or name
                self.exports[alias] = (source, name) if source else name
        if source and any(child.type == "*" for child in node.children):
            self.stars.append(source)


def _walk(node: Any) -> Iterator[Any]:
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.named_children))


def _unwrap(node: Any) -> Any:
    while node is not None and node.type in _WRAPPED and node.named_children:
        node = node.named_children[-1 if node.type == "type_assertion" else 0]
    return node


def _params(fn: Any) -> list[Any]:
    single = fn.child_by_field_name("parameter")
    if single is not None:
        return [single]
    group = fn.child_by_field_name("parameters")
    return [p for p in group.named_children if p.type != "comment"] if group is not None else []


def _param_parts(param: Any) -> tuple[Any, Any]:
    """(pattern, default) of a parameter, in JavaScript and TypeScript trees."""
    if param.type in ("required_parameter", "optional_parameter"):
        return param.child_by_field_name("pattern"), param.child_by_field_name("value")
    if param.type == "assignment_pattern":
        return param.child_by_field_name("left"), param.child_by_field_name("right")
    return param, None


def _pattern_names(pattern: Any, module: Any) -> list[tuple[str | None, str]]:
    """(property, local name) of `{ a, b: c, d = 1, ...rest }`; the property of `rest` is None."""
    out: list[tuple[str | None, str]] = []
    for item in pattern.named_children:
        if item.type == "pair_pattern":
            value = item.child_by_field_name("value")
            value = value.child_by_field_name("left") if value.type == "assignment_pattern" else value
            out.append((module.text(item.child_by_field_name("key")), module.text(value)))
        elif item.type in ("rest_pattern", "rest_element"):
            out.append((None, module.text(item).lstrip(". ")))
        elif item.type == "object_assignment_pattern":
            out.append((module.text(item.child_by_field_name("left")),) * 2)
        elif item.type != "comment":
            out.append((module.text(item),) * 2)
    return out


def _enclosing(node: Any, types: frozenset[str] | tuple[str, ...]) -> Any:
    node = node.parent
    while node is not None and node.type not in types:
        node = node.parent
    return node


class Reader:
    """Reads the HTTP calls of one project. `parse(path, content)` returns (bytes, tree root) or None."""

    def __init__(self, parse: Callable[[str, str], Any], root: str = "."):
        self.parse, self.root = parse, root
        self.modules: dict[str, tuple[Any, _Module | None]] = {}
        self._aliases: list[tuple[str, list[str]]] | None = None
        self._reaches: dict[tuple[int, int], bool] = {}
        self._open: set[tuple[int, int]] = set()
        self._cut = False
        self._scopes: dict[tuple[int, int], list[Any]] = {}
        self.steps = 0
        self.current = ""
        self.serial = 0

    # ── files ────────────────────────────────────────────────────────────────

    def _load(self, path: str, content: str | None = None) -> _Module | None:
        full = os.path.join(self.root, path)
        if content is None and path == self.current:  # its own content was given, maybe not on disk
            return self.modules[path][1]
        try:
            stamp = hash(content) if content is not None else (os.path.getmtime(full), os.path.getsize(full))
            known = self.modules.get(path)
            if known and known[0] == stamp:
                return known[1]
            if content is None:
                if os.path.getsize(full) > 1_000_000:
                    return None
                with open(full, encoding="utf-8", errors="ignore") as handle:
                    content = handle.read()
            parsed = self.parse(path, content)
            module = _Module(path, *parsed) if parsed else None
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
            return None
        if module:
            self.serial += 1
            module.serial = self.serial
        self.modules[path] = (stamp, module)
        return module

    def _alias_paths(self) -> list[tuple[str, list[str]]]:
        if self._aliases is None:
            self._aliases = []
            for name in ("tsconfig.json", "tsconfig.app.json", "tsconfig.base.json", "jsconfig.json"):
                try:
                    with open(os.path.join(self.root, name), encoding="utf-8") as handle:
                        text = re.sub(r"(?m)^\s*//.*$|/\*(?!\*?[\"'])[^\n]*?\*/", "", handle.read())
                    options = json.loads(re.sub(r",(\s*[}\]])", r"\1", text)).get("compilerOptions") or {}
                    base = options.get("baseUrl") or "."
                    for key, targets in (options.get("paths") or {}).items():
                        self._aliases.append((key, [os.path.join(base, t) for t in targets]))
                    if options.get("baseUrl"):
                        self._aliases.append(("*", [os.path.join(base, "*")]))
                except (OSError, ValueError, AttributeError, TypeError):
                    continue
            self._aliases += [(f"{p}/*", ["src/*", "app/*", "*"]) for p in ("@", "~", "@@", "~~")]
            self._aliases.append(("src/*", ["src/*"]))
        return self._aliases

    def _find(self, source: str, origin: str) -> str | None:
        if source.startswith("."):
            bases = [os.path.join(os.path.dirname(origin), source)]
        else:
            bases = []
            for key, targets in self._alias_paths():
                head, star, tail = key.partition("*")
                if (star and source.startswith(head) and source.endswith(tail)) or source == key:
                    middle = source[len(head):len(source) - len(tail)] if star else ""
                    bases += [t.replace("*", middle) for t in targets]
            # An alias declared in a bundler, or in a package of a monorepo: look above the importing file.
            if match := re.match(r"(?:@|~|@@|~~)/(.+)", source):
                folder = os.path.dirname(origin)
                while folder:
                    bases += [os.path.join(folder, match.group(1)), os.path.join(folder, "src", match.group(1))]
                    folder = os.path.dirname(folder)
        for base in bases:
            base = os.path.normpath(base)
            if base.startswith(".."):
                continue
            stem = re.sub(r"\.(?:js|mjs|jsx)$", "", base)
            for candidate in [base] + [s + e for s in dict.fromkeys((base, stem)) for e in _EXTENSIONS] \
                    + [os.path.join(base, "index" + e) for e in _EXTENSIONS]:
                if candidate.endswith(_EXTENSIONS) and os.path.isfile(os.path.join(self.root, candidate)):
                    return candidate
        return None

    # ── names ────────────────────────────────────────────────────────────────

    def _exported(self, module: _Module, name: str, depth: int) -> Any:
        if depth > _MAX_NAMES:
            return None
        entry = module.exports.get(name)
        if isinstance(entry, tuple):
            return self._imported(entry, module, depth + 1)
        if isinstance(entry, str):
            return self._name(entry, module, depth + 1)
        if entry is not None:
            return self._ref(entry, module, None, depth + 1)
        for source in module.stars:
            found = self._imported((source, name), module, depth + 1)
            if found is not None:
                return found
        # `import { api } from` a CommonJS module that exports an object.
        if name != "default" and "default" in module.exports:
            return self._member(self._exported(module, "default", depth + 1), name, depth + 1)
        return None

    def _imported(self, target: tuple[str, str], module: _Module, depth: int) -> Any:
        source, name = target
        if source in _PACKAGES:
            return Prim(_PACKAGES[source])
        path = self._find(source, module.path)
        other = self._load(path) if path else None
        if other is None:
            return None
        return Space(other) if name == "*" else self._exported(other, name, depth)

    def _name(self, name: str, module: _Module, depth: int) -> Any:
        if depth > _MAX_NAMES:
            return None
        node = module.defs.get(name)
        if node is not None:
            return self._ref(node, module, None, depth + 1)
        if name in module.imports:
            return self._imported(module.imports[name], module, depth + 1)
        return Prim(_GLOBALS[name]) if name in _GLOBALS else None

    def _typed(self, annotation: str, module: _Module, depth: int) -> Any:
        match = re.search(r"[A-Za-z_$][\w$]*", annotation or "")
        if not match:
            return None
        if match.group(0) in _CLIENT_TYPES:
            return Prim("client")
        found = self._name(match.group(0), module, depth + 1)
        return found if isinstance(found, Cls) else None

    def _ref(self, node: Any, module: _Module, env: Any, depth: int = 0) -> Any:
        """What an expression refers to: a client, a function, an object, a class… or None."""
        self._step()
        node = _unwrap(node)
        if node is None or depth > _MAX_NAMES:
            return None
        kind = node.type
        if kind == "variable_declarator":
            value = node.child_by_field_name("value")
            return (self._ref(value, module, env, depth + 1) if value is not None else None) or self._typed(
                module.text(node.child_by_field_name("type")), module, depth)
        if kind in _FUNCTIONS:
            return Fn(module, node)
        if kind == "object":
            return Obj(module, node)
        if kind in ("class_declaration", "class", "abstract_class_declaration"):
            return Cls(module, node)
        if kind in ("identifier", "shorthand_property_identifier"):
            name = module.text(node)
            local = self._local(node, name, module, env)
            if isinstance(local, list):
                return None
            if isinstance(local, Bound):
                return self._ref(local.node, local.module, local.env, depth + 1)
            if local is not None and local is not ABSENT:
                if local.type == "variable_declarator":
                    if local.child_by_field_name("name").type != "object_pattern":
                        return self._ref(local, module, env, depth + 1)
                    key = next((k for k, own in _pattern_names(local.child_by_field_name("name"), module)
                                if own == name), None)
                    owner = self._ref(local.child_by_field_name("value"), module, env, depth + 1)
                    return self._member(owner, key, depth + 1) if key else None
                return (
                    self._typed(module.text(local.child_by_field_name("type")), module, depth))
            return None if local is ABSENT else self._name(name, module, depth)
        if kind == "this":
            # An arrow function keeps the `this` of the place where it is written.
            scope = _enclosing(node, _OWN_THIS | {"class_body"})
            owner = scope if scope is None or scope.type == "class_body" else (
                scope.parent if scope.type == "method_definition" else _enclosing(scope, ("object",)))
            if owner is None or owner.type not in ("class_body", "object"):
                return None
            return Cls(module, owner.parent) if owner.type == "class_body" else Obj(module, owner)
        if kind == "member_expression":
            prop = module.text(node.child_by_field_name("property"))
            if prop in ("$axios", "$http"):
                return Prim("client")
            owner = self._ref(node.child_by_field_name("object"), module, env, depth + 1)
            if owner is None and module.text(node.child_by_field_name("object")) in ("window", "globalThis", "self"):
                return Prim(_GLOBALS[prop]) if prop in _GLOBALS else None
            return self._member(owner, prop, depth + 1)
        if kind == "new_expression":
            made = self._ref(node.child_by_field_name("constructor"), module, env, depth + 1)
            return made if isinstance(made, Cls) else None
        if kind == "call_expression":
            return self._made_by_call(node, module, env, depth)
        if kind in ("binary_expression", "ternary_expression"):
            for child in reversed(node.named_children):
                found = self._ref(child, module, env, depth + 1)
                if found is not None:
                    return found
        return None

    def _made_by_call(self, node: Any, module: _Module, env: Any, depth: int) -> Any:
        callee, args = node.child_by_field_name("function"), self._args(node)
        text = module.text(callee)
        if text.split(".")[-1] in ("useCallback", "useMemo", "markRaw", "memoize", "debounce", "throttle") and args:
            inner = self._ref(args[0], module, env, depth + 1)
            if text.endswith("useMemo") and isinstance(inner, Fn):
                return next((f for v in self._returns(inner.node)
                             if (f := self._ref(v, module, env, depth + 1)) is not None), None)
            return inner
        if text == "inject" and args:  # Angular
            return self._typed(module.text(args[0]), module, depth)
        if text == "Object.freeze" and args:
            return self._ref(args[0], module, env, depth + 1)
        if callee is not None and callee.type == "member_expression" \
                and module.text(callee.child_by_field_name("property")) in _FACTORIES:
            owner = self._ref(callee.child_by_field_name("object"), module, env, depth + 1)
            if isinstance(owner, Prim):
                base = self._prop(args[0], ("baseURL", "baseUrl", "prefixUrl", "prefix"), module, env) if args else None
                return Prim(owner.kind, base or owner.base, module)
            if isinstance(owner, Cls) and module.text(callee.child_by_field_name("property")) == "instance":
                return owner
        made = self._ref(callee, module, env, depth + 1)
        if made is None:  # `promisify(superagent)`, `withRetry(axios.create())`: still that client
            return next((p for a in args[:2] if isinstance(p := self._ref(a, module, env, depth + 1), Prim)), None)
        if isinstance(made, Fn):  # `useApi()` returns the client
            for value in self._returns(made.node):
                found = self._ref(value, made.module, None, depth + 2)
                if found is not None and not isinstance(found, Fn):
                    return found
        return None

    def _member(self, owner: Any, name: str, depth: int) -> Any:
        if owner is None or depth > _MAX_NAMES:
            return None
        if isinstance(owner, Space):
            return self._exported(owner.module, name, depth + 1)
        if isinstance(owner, Obj):
            for item in owner.node.named_children:
                if item.type == "method_definition" and owner.module.text(item.child_by_field_name("name")) == name:
                    return Fn(owner.module, item)
                if item.type == "pair" and owner.module.text(item.child_by_field_name("key")).strip("'\"") == name:
                    return self._ref(item.child_by_field_name("value"), owner.module, None, depth + 1)
                if item.type == "shorthand_property_identifier" and owner.module.text(item) == name:
                    return self._ref(item, owner.module, None, depth + 1)
        if isinstance(owner, Cls):
            return self._class_member(owner, name, depth)
        return None

    def _class_member(self, owner: Cls, name: str, depth: int) -> Any:
        module, body = owner.module, owner.node.child_by_field_name("body")
        for item in body.named_children if body is not None else ():
            field = module.text(item.child_by_field_name("name") or item.child_by_field_name("property"))
            if item.type == "method_definition":
                if field == name:
                    return Fn(module, item)
                if field == "constructor":
                    for param in _params(item):
                        pattern, _ = _param_parts(param)
                        if module.text(pattern) == name:
                            return self._typed(module.text(param.child_by_field_name("type")), module, depth)
                    for sub in _walk(item.child_by_field_name("body") or item):
                        if sub.type == "assignment_expression" \
                                and module.text(sub.child_by_field_name("left")) == f"this.{name}":
                            return self._ref(sub.child_by_field_name("right"), module, None, depth + 1)
            elif field == name:
                value = item.child_by_field_name("value")
                found = self._ref(value, module, None, depth + 1) if value is not None else None
                found = found or self._typed(module.text(item.child_by_field_name("type")), module, depth)
                if found is not None:
                    return found
        heritage = next((c for c in owner.node.named_children if c.type == "class_heritage"), None)
        if heritage is not None:
            match = re.search(r"extends\s+([\w$]+)", module.text(heritage))
            parent = self._name(match.group(1), module, depth + 1) if match else None
            if isinstance(parent, Cls) and parent.node != owner.node:
                return self._class_member(parent, name, depth + 1) if depth < _MAX_NAMES else None
        return None

    def _local(self, node: Any, name: str, module: _Module, env: Any) -> Any:
        """The parameter or local variable `name` refers to at `node`; None when it is not local."""
        scope = _enclosing(node, _FUNCTIONS)
        while scope is not None:
            if env is not None and (scope.id, name) in env:
                return env[(scope.id, name)]
            for param in _params(scope):
                pattern, _ = _param_parts(param)
                if pattern is not None and (module.text(pattern) == name or (
                        pattern.type in ("object_pattern", "array_pattern")
                        and re.search(rf"(?<![\w$]){re.escape(name)}(?![\w$])", module.text(pattern)))):
                    return param
            for item in self._variables(scope, module):
                if self._declares(item, name, module):
                    return item
            scope = _enclosing(scope, _FUNCTIONS)
        return None

    def _variables(self, scope: Any, module: _Module) -> list[Any]:
        key = (module.serial, scope.id)
        if key not in self._scopes:
            body = scope.child_by_field_name("body")
            self._scopes[key] = [item for item in _walk(body) if item.type == "variable_declarator"
                                 and item.child_by_field_name("value") is not None
                                 and _enclosing(item, _FUNCTIONS) == scope] if body is not None else []
        return self._scopes[key]

    @staticmethod
    def _declares(item: Any, name: str, module: _Module) -> bool:
        target = item.child_by_field_name("name")
        if target.type == "object_pattern":
            return any(name == own for _, own in _pattern_names(target, module))
        return module.text(target) == name

    def _declared(self, item: Any, name: str, module: _Module, env: Any) -> Any:
        """(node, module, env) of `name` in `const name = …` or `const { name, ...rest } = …`; None if unknown."""
        target, value = item.child_by_field_name("name"), item.child_by_field_name("value")
        if value is None:
            return None
        if target.type != "object_pattern":
            return value, module, env
        key = next((key for key, own in _pattern_names(target, module) if own == name), None)
        if key is None:  # `...rest`: the whole object is close enough
            return value, module, env
        found = self._prop(value, (key,), module, env)
        return None if found is ABSENT else found

    # ── values ───────────────────────────────────────────────────────────────

    def _step(self) -> None:
        self.steps += 1
        if self.steps > _MAX_STEPS:
            raise _Budget

    @staticmethod
    def _args(call: Any) -> list[Any]:
        group = call.child_by_field_name("arguments")
        return [a for a in group.named_children if a.type != "comment"] if group is not None else []

    def _bound_args(self, call: Any, module: _Module, env: Any) -> list[Bound]:
        out: list[Bound] = []
        for arg in self._args(call):
            if arg.type != "spread_element":
                out.append(Bound(arg, module, env))
                continue
            inner = arg.named_children[0] if arg.named_children else None
            rest = self._local(inner, module.text(inner), module, env) \
                if inner is not None and inner.type == "identifier" else None
            if not isinstance(rest, list):  # unknown number of arguments: the following ones are unknown too
                break
            out += rest
        return out

    @staticmethod
    def _returns(fn: Any) -> list[Any]:
        body = fn.child_by_field_name("body")
        if body is None:
            return []
        if body.type != "statement_block":
            return [body]
        return [n.named_children[0] for n in _walk(body)
                if n.type == "return_statement" and n.named_children and _enclosing(n, _FUNCTIONS) == fn]

    def _value(self, node: Any, module: _Module, env: Any, depth: int = 0) -> list[str]:
        """Possible strings of an expression. Unknown parts are `{name}`; an absent argument is ''."""
        self._step()
        node = _unwrap(node)
        if node is None:
            return [""]
        text, kind = module.text(node), node.type
        unknown = ["{" + re.sub(r"[^\w.$]", "", text)[:60] + "}"]
        if depth > _MAX_DEPTH * 4:
            return unknown
        if kind == "string":
            return [text[1:-1]]
        if kind == "number":
            return [text]
        if kind in ("null", "undefined"):
            return [""]
        if kind == "template_string":
            parts, position = [[]], node.start_byte + 1
            options: list[list[str]] = []
            for child in node.named_children:
                if child.type != "template_substitution":
                    continue
                options.append([module.src[position:child.start_byte].decode("utf8", "ignore")])
                options.append(self._value(child.named_children[0], module, env, depth + 1)
                               if child.named_children else [""])
                position = child.end_byte
            options.append([module.src[position:node.end_byte - 1].decode("utf8", "ignore")])
            for option in options:
                parts = [p + [o] for p in parts for o in option][:_MAX_ALTERNATIVES]
            return ["".join(p) for p in parts]
        if kind == "binary_expression":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            operator = module.text(node.child_by_field_name("operator"))
            if operator == "+":
                return [a + b for a in self._value(left, module, env, depth + 1)
                        for b in self._value(right, module, env, depth + 1)][:_MAX_ALTERNATIVES]
            if operator in ("||", "??"):
                first = [v for v in self._value(left, module, env, depth + 1) if v]
                # `process.env.API || "/api"`: the written default says more than the variable.
                if first and not all(re.fullmatch(r"\{[^}]*\}", v) for v in first):
                    return first
                second = [v for v in self._value(right, module, env, depth + 1) if v]
                return second or first or [""]
            return unknown
        if kind == "ternary_expression":
            known = self._truth(node.child_by_field_name("condition"), module, env, depth + 1)
            out: list[str] = []
            if known is not False:
                out += self._value(node.child_by_field_name("consequence"), module, env, depth + 1)
            if known is not True:
                out += self._value(node.child_by_field_name("alternative"), module, env, depth + 1)
            return list(dict.fromkeys(out))[:_MAX_ALTERNATIVES]
        if kind == "identifier":
            found = self._binding(node, module, env)
            if found is ABSENT:
                return [""]
            return self._value(*found, depth + 1) if found else unknown
        if kind == "member_expression":
            found = self._owned(node, module, env, depth)
            return self._value(*found, depth + 1) if found else unknown
        if kind == "new_expression" and module.text(node.child_by_field_name("constructor")) == "URL":
            args = self._args(node)
            return self._value(args[0], module, env, depth + 1) if args else unknown
        if kind == "call_expression":
            return self._called_value(node, module, env, depth) or unknown
        return unknown

    def _called_value(self, node: Any, module: _Module, env: Any, depth: int) -> list[str] | None:
        callee, args = node.child_by_field_name("function"), self._args(node)
        if callee is None:
            return None
        if callee.type == "member_expression":
            method, owner = module.text(callee.child_by_field_name("property")), callee.child_by_field_name("object")
            if method == "join" and _unwrap(owner).type == "array":
                glue = self._value(args[0], module, env, depth + 1)[0] if args else ","
                out = [""]
                for i, item in enumerate(_unwrap(owner).named_children):
                    out = [o + (glue if i else "") + v for o in out
                           for v in self._value(item, module, env, depth + 1)][:_MAX_ALTERNATIVES]
                return out
            if method in ("toUpperCase", "toLowerCase", "toString", "trim", "replace", "concat"):
                values = self._value(owner, module, env, depth + 1)
                if method == "concat" and args:
                    return [v + w for v in values for w in self._value(args[0], module, env, depth + 1)]
                return values
        elif module.text(callee) in ("String", "encodeURIComponent", "encodeURI", "unref", "toValue") and args:
            return self._value(args[0], module, env, depth + 1)
        target = self._ref(callee, module, env)
        if isinstance(target, Fn) and depth < _MAX_DEPTH * 3:
            inner = self._bind(target, self._bound_args(node, module, env))
            out = [v for r in self._returns(target.node) for v in self._value(r, target.module, inner, depth + 2)]
            if out:
                return list(dict.fromkeys(out))[:_MAX_ALTERNATIVES]
        # `generatePath("/orders/:id", …)`: a path builder keeps the path it was given.
        first = self._value(args[0], module, env, depth + 1) if args and target is None else []
        return first if first and first[0].startswith("/") else None

    def _truth(self, node: Any, module: _Module, env: Any, depth: int) -> bool | None:
        node = _unwrap(node)
        if node is not None and node.type == "identifier":
            local = self._local(node, module.text(node), module, env)
            if local is ABSENT:
                return False
            if isinstance(local, Bound):
                return any(self._value(local.node, local.module, local.env, depth + 1))
        return None

    def _binding(self, node: Any, module: _Module, env: Any) -> Any:
        """(node, module, env) of the expression an identifier stands for, ABSENT, or None if unknown."""
        name = module.text(node)
        local = self._local(node, name, module, env)
        if local is ABSENT:
            return ABSENT
        if isinstance(local, list):
            return None
        if isinstance(local, Bound):
            return tuple(local)
        if local is not None:
            return self._declared(local, name, module, env) if local.type == "variable_declarator" else None
        found = module.defs.get(name)
        if found is not None and found.type == "variable_declarator" and found.child_by_field_name("value") is not None:
            return found.child_by_field_name("value"), module, None
        if name in module.imports:
            source, exported = module.imports[name]
            path = None if source in _PACKAGES else self._find(source, module.path)
            other = self._load(path) if path else None
            entry = other.exports.get(exported) if other else None
            if isinstance(entry, str) and entry in other.defs:
                value = other.defs[entry].child_by_field_name("value")
                return (value, other, None) if value is not None else None
            if entry is not None and not isinstance(entry, (str, tuple)):
                return entry, other, None
        return None

    def _prop(self, node: Any, names: tuple[str, ...], module: _Module, env: Any, depth: int = 0) -> Any:
        """(node, module, env) of a property of an object expression; ABSENT if it has none; None if unknown."""
        self._step()
        node = _unwrap(node)
        if node is None:
            return ABSENT
        if depth > _MAX_DEPTH * 2:
            return None
        if node.type == "identifier":
            found = self._binding(node, module, env)
            return ABSENT if found is ABSENT else (
                self._prop(found[0], names, found[1], found[2], depth + 1) if found else None)
        if node.type == "member_expression":
            found = self._owned(node, module, env, depth)
            return self._prop(found[0], names, found[1], found[2], depth + 1) if found else None
        if node.type == "call_expression":
            made = self._ref(node.child_by_field_name("function"), module, env)
            values = self._returns(made.node) if isinstance(made, Fn) else []
            return self._prop(values[0], names, made.module,
                              self._bind(made, self._bound_args(node, module, env)), depth + 1) if values else None
        if node.type == "binary_expression":
            sides = [self._prop(c, names, module, env, depth + 1) for c in node.named_children]
            return next((x for x in sides if x is not None and x is not ABSENT), None if None in sides else ABSENT)
        if node.type in ("null", "undefined", "false"):
            return ABSENT
        if node.type != "object":
            return None
        result: Any = ABSENT
        for item in node.named_children:
            if item.type == "pair" and module.text(item.child_by_field_name("key")).strip("'\"") in names:
                result = (item.child_by_field_name("value"), module, env)
            elif item.type == "shorthand_property_identifier" and module.text(item) in names:
                result = self._shorthand(item, module, env)
            elif item.type == "spread_element" and item.named_children:
                inner = self._prop(item.named_children[0], names, module, env, depth + 1)
                if inner is not ABSENT and (inner is not None or result is ABSENT):
                    result = inner
        return result

    def _shorthand(self, item: Any, module: _Module, env: Any) -> Any:
        found = self._binding(item, module, env)
        return found if found is ABSENT or found else None

    def _owned(self, node: Any, module: _Module, env: Any, depth: int) -> Any:
        """(node, module, env) of `config.apiUrl` or `this.base`, or None."""
        owner, prop = node.child_by_field_name("object"), module.text(node.child_by_field_name("property"))
        if owner is not None and owner.type == "this":
            holder = self._ref(owner, module, env)
            if isinstance(holder, Cls):
                body = holder.node.child_by_field_name("body")
                for item in body.named_children if body is not None else ():
                    name = item.child_by_field_name("name") or item.child_by_field_name("property")
                    if item.type != "method_definition" and module.text(name) == prop \
                            and item.child_by_field_name("value") is not None:
                        return item.child_by_field_name("value"), module, None
                return None
        if owner is None or owner.type not in ("identifier", "member_expression", "this"):
            return None
        found = self._prop(owner, (prop,), module, env, depth + 1) if owner.type != "this" else None
        return None if found is ABSENT else found

    def _bind(self, fn: Fn, args: list[Bound]) -> dict[Any, Any]:
        """The environment of a call: each parameter tied to its argument."""
        bound: dict[Any, Any] = {}
        for index, param in enumerate(_params(fn.node)):
            pattern, default = _param_parts(param)
            if pattern is None:
                continue
            if pattern.type in ("rest_pattern", "rest_element"):
                bound[(fn.node.id, fn.module.text(pattern).lstrip(". "))] = args[index:]
                continue
            arg = args[index] if index < len(args) else None
            if pattern.type == "object_pattern":
                for item in pattern.named_children:
                    left, fallback = item, None
                    if item.type == "object_assignment_pattern":
                        left, fallback = item.child_by_field_name("left"), item.child_by_field_name("right")
                    if item.type in ("rest_pattern", "rest_element") and arg is not None:
                        bound[(fn.node.id, fn.module.text(item).lstrip(". "))] = arg
                    if left.type not in ("shorthand_property_identifier_pattern", "identifier"):
                        continue
                    name = fn.module.text(left)
                    found = self._prop(arg.node, (name,), arg.module, arg.env) if arg is not None else ABSENT
                    if found is ABSENT:
                        bound[(fn.node.id, name)] = Bound(fallback, fn.module, bound) if fallback is not None else ABSENT
                    elif found:
                        bound[(fn.node.id, name)] = Bound(*found)
                continue
            key = (fn.node.id, fn.module.text(pattern))
            if arg is not None:
                bound[key] = arg
            else:
                bound[key] = Bound(default, fn.module, bound) if default is not None else ABSENT
        return bound

    # ── calls ────────────────────────────────────────────────────────────────

    def _method(self, options: Any, module: _Module, env: Any) -> list[str]:
        found = self._prop(options, ("method", "type"), module, env) if options is not None else ABSENT
        if found is ABSENT:
            return ["GET"]
        verbs = [v.upper() for v in self._value(*found)] if found else ["ALL"]
        return [v if v in _HTTP_VERBS else ("GET" if not v else "ALL") for v in verbs]

    def _primitive(self, client: Prim, verb: str | None, args: list[Bound]) -> list[tuple[str, str]]:
        if not args:
            return []
        first, config = args[0], None
        if _EXTERNAL.match(first.module.text(first.node)):
            return []  # another company's service, written in the call itself
        if verb is None:
            own_url = self._prop(first.node, ("url",), first.module, first.env)
            is_config = _unwrap(first.node).type == "object" or (
                len(args) == 1 and client.kind == "client" and own_url not in (None, ABSENT))
            config = first if is_config else (args[1] if len(args) > 1 else None)
            found = own_url if is_config else tuple(first)
            if found in (None, ABSENT):
                return []
            verbs = self._method(*config) if config is not None else ["GET"]
            paths = self._value(*found)
        else:
            verbs, paths = [verb], self._value(*first)
        base = client.base
        if config is not None:
            own = self._prop(config.node, ("baseURL", "baseUrl"), config.module, config.env)
            base = own if own not in (None, ABSENT) else base
        if base not in (None, ABSENT):
            prefix = self._value(*base)[0].rstrip("/")
            paths = [p if re.match(r"https?://", p) else prefix + "/" + p.lstrip("/") for p in paths]
        return [(v, p) for v in dict.fromkeys(verbs) for p in paths]

    def _reach(self, fn: Fn, depth: int = 0) -> bool:
        """Does this function end up in an HTTP client? Remembered, because most functions do not."""
        key = (fn.module.serial, fn.node.id)
        if key in self._reaches:
            return self._reaches[key]
        if depth > _MAX_DEPTH or key in self._open:
            self._cut = True
            return False
        if not depth:
            self._cut = False
        self._open.add(key)
        body, found = fn.node.child_by_field_name("body"), False
        try:
            for node in _walk(body) if body is not None else ():
                if node.type != "call_expression":
                    continue
                target, _ = self._target(node, fn.module, None)
                if isinstance(target, Prim) or (isinstance(target, Fn) and self._reach(target, depth + 1)):
                    found = True
                    break
        finally:
            self._open.discard(key)
        # A "no" reached by cutting a cycle is only valid for where the question started.
        if found or not self._cut or not depth:
            self._reaches[key] = found
        return found

    def _target(self, call: Any, module: _Module, env: Any) -> tuple[Any, str | None]:
        callee = _unwrap(call.child_by_field_name("function"))
        if callee is None:
            return None, None
        if callee.type == "member_expression":
            prop = module.text(callee.child_by_field_name("property"))
            if prop in _VERBS or prop == "request":
                owner = self._ref(callee.child_by_field_name("object"), module, env)
                if isinstance(owner, Prim):
                    return owner, _VERBS.get(prop)
        found = self._ref(callee, module, env)
        return (found if isinstance(found, (Prim, Fn)) else None), None

    def _requests(self, call: Any, module: _Module, env: Any, depth: int = 0) -> list[tuple[str, str]]:
        """(verb, raw path) of every request a call ends up making."""
        self._step()
        target, verb = self._target(call, module, env)
        args = self._bound_args(call, module, env)
        if isinstance(target, Prim):
            return self._primitive(target, verb, args)
        if not isinstance(target, Fn) or depth >= _MAX_DEPTH or not self._reach(target):
            return []
        return self._inside(target, self._bind(target, args), depth + 1)

    def _inside(self, fn: Fn, env: Any, depth: int) -> list[tuple[str, str]]:
        body, out = fn.node.child_by_field_name("body"), []
        for node in _walk(body) if body is not None else ():
            if node.type == "call_expression":
                out += self._requests(node, fn.module, env, depth)
        return out

    def calls(self, path: str, content: str) -> list[dict[str, str | int]]:
        """The requests written in this file: `{method, path, caller, line}`."""
        if not _WORTH.search(content):
            return []
        self.steps, self.current = 0, ""
        module = self._load(path, content)
        if module is None:
            return []
        self.current = path
        out: dict[tuple[str, str, str], dict[str, str | int]] = {}
        try:
            for node in _walk(module.root):
                if node.type != "call_expression":
                    continue
                made = {(v, p) for v, raw in self._requests(node, module, None) if (p := clean_path(raw))}
                if not made:
                    continue
                target, _ = self._target(node, module, None)
                if isinstance(target, Fn):
                    # What the function requests by itself belongs to the function, not to each caller.
                    made -= {(v, p) for v, raw in self._inside(target, None, 1) if (p := clean_path(raw))}
                caller, line = _caller(node, module), node.start_point[0] + 1
                for verb, route in sorted(made):
                    out.setdefault((verb, route, caller),
                                   {"method": verb, "path": route, "caller": caller, "line": line})
        except (_Budget, RecursionError):
            pass
        return list(out.values())


def _caller(node: Any, module: _Module) -> str:
    """Name of the function that makes the call, or the file name."""
    scope = _enclosing(node, _FUNCTIONS)
    while scope is not None:
        name = module.text(scope.child_by_field_name("name"))
        if not name and scope.parent is not None and scope.parent.type in (
                "variable_declarator", "pair", "public_field_definition", "field_definition"):
            holder = scope.parent
            name = module.text(holder.child_by_field_name("name") or holder.child_by_field_name("key")
                               or holder.child_by_field_name("property"))
        if re.fullmatch(r"[\w$]+", name or ""):
            return name
        scope = _enclosing(scope, _FUNCTIONS)
    return os.path.basename(module.path)


def clean_path(raw: str) -> str | None:
    """`{API_URL}/articles/{slug}?x=1` -> `/articles/{id}`; None when the route is not known."""
    path = re.sub(r"^https?://[^/{]*", "", raw.strip())
    while match := re.match(r"\{([^}]*)\}", path):
        rest = path[match.end():]
        if not rest or not (_BASE_NAME.search(match.group(1)) and (rest[0] in "/{" or rest[0].isalpha())):
            return None
        path = rest
    path = path.split("?", 1)[0].split("#", 1)[0]
    path = re.sub(r"(?<=[^/{}])\{[^}]*\}$", "", path)  # `/orders${query}`
    path = re.sub(r"\{[^}]*\}|(?<=/):[A-Za-z_$][\w$]*", "{id}", path)
    path = "/" + "/".join(part for part in path.split("/") if part)
    # `/api/{id}`: only the base is known, not which resource is requested.
    if re.fullmatch(r"(?:/(?:api|rest|v\d+))*(?:/\{id\}.*)?", path):
        return None
    if re.search(r"[\s'\"`<>\\]", path) or not re.search(r"/[A-Za-z_]", path) \
            or re.search(r"\.(?:json|html|svg|png|css|js|md|txt)$", path):
        return None
    return path
