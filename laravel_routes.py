"""Routes a Laravel or Lumen route file declares, as the framework registers them.

`Route::resource('articles/{article}/comments', 'CommentController')` is several routes, and its
group, its chain (`Route::prefix('v1')->get(…)`) or its options change them. Reads text only: it
never runs the project.
"""
from __future__ import annotations

import os
import re
from collections.abc import Iterator
from typing import NamedTuple

_HEAD = re.compile(r"(?:\bRoute\s*::\s*|\$(?:router|route)\s*->\s*)(?=\w+\s*\()")
_NAME = re.compile(r"\s*(\w+)\s*\(")
_NEXT = re.compile(r"\s*->\s*(?=\w+\s*\()")
# Strings and comments: a bracket or a route written inside them is not code.
_OPAQUE = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|/\*.*?\*/|//[^\n]*|#(?!\[)[^\n]*", re.S)
_STRING = re.compile(r"^\s*(['\"])(.*)\1\s*$", re.S)
_STRINGS = re.compile(r"'([^']*)'|\"([^\"]*)\"")
_PAIR = re.compile(r"^\s*['\"]([^'\"]*)['\"]\s*=>\s*(.+)$", re.S)
_CLASS = re.compile(r"([\w\\]+)::class")
_VERBS = ("get", "post", "put", "patch", "delete")
_REST = (("GET", "", "index"), ("GET", "/create", "create"), ("POST", "", "store"), ("GET", "/*", "show"),
         ("GET", "/*/edit", "edit"), ("PUT", "/*", "update"), ("PATCH", "/*", "update"), ("DELETE", "/*", "destroy"))

Route = tuple[int, str, str, str]            # (line, VERB, path, `Controller.method`)


class _Call(NamedTuple):
    name: str
    args: list[str]
    start: int                               # of the arguments, in the file
    end: int


def _without_comments(text: str) -> str:
    return _OPAQUE.sub(lambda m: m.group(0) if m.group(0)[0] in "'\"" else re.sub(r"[^\n]", " ", m.group(0)), text)


