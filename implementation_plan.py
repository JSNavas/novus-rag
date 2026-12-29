"""Layers, main symbol and the 9-point template.

Pure functions over the text the RAG already returned: they query nothing and
invent nothing. Whatever is not in the context comes out as NO_DATA.

NOTE: `DOMINIO`, `capa_de_ruta`, `candidatos_edicion`, `plantilla` and its
`candidatos`/`reglas`/`evidencia`/`impact_tecnico` arguments keep their Spanish names because
novus_mcp.py and the tests call them; the layer labels and the emitted prose are RAG output
(kept in Spanish and translated by i18n.py).
"""
import os
import re

from novus_symbol_selection import (
    _JS_NON_SYMBOLS,
    _PY_NON_SYMBOLS,
    classify_symbol_occurrence,
    is_editable_declaration,
)

DOMINIO = "dominio/aplicación (lógica de negocio)"
_LAYER_PATHS = (
    ("test", r"(?:^|/)(?:tests?|__tests__|spec)/|\.(?:spec|test)\.\w+$|(?:^|/)test_\w+\.py$"),
    ("adapter-in (HTTP/entrada)", r"controller|(?:^|/)(?:routes?|handlers?|resolvers?|http|api)/|/adapters?/in|views?\.py$|(?:^|/)(?:main|app|server)\.py$"),
    ("dto/contrato", r"/dtos?/|\.dto\.|/contracts?/|/schemas?/|/interfaces?/|\.interface\.|/ports?/"),
    ("adapter-out (persistencia/externo)", (r"repositor|/infrastructure/|/adapters?/out|/persistence/|/clients?/|"
                                            r"/gateways?/|/migrations?/|\.entity\.|/entit(?:y|ies)/|/models?/")),
    ("dominio/aplicación (lógica de negocio)", r"service|(?:^|/)(?:core|domain|application|use-?cases?|services?|lib|actions?)/"),
    ("eventos/colas (listeners, observers, jobs, notificaciones)",
     r"(?:^|/)(?:listeners?|observers?|jobs?|notifications?|events?|subscribers?|messagehandler)/"),
    ("autorización (policies)", r"(?:^|/)policies/|policy\.php$"),
    ("ui (frontend)", r"\.(?:vue|tsx|jsx|svelte)$|/components?/|/hooks?/|/stores?/|/pages?/"),
)


# The file SUFFIX wins over the folder: `src/modules/api/v1/services/
# x.service.ts` is a service even though it lives under `api/`, and `clients/x.service.ts`
# is not an HTTP client. The folder is only checked when the name does not say it.
_LAYER_BY_FILE = (
    ("test", r"\.(?:spec|test|e2e-spec)\.\w+$|^test_\w+\.py$"),
    ("adapter-in (HTTP/entrada)", r"[.-](?:controller|resolver|handler|gateway\.controller)\.\w+$|^views?\.py$"),
    ("adapter-out (persistencia/externo)", r"[.-](?:repository|repo|entity|model|schema|client|api\.server|api)\.\w+$"),
    ("dto/contrato", r"[.-](?:dto|interface|types?|contract|port)\.\w+$"),
    (DOMINIO, r"[.-](?:service|use-?case|usecase|domain|manager)\.\w+$"),
    ("ui (frontend)", r"\.(?:vue|tsx|jsx|svelte)$"),
)


def route_layer(path: str) -> str:
    """Architectural layer of a file: by its suffix and, failing that, by its folder.

    NOTE: Spanish name kept: novus_mcp.py and the tests call it.
    """
    p = (path or "").replace("\\", "/").lower()
    base = p.rsplit("/", 1)[-1]
    for layer, rx in _LAYER_BY_FILE:
        if re.search(rx, base):
            return layer
    for layer, rx in _LAYER_PATHS:
        if re.search(rx, p):
            return layer
    return "sin capa reconocible"


_STOP = {"the", "and", "for", "with", "without", "change", "add", "make", "from", "into",
         "que", "con", "sin", "para", "por", "del", "los", "las", "una", "uno", "cambiar",
         "agregar", "añadir", "permitir", "user", "identify", "editing", "tests", "conventions"}


def task_words(task: str) -> set[str]:
    out = set()
    for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", task or ""):
        out.add(tok.lower())
        for part in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", tok):
            if len(part) > 2:
                out.add(part.lower())
    return {w for w in out if w not in _STOP}


