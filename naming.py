"""Naming pattern of a project, measured from its own indexed methods.

Nothing here is written for a specific project: the pattern is whatever the
majority of the project's methods already do. Given `editarUsuario`,
`crearUsuario` and `listarUsuarios`, the pattern is "verb first, Spanish verbs,
camelCase", and `userDelete` breaks it twice (order and language) while
`borrarUsuario` breaks only the verb choice (the project says `eliminar`).
"""
from __future__ import annotations

import re
from collections import Counter

# Canonical action -> verbs per language. Only verbs: nouns are the project's own
# vocabulary and cannot be judged by a fixed list.
ACCIONES: dict[str, dict[str, tuple[str, ...]]] = {
    "create": {"en": ("create", "add", "insert", "register", "store", "new"),
               "es": ("crear", "agregar", "anadir", "insertar", "registrar", "nuevo", "alta")},
    "read": {"en": ("get", "find", "fetch", "list", "show", "read", "retrieve", "load", "search", "query"),
             "es": ("obtener", "buscar", "listar", "consultar", "ver", "traer", "mostrar", "cargar", "leer")},
    "update": {"en": ("update", "edit", "modify", "change", "patch"),
               "es": ("actualizar", "editar", "modificar", "cambiar")},
    "delete": {"en": ("delete", "remove", "destroy", "drop", "erase"),
               "es": ("eliminar", "borrar", "quitar", "remover", "destruir", "baja")},
    "save": {"en": ("save", "upsert", "persist"), "es": ("guardar", "persistir")},
    "validate": {"en": ("validate", "check", "verify", "review"),
                 "es": ("validar", "verificar", "comprobar", "chequear", "revisar")},
    "send": {"en": ("send", "notify", "emit", "publish"), "es": ("enviar", "notificar", "emitir", "publicar")},
    "calculate": {"en": ("calculate", "compute"), "es": ("calcular", "computar")},
    "process": {"en": ("process", "handle", "execute", "run"), "es": ("procesar", "manejar", "ejecutar")},
}
VERBO: dict[str, tuple[str, str]] = {v: (accion, idioma)
                                     for accion, por in ACCIONES.items()
                                     for idioma, vs in por.items() for v in vs}

