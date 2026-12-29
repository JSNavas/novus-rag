"""Naming pattern of a project, measured from its own indexed methods.

Nothing here is written for a specific project: the pattern is whatever the
majority of the project's methods already do. Given `editarUsuario`,
`crearUsuario` and `listarUsuarios`, the pattern is "verb first, Spanish verbs,
camelCase", and `userDelete` breaks it twice (order and language) while
`borrarUsuario` breaks only the verb choice (the project says `eliminar`).

NOTE: the public function names (`patron`, `patrones`, `familia`, `definidos`,
`revisar_*`, `patron_*`, `instrucciones*`, `booleanas*`, `bd_nuevas`, `rutas_nuevas`)
and their arguments keep their Spanish names because task_resolver.py (out of scope) and the
tests call them. The finding strings are also left in Spanish: they are RAG output and i18n.py
translates them by exact replacement.
"""
from __future__ import annotations

import os
import re
from collections import Counter

# Canonical action -> verbs per language. Only verbs: nouns are the project's own
# vocabulary and cannot be judged by a fixed list.
ACTIONS: dict[str, dict[str, tuple[str, ...]]] = {
    "create": {"en": ("create", "add", "insert", "register", "store", "new"),
               "es": ("crear", "agregar", "anadir", "insertar", "registrar", "nuevo", "alta")},
    "read": {"en": ("get", "find", "fetch", "list", "show", "read", "retrieve", "load", "search", "query"),
             "es": ("obtener", "buscar", "listar", "consultar", "ver", "traer", "mostrar", "cargar", "leer")},
    "update": {"en": ("update", "edit", "modify", "change", "patch"),
               "es": ("actualizar", "editar", "modificar", "cambiar")},
    "delete": {"en": ("delete", "remove", "destroy", "drop", "erase"),
               "es": ("eliminar", "borrar", "quitar", "remover", "destruir", "baja")},
    "save": {"en": ("save", "upsert", "persist"), "es": ("save", "persistir")},
    "validate": {"en": ("validate", "check", "verify", "review"),
                 "es": ("validar", "verificar", "comprobar", "chequear", "revisar")},
    # Four actions, not one: emitting a progress event is not publishing a record nor sending an email.
    "send": {"en": ("send",), "es": ("enviar",)},
    "notify": {"en": ("notify",), "es": ("notificar",)},
    "emit": {"en": ("emit",), "es": ("emitir",)},
    "publish": {"en": ("publish",), "es": ("publicar",)},
    "calculate": {"en": ("calculate", "compute"), "es": ("calcular", "computar")},
    "process": {"en": ("process", "handle", "execute", "run"), "es": ("procesar", "manejar", "ejecutar")},
}
VERB: dict[str, tuple[str, str]] = {verb: (action, lang)
                                    for action, per_lang in ACTIONS.items()
                                    for lang, verbs in per_lang.items() for verb in verbs}

# Common nouns in both languages. A translation is suggested ONLY when the target word
# already appears in the project's own method names: the project's vocabulary decides.
_NOUNS = {"user": "usuario", "users": "usuarios", "client": "cliente", "clients": "clientes",
          "customer": "cliente", "order": "pedido", "orders": "pedidos", "payment": "pago",
          "payments": "pagos", "product": "producto", "products": "productos", "account": "cuenta",
          "accounts": "cuentas", "invoice": "factura", "invoices": "facturas", "price": "precio",
          "name": "nombre", "date": "fecha", "status": "estado", "file": "archivo", "files": "archivos",
          "document": "documento", "documents": "documentos", "note": "nota", "notes": "notas",
          "role": "rol", "roles": "roles", "permission": "permiso", "permissions": "permisos",
          "company": "empresa", "address": "direccion", "email": "correo", "report": "reporte",
          "item": "articulo", "items": "articulos", "category": "categoria", "message": "mensaje",
          "messages": "mensajes", "notification": "notificacion", "notifications": "notificaciones",
          "setting": "configuracion", "settings": "configuracion", "list": "lista", "data": "datos",
          "by": "por", "all": "todos", "id": "id", "detail": "detalle", "details": "detalles"}
_NOUNS_INV: dict[str, list[str]] = {}
for _en, _es in _NOUNS.items():
    _NOUNS_INV.setdefault(_es, []).append(_en)

_STRIP_ACCENTS = str.maketrans("áéíóúñ", "aeioun")
_IGNORE = {"constructor", "__construct", "__init__", "main", "index", "handle", "render", "setup",
           "ngOnInit", "ngOnDestroy", "onModuleInit", "toString", "toJSON", "up", "down", "boot",
           "register", "run", "invoke", "__call", "__get", "__set", "mounted", "created", "data"}
# Listed verbs that are just as often nouns at the end of a name: `storage_change` is a change. `update` or
# `delete` are not here: `orderUpdate` still has its verb in the wrong place.
_ALSO_NOUNS = {"change", "list", "query", "review", "search", "patch", "check", "run", "alta", "baja"}
# Compounds that open a noun phrase: `change_request_note` is a note about a change request.
_NOUN_PAIRS = {("change", "request"), ("change", "log"), ("change", "set"), ("query", "string"), ("query", "param"),
               ("query", "params"), ("query", "builder"), ("query", "plan"), ("query", "text"), ("list", "item"),
               ("list", "items"), ("list", "view"), ("search", "param"), ("search", "params"), ("search", "result"),
               ("search", "results"), ("search", "index"), ("search", "term"), ("review", "request"),
               ("patch", "notes"), ("process", "id"), ("run", "id"), ("store", "id"), ("store", "name")}