_SNIPPET_RE = re.compile(r"(?m)^`([^`\n]+?):(\d+)`([^\n]*)\n```[^\n]*\n(.*?)^```", re.DOTALL)
_SYM_RE = re.compile(r"(?:function|def|fn)\s+([A-Za-z_$][\w$]*)|^\s*(?:export\s+)?(?:public\s+|private\s+|"
                     r"protected\s+|static\s+|async\s+)*([A-Za-z_$][\w$]*)\s*[(<]", re.MULTILINE)
_NOT_SYMBOLS = {"if", "for", "while", "switch", "catch", "return", "constructor"}
_DOC_TEST_LAYER_RE = re.compile(
    r"(?i)(?:^|/)(?:swagger|docs?|tests?|__tests__)/|\.(?:spec|test)\.|\.(?:md|json)$")
_TASK_DOC_MENTION_RE = re.compile(
    r"(?i)\b(?:swagger|documentaci[oó]n|docs?|test\w*)\b")


def is_doc_test_layer_path(path: str) -> bool:
    """Documentation/Swagger/test path that cannot stand in as the main code symbol."""
    return bool(_DOC_TEST_LAYER_RE.search((path or "").replace("\\", "/")))


def task_mentions_doc_layer(task: str) -> bool:
    """Explicit request for Swagger/docs/tests keeps those layers eligible."""
    return bool(_TASK_DOC_MENTION_RE.search(task or ""))


def _is_doc_test_edit_candidate(candidate: tuple[int, str, str]) -> bool:
    """Edit-set candidates hidden by documentation/test paths.

    Support-only (score 0) test/contract routes still belong in the edit set so
    the agent can update them, and gateway route config JSON is real routing
    evidence rather than documentation.
    """
    route = candidate[1].rsplit(":", 1)[0]
    if not is_doc_test_layer_path(route):
        return False
    if candidate[0] <= 0:
        return False
    low = route.replace("\\", "/").lower()
    return not ("/config/" in low and low.endswith(".json"))

# A file the task names explicitly ("v6Records (SampleView.vue)") is where the
# change goes. Without this the layer bonus picked the homonymous domain service instead
# (on the public flask fixture: the guide sent an agent to sample-domain.service.ts when the task was
# about SampleView.vue).
_FILE_HINT_RE = re.compile(
    r"[\w./\\-]+\.(?:vue|tsx?|jsx?|py|php|go|java|rb|cs|sql|md)\b", re.IGNORECASE)


def _task_file_hints(task: str) -> set[str]:
    hints: set[str] = set()
    for m in _FILE_HINT_RE.finditer(task or ""):
        path = m.group(0).replace("\\", "/").lower()
        hints.add(path)
        hints.add(os.path.basename(path))
    return {h for h in hints if len(h) >= 4}


def _declarable_name(symbol: str) -> bool:
    """Name-level veto for words that cannot be an edit symbol in any stack.

    A user-defined `def print(...)` would still pass the AST check in
    `is_edit_symbol`; this guard is only the final backstop for candidates that
    arrive from index helpers with no snippet body attached.
    """
    name = (symbol or "").strip().strip("`").split(".")[-1].lower()
    if not name:
        return False
    return name not in _PY_NON_SYMBOLS and name not in _JS_NON_SYMBOLS


def is_edit_symbol(sym: str, body: str, path: str) -> bool:
    """FQ.2 — only a declared symbol may be recommended as an edit point.

    A backticked `print`/`except` in a snippet tail, a call expression, or a
    keyword inside a string is evidence about the code but not a declaration.
    It stays in the map; it just cannot become the "símbolo principal a editar".
    Reuses the FQ.2 classifier (stdlib `ast` for Python).
    """
    return is_editable_declaration(body, sym, path)


def call_occurrences(feature_context: str, task: str) -> list[tuple[str, str, str]]:
    """FQ.2 — (kind, symbol, path:line) for non-definitions in the snippets.

    The occurrences are NOT deleted from the map: callers can still show that
    `print` is called or `except` handles an error. They are simply labelled so
    they are never confused with editable declarations.
    """
    words = task_words(task)
    out: list[tuple[str, str, str]] = []
    for m in _SNIPPET_RE.finditer(feature_context or ""):
        path, line, tail, body = m.groups()
        mc = re.search(r"`([A-Za-z_$][\w$.]*)`", tail)
        sym = mc.group(1) if mc else os.path.basename(path)
        kind = classify_symbol_occurrence(body, sym, path)
        if kind in ("call", "keyword", "text") and any(
                w in (sym + " " + path).lower() for w in words):
            out.append((kind, sym, f"{path}:{line}"))
    return out