# Common nouns in both languages. A translation is suggested ONLY when the target word
# already appears in the project's own method names: the project's vocabulary decides.
_SUSTANTIVOS = {"user": "usuario", "users": "usuarios", "client": "cliente", "clients": "clientes",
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
_SUSTANTIVOS_INV: dict[str, list[str]] = {}
for _en, _es in _SUSTANTIVOS.items():
    _SUSTANTIVOS_INV.setdefault(_es, []).append(_en)

_SIN_TILDE = str.maketrans("áéíóúñ", "aeioun")
_IGNORAR = {"constructor", "__construct", "__init__", "main", "index", "handle", "render", "setup",
            "ngOnInit", "ngOnDestroy", "onModuleInit", "toString", "toJSON", "up", "down", "boot",
            "register", "run", "invoke", "__call", "__get", "__set", "mounted", "created", "data"}
MINIMO = 8  # below this many methods with a known verb there is no pattern worth enforcing


def partes(nombre: str) -> list[str]:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", nombre.strip("_"))
    s = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", s)
    return [p.lower().translate(_SIN_TILDE) for p in s.split("_") if p]


def estilo(nombre: str) -> str:
    n = nombre.strip("_")
    if "_" in n:
        return "snake_case"
    if n[:1].isupper():
        return "PascalCase"
    return "camelCase"


def analizar(nombre: str) -> dict | None:
    """Verb, its position, language and case of one method name; None without a known verb."""
    if nombre in _IGNORAR or nombre.startswith("__"):
        return None
    ps = partes(nombre)
    if len(ps) < 2:
        return None
    for pos, idx in (("first", 0), ("last", len(ps) - 1)):
        if ps[idx] in VERBO:
            accion, idioma = VERBO[ps[idx]]
            return {"name": nombre, "verb": ps[idx], "action": accion, "lang": idioma,
                    "order": pos, "case": estilo(nombre), "rest": ps[1:] if idx == 0 else ps[:-1]}
    return None


def _mayoria(c: Counter) -> tuple[str | None, float]:
    if not c:
        return None, 0.0
    v, n = c.most_common(1)[0]
    return v, n / sum(c.values())


def patron(nombres: list[str]) -> dict | None:
    """The project's naming pattern: majority order, language, case and verb per action."""
    vistos = [a for a in (analizar(n) for n in dict.fromkeys(nombres)) if a]
    if len(vistos) < MINIMO:
        return None
    orden, p_orden = _mayoria(Counter(a["order"] for a in vistos))
    idioma, p_idioma = _mayoria(Counter(a["lang"] for a in vistos))
    casos = Counter(a["case"] for a in vistos)
    # PascalCase functions in a camelCase/snake_case codebase are decorators, components or
    # factories (`CreateUserSwagger`), not a different style for methods: they do not vote.
    if casos["PascalCase"] * 2 < sum(casos.values()):
        casos.pop("PascalCase", None)
    caso, p_caso = _mayoria(casos)
    verbos: dict[str, dict] = {}
    for accion in ACCIONES:
        c = Counter(a["verb"] for a in vistos if a["action"] == accion)
        if c:
            v, p = _mayoria(c)
            total = sum(c.values())

            def ejemplos(verbo):
                xs = [a["name"] for a in vistos if a["verb"] == verbo]
                return sorted(xs, key=lambda nombre, c_=caso: estilo(nombre) != c_)[:3]
            verbos[accion] = {"verb": v, "share": p, "count": total, "examples": ejemplos(v),
                              "alts": [(w, n / total, ejemplos(w)[0]) for w, n in c.most_common(3)]}
    return {"total": len(vistos), "order": orden, "order_share": p_orden, "lang": idioma,
            "lang_share": p_idioma, "case": caso, "case_share": p_caso, "verbs": verbos,
            "vocab": sorted({p for n in nombres for p in partes(n)}),
            "examples": [a["name"] for a in vistos
                         if a["order"] == orden and a["lang"] == idioma and a["case"] == caso][:4]}


_FIRME = 0.7  # a rule is enforced only when at least 70% of the project follows it


def _componer(verbo: str, resto: list[str], orden: str, caso: str) -> str:
    ps = [verbo] + resto if orden == "first" else resto + [verbo]
    if caso == "snake_case":
        return "_".join(ps)
    cap = "".join(p[:1].upper() + p[1:] for p in ps)
    return cap if caso == "PascalCase" else cap[:1].lower() + cap[1:]


def revisar_nombre(nombre: str, pat: dict) -> list[str]:
    """What breaks the pattern in one NEW method name, with a suggested name when possible."""
    a = analizar(nombre)
    if not a or not pat:
        return []
    fallos, sug_verbo, sug_orden = [], a["verb"], a["order"]
    if pat["lang_share"] >= _FIRME and a["lang"] != pat["lang"]:
        fallos.append(f"verbo en {'inglés' if a['lang'] == 'en' else 'español'}; "
                      f"el proyecto nombra en {'español' if pat['lang'] == 'es' else 'inglés'}"
                      + (" (convención del usuario)" if "lang" in pat.get("user", ()) else ""))
    pref = pat["verbs"].get(a["action"])
    if a["lang"] != pat["lang"] and pat["lang_share"] >= _FIRME:
        # The verb CAN be translated: same action, in the project's language and its usual word.
        sug_verbo = (pref["verb"] if pref and VERBO.get(pref["verb"], ("", pat["lang"]))[1] == pat["lang"]
                     else ACCIONES[a["action"]].get(pat["lang"], (a["verb"],))[0])
    if (pref and pref["share"] >= _FIRME and pref["count"] >= 2 and pref["verb"] != a["verb"]
            and a["lang"] == pat["lang"]):
        sug_verbo = pref["verb"]
        fallos.append(f"`{a['verb']}` donde el proyecto usa `{pref['verb']}` "
                      + ("(convención del usuario)" if pref.get("user") else
                         f"({', '.join(f'`{e}`' for e in pref['examples'][:2])})"))
    if pat["order_share"] >= _FIRME and a["order"] != pat["order"]:
        sug_orden = pat["order"]
        fallos.append("el verbo va " + ("al principio" if pat["order"] == "first" else "al final")
                      + (f" ({', '.join(f'`{e}`' for e in pat['examples'][:2])})" if pat["examples"] else ""))
    pascal_aparte = a["case"] == "PascalCase" and pat["case"] != "PascalCase"
    if pat["case_share"] >= _FIRME and a["case"] != pat["case"] and not pascal_aparte:
        fallos.append(f"{a['case']}; el proyecto usa {pat['case']}")
    if not fallos:
        return []
    resto, sin_traducir = list(a["rest"]), False
    if a["lang"] != pat["lang"] and pat["lang_share"] >= _FIRME:
        vocab = set(pat.get("vocab", []))
        for i, w in enumerate(resto):
            cands = [_SUSTANTIVOS[w]] if pat["lang"] == "es" and w in _SUSTANTIVOS else _SUSTANTIVOS_INV.get(w, [])
            # Migrating by the user's decision: the project has no words in the new language yet,
            # so the dictionary is the only vocabulary there is.
            t = next((c for c in cands if c in vocab or "lang" in pat.get("user", ())), None)
            if t:
                resto[i] = t
            elif w not in vocab:
                sin_traducir = True
    caso = pat["case"] if pat["case_share"] >= _FIRME and not pascal_aparte else a["case"]
    sugerido = _componer(sug_verbo, resto, sug_orden, caso)
    # The noun cannot be translated reliably: when the language is wrong, the suggestion
    # fixes verb, order and case and says the rest must be renamed by hand.
    nota = " (traduce también el resto del nombre)" if sin_traducir else ""
    return [f"`{nombre}` no sigue el patrón: " + "; ".join(fallos)
            + (f" → `{sugerido}`{nota}" if sugerido != nombre else "")]


_FAMILIAS = {".ts": "TypeScript/JavaScript", ".tsx": "TypeScript/JavaScript", ".js": "TypeScript/JavaScript",
             ".jsx": "TypeScript/JavaScript", ".vue": "TypeScript/JavaScript", ".mjs": "TypeScript/JavaScript",
             ".py": "Python", ".php": "PHP", ".go": "Go", ".java": "Java", ".kt": "Kotlin", ".cs": "C#",
             ".rb": "Ruby", ".rs": "Rust", ".swift": "Swift", ".dart": "Dart"}


def familia(path: str) -> str:
    """Language family of a file: each one gets its own pattern (Python is snake_case, TS camelCase)."""
    m = re.search(r"\.\w+$", path or "")
    return _FAMILIAS.get(m.group(0).lower() if m else "", "other")


def patrones(metodos: list[dict]) -> dict[str, dict]:
    """One pattern per language family present in the project (`metodos` = [{name, path}])."""
    por: dict[str, list[str]] = {}
    for m in metodos:
        por.setdefault(familia(m.get("path", "")), []).append(m["name"])
    return {f: p for f, ns in por.items() if (p := patron(ns))}


def instrucciones(pat: dict | None, lenguaje: str | None = None) -> list[str]:
    """How to name new methods in this project, as rules the agent can follow literally."""
    if not pat:
        return []
    idioma = "español" if pat["lang"] == "es" else "inglés"
    u = pat.get("user", ())

    def pct(campo):
        return "convención del usuario" if campo in u else f"{pat[campo + '_share']:.0%}"
    lineas = [f"- **Patrón de nombres{f' ({lenguaje})' if lenguaje and lenguaje != 'other' else ''}** "
              + (f"(medido sobre {pat['total']} métodos)" if pat["total"] else "(convención del usuario)")
              + ": verbo " + ("al principio" if pat["order"] == "first" else "al final")
              + f" ({pct('order')}), verbos en {idioma} ({pct('lang')}), {pat['case']} ({pct('case')})."
              + (" Ejemplos: " + ", ".join(f"`{e}`" for e in pat["examples"][:4]) + "." if pat["examples"] else "")]
    usados = [(acc, v) for acc, v in pat["verbs"].items() if v["count"] >= 2]
    if usados:
        lineas.append("- **Verbo para cada acción** (usa este, no un sinónimo): "
                      + "; ".join(_verbo_txt(acc, v) for acc, v in usados) + ".")
    return lineas


def _verbo_txt(accion: str, v: dict) -> str:
    if v.get("user"):
        return f"{accion} → `{v['verb']}` (convención del usuario)"
    if v["share"] >= _FIRME:
        return f"{accion} → `{v['verb']}` (p. ej. `{v['examples'][0]}`)"
    # No single verb wins: show the ones in use so the agent copies the one of the module it touches.
    return (f"{accion} → " + " / ".join(f"`{w}` {p:.0%} (`{e}`)" for w, p, e in v["alts"])
            + ", el del módulo que tocas")


_RX_DEF = re.compile(
    r"^\s*(?:export\s+)?(?:(?:public|private|protected|static|async|def|function|fn|func)\s+)*"
    r"(?:function\s+)?([A-Za-z_]\w*)\s*\([^)]*\)\s*(?:->\s*[^:\n]+)?(?::[^{=;\n]+)?[{:]", re.MULTILINE)
_NO_NOMBRE = {"if", "for", "while", "switch", "catch", "return", "constructor", "super", "elseif", "foreach"}


_RX_DEF_PY = re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(", re.MULTILINE)


def definidos(texto: str, path: str = "") -> list[tuple[str, int]]:
    """Method/function names defined in a source file, with their line. In Python only `def`
    counts: code inside strings (templates, generators) is not a definition."""
    out = []
    rx = _RX_DEF_PY if path.endswith(".py") else _RX_DEF
    for m in rx.finditer(texto):
        n = m.group(1)
        if n not in _NO_NOMBRE:
            out.append((n, texto.count("\n", 0, m.start(1)) + 1))
    return out


# ── Database naming: tables and columns ───────────────────────────────────
# Same idea as methods: the pattern is what the project's existing schema does
# (read from the indexed DB_SCHEMA chunks), and a new table or column must match it.

_ES_MARCAS = re.compile(r"(cion|ciones|dad|dades|miento|mientos|ario|aria|ero|era)$")
_EN_MARCAS = re.compile(r"(tion|tions|ment|ments|ness|ing|ity|ies|er|ers)$")
_ES_PALABRAS = set(_SUSTANTIVOS.values()) | {"de", "por", "fecha", "creacion", "actualizacion", "tipo", "pais",
                                             "codigo", "banco", "monto", "saldo", "tarjeta", "activo", "sub"}
_EN_PALABRAS = set(_SUSTANTIVOS) | {"created", "updated", "deleted", "at", "type", "code", "country", "amount",
                                    "balance", "card", "active", "key", "value", "description", "is", "has"}


def idioma_palabras(nombre: str) -> str | None:
    es = en = 0
    for p in partes(nombre):
        if p in _ES_PALABRAS and p in _EN_PALABRAS:
            continue  # the same in both languages ("id", "roles"): it says nothing
        if p in _ES_PALABRAS or (p not in _EN_PALABRAS and _ES_MARCAS.search(p)):
            es += 1
        elif p in _EN_PALABRAS or _EN_MARCAS.search(p):
            en += 1
    if es == en:
        return None
    return "es" if es > en else "en"


def _palabra_plural(p: str) -> bool:
    return p.endswith("s") and not p.endswith(("ss", "us", "is", "status", "sis"))


def _plural(nombre: str) -> bool:
    # English puts the head noun last (`user_balances`), Spanish first (`saldos_usuario`).
    ps = partes(nombre) or [""]
    return _palabra_plural(ps[-1]) or (idioma_palabras(nombre) == "es" and _palabra_plural(ps[0]))


def _fk_estilo(col: str) -> str | None:
    ps = partes(col)
    if len(ps) < 2 or "id" not in (ps[0], ps[-1]):
        return None
    suf = ps[-1] == "id"
    return ("<entidad>_id" if suf else "id_<entidad>") if "_" in col else ("<entidad>Id" if suf else "id<Entidad>")


_TIEMPOS = {"created", "updated", "deleted", "creacion", "actualizacion", "eliminacion", "creado", "actualizado"}


def _es_tiempo(col: str) -> bool:
    return bool(set(partes(col)) & _TIEMPOS)


def esquema_de_texto(raw: str) -> tuple[str, list[str]] | None:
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
        fisica = re.search(r"col=(\w+)", item)
        cols.append(fisica.group(1) if fisica else mn.group(1))
    return mt.group(1).split(".")[-1], cols


def patron_bd(esquemas: list[str]) -> dict | None:
    tablas: dict[str, list[str]] = {}
    for raw in esquemas:
        r = esquema_de_texto(raw)
        if r:
            tablas.setdefault(r[0], r[1])
    if len(tablas) < 3:
        return None
    cols = [c for cs in tablas.values() for c in cs if c.lower() != "id"]

    def mayor(valores):
        c = Counter(v for v in valores if v)
        v, p = _mayoria(c)
        return {"value": v, "share": p, "n": sum(c.values())}
    prefijos = Counter(t.split("_")[0] + "_" for t in tablas if "_" in t)
    pref, n_pref = (prefijos.most_common(1)[0] if prefijos else ("", 0))
    tiempos = [c for c in cols if _es_tiempo(c)]
    return {
        "tables": len(tablas), "columns": len(cols),
        "table_case": mayor(estilo(t) for t in tablas if len(partes(t)) > 1),
        "table_plural": mayor("plural" if _plural(t) else "singular" for t in tablas),
        "table_lang": mayor(idioma_palabras(t) for t in tablas),
        "prefix": pref if n_pref * 10 >= len(tablas) * 8 and n_pref >= 3 else "",
        "col_case": mayor(estilo(c) for c in cols if len(partes(c)) > 1),
        "col_lang": mayor(idioma_palabras(c) for c in cols),
        "fk": mayor(_fk_estilo(c) for c in cols),
        "times": Counter(tiempos).most_common(4),
        "table_examples": sorted(tablas)[:4],
        "tables_lower": sum(t == t.lower() for t in tablas) * 10 >= len(tablas) * 9,
    }


def _firme(x: dict) -> bool:
    return bool(x and x["value"] and x["share"] >= _FIRME and x["n"] >= 3)


def revisar_tabla(nombre: str, pat: dict) -> list[str]:
    if not pat:
        return []
    fallos = []
    if _firme(pat["table_case"]) and estilo(nombre) != pat["table_case"]["value"] and len(partes(nombre)) > 1:
        fallos.append(f"{estilo(nombre)}; las tablas del proyecto van en {pat['table_case']['value']}")
    elif not _firme(pat["table_case"]) and pat.get("tables_lower") and nombre != nombre.lower():
        fallos.append(f"{estilo(nombre)}; las tablas del proyecto van en minúsculas")
    if _firme(pat["table_plural"]) and ("plural" if _plural(nombre) else "singular") != pat["table_plural"]["value"]:
        fallos.append(f"en {'plural' if _plural(nombre) else 'singular'}; las tablas del proyecto van en "
                      f"{pat['table_plural']['value']}")
    lang = idioma_palabras(nombre)
    if _firme(pat["table_lang"]) and lang and lang != pat["table_lang"]["value"]:
        fallos.append(f"en {'inglés' if lang == 'en' else 'español'}; las tablas del proyecto van en "
                      f"{'español' if pat['table_lang']['value'] == 'es' else 'inglés'}")
    if pat["prefix"] and not nombre.startswith(pat["prefix"]):
        fallos.append(f"sin el prefijo `{pat['prefix']}` que llevan las tablas del proyecto")
    if not fallos:
        return []
    return [f"tabla `{nombre}` no sigue el patrón: " + "; ".join(fallos)
            + f" (p. ej. {', '.join(f'`{t}`' for t in pat['table_examples'][:3])})"]


def revisar_columna(nombre: str, pat: dict) -> list[str]:
    if not pat or nombre.lower() == "id":
        return []
    fallos = []
    if _firme(pat["col_case"]) and len(partes(nombre)) > 1 and estilo(nombre) != pat["col_case"]["value"]:
        fallos.append(f"{estilo(nombre)}; las columnas del proyecto van en {pat['col_case']['value']}")
    lang = idioma_palabras(nombre)
    if _firme(pat["col_lang"]) and lang and lang != pat["col_lang"]["value"]:
        fallos.append(f"en {'inglés' if lang == 'en' else 'español'}; las columnas del proyecto van en "
                      f"{'español' if pat['col_lang']['value'] == 'es' else 'inglés'}")
    fk = _fk_estilo(nombre)
    if fk and _firme(pat["fk"]) and fk != pat["fk"]["value"]:
        fallos.append(f"clave foránea como `{fk}`; el proyecto usa `{pat['fk']['value']}`")
    if _es_tiempo(nombre) and pat["times"] and nombre not in [t for t, _ in pat["times"]]:
        fallos.append("fecha con otro nombre; el proyecto usa " + ", ".join(f"`{t}`" for t, _ in pat["times"][:3]))
    if not fallos:
        return []
    return [f"columna `{nombre}` no sigue el patrón: " + "; ".join(fallos)]


def instrucciones_bd(pat: dict | None) -> list[str]:
    if not pat:
        return []
    def d(x, txt):
        return f"{txt} {x['value']} ({x['share']:.0%})" if x and x["value"] else ""
    partes_t = [p for p in (d(pat["table_case"], ""), d(pat["table_plural"], "en"),
                            d({**pat["table_lang"], "value": {"es": "español", "en": "inglés"}.get(pat["table_lang"]["value"])}
                              if pat["table_lang"]["value"] else None, "en")) if p]
    lineas = [f"- **Tablas** (medido sobre {pat['tables']}): " + ", ".join(x.strip() for x in partes_t)
              + (f", prefijo `{pat['prefix']}`" if pat["prefix"] else "")
              + ". Ejemplos: " + ", ".join(f"`{t}`" for t in pat["table_examples"]) + "."]
    cs = [p for p in (d(pat["col_case"], ""),
                      d({**pat["col_lang"], "value": {"es": "español", "en": "inglés"}.get(pat["col_lang"]["value"])}
                        if pat["col_lang"]["value"] else None, "en"),
                      (f"claves foráneas `{pat['fk']['value']}` ({pat['fk']['share']:.0%})" if pat["fk"]["value"] else ""),
                      ("fechas " + ", ".join(f"`{t}`" for t, _ in pat["times"][:3]) if pat["times"] else "")) if p]
    if cs:
        lineas.append(f"- **Columnas** (medido sobre {pat['columns']}): " + ", ".join(x.strip() for x in cs) + ".")
    return lineas


_RX_TABLA_NUEVA = [
    re.compile(r"@Entity\(\s*(?:\{[^}]*name\s*:\s*)?['\"`](\w+)['\"`]"),                 # TypeORM
    re.compile(r"Schema::create\(\s*['\"](\w+)['\"]"),                                    # Laravel
    re.compile(r"ORM\\?Table\(\s*name\s*[:=]\s*['\"](\w+)['\"]"),                          # Doctrine
    re.compile(r"CREATE TABLE\s+(?:IF NOT EXISTS\s+)?[`\"']?(\w+)[`\"']?", re.IGNORECASE),          # SQL
    re.compile(r"__tablename__\s*=\s*['\"](\w+)['\"]"),                                    # SQLAlchemy
]
_RX_COLUMNA_NUEVA = [
    re.compile(r"@(?:Column|PrimaryColumn|CreateDateColumn|UpdateDateColumn|DeleteDateColumn)\(\s*\{[^}]*name\s*:\s*['\"`](\w+)['\"`]"),
    re.compile(r"\$table->\w+\(\s*['\"](\w+)['\"]"),
    re.compile(r"ORM\\?Column\([^)]*name\s*[:=]\s*['\"](\w+)['\"]"),
    re.compile(r"ADD COLUMN\s+[`\"']?(\w+)[`\"']?", re.IGNORECASE),
    re.compile(r"(\w+)\s*=\s*(?:db\.)?Column\("),
]
# TypeORM property without an explicit name: the property IS the column.
_RX_PROP_TYPEORM = re.compile(r"@(?:Column|CreateDateColumn|UpdateDateColumn|DeleteDateColumn)\((?:(?!name\s*:)[^)])*\)\s*\n\s*(\w+)\s*[!?]?:")


def bd_nuevas(texto: str) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    """(new tables, new columns) declared in a migration/entity/model file, with their line."""
    def con_linea(rxs):
        out = []
        for rx in rxs:
            for m in rx.finditer(texto):
                out.append((m.group(1), texto.count("\n", 0, m.start(1)) + 1))
        return out
    tablas = con_linea(_RX_TABLA_NUEVA)
    cols = con_linea(_RX_COLUMNA_NUEVA + [_RX_PROP_TYPEORM])
    vistos, cols_u = set(), []
    for c, ln in cols:
        if (c, ln) not in vistos and c not in ("id", "timestamps", "foreign", "index", "unique", "primary"):
            vistos.add((c, ln))
            cols_u.append((c, ln))
    return tablas, cols_u


# ── Boolean columns, file names and HTTP routes ───────────────────────────
_BOOL_PREF = {"is", "has", "can", "should", "es", "esta", "tiene", "puede", "flag"}


def _bool_estilo(col: str) -> str:
    ps = partes(col)
    return f"{ps[0]}_" if ps and ps[0] in _BOOL_PREF and len(ps) > 1 else "sin prefijo"


def booleanas(esquemas: list[str]) -> list[str]:
    out = []
    for raw in esquemas:
        for item in raw.split(";"):
            m = re.match(r"\s*(?:COLUMNS:\s*)?(\w+)", item.split("|")[-1])
            if m and re.search(r"\b(?:boolean\b|bool\b|tinyint\(1\))", item, re.IGNORECASE):
                fis = re.search(r"col=(\w+)", item)
                out.append(fis.group(1) if fis else m.group(1))
    return out


def patron_booleanas(cols: list[str]) -> dict | None:
    if len(cols) < 4:
        return None
    c = Counter(_bool_estilo(x) for x in dict.fromkeys(cols))
    v, p = _mayoria(c)
    return {"value": v, "share": p, "n": sum(c.values()), "examples": [x for x in cols if _bool_estilo(x) == v][:3]}


def revisar_booleana(col: str, pat: dict | None) -> list[str]:
    if not pat or pat["share"] < _FIRME or _bool_estilo(col) == pat["value"]:
        return []
    regla = "sin prefijo" if pat["value"] == "sin prefijo" else f"con prefijo `{pat['value']}`"
    return [(f"columna booleana `{col}` no sigue el patrón: el proyecto las nombra {regla} "
             f"({', '.join(f'`{e}`' for e in pat['examples'])})")]


def estilo_fichero(base: str) -> str:
    raiz = base.split(".")[0]
    if "-" in raiz:
        return "kebab-case"
    if "_" in raiz:
        return "snake_case"
    if raiz[:1].isupper():
        return "PascalCase"
    return "camelCase" if re.search(r"[a-z][A-Z]", raiz) else "una palabra"


def _sufijo(base: str) -> str | None:
    ps = base.split(".")
    return ps[-2] if len(ps) >= 3 else None


def _carpeta(path: str) -> str:
    return path.rsplit("/", 2)[-2] if path.count("/") >= 1 else ""


def patron_ficheros(paths: list[str]) -> dict:
    """Per language family: the file-name style; per folder: the kind suffix (`.dto`, `.service`)."""
    por_fam: dict[str, Counter] = {}
    por_dir: dict[str, Counter] = {}
    for p in dict.fromkeys(paths):
        base = p.rsplit("/", 1)[-1]
        est = estilo_fichero(base)
        if est != "una palabra":
            por_fam.setdefault(familia(p), Counter())[est] += 1
        # By folder NAME, not full path: every `dto/` of the project votes together.
        por_dir.setdefault(_carpeta(p), Counter())[_sufijo(base) or "-"] += 1
    estilos = {f: dict(zip(("value", "share"), _mayoria(c)), n=sum(c.values())) for f, c in por_fam.items()}
    sufijos = {}
    for d, c in por_dir.items():
        v, sh = _mayoria(c)
        if v != "-" and sh >= 0.8 and sum(c.values()) >= 3:
            sufijos[d] = v
    return {"styles": estilos, "suffixes": sufijos}


def revisar_fichero(path: str, pat: dict) -> list[str]:
    base = path.rsplit("/", 1)[-1]
    fallos = []
    st = pat["styles"].get(familia(path))
    est = estilo_fichero(base)
    if st and st["n"] >= 5 and st["share"] >= _FIRME and est not in ("una palabra", st["value"]):
        fallos.append(f"nombre en {est}; los ficheros del proyecto van en {st['value']}")
    carpeta = _carpeta(path)
    suf = pat["suffixes"].get(carpeta)
    if suf and _sufijo(base) != suf:
        fallos.append(f"sin el sufijo `.{suf}` que llevan los ficheros de `{carpeta}/`")
    return [f"fichero `{path}` no sigue el patrón: " + "; ".join(fallos)] if fallos else []


def _segmentos(ruta: str) -> list[str]:
    return [s for s in re.split(r"[/]", ruta) if s and not re.match(r"^[:{<\[]|^\$|^v\d+$|^api$", s)]


def estilo_segmento(seg: str) -> str:
    return estilo_fichero(seg) if not re.search(r"[A-Z]", seg) or "-" in seg or "_" in seg else (
        "camelCase" if seg[:1].islower() else "PascalCase")


def patron_rutas(rutas: list[str]) -> dict | None:
    segs = [s for r in rutas for s in _segmentos(r)]
    est = Counter(e for e in (estilo_segmento(s) for s in segs) if e != "una palabra")
    if sum(est.values()) < 4:
        return None
    v, p = _mayoria(est)
    ejemplos = [r for r in rutas if any(estilo_segmento(s) == v for s in _segmentos(r))][:3]
    return {"value": v, "share": p, "n": sum(est.values()), "examples": ejemplos}


def revisar_ruta(ruta: str, pat: dict | None) -> list[str]:
    if not pat or pat["share"] < _FIRME:
        return []
    malos = [s for s in _segmentos(ruta) if estilo_segmento(s) not in ("una palabra", pat["value"])]
    if not malos:
        return []
    return [(f"ruta `{ruta}` no sigue el patrón: `{malos[0]}` en {estilo_segmento(malos[0])}; las rutas del proyecto "
             f"van en {pat['value']} ({', '.join(f'`{e}`' for e in pat['examples'][:2])})")]


_RX_RUTA_NUEVA = [
    re.compile(r"@(?:Controller|Get|Post|Put|Patch|Delete|All)\(\s*['\"`]([^'\"`]+)['\"`]"),       # Nest
    re.compile(r"Route::\w+\(\s*['\"]([^'\"]+)['\"]"),                                              # Laravel
    re.compile(r"#\[Route\(\s*['\"]([^'\"]+)['\"]"),                                                # Symfony
    re.compile(r"\b(?:app|router)\.(?:get|post|put|patch|delete)\(\s*['\"`]([^'\"`]+)['\"`]"),     # Express / FastAPI
]
_RX_BOOL_NUEVA = [
    re.compile(r"\$table->boolean\(\s*['\"](\w+)['\"]"),
    re.compile(r"@Column\(\s*\{[^}]*type\s*:\s*['\"]bool(?:ean)?['\"][^}]*\}\s*\)\s*\n\s*(\w+)\s*[!?]?:"),
    re.compile(r"@Column\([^)]*\)\s*\n\s*(\w+)\s*[!?]?:\s*boolean\b"),
    re.compile(r"ADD COLUMN\s+[`\"']?(\w+)[`\"']?\s+(?:BOOLEAN|BOOL|TINYINT\(1\))", re.IGNORECASE),
]


def _con_linea(texto: str, rxs) -> list[tuple[str, int]]:
    return [(m.group(1), texto.count("\n", 0, m.start(1)) + 1) for rx in rxs for m in rx.finditer(texto)]


def rutas_nuevas(texto: str) -> list[tuple[str, int]]:
    return _con_linea(texto, _RX_RUTA_NUEVA)


def booleanas_nuevas(texto: str) -> list[tuple[str, int]]:
    return list(dict.fromkeys(_con_linea(texto, _RX_BOOL_NUEVA)))


# ── The user's own conventions (Engram) win over the measured pattern ─────
_FORZADO = {"value": None, "share": 1.0, "n": 99, "user": True}


def aplicar_reglas_usuario(P: dict, reglas: dict[str, str]) -> None:
    """`lang=en`, `order=first`, `case=camelCase`, `verb.delete=remove`, `table_lang=es`,
    `table_case=snake_case`, `table_plural=plural`, `col_lang=en`, `col_case=snake_case`,
    `fk=<entidad>_id`, `route_case=kebab-case`, `file_case=kebab-case`. A project migrating
    from Spanish to English says `lang=en` and new code is judged in English from then on."""
    if not reglas:
        return
    P["user_rules"] = dict(reglas)
    mapa = {"lang": "lang", "order": "order", "case": "case"}
    for pat in (P.get("metodos") or {}).values():
        for k, campo in mapa.items():
            if k in reglas:
                pat[campo], pat[campo + "_share"] = reglas[k], 1.0
                pat.setdefault("user", set()).add(campo)
        for k, v in reglas.items():
            if k.startswith("verb."):
                acc = k.split(".", 1)[1]
                pat["verbs"][acc] = {"verb": v, "share": 1.0, "count": 99, "examples": [f"{v}…"],
                                     "alts": [(v, 1.0, f"{v}…")], "user": True}
        if "lang" in reglas:
            pat["examples"] = [e for e in pat["examples"] if (analizar(e) or {}).get("lang") == reglas["lang"]]
    if not P.get("metodos") and any(k in reglas for k in ("lang", "order", "case")):
        P["metodos"] = {"other": {"total": 0, "order": reglas.get("order", "first"), "order_share": 1.0,
                                  "lang": reglas.get("lang", "en"), "lang_share": 1.0 if "lang" in reglas else 0,
                                  "case": reglas.get("case", "camelCase"), "case_share": 1.0 if "case" in reglas else 0,
                                  "verbs": {}, "examples": [], "vocab": [], "user": {"lang", "order", "case"}}}
    bd = P.get("bd")
    claves_bd = {"table_lang": "table_lang", "table_case": "table_case", "table_plural": "table_plural",
                 "col_lang": "col_lang", "col_case": "col_case", "fk": "fk"}
    if any(k in reglas for k in claves_bd):
        if not bd:
            bd = P["bd"] = {"tables": 0, "columns": 0, "table_case": {}, "table_plural": {}, "table_lang": {},
                            "prefix": "", "col_case": {}, "col_lang": {}, "fk": {}, "times": [],
                            "table_examples": [], "tables_lower": False}
        for k, campo in claves_bd.items():
            if k in reglas:
                bd[campo] = {**_FORZADO, "value": reglas[k]}
    if "route_case" in reglas:
        P["rutas"] = {"value": reglas["route_case"], "share": 1.0, "n": 99, "examples": [], "user": True}
    if "file_case" in reglas:
        for st in P.get("ficheros", {}).get("styles", {}).values():
            st.update(value=reglas["file_case"], share=1.0, n=99)