# Names that already start with a verb, or with the command they wrap: their last word is the object.
# `prepare_review` prepares a review and `git_show` runs `git show`.
_OTHER_FIRST = {"prepare", "merge", "build", "make", "parse", "format", "render", "apply", "set", "reset", "start",
                "stop", "open", "close", "enable", "disable", "init", "ensure", "require", "allow", "skip", "wait",
                "schedule", "trigger", "finish", "cancel", "retry", "convert", "map", "filter", "sort",
                "sync", "write", "print", "log", "count", "mark", "clear", "clean", "copy", "move", "split", "join",
                "is", "has", "can", "should", "will", "did", "on", "before", "after", "to", "from", "with", "use",
                "git", "docker", "npm", "gh", "pip", "kubectl", "curl"}
MINIMUM = 8  # below this many methods with a known verb there is no pattern worth enforcing


def parts(nombre: str) -> list[str]:
    """Split a name into lowercase words, folding accents (Spanish n-with-tilde -> n)."""
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", nombre.strip("_"))
    s = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", s)
    return [p.lower().translate(_STRIP_ACCENTS) for p in s.split("_") if p]


def style(nombre: str) -> str:
    """Case style of a name: snake_case, PascalCase or camelCase."""
    n = nombre.strip("_")
    if "_" in n:
        return "snake_case"
    if n[:1].isupper():
        return "PascalCase"
    return "camelCase"


def analyze(nombre: str) -> dict | None:
    """Verb, its position, language and case of one method name; None without a known verb."""
    if nombre in _IGNORE or nombre.startswith("__"):
        return None
    ps = parts(nombre)
    if len(ps) < 2:
        return None
    for position, idx in (("first", 0), ("last", len(ps) - 1)):
        if ps[idx] in VERB:
            action, lang = VERB[ps[idx]]
            return {"name": nombre, "verb": ps[idx], "action": action, "lang": lang,
                    "order": position, "case": style(nombre), "rest": ps[1:] if idx == 0 else ps[:-1]}
    return None


def _majority(c: Counter) -> tuple[str | None, float]:
    if not c:
        return None, 0.0
    v, n = c.most_common(1)[0]
    return v, n / sum(c.values())


def pattern(nombres: list[str]) -> dict | None:
    """The project's naming pattern: majority order, language, case and verb per action.

    NOTE: the name and argument keep their Spanish form (task_resolver.py and tests call it).
    """
    seen = [a for a in (analyze(n) for n in dict.fromkeys(nombres)) if a]
    if len(seen) < MINIMUM:
        return None
    order, order_share = _majority(Counter(a["order"] for a in seen))
    lang, lang_share = _majority(Counter(a["lang"] for a in seen))
    cases = Counter(a["case"] for a in seen)
    # PascalCase functions in a camelCase/snake_case codebase are decorators, components or
    # factories (`CreateUserSwagger`), not a different style for methods: they do not vote.
    if cases["PascalCase"] * 2 < sum(cases.values()):
        cases.pop("PascalCase", None)
    case, case_share = _majority(cases)
    verbs: dict[str, dict] = {}
    for action in ACTIONS:
        c = Counter(a["verb"] for a in seen if a["action"] == action)
        if c:
            v, p = _majority(c)
            total = sum(c.values())

            def examples(verb):
                xs = [a["name"] for a in seen if a["verb"] == verb]
                return sorted(xs, key=lambda name, c_=case: style(name) != c_)[:3]
            verbs[action] = {"verb": v, "share": p, "count": total, "examples": examples(v),
                             "alts": [(w, n / total, examples(w)[0]) for w, n in c.most_common(3)]}
    return {"total": len(seen), "order": order, "order_share": order_share, "lang": lang,
            "lang_share": lang_share, "case": case, "case_share": case_share, "verbs": verbs,
            "vocab": sorted({p for n in nombres for p in parts(n)}),
            "examples": [a["name"] for a in seen
                         if a["order"] == order and a["lang"] == lang and a["case"] == case][:4]}


_FIRM = 0.7  # a rule is enforced only when at least 70% of the project follows it


def _compose(verb: str, rest: list[str], order: str, case: str) -> str:
    ps = [verb] + rest if order == "first" else rest + [verb]
    if case == "snake_case":
        return "_".join(ps)
    cap = "".join(p[:1].upper() + p[1:] for p in ps)
    return cap if case == "PascalCase" else cap[:1].lower() + cap[1:]


def _noun_phrase(a: dict, pat: dict) -> bool:
    """The listed verb is not what the function does, so there is no verb to judge.

    Only in the project's own language, and only when verbs go first: where the project writes
    `orderUpdate`, the last word is the verb.
    """
    if a["lang"] != pat["lang"] or pat["order"] != "first":
        return False
    if a["order"] == "first":
        return (a["verb"], a["rest"][0]) in _NOUN_PAIRS
    return a["verb"] in _ALSO_NOUNS or a["rest"][0] in _OTHER_FIRST