def _split(text: str) -> list[str]:
    """Arguments of a call or items of an array, split at the commas of the first level."""
    out, depth, last = [], 0, 0
    strings = {m.start(): m.end() for m in _OPAQUE.finditer(text)}
    i = 0
    while i < len(text):
        if i in strings:
            i = strings[i]
            continue
        c = text[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and not depth:
            out.append(text[last:i])
            last = i + 1
        i += 1
    return [x for x in [*out, text[last:]] if x.strip()]


def _closing(text: str, start: int, end: int) -> int:
    """Index of the parenthesis that closes the one before `start`, or -1."""
    depth, i = 1, start
    while i < end:
        c = text[i]
        if c in "'\"":
            m = _OPAQUE.match(text, i)
            if not m:
                return -1
            i = m.end()
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if not depth:
                return i
        i += 1
    return -1


def _string(arg: str) -> str | None:
    m = _STRING.match(arg or "")
    return m.group(2) if m and m.group(1) not in m.group(2) else None


def _items(arg: str) -> list[str]:
    """Items of a literal array, `[…]` or `array(…)`."""
    m = re.match(r"^\s*(?:\[(.*)\]|array\s*\((.*)\))\s*$", arg or "", re.S)
    return _split(m.group(1) if m.group(1) is not None else m.group(2)) if m else []


def _pairs(arg: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for x in _items(arg) if (m := _PAIR.match(x))}


def _names(args: list[str]) -> list[str]:
    return [a or b for x in args for a, b in _STRINGS.findall(x)]


def _controller(arg: str) -> str:
    m = _CLASS.search(arg or "")
    return (m.group(1) if m else _string(arg) or "").split("\\")[-1]


def _handler(arg: str, controller: str) -> str:
    """`Controller.method` of the second argument; empty for a closure."""
    if "uses" in (options := _pairs(arg)):                   # Lumen: ['as' => 'x', 'uses' => 'Ctrl@m']
        arg = options["uses"]
    text = _string(arg)
    if text and "@" in text:
        owner, _, method = text.partition("@")
        return f"{owner.split(chr(92))[-1]}.{method}"
    if text and re.fullmatch(r"\w+", text):
        return f"{controller}.{text}" if controller else f"{text}.__invoke"
    items = _items(arg)
    if len(items) == 2 and _CLASS.search(items[0]):
        return f"{_controller(items[0])}.{_string(items[1]) or ''}"
    if re.match(r"^\s*[\w\\]+::class\s*$", arg or ""):
        return f"{_controller(arg)}.__invoke"
    return ""


def parameter(resource: str) -> str:
    """Name Laravel gives to the parameter of a resource: `order-items` → `order_item`."""
    word = resource.strip("/").replace("-", "_")
    for ending, single in (("ies", "y"), ("sses", "ss"), ("shes", "sh"), ("ches", "ch"), ("xes", "x"),
                           ("uses", "us"), ("people", "person"), ("children", "child")):
        if word.endswith(ending) and len(word) > len(ending) + (ending == "ies"):
            return word[:-len(ending)] + single
    if word in ("people", "children"):
        return {"people": "person", "children": "child"}[word]
    return word[:-1] if word.endswith("s") and not word.endswith(("ss", "us", "is", "news", "series")) else word


def _resource(name: str, controller: str, options: dict[str, str], chain: list[_Call],
              api: bool) -> Iterator[tuple[str, str, str]]:
    only, excluded, named, shallow = None, set(), {}, False
    if "only" in options:
        only = set(_names([options["only"]]))
    if "except" in options:
        excluded = set(_names([options["except"]]))
    if "parameters" in options:
        named = _pairs(options["parameters"])
    for call in chain:
        if call.name == "only":
            only = set(_names(call.args))
        elif call.name == "except":
            excluded = set(_names(call.args))
        elif call.name == "parameters" and call.args:
            named = _pairs(call.args[0])
        elif call.name == "parameter" and len(call.args) == 2:
            named = {**named, _string(call.args[0]) or "": call.args[1]}
        elif call.name == "shallow":
            shallow = True
    parents, _, last = name.strip("/").rpartition("/")
    nested = last.split(".")

    def slot(resource: str) -> str:
        return "{" + (_string(named.get(resource, "")) or parameter(resource)) + "}"

    before = "/".join(x for r in nested[:-1] for x in (r, slot(r)))
    collection = "/".join(x for x in (parents, before, nested[-1]) if x)
    member = "/".join(x for x in (parents, "" if shallow else before, nested[-1]) if x)
    for verb, suffix, method in _REST:
        if (api and method in ("create", "edit")) or method in excluded or (only is not None and method not in only):
            continue
        base = member if "*" in suffix else collection
        yield verb, base + suffix.replace("*", slot(nested[-1])), f"{controller}.{method}"


def routes(text: str, prefix: str = "") -> list[Route]:
    """Every route of the file, in the order it declares them. `prefix` is the one of the whole file."""
    if not _HEAD.search(text):
        return []
    code = _without_comments(text)
    out: list[Route] = []

    def add(position: int, verb: str, parts: list[str], handler: str) -> None:
        path = "/" + "/".join(x for p in parts for x in p.split("/") if x)
        out.append((code[:position].count("\n") + 1, verb, path, handler))

    def read(start: int, end: int, parts: list[str], controller: str) -> None:
        while head := _HEAD.search(code, start, end):
            chain: list[_Call] = []
            at = head.end()
            while name := _NAME.match(code, at, end):
                close = _closing(code, name.end(), end)
                if close < 0:
                    break
                chain.append(_Call(name.group(1), _split(code[name.end():close]), name.end(), close))
                follows = _NEXT.match(code, close + 1, end)
                at = close + 1
                if not follows:
                    break
                at = follows.end()
            start = max(at, head.end())
            statement(head.start(), chain, parts, controller)

    def statement(position: int, chain: list[_Call], parts: list[str], controller: str) -> None:
        inside = list(parts)
        for i, call in enumerate(chain):
            name, args = call.name.lower(), call.args
            if name == "prefix" and args:
                inside.append(_string(args[0]) or "")
            elif name == "controller" and args:
                controller = _controller(args[0])
            elif name == "group":
                options = _pairs(args[0]) if len(args) > 1 else {}
                read(call.start, call.end, [*inside, _string(options.get("prefix", "")) or ""],
                     _controller(options["controller"]) if "controller" in options else controller)
                return
            elif name in ("resource", "apiresource") and len(args) > 1 and (path := _string(args[0])):
                options = _pairs(args[2]) if len(args) > 2 else {}
                for verb, route, handler in _resource(path, _controller(args[1]), options, chain[i + 1:],
                                                      name == "apiresource"):
                    add(position, verb, [*inside, route], handler)
                return
            elif name in ("resources", "apiresources") and args:
                options = _pairs(args[1]) if len(args) > 1 else {}
                for path, owner in _pairs(args[0]).items():
                    for verb, route, handler in _resource(path, _controller(owner), options, [],
                                                          name == "apiresources"):
                        add(position, verb, [*inside, route], handler)
                return
            elif name in (*_VERBS, "any", "match"):
                verbs = _names(args[:1]) if name == "match" else _VERBS if name == "any" else (name,)
                rest = args[1:] if name == "match" else args
                if rest and (path := _string(rest[0])) is not None:
                    late = [_string(c.args[0]) or "" for c in chain[i + 1:] if c.name == "prefix" and c.args]
                    for verb in verbs:
                        if verb.lower() in _VERBS:
                            add(position, verb.upper(), [*parts, *late, *inside[len(parts):], path],
                                _handler(rest[1], controller) if len(rest) > 1 else "")
                return

    read(0, len(code), [prefix], "")
    return out


_PROVIDER_PREFIX = re.compile(r"prefix\(\s*['\"]([^'\"]*)['\"]\s*\)[\s\S]{0,200}?base_path\(\s*['\"]([^'\"]+)['\"]")
_BOOTSTRAP_API = re.compile(r"\bapi\s*:\s*[^,]*?['\"]/?(?:\.\./)*([\w./-]+\.php)['\"]")
_BOOTSTRAP_PREFIX = re.compile(r"\bapiPrefix\s*:\s*['\"]([^'\"]*)['\"]")


def file_prefix(root: str, path: str) -> str:
    """Prefix the application gives to a whole route file, outside it.

    `Route::prefix('api')->group(base_path('routes/api.php'))` in RouteServiceProvider, or
    `withRouting(api: __DIR__.'/../routes/api.php')` in bootstrap/app.php since Laravel 11.
    """
    def text(rel: str) -> str:
        try:
            with open(os.path.join(root, rel), encoding="utf-8", errors="ignore") as handle:
                return handle.read()
        except OSError:
            return ""

    for prefix, file in _PROVIDER_PREFIX.findall(text("app/Providers/RouteServiceProvider.php")):
        file = file.strip("/")
        if path.endswith(file) or file.endswith(path):
            return prefix.strip("/")
    bootstrap = text("bootstrap/app.php")
    if "withRouting" in bootstrap and (m := _BOOTSTRAP_API.search(bootstrap)) and path.endswith(m.group(1).strip("/")):
        named = _BOOTSTRAP_PREFIX.search(bootstrap)
        return named.group(1).strip("/") if named else "api"
    return ""


_METHOD = re.compile(r"\bfunction\s+(\w+)\s*\(([^)]*)\)")
_MODEL_ARGUMENT = re.compile(r"(?:^|,)\s*\??\\?((?:\w+\\)*[A-Z]\w*)\s+\$(\w+)")


def unbound_models(old: list[Route], new: list[Route], controllers: dict[str, str]) -> list[tuple[int, str, str, str, str]]:
    """Models that a change of route stops binding: (line, route, `Controller.method`, model, argument).

    Laravel fills `Comment $comment` from the `{comment}` of the route. Moving a resource from
    `comments` to `notes` renames it to `{note}`, and the method receives an empty model with no
    error. `controllers` maps a class name to its code.
    """
    def slots(route: Route) -> set[str]:
        return set(re.findall(r"\{(\w+)", route[2]))

    before = {(r[1], r[3]): slots(r) for r in old if r[3]}
    known, found = {(r[1], r[2]) for r in old}, []
    for route in new:
        line, verb, path, handler = route
        owner, _, method = handler.partition(".")
        lost = before.get((verb, handler), set()) - slots(route)
        if (verb, path) in known or not lost or owner not in controllers:
            continue
        body = next((m.group(2) for m in _METHOD.finditer(controllers[owner]) if m.group(1) == method), "")
        for model, argument in _MODEL_ARGUMENT.findall(body):
            if {argument, re.sub(r"(?<!^)(?=[A-Z])", "_", argument).lower()} & lost:
                found.append((line, path, handler, model.split("\\")[-1], argument))
    return found