def update_candidates(feature_context: str, task: str) -> list[tuple[int, str, str]]:
    """(score, path:line, symbol) of the literal snippets, best first.
    The business service beats the homonymous controller; tests lose.

    NOTE: Spanish name and arguments kept: novus_mcp.py and the tests call them.
    """
    words = task_words(task)
    hints = _task_file_hints(task)
    out = []
    for m in _SNIPPET_RE.finditer(feature_context or ""):
        path, line, tail, body = m.groups()
        sym = None
        mc = re.search(r"`([A-Za-z_$][\w$.]*)`", tail)
        if mc:
            sym = mc.group(1)
        else:
            for ms in _SYM_RE.finditer(body):
                candidate = ms.group(1) or ms.group(2)
                if candidate and candidate not in _NOT_SYMBOLS:
                    sym = candidate
                    break
        sym = sym or os.path.basename(path)
        # FQ.2 — a call/keyword/text occurrence is not an edit symbol. Keep it
        # in the map (call_occurrences) but do not offer it for editing.
        if not is_edit_symbol(sym, body, path):
            continue
        haystack = (sym + " " + path).lower()
        score = sum(3 if w in sym.lower() else 1 for w in words if w in haystack)
        low_path = path.replace("\\", "/").lower()
        if hints and any(low_path.endswith(h) or h in low_path for h in hints):
            score += 8
        layer = route_layer(path)
        if layer == DOMINIO:
            score += 2
        elif layer == "test":
            score -= 3
        out.append((score, f"{path}:{line}", sym))
    out.sort(key=lambda x: -x[0])
    return out


def prefer_domain_superset(candidatos: list[tuple[int, str, str]],
                           hits_por_nombre: dict[str, set]) -> list[tuple[int, str, str]]:
    """A domain method that covers every term of the leading adapter and more is the implementation.

    Measured on the public flask fixture: `createWalletCheckout` (controller, with its route and DTO) scored
    62 over `purchaseItemWithFunds` (service) at 42, although the service covered one
    more task term (`consumible`). Route/DTO tokens outweighed the specific concept.
    """
    if not candidatos:
        return candidatos
    top = candidatos[0]
    top_hits = set(hits_por_nombre.get(top[2]) or ())
    if not top_hits or route_layer(top[1].rsplit(":", 1)[0]) == DOMINIO:
        return candidatos
    for i, cand in enumerate(candidatos[1:], 1):
        hits = set(hits_por_nombre.get(cand[2]) or ())
        if hits and top_hits < hits and route_layer(cand[1].rsplit(":", 1)[0]) == DOMINIO:
            return [cand] + candidatos[:i] + candidatos[i + 1:]
    return candidatos


_CATEGORIES = {
    "naming": r"naming|camelcase|pascalcase|snake_case|sufijo|suffix",
    "errores": r"exception|throw |raise |httpexception|notfound|badrequest",
    "validación": r"class-validator|@is[A-Z]\w+|zod|pydantic|validat",
    "DTOs": r"\bdto\b|partialtype|mapper",
    "persistencia": r"typeorm|prisma|sqlalchemy|supabase|repository|transaction|eloquent|doctrine",
    "inyección": r"@inject|constructor\(|provider|depends",
    "logging": r"logger|pino|winston|structlog",
    "tests": r"jest|pytest|vitest|describe\(|mock|fixture",
}


_KEYS = {
    "naming": r"NAMING_\w*:", "errores": r"(?:MANEJO_)?ERRORES?\w*:", "validación": r"VALIDACION\w*:",
    "DTOs": r"DTOS?\w*:", "persistencia": r"(?:PERSISTENCIA|ORM|BASE_DATOS|DB|ARQUITECTURA_CAPAS|REPOSITORIOS)\w*:",
    "inyección": r"INYECCION\w*:", "logging": r"LOG\w*:", "tests": r"TESTS?\w*:",
}