def review_name(nombre: str, pat: dict) -> list[str]:
    """What breaks the pattern in one NEW method name, with a suggested name when possible.

    NOTE: Spanish name and arguments kept: task_resolver.py and tests call it.
    """
    a = analyze(nombre)
    if not a or not pat or _noun_phrase(a, pat):
        return []
    failures, suggested_verb, suggested_order = [], a["verb"], a["order"]
    if pat["lang_share"] >= _FIRM and a["lang"] != pat["lang"]:
        failures.append(f"verbo en {'inglés' if a['lang'] == 'en' else 'español'}; "
                        f"el proyecto nombra en {'español' if pat['lang'] == 'es' else 'inglés'}"
                        + (" (convención del usuario)" if "lang" in pat.get("user", ()) else ""))
    pref = pat["verbs"].get(a["action"])
    if a["lang"] != pat["lang"] and pat["lang_share"] >= _FIRM:
        # The verb CAN be translated: same action, in the project's language and its usual word.
        suggested_verb = (pref["verb"] if pref and VERB.get(pref["verb"], ("", pat["lang"]))[1] == pat["lang"]
                          else ACTIONS[a["action"]].get(pat["lang"], (a["verb"],))[0])
    if (pref and pref["share"] >= _FIRM and pref["count"] >= 2 and pref["verb"] != a["verb"]
            and a["lang"] == pat["lang"]):
        suggested_verb = pref["verb"]
        failures.append(f"`{a['verb']}` donde el proyecto usa `{pref['verb']}` "
                        + ("(convención del usuario)" if pref.get("user") else
                           f"({', '.join(f'`{e}`' for e in pref['examples'][:2])})"))
    if pat["order_share"] >= _FIRM and a["order"] != pat["order"]:
        suggested_order = pat["order"]
        failures.append("el verbo va " + ("al principio" if pat["order"] == "first" else "al final")
                        + (f" ({', '.join(f'`{e}`' for e in pat['examples'][:2])})" if pat["examples"] else ""))
    pascal_apart = a["case"] == "PascalCase" and pat["case"] != "PascalCase"
    if pat["case_share"] >= _FIRM and a["case"] != pat["case"] and not pascal_apart:
        failures.append(f"{a['case']}; el proyecto usa {pat['case']}")
    if not failures:
        return []
    rest, untranslated = list(a["rest"]), False
    if a["lang"] != pat["lang"] and pat["lang_share"] >= _FIRM:
        vocab = set(pat.get("vocab", []))
        for i, w in enumerate(rest):
            cands = [_NOUNS[w]] if pat["lang"] == "es" and w in _NOUNS else _NOUNS_INV.get(w, [])
            # Migrating by the user's decision: the project has no words in the new language yet,
            # so the dictionary is the only vocabulary there is.
            t = next((c for c in cands if c in vocab or "lang" in pat.get("user", ())), None)
            if t:
                rest[i] = t
            elif w not in vocab:
                untranslated = True
    case = pat["case"] if pat["case_share"] >= _FIRM and not pascal_apart else a["case"]
    suggested = _compose(suggested_verb, rest, suggested_order, case)
    # The noun cannot be translated reliably: when the language is wrong, the suggestion
    # fixes verb, order and case and says the rest must be renamed by hand.
    note = " (traduce también el resto del nombre)" if untranslated else ""
    return [f"`{nombre}` no sigue el patrón: " + "; ".join(failures)
            + (f" → `{suggested}`{note}" if suggested != nombre else "")]


_FAMILIES = {".ts": "TypeScript/JavaScript", ".tsx": "TypeScript/JavaScript", ".js": "TypeScript/JavaScript",
             ".jsx": "TypeScript/JavaScript", ".vue": "TypeScript/JavaScript", ".mjs": "TypeScript/JavaScript",
             ".py": "Python", ".php": "PHP", ".go": "Go", ".java": "Java", ".kt": "Kotlin", ".cs": "C#",
             ".rb": "Ruby", ".rs": "Rust", ".swift": "Swift", ".dart": "Dart"}


def familia(path: str) -> str:
    """Language family of a file: each one gets its own pattern (Python is snake_case, TS camelCase).

    NOTE: Spanish name kept: task_resolver.py calls it.
    """
    m = re.search(r"\.\w+$", path or "")
    return _FAMILIES.get(m.group(0).lower() if m else "", "other")


def patterns(metodos: list[dict]) -> dict[str, dict]:
    """One pattern per language family present in the project (`metodos` = [{name, path}]).

    NOTE: Spanish name and argument kept: task_resolver.py calls it.
    """
    by_family: dict[str, list[str]] = {}
    for m in metodos:
        by_family.setdefault(familia(m.get("path", "")), []).append(m["name"])
    return {f: p for f, names in by_family.items() if (p := pattern(names))}


def instrucciones(pat: dict | None, lenguaje: str | None = None) -> list[str]:
    """How to name new methods in this project, as rules the agent can follow literally.

    NOTE: Spanish name and arguments kept: task_resolver.py calls it.
    """
    if not pat:
        return []
    lang = "español" if pat["lang"] == "es" else "inglés"
    u = pat.get("user", ())

    def pct(field):
        return "convención del usuario" if field in u else f"{pat[field + '_share']:.0%}"
    lines = [f"- **Patrón de nombres{f' ({lenguaje})' if lenguaje and lenguaje != 'other' else ''}** "
             + (f"(medido sobre {pat['total']} métodos)" if pat["total"] else "(convención del usuario)")
             + ": verbo " + ("al principio" if pat["order"] == "first" else "al final")
             + f" ({pct('order')}), verbos en {lang} ({pct('lang')}), {pat['case']} ({pct('case')})."
             + (" Ejemplos: " + ", ".join(f"`{e}`" for e in pat["examples"][:4]) + "." if pat["examples"] else "")]
    used = [(acc, v) for acc, v in pat["verbs"].items() if v["count"] >= 2]
    if used:
        lines.append("- **Verbo para cada acción** (usa este, no un sinónimo): "
                     + "; ".join(_verb_txt(acc, v) for acc, v in used) + ".")
    return lines


def _verb_txt(action: str, v: dict) -> str:
    if v.get("user"):
        return f"{action} → `{v['verb']}` (convención del usuario)"
    if v["share"] >= _FIRM:
        return f"{action} → `{v['verb']}` (p. ej. `{v['examples'][0]}`)"
    # No single verb wins: show the ones in use so the agent copies the one of the module it touches.
    return (f"{action} → " + " / ".join(f"`{w}` {p:.0%} (`{e}`)" for w, p, e in v["alts"])
            + ", el del módulo que tocas")


_RX_DEF = re.compile(
    r"^\s*(?:export\s+)?(?:(?:public|private|protected|static|async|def|function|fn|func)\s+)*"
    r"(?:function\s+)?([A-Za-z_]\w*)\s*\([^)]*\)\s*(?:->\s*[^:\n]+)?(?::[^{=;\n]+)?[{:]", re.MULTILINE)
_NOT_A_NAME = {"if", "for", "while", "switch", "catch", "return", "constructor", "super", "elseif", "foreach"}


_RX_DEF_PY = re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(", re.MULTILINE)


def definidos(texto: str, path: str = "") -> list[tuple[str, int]]:
    """Method/function names defined in a source file, with their line. In Python only `def`
    counts: code inside strings (templates, generators) is not a definition.

    NOTE: Spanish name and arguments kept: task_resolver.py, novus_mcp.py and tests call it.
    """
    out = []
    rx = _RX_DEF_PY if path.endswith(".py") else _RX_DEF
    for m in rx.finditer(texto):
        n = m.group(1)
        if n not in _NOT_A_NAME:
            out.append((n, texto.count("\n", 0, m.start(1)) + 1))
    return out


# ── Code written inside a string ──────────────────────────────────────────
_GRAMMAR = {".py": "python", ".ts": "typescript", ".tsx": "tsx", ".js": "javascript", ".jsx": "javascript",
            ".mjs": "javascript", ".cjs": "javascript"}


def without_embedded_code(texto: str, path: str, declarations=()) -> str:
    """The file with the strings that hold somebody else's code blanked out, line by line.

    A generator, a demo or a test writes `@Get('/users')` or `$table->string('name')` inside a
    string: this file declares neither a route nor a column. SQL stays, since a program does run it
    from a string. Without a grammar for the file, the text is returned as it is.
    """
    rxs = [*_RX_NEW_ROUTE, *(rx for rx in _RX_NEW_TABLE + _RX_NEW_COLUMN if rx not in _RX_SQL),
           _RX_PROP_TYPEORM, *declarations]
    grammar = _GRAMMAR.get(os.path.splitext(path)[1])
    if not grammar or not any(rx.search(texto) for rx in rxs):
        return texto
    try:
        from tree_sitter_language_pack import get_parser
        source = texto.encode("utf-8")
        pending = [get_parser(grammar).parse(source).root_node]
    except (ImportError, AttributeError, LookupError, TypeError, ValueError, RuntimeError, OSError):
        return texto
    out, last = [], 0
    while pending:
        node = pending.pop()
        if node.type not in ("string", "template_string"):
            pending.extend(reversed(node.children))
            continue
        body = source[node.start_byte:node.end_byte].decode("utf-8", "replace")
        if any(rx.search(body) for rx in rxs):
            out += [source[last:node.start_byte].decode("utf-8", "replace"), re.sub(r"[^\n]", " ", body)]
            last = node.end_byte
    return "".join(out) + source[last:].decode("utf-8", "replace")


# ── Database naming: tables and columns ───────────────────────────────────
# Same idea as methods: the pattern is what the project's existing schema does
# (read from the indexed DB_SCHEMA chunks), and a new table or column must match it.

_ES_MARKERS = re.compile(r"(cion|ciones|dad|dades|miento|mientos|ario|aria|ero|era)$")
_EN_MARKERS = re.compile(r"(tion|tions|ment|ments|ness|ing|ity|ies|er|ers)$")
_ES_WORDS = set(_NOUNS.values()) | {"de", "por", "fecha", "creacion", "actualizacion", "tipo", "pais",
                                    "codigo", "banco", "monto", "saldo", "tarjeta", "activo", "sub"}
_EN_WORDS = set(_NOUNS) | {"created", "updated", "deleted", "at", "type", "code", "country", "amount",
                           "balance", "card", "active", "key", "value", "description", "is", "has"}


def language_words(nombre: str) -> str | None:
    """Which language the words of a name come from ("es", "en"), or None when it cannot tell."""
    es = en = 0
    for p in parts(nombre):
        if p in _ES_WORDS and p in _EN_WORDS:
            continue  # the same in both languages ("id", "roles"): it says nothing
        if p in _ES_WORDS or (p not in _EN_WORDS and _ES_MARKERS.search(p)):
            es += 1
        elif p in _EN_WORDS or _EN_MARKERS.search(p):
            en += 1
    if es == en:
        return None
    return "es" if es > en else "en"


def _is_plural_word(p: str) -> bool:
    return p.endswith("s") and not p.endswith(("ss", "us", "is", "status", "sis"))


def _plural(nombre: str) -> bool:
    # English puts the head noun last (`user_balances`), Spanish first (`saldos_usuario`).
    ps = parts(nombre) or [""]
    return _is_plural_word(ps[-1]) or (language_words(nombre) == "es" and _is_plural_word(ps[0]))


def _fk_style(col: str) -> str | None:
    ps = parts(col)
    if len(ps) < 2 or "id" not in (ps[0], ps[-1]):
        return None
    suffix = ps[-1] == "id"
    return ("<entidad>_id" if suffix else "id_<entidad>") if "_" in col else ("<entidad>Id" if suffix else "id<Entidad>")


_TIMES = {"created", "updated", "deleted", "creacion", "actualizacion", "eliminacion", "creado", "actualizado"}


def _is_time(col: str) -> bool:
    return bool(set(parts(col)) & _TIMES)


def schema_from_text(raw: str) -> tuple[str, list[str]] | None:
    """(table, physical column names) from one DB_SCHEMA chunk."""
    mt = re.match(r"DB_SCHEMA: table '([\w.]+)'", raw)
    if not mt:
        return None
    cols = []
    mc = re.search(r"COLUMNS: (.*?)(?: \| [A-Z ]+:|\s\[[^\]]*\]\s*$|$)", raw, re.DOTALL)
    for item in (mc.group(1) if mc else "").split(";"):
        item = item.strip()
        mn = re.match(r"(\w+)", item)
        if not mn:
            continue
        if re.search(r"\((?:One|Many)To(?:One|Many)", item) and "col=" not in item:
            continue  # relation property, not a column
        physical = re.search(r"col=(\w+)", item)
        cols.append(physical.group(1) if physical else mn.group(1))
    return mt.group(1).split(".")[-1], cols


def db_pattern(esquemas: list[str]) -> dict | None:
    """Table/column pattern measured from the project's DB_SCHEMA chunks.

    NOTE: Spanish name and argument kept: task_resolver.py calls it.
    """
    tables: dict[str, list[str]] = {}
    for raw in esquemas:
        r = schema_from_text(raw)
        if r:
            tables.setdefault(r[0], r[1])
    if len(tables) < 3:
        return None
    cols = [c for cs in tables.values() for c in cs if c.lower() != "id"]

    def most(values):
        c = Counter(v for v in values if v)
        v, p = _majority(c)
        return {"value": v, "share": p, "n": sum(c.values())}
    prefixes = Counter(t.split("_")[0] + "_" for t in tables if "_" in t)
    pref, n_pref = (prefixes.most_common(1)[0] if prefixes else ("", 0))
    times = [c for c in cols if _is_time(c)]
    return {
        "tables": len(tables), "columns": len(cols),
        "table_case": most(style(t) for t in tables if len(parts(t)) > 1),
        "table_plural": most("plural" if _plural(t) else "singular" for t in tables),
        "table_lang": most(language_words(t) for t in tables),
        "prefix": pref if n_pref * 10 >= len(tables) * 8 and n_pref >= 3 else "",
        "col_case": most(style(c) for c in cols if len(parts(c)) > 1),
        "col_lang": most(language_words(c) for c in cols),
        "fk": most(_fk_style(c) for c in cols),
        "times": Counter(times).most_common(4),
        "table_examples": sorted(tables)[:4],
        "tables_lower": sum(t == t.lower() for t in tables) * 10 >= len(tables) * 9,
    }


def _firm(x: dict) -> bool:
    return bool(x and x["value"] and x["share"] >= _FIRM and x["n"] >= 3)


def review_table(nombre: str, pat: dict) -> list[str]:
    """What breaks the pattern in one NEW table name (NOTE: Spanish name kept: task_resolver/tests)."""
    if not pat:
        return []
    failures = []
    if _firm(pat["table_case"]) and style(nombre) != pat["table_case"]["value"] and len(parts(nombre)) > 1:
        failures.append(f"{style(nombre)}; las tablas del proyecto van en {pat['table_case']['value']}")
    elif not _firm(pat["table_case"]) and pat.get("tables_lower") and nombre != nombre.lower():
        failures.append(f"{style(nombre)}; las tablas del proyecto van en minúsculas")
    if _firm(pat["table_plural"]) and ("plural" if _plural(nombre) else "singular") != pat["table_plural"]["value"]:
        failures.append(f"en {'plural' if _plural(nombre) else 'singular'}; las tablas del proyecto van en "
                        f"{pat['table_plural']['value']}")
    lang = language_words(nombre)
    if _firm(pat["table_lang"]) and lang and lang != pat["table_lang"]["value"]:
        failures.append(f"en {'inglés' if lang == 'en' else 'español'}; las tablas del proyecto van en "
                        f"{'español' if pat['table_lang']['value'] == 'es' else 'inglés'}")
    if pat["prefix"] and not nombre.startswith(pat["prefix"]):
        failures.append(f"sin el prefijo `{pat['prefix']}` que llevan las tablas del proyecto")
    if not failures:
        return []
    return [f"tabla `{nombre}` no sigue el patrón: " + "; ".join(failures)
            + f" (p. ej. {', '.join(f'`{t}`' for t in pat['table_examples'][:3])})"]


def review_column(nombre: str, pat: dict) -> list[str]:
    """What breaks the pattern in one NEW column name (NOTE: Spanish name kept: task_resolver/tests)."""
    if not pat or nombre.lower() == "id":
        return []
    failures = []
    if _firm(pat["col_case"]) and len(parts(nombre)) > 1 and style(nombre) != pat["col_case"]["value"]:
        failures.append(f"{style(nombre)}; las columnas del proyecto van en {pat['col_case']['value']}")
    lang = language_words(nombre)
    if _firm(pat["col_lang"]) and lang and lang != pat["col_lang"]["value"]:
        failures.append(f"en {'inglés' if lang == 'en' else 'español'}; las columnas del proyecto van en "
                        f"{'español' if pat['col_lang']['value'] == 'es' else 'inglés'}")
    fk = _fk_style(nombre)
    if fk and _firm(pat["fk"]) and fk != pat["fk"]["value"]:
        failures.append(f"clave foránea como `{fk}`; el proyecto usa `{pat['fk']['value']}`")
    if _is_time(nombre) and pat["times"] and nombre not in [t for t, _ in pat["times"]]:
        failures.append("fecha con otro nombre; el proyecto usa " + ", ".join(f"`{t}`" for t, _ in pat["times"][:3]))
    if not failures:
        return []
    return [f"columna `{nombre}` no sigue el patrón: " + "; ".join(failures)]


def instrucciones_bd(pat: dict | None) -> list[str]:
    """How to name new tables and columns (NOTE: Spanish name kept: task_resolver.py)."""
    if not pat:
        return []
    def fmt(x, txt):
        return f"{txt} {x['value']} ({x['share']:.0%})" if x and x["value"] else ""
    table_parts = [p for p in (fmt(pat["table_case"], ""), fmt(pat["table_plural"], "en"),
                               fmt({**pat["table_lang"], "value": {"es": "español", "en": "inglés"}.get(pat["table_lang"]["value"])}
                                   if pat["table_lang"]["value"] else None, "en")) if p]
    lines = [f"- **Tablas** (medido sobre {pat['tables']}): " + ", ".join(x.strip() for x in table_parts)
             + (f", prefijo `{pat['prefix']}`" if pat["prefix"] else "")
             + ". Ejemplos: " + ", ".join(f"`{t}`" for t in pat["table_examples"]) + "."]
    col_parts = [p for p in (fmt(pat["col_case"], ""),
                             fmt({**pat["col_lang"], "value": {"es": "español", "en": "inglés"}.get(pat["col_lang"]["value"])}
                                 if pat["col_lang"]["value"] else None, "en"),
                             (f"claves foráneas `{pat['fk']['value']}` ({pat['fk']['share']:.0%})" if pat["fk"]["value"] else ""),
                             ("fechas " + ", ".join(f"`{t}`" for t, _ in pat["times"][:3]) if pat["times"] else "")) if p]
    if col_parts:
        lines.append(f"- **Columnas** (medido sobre {pat['columns']}): " + ", ".join(x.strip() for x in col_parts) + ".")
    return lines


_RX_NEW_TABLE = [
    re.compile(r"@Entity\(\s*(?:\{[^}]*name\s*:\s*)?['\"`](\w+)['\"`]"),                 # TypeORM
    re.compile(r"Schema::create\(\s*['\"](\w+)['\"]"),                                    # Laravel
    re.compile(r"ORM\\?Table\(\s*name\s*[:=]\s*['\"](\w+)['\"]"),                          # Doctrine
    re.compile(r"CREATE TABLE\s+(?:IF NOT EXISTS\s+)?[`\"']?(\w+)[`\"']?", re.IGNORECASE),          # SQL
    re.compile(r"__tablename__\s*=\s*['\"](\w+)['\"]"),                                    # SQLAlchemy
]
_RX_NEW_COLUMN = [
    re.compile(r"@(?:Column|PrimaryColumn|CreateDateColumn|UpdateDateColumn|DeleteDateColumn)\(\s*\{[^}]*name\s*:\s*['\"`](\w+)['\"`]"),
    re.compile(r"\$table->\w+\(\s*['\"](\w+)['\"]"),
    re.compile(r"ORM\\?Column\([^)]*name\s*[:=]\s*['\"](\w+)['\"]"),
    re.compile(r"ADD COLUMN\s+[`\"']?(\w+)[`\"']?", re.IGNORECASE),
    re.compile(r"(\w+)\s*=\s*(?:db\.)?Column\("),
]
_RX_SQL = [rx for rx in _RX_NEW_TABLE + _RX_NEW_COLUMN if rx.pattern.startswith(("CREATE TABLE", "ADD COLUMN"))]
# TypeORM property without an explicit name: the property IS the column.
_RX_PROP_TYPEORM = re.compile(r"@(?:Column|CreateDateColumn|UpdateDateColumn|DeleteDateColumn)\((?:(?!name\s*:)[^)])*\)\s*\n\s*(\w+)\s*[!?]?:")


def bd_nuevas(texto: str) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    """(new tables, new columns) declared in a migration/entity/model file, with their line.

    NOTE: Spanish name kept: task_resolver.py calls it.
    """
    def with_line(rxs):
        out = []
        for rx in rxs:
            for m in rx.finditer(texto):
                out.append((m.group(1), texto.count("\n", 0, m.start(1)) + 1))
        return out
    tables = with_line(_RX_NEW_TABLE)
    cols = with_line(_RX_NEW_COLUMN + [_RX_PROP_TYPEORM])
    seen, unique_cols = set(), []
    for c, ln in cols:
        if (c, ln) not in seen and c not in ("id", "timestamps", "foreign", "index", "unique", "primary"):
            seen.add((c, ln))
            unique_cols.append((c, ln))
    return tables, unique_cols


# ── Boolean columns, file names and HTTP routes ───────────────────────────
_BOOL_PREFIXES = {"is", "has", "can", "should", "es", "esta", "tiene", "puede", "flag"}


def _bool_style(col: str) -> str:
    ps = parts(col)
    return f"{ps[0]}_" if ps and ps[0] in _BOOL_PREFIXES and len(ps) > 1 else "sin prefijo"


def booleanas(esquemas: list[str]) -> list[str]:
    """Boolean column names found in the DB_SCHEMA chunks (NOTE: Spanish name kept: task_resolver/tests)."""
    out = []
    for raw in esquemas:
        for item in raw.split(";"):
            m = re.match(r"\s*(?:COLUMNS:\s*)?(\w+)", item.split("|")[-1])
            if m and re.search(r"\b(?:boolean\b|bool\b|tinyint\(1\))", item, re.IGNORECASE):
                physical = re.search(r"col=(\w+)", item)
                out.append(physical.group(1) if physical else m.group(1))
    return out


def booleans_pattern(cols: list[str]) -> dict | None:
    """Boolean naming pattern (NOTE: Spanish name kept: task_resolver.py)."""
    if len(cols) < 4:
        return None
    c = Counter(_bool_style(x) for x in dict.fromkeys(cols))
    v, p = _majority(c)
    return {"value": v, "share": p, "n": sum(c.values()), "examples": [x for x in cols if _bool_style(x) == v][:3]}


def revisar_booleana(col: str, pat: dict | None) -> list[str]:
    """What breaks the pattern in one NEW boolean column (NOTE: Spanish name kept: task_resolver/tests)."""
    if not pat or pat["share"] < _FIRM or _bool_style(col) == pat["value"]:
        return []
    rule = "sin prefijo" if pat["value"] == "sin prefijo" else f"con prefijo `{pat['value']}`"
    return [(f"columna booleana `{col}` no sigue el patrón: el proyecto las nombra {rule} "
             f"({', '.join(f'`{e}`' for e in pat['examples'])})")]


def file_style(base: str) -> str:
    """Case style of a file name (kebab-case, snake_case, PascalCase, camelCase or "una palabra")."""
    root = base.split(".")[0]
    if "-" in root:
        return "kebab-case"
    if "_" in root:
        return "snake_case"
    if root[:1].isupper():
        return "PascalCase"
    return "camelCase" if re.search(r"[a-z][A-Z]", root) else "una palabra"


def _suffix(base: str) -> str | None:
    ps = base.split(".")
    return ps[-2] if len(ps) >= 3 else None


def _folder(path: str) -> str:
    return path.rsplit("/", 2)[-2] if path.count("/") >= 1 else ""


def file_family(path: str) -> str:
    """File-name style family: components and scripts split inside TS/JS.

    A project with 33 PascalCase `.tsx` components and 8 camelCase `.ts` utils
    must not force a new util into PascalCase: one language family is too coarse
    for file names, even when it is right for method names.
    """
    m = re.search(r"\.\w+$", path or "")
    ext = m.group(0).lower() if m else ""
    if ext in (".tsx", ".jsx", ".vue"):
        return "TypeScript/JavaScript:component"
    if ext in (".ts", ".js", ".mjs"):
        return "TypeScript/JavaScript:script"
    return familia(path)


def files_pattern(paths: list[str]) -> dict:
    """Per file-name family: its case style; per folder: the kind suffix (`.dto`, `.service`).

    NOTE: Spanish name kept: task_resolver.py calls it.
    """
    by_family: dict[str, Counter] = {}
    by_dir: dict[str, Counter] = {}
    for p in dict.fromkeys(paths):
        base = p.rsplit("/", 1)[-1]
        st = file_style(base)
        if st != "una palabra":
            by_family.setdefault(file_family(p), Counter())[st] += 1
        # By folder NAME, not full path: every `dto/` of the project votes together.
        by_dir.setdefault(_folder(p), Counter())[_suffix(base) or "-"] += 1
    styles = {f: dict(zip(("value", "share"), _majority(c)), n=sum(c.values())) for f, c in by_family.items()}
    suffixes = {}
    for d, c in by_dir.items():
        v, sh = _majority(c)
        if v != "-" and sh >= 0.8 and sum(c.values()) >= 3:
            suffixes[d] = v
    return {"styles": styles, "suffixes": suffixes}


def review_file(path: str, pat: dict) -> list[str]:
    """What breaks the pattern in one NEW file name (NOTE: Spanish name kept: task_resolver/tests)."""
    base = path.rsplit("/", 1)[-1]
    failures = []
    st = pat["styles"].get(file_family(path))
    est = file_style(base)
    if st and st["n"] >= 5 and st["share"] >= _FIRM and est not in ("una palabra", st["value"]):
        failures.append(f"nombre en {est}; los ficheros del proyecto van en {st['value']}")
    folder = _folder(path)
    suf = pat["suffixes"].get(folder)
    if suf and _suffix(base) != suf:
        failures.append(f"sin el sufijo `.{suf}` que llevan los ficheros de `{folder}/`")
    return [f"fichero `{path}` no sigue el patrón: " + "; ".join(failures)] if failures else []


def _segments(ruta: str) -> list[str]:
    return [s for s in re.split(r"[/]", ruta) if s and not re.match(r"^[:{<\[]|^\$|^v\d+$|^api$", s)]


def segment_style(seg: str) -> str:
    """Case style of one route segment."""
    return file_style(seg) if not re.search(r"[A-Z]", seg) or "-" in seg or "_" in seg else (
        "camelCase" if seg[:1].islower() else "PascalCase")


def routes_pattern(rutas: list[str]) -> dict | None:
    """HTTP route pattern (NOTE: Spanish name and argument kept: task_resolver.py)."""
    segs = [s for r in rutas for s in _segments(r)]
    est = Counter(e for e in (segment_style(s) for s in segs) if e != "una palabra")
    if sum(est.values()) < 4:
        return None
    v, p = _majority(est)
    examples = [r for r in rutas if any(segment_style(s) == v for s in _segments(r))][:3]
    return {"value": v, "share": p, "n": sum(est.values()), "examples": examples}


def review_route(ruta: str, pat: dict | None) -> list[str]:
    """What breaks the pattern in one NEW route (NOTE: Spanish name kept: task_resolver/tests)."""
    if not pat or pat["share"] < _FIRM:
        return []
    bad = [s for s in _segments(ruta) if segment_style(s) not in ("una palabra", pat["value"])]
    if not bad:
        return []
    return [(f"ruta `{ruta}` no sigue el patrón: `{bad[0]}` en {segment_style(bad[0])}; las rutas del proyecto "
             f"van en {pat['value']} ({', '.join(f'`{e}`' for e in pat['examples'][:2])})")]


_RX_NEW_ROUTE = [
    re.compile(r"@(?:Controller|Get|Post|Put|Patch|Delete|All)\(\s*['\"`]([^'\"`]+)['\"`]"),       # Nest
    re.compile(r"Route::\w+\(\s*['\"]([^'\"]+)['\"]"),                                              # Laravel
    re.compile(r"#\[Route\(\s*['\"]([^'\"]+)['\"]"),                                                # Symfony
    re.compile(r"\b(?:app|router)\.(?:get|post|put|patch|delete)\(\s*['\"`]([^'\"`]+)['\"`]"),     # Express / FastAPI
]
_RX_NEW_BOOL = [
    re.compile(r"\$table->boolean\(\s*['\"](\w+)['\"]"),
    re.compile(r"@Column\(\s*\{[^}]*type\s*:\s*['\"]bool(?:ean)?['\"][^}]*\}\s*\)\s*\n\s*(\w+)\s*[!?]?:"),
    re.compile(r"@Column\([^)]*\)\s*\n\s*(\w+)\s*[!?]?:\s*boolean\b"),
    re.compile(r"ADD COLUMN\s+[`\"']?(\w+)[`\"']?\s+(?:BOOLEAN|BOOL|TINYINT\(1\))", re.IGNORECASE),
]


def _with_line(texto: str, rxs) -> list[tuple[str, int]]:
    return [(m.group(1), texto.count("\n", 0, m.start(1)) + 1) for rx in rxs for m in rx.finditer(texto)]


def new_routes(texto: str) -> list[tuple[str, int]]:
    """New routes declared in a file, with their line (NOTE: Spanish name kept: task_resolver)."""
    return _with_line(texto, _RX_NEW_ROUTE)


def booleanas_nuevas(texto: str) -> list[tuple[str, int]]:
    """New boolean columns declared in a file, with their line (NOTE: Spanish name kept)."""
    return list(dict.fromkeys(_with_line(texto, _RX_NEW_BOOL)))


# ── The user's own conventions ([conventions] config) win over the measured pattern ─────
_FORCED = {"value": None, "share": 1.0, "n": 99, "user": True}


def apply_user_rules(P: dict, reglas: dict[str, str]) -> None:
    """`lang=en`, `order=first`, `case=camelCase`, `verb.delete=remove`, `table_lang=es`,
    `table_case=snake_case`, `table_plural=plural`, `col_lang=en`, `col_case=snake_case`,
    `fk=<entidad>_id`, `route_case=kebab-case`, `file_case=kebab-case`. A project migrating
    from Spanish to English says `lang=en` and new code is judged in English from then on.

    NOTE: Spanish name and arguments kept: task_resolver.py calls it.
    """
    if not reglas:
        return
    P["user_rules"] = dict(reglas)
    mapping = {"lang": "lang", "order": "order", "case": "case"}
    for pat in (P.get("metodos") or {}).values():
        for k, field in mapping.items():
            if k in reglas:
                pat[field], pat[field + "_share"] = reglas[k], 1.0
                pat.setdefault("user", set()).add(field)
        for k, v in reglas.items():
            if k.startswith("verb."):
                acc = k.split(".", 1)[1]
                pat["verbs"][acc] = {"verb": v, "share": 1.0, "count": 99, "examples": [f"{v}…"],
                                     "alts": [(v, 1.0, f"{v}…")], "user": True}
        if "lang" in reglas:
            pat["examples"] = [e for e in pat["examples"] if (analyze(e) or {}).get("lang") == reglas["lang"]]
    if not P.get("metodos") and any(k in reglas for k in ("lang", "order", "case")):
        P["metodos"] = {"other": {"total": 0, "order": reglas.get("order", "first"), "order_share": 1.0,
                                  "lang": reglas.get("lang", "en"), "lang_share": 1.0 if "lang" in reglas else 0,
                                  "case": reglas.get("case", "camelCase"), "case_share": 1.0 if "case" in reglas else 0,
                                  "verbs": {}, "examples": [], "vocab": [], "user": {"lang", "order", "case"}}}
    bd = P.get("bd")
    db_keys = {"table_lang": "table_lang", "table_case": "table_case", "table_plural": "table_plural",
               "col_lang": "col_lang", "col_case": "col_case", "fk": "fk"}
    if any(k in reglas for k in db_keys):
        if not bd:
            bd = P["bd"] = {"tables": 0, "columns": 0, "table_case": {}, "table_plural": {}, "table_lang": {},
                            "prefix": "", "col_case": {}, "col_lang": {}, "fk": {}, "times": [],
                            "table_examples": [], "tables_lower": False}
        for k, field in db_keys.items():
            if k in reglas:
                bd[field] = {**_FORCED, "value": reglas[k]}
    if "route_case" in reglas:
        P["rutas"] = {"value": reglas["route_case"], "share": 1.0, "n": 99, "examples": [], "user": True}
    if "file_case" in reglas:
        for st in P.get("ficheros", {}).get("styles", {}).values():
            st.update(value=reglas["file_case"], share=1.0, n=99)