def conventions_by_category(feature_context: str) -> str:
    lines = [l.strip() for l in (feature_context or "").splitlines()
              if l.strip() and not l.strip().startswith(("```", "#")) and len(l.strip()) < 300]
    start = next((i for i, l in enumerate(lines) if re.search(r"(?i)convenci|conventions", l)), 0)
    source = lines[start:] + lines[:start]
    out_lines = []
    for category, rx in _CATEGORIES.items():
        # First the catalog lines whose KEY is the category
        # (`MANEJO_ERRORES: ...`); the loose regex only when there is no key.
        key = _KEYS.get(category)
        hits = [l for l in source if key and re.match(key, l.lstrip("- "), re.IGNORECASE)][:2]
        if not hits:
            hits = [l for l in source if re.search(rx, l, re.IGNORECASE)
                    and not re.match(r"[A-Z_]{4,}:", l.lstrip("- "))][:2]
        out_lines.append(f"- **{category}:** " + (" · ".join(hits) if hits else
                   "NO_DATA en el contexto (no inventar; lanzar `conventions` del proyecto)."))
    return "\n".join(out_lines)


_TEST_EVIDENCE_RX = re.compile(
    r"^(?:[-*]\s*)?(?:\*\*)?TESTS?\*{0,2}\s*:\s*(?:\*\*)?\s*(.+)$", re.IGNORECASE)
# Only real runners are frameworks; a test title starting with "should" or a
# path such as `app/test_core_selector.py` is not a framework declaration.
_TEST_FRAMEWORKS = frozenset(
    ("pytest", "unittest", "jest", "vitest", "mocha", "jasmine", "phpunit",
     "rspec", "minitest", "junit", "xunit", "karma", "cypress", "playwright",
     "nose", "nose2", "tox", "testng", "avocado", "nose3"))
_TEST_FILE_RX = re.compile(
    r"[\w./\-]+\.(?:py|tsx?|jsx?|php|go|java|rb)\b")
_TEST_NO_EVIDENCE_RX = re.compile(
    r"(?i)\b(?:sin tests|no hay tests|NO_DATA|no se detect\w*|no disponible)\b")


def _indexed_test_evidence(feature_context: str, reglas: list[str] | None = None,
                           extra: str = "") -> tuple[str, list[str]]:
    """Only test evidence actually present in the report, never an assumption."""
    framework = ""
    paths: list[str] = []
    for source in [feature_context or "", extra or ""] + [str(r) for r in (reglas or [])]:
        for raw in source.splitlines():
            match = _TEST_EVIDENCE_RX.match(raw.strip())
            if not match:
                continue
            value = match.group(1).strip()
            if _TEST_NO_EVIDENCE_RX.search(value):
                continue
            paths += [p for p in _TEST_FILE_RX.findall(value)
                      if re.search(r"(?:^|/)(?:tests?|__tests__|spec)/|(?:^|/)test_|\.(?:spec|test)\.", p)]
            lead = re.match(r"([A-Za-z][\w-]*)", value)
            if lead and lead.group(1).lower() in _TEST_FRAMEWORKS:
                framework = framework or lead.group(1).lower()
    return framework, list(dict.fromkeys(paths))


def tests_provenance_note(test_paths: list[str], feature_context: str = "",
                          reglas: list[str] | None = None,
                          test_evidence_context: str = "") -> str:
    """Point 8: tests localized for this symbol vs tests known in the project.

    `test_evidence_context` is the literal sections of the guide; in the normal
    path the `## 📏 Reglas` block is filtered out of `feature_context`, so the
    indexed `TESTS:` line would otherwise be lost and a contradiction printed.
    """
    if test_paths:
        return "Tests existentes: " + ", ".join(f"`{t}`" for t in test_paths[:6])
    framework, paths = _indexed_test_evidence(feature_context, reglas, test_evidence_context)
    if framework or paths:
        detail = (f"framework `{framework}`. " if framework else "")
        if paths:
            detail += "ficheros: " + ", ".join(f"`{p}`" for p in paths[:3]) + ". "
        return ("NO_DATA: no se localizaron tests para este símbolo; el índice sí registra "
                "la convención TESTS del proyecto. " + detail
                + "Créalos o actualízalos junto al símbolo.")
    return ("NO_DATA: no se localizó evidencia de tests en el índice para esta tarea; "
            "créalos junto al símbolo principal.")


def tests_status_suffix(feature_context: str = "", reglas: list[str] | None = None,
                        test_evidence_context: str = "") -> str:
    """Status continuation using the same provenance distinction as point 8."""
    framework, paths = _indexed_test_evidence(feature_context, reglas, test_evidence_context)
    if framework or paths:
        return ("no se localizaron tests para este símbolo (el índice sí registra "
                "su convención TESTS); créalos antes de cerrar")
    return "no se localizó evidencia de tests en el índice; créalos antes de cerrar"


def project_order(primary: str, impact: str, related: list[str] | None = None,
                       evidencia: dict[str, str] | None = None) -> str:
    """Edit order: providers of `primary` → `primary` → its consumers.

    It is read from the `📂 P:` blocks of the cross map: in P's block, a
    line `➜ atiende Q` means P calls Q (Q is a provider of P)."""
    calls: dict[str, set[str]] = {}
    current = None
    for line in (impact or "").splitlines():
        m = re.match(r"\s*📂 ([\w.\-]+):", line)
        if m:
            current = m.group(1)
            continue
        m = re.search(r"➜ atiende ([\w.\-]+)", line)
        if m and current:
            calls.setdefault(current, set()).add(m.group(1))
    providers = sorted(q for q in calls.get(primary, ()) if q != primary)
    consumers = sorted(p for p, qs in calls.items() if primary in qs and p != primary)
    steps = [f"`{q}` — atiende llamadas de `{primary}`: si su contrato cambia, va y se despliega primero."
             for q in providers]
    steps.append(f"`{primary}` — el cambio principal."
                 + (" Si altera la forma de la respuesta, mantén compatibilidad hasta migrar a sus consumidores."
                    if consumers else ""))
    steps += [f"`{c}` — consume `{primary}` (llamada HTTP indexada): adaptarlo después y desplegarlo cuando el "
              "contrato nuevo esté publicado." for c in consumers]
    without_evidence = [r for r in (related or []) if r not in providers and r not in consumers and r != primary]
    for r in without_evidence:
        role = (evidencia or {}).get(r)
        if role:
            steps.append(f"`{r}` — {role} (ver 🎯 Proyectos a tocar y el mapa de propagación).")
        else:
            steps.append(f"`{r}` — relacionado en la consulta, pero sin llamada HTTP indexada hacia/desde "
                         f"`{primary}`: revisar a mano si comparte el contrato (no hay evidencia de orden).")
    return "\n".join(f"{i}. {t}" for i, t in enumerate(steps, 1))


def _plan_file_paths(primary: str, relevant: list[tuple[int, str, str]],
                     related: list[str] | None,
                     file_candidates: list[tuple[int, str, str]] | None) -> list[str]:
    """Section 3 routes with a per-project quota so related projects keep room.

    `relevant` paths belong to the primary project. `file_candidates` comes
    from `_cfg + _cross_cands`: cross-project entries carry the owner project
    as a `project/` prefix, primary config entries do not. Without related
    projects the result is the old deduplicated `relevant + file_candidates`
    list capped at 10.
    """
    related_names: list[str] = []
    for name in (related or []):
        if name and name != primary and name not in related_names:
            related_names.append(name)

    primary_paths: list[str] = []
    primary_positive: dict[str, bool] = {}
    related_paths: dict[str, list[str]] = {name: [] for name in related_names}

    def _route(candidate: tuple[int, str, str]) -> str:
        return candidate[1].rsplit(":", 1)[0]

    def _append_unique(target: list[str], route: str) -> None:
        # `project/src/x` and `src/x` of the primary project are the same file.
        if route and route not in target and route.removeprefix(primary + "/") not in target:
            target.append(route)

    for candidate in relevant:
        route = _route(candidate)
        _append_unique(primary_paths, route)
        if candidate[0] > 0:
            primary_positive[route] = True
    for candidate in (file_candidates or []):
        route = _route(candidate)
        owner = next((name for name in related_names
                      if route.startswith(name + "/")), None)
        if owner:
            _append_unique(related_paths[owner], route)
        else:
            _append_unique(primary_paths, route)
            if candidate[0] > 0:
                primary_positive[route] = True

    present = [name for name in related_names if related_paths[name]]
    # A related project only gets slots if the primary leaves room: reserve 4
    # for the related set (edit-set evidence is worthless if it never arrives).
    primary_quota = 6 if present else 10
    selected: list[str] = []

    def _select(route: str) -> bool:
        if route and route not in selected and route.removeprefix(primary + "/") not in selected and len(selected) < 10:
            selected.append(route)
            return True
        return False

    # With related projects, score-backed primary routes go first; support-only
    # (score 0) primary routes fill the remaining primary quota after the
    # related slots instead of displacing their code.
    for route in primary_paths:
        if len(selected) >= primary_quota:
            break
        if not present or primary_positive.get(route):
            _select(route)

    # Give every present related project at least one slot before seconds,
    # while keeping each one capped at two and the total capped at 10.
    remaining = 10 - len(selected)
    allocation = {name: 0 for name in present}
    # Round-robin up to 4 per related project: the first slots went to whatever
    # scored highest in one file (a service), leaving the route/action files out.
    for _ in range(4):
        for name in present:
            if remaining > 0 and len(related_paths[name]) > allocation[name]:
                allocation[name] += 1
                remaining -= 1
    for name in present:
        for route in related_paths[name][:allocation[name]]:
            _select(route)

    for route in primary_paths:
        if len(selected) >= 10:
            break
        _select(route)
    return selected


def plantilla(task: str, primary: str, feature_context: str, consumers: str,
              test_paths: list[str], reuse: str, test_plan: str, impact: str,
              related: list[str] | None = None,
              candidatos: list[tuple[int, str, str]] | None = None,
              reglas: list[str] | None = None,
              evidencia: dict[str, str] | None = None,
              impact_tecnico: bool = False,
              file_candidates: list[tuple[int, str, str]] | None = None,
              test_evidence_context: str = "",
              almacenamiento: tuple[list[str], list[str]] = ([], []),
              usos: dict | None = None,
              ruta: list[str] | None = None) -> str:
    cands = candidatos if candidatos else update_candidates(feature_context, task)
    # FQ.2 — final backstop: whatever the extractor supplied, a keyword or a
    # bare builtin call is not an editable declaration. The occurrence is not
    # erased (see call_occurrences); it simply cannot become the main symbol.
    observed = {}
    for match in _SNIPPET_RE.finditer(feature_context or ""):
        path, line, tail, body = match.groups()
        named = re.search(r"`([A-Za-z_$][\w$.]*)`", tail)
        if named:
            symbol = named.group(1)
            observed[(f"{path}:{line}", symbol)] = is_edit_symbol(symbol, body, path)
    cands = [c for c in cands if _declarable_name(c[2])
             and observed.get((c[1], c[2]), True)]
    relevant = [c for c in cands if c[0] > 0]
    file_candidates = list(file_candidates or [])
    path_relevant = relevant
    if not task_mentions_doc_layer(task):
        code_relevant = [c for c in relevant
                         if not is_doc_test_layer_path(c[1].rsplit(":", 1)[0])]
        if code_relevant:
            relevant = code_relevant
        # The edit-set/path selection follows the same preference whenever
        # there is code to prefer; when every candidate is a doc/test layer it
        # keeps the previous order.
        has_code_alternative = (
            any(not is_doc_test_layer_path(c[1].rsplit(":", 1)[0]) for c in relevant)
            or any(not _is_doc_test_edit_candidate(c) for c in file_candidates))
        if has_code_alternative:
            path_relevant = [c for c in relevant
                             if not is_doc_test_layer_path(c[1].rsplit(":", 1)[0])]
            file_candidates = [
                c for c in file_candidates if not _is_doc_test_edit_candidate(c)]
    if relevant:
        top = relevant[0]
        main = f"`{top[2]}` en `{top[1]}` — capa: {route_layer(top[1].rsplit(':', 1)[0])}"
        tie = [c for c in relevant[1:4] if c[0] == top[0] and c[2] != top[2]]
        if tie:
            main += ("\n\n⚠️ **AMBIGÜEDAD:** con la misma evidencia también encajan "
                          + ", ".join(f"`{c[2]}` (`{c[1]}`)" for c in tie)
                          + ". Confirma cuál antes de editar.")
    else:
        main = ("**No es un cambio de código en estos proyectos**: ningún método coincide; ver la sección "
                     "⚙️ (¿Código, configuración o infraestructura?) para saber si es solo infra/AWS o "
                     "configuración nueva." if "## ⚙️" in feature_context or impact_tecnico else
                     "NO_DATA: ningún snippet literal coincide con la tarea. Lanzar "
                     f"`analyze_feature(\"<NombreExacto>\", projects=[\"{primary}\"])`.")
    paths = _plan_file_paths(primary, path_relevant, related, file_candidates)
    # What the task stores goes in even with the list full: a plan without its entity is a gap.
    entities, migrations = almacenamiento
    missing = [e for e in entities if e not in paths]
    if missing:
        paths = [*paths[:1], *missing, *paths[1:]][:max(10, len(missing) + 1)]
    # A route is edited where it is declared and wherever it is called; what the module
    # merely imports (logger, DTOs, entity) does not change with it.
    if ruta:
        evidenced = {c[1].rsplit(":", 1)[0] for c in path_relevant}
        paths = list(dict.fromkeys([*ruta, *(r for r in paths if r in evidenced)]))[:max(10, len(ruta))]
    # A field change is edited exactly where the field is written: the index knows every
    # line, so files that merely resemble the task would only mislead.
    exact = [(p, path, lines) for p, files in ((usos or {}).get("uses") or {}).items()
             for path, lines in files.items() if not re.search(r"(^|/)migrations?/", path)]
    if exact:
        names = ", ".join(f"`{x}`" for x in usos["fields"])
        paths = list(dict.fromkeys(
            [r for r in paths[:1] if any(r == path and p == primary for p, path, _ in exact)]
            + [path if p == primary else f"{p}/{path}" for p, path, _ in sorted(exact, key=lambda x: x[0] != primary)]))
        evidencia = {**(evidencia or {}), **{p: f"usa {names}: cámbialo en el mismo trabajo"
                                             for p, _path, _lines in exact if p != primary}}
        consumers = (f"Usos literales de {names} en este proyecto y los conectados con él (cámbialos todos):\n"
                     + "\n".join(f"- `{p}`: `{path}` — líneas {', '.join(map(str, lines[:12]))}" for p, path, lines in exact)
                     + "\n\n" + consumers)
    doubtful = [(p, path, lines) for p, files in ((usos or {}).get("check") or {}).items()
                for path, lines in files.items() if not re.search(r"(^|/)migrations?/", path)]
    if doubtful:
        names = ", ".join(f"`{x}`" for x in usos["fields"])
        consumers += (f"\n\nEl nombre {names} también aparece aquí. Abre cada uno: si es el mismo dato, "
                      "cámbialo en el mismo trabajo; si es de otra entidad, déjalo:\n"
                      + "\n".join(f"- `{p}`: `{path}` — líneas {', '.join(map(str, lines[:6]))}"
                                  for p, path, lines in doubtful[:12]))
    modify = "\n".join(f"- `{r}` — {route_layer(r)}" for r in paths) or "- NO_DATA."
    create = ("- Ninguno obligatorio: el símbolo principal ya existe. Un endpoint/DTO/test nuevo va junto a "
             "sus homólogos de la lista anterior." if relevant else
             "- Probablemente sí: ningún símbolo cubre la tarea; ubícalo en la capa de dominio junto al servicio más cercano.")
    if migrations:
        create = "\n".join(migrations) + ("\n- Lo demás ya existe: un endpoint/DTO/test nuevo va junto a sus "
                                           "homólogos de la lista anterior." if relevant else "\n" + create)
    layers = {route_layer(r) for r in paths}
    layer_txt = ("La lógica va en la capa **dominio/aplicación**; el adapter-in (controlador) solo delega y "
                "la persistencia va en el adapter-out (repositorio)." if DOMINIO in layers else
                "No se recuperó fichero de dominio: no metas lógica de negocio en el controlador sin confirmarlo.")
    tests_text = tests_provenance_note(test_paths, feature_context, reglas,
                                       test_evidence_context)
    return (
        "## 🗺️ Plan de implementación\n\n"
        f"**1. Resumen:** {task}\n\n"
        f"**2. Símbolo principal a editar:** {main}\n\n"
        f"**3. Archivos a modificar:**\n{modify}\n\n"
        f"**4. Archivos a crear:**\n{create}\n\n"
        f"**5. Convenciones a seguir:**\n"
        f"{chr(10).join(reglas) if reglas else conventions_by_category(feature_context)}\n\n"
        f"**6. Lógica a implementar / reutilizar:** {layer_txt}\n{reuse}\n\n"
        f"**7. Impacto y regresiones:**\n{consumers}\n\n"
        f"**8. Tests sugeridos:** {tests_text}\n{test_plan}\n\n"
        f"**9. Pasos en orden:**\n{project_order(primary, impact, related, evidencia)}\n"
    )
