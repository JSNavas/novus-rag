"""Capas, símbolo principal y plantilla de 9 puntos.

Funciones puras sobre el texto que ya devolvió el RAG: no consultan nada ni
inventan. Lo que no está en el contexto sale como NO_DATA.
"""
import os
import re

DOMINIO = "dominio/aplicación (lógica de negocio)"
_CAPAS_RUTA = (
    ("test", r"(?:^|/)(?:tests?|__tests__|spec)/|\.(?:spec|test)\.\w+$|(?:^|/)test_\w+\.py$"),
    ("adapter-in (HTTP/entrada)", r"controller|(?:^|/)(?:routes?|handlers?|resolvers?|http|api)/|/adapters?/in|views?\.py$|(?:^|/)(?:main|app|server)\.py$"),
    ("dto/contrato", r"/dtos?/|\.dto\.|/contracts?/|/schemas?/|/interfaces?/|\.interface\.|/ports?/"),
    ("adapter-out (persistencia/externo)", r"repositor|/infrastructure/|/adapters?/out|/persistence/|/clients?/|"
                                           r"/gateways?/|/migrations?/|\.entity\.|/entit(?:y|ies)/|/models?/"),
    ("dominio/aplicación (lógica de negocio)", r"service|(?:^|/)(?:core|domain|application|use-?cases?|services?|lib|actions?)/"),
    ("eventos/colas (listeners, observers, jobs, notificaciones)",
     r"(?:^|/)(?:listeners?|observers?|jobs?|notifications?|events?|subscribers?|messagehandler)/"),
    ("autorización (policies)", r"(?:^|/)policies/|policy\.php$"),
    ("ui (frontend)", r"\.(?:vue|tsx|jsx|svelte)$|/components?/|/hooks?/|/stores?/|/pages?/"),
)


# El SUFIJO del fichero manda sobre la carpeta: `src/modules/api/v1/services/
# x.service.ts` es un servicio aunque viva bajo `api/`, y `clients/x.service.ts`
# no es un cliente HTTP. Solo si el nombre no lo dice se mira la carpeta.
_CAPA_POR_FICHERO = (
    ("test", r"\.(?:spec|test|e2e-spec)\.\w+$|^test_\w+\.py$"),
    ("adapter-in (HTTP/entrada)", r"[.-](?:controller|resolver|handler|gateway\.controller)\.\w+$|^views?\.py$"),
    ("adapter-out (persistencia/externo)", r"[.-](?:repository|repo|entity|model|schema|client|api\.server|api)\.\w+$"),
    ("dto/contrato", r"[.-](?:dto|interface|types?|contract|port)\.\w+$"),
    (DOMINIO, r"[.-](?:service|use-?case|usecase|domain|manager)\.\w+$"),
    ("ui (frontend)", r"\.(?:vue|tsx|jsx|svelte)$"),
)


def capa_de_ruta(path: str) -> str:
    """Capa arquitectónica de un fichero: por su sufijo y, si no, por su carpeta."""
    p = (path or "").replace("\\", "/").lower()
    base = p.rsplit("/", 1)[-1]
    for capa, rx in _CAPA_POR_FICHERO:
        if re.search(rx, base):
            return capa
    for capa, rx in _CAPAS_RUTA:
        if re.search(rx, p):
            return capa
    return "sin capa reconocible"


_STOP = {"the", "and", "for", "with", "without", "change", "add", "make", "from", "into",
         "que", "con", "sin", "para", "por", "del", "los", "las", "una", "uno", "cambiar",
         "agregar", "añadir", "permitir", "user", "identify", "editing", "tests", "conventions"}


def palabras_tarea(task: str) -> set[str]:
    out = set()
    for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", task or ""):
        out.add(tok.lower())
        for part in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", tok):
            if len(part) > 2:
                out.add(part.lower())
    return {w for w in out if w not in _STOP}


_SNIPPET_RE = re.compile(r"(?m)^`([^`\n]+?):(\d+)`([^\n]*)\n```[^\n]*\n(.*?)^```", re.DOTALL)
_SYM_RE = re.compile(r"(?:function|def|fn)\s+([A-Za-z_$][\w$]*)|^\s*(?:export\s+)?(?:public\s+|private\s+|"
                     r"protected\s+|static\s+|async\s+)*([A-Za-z_$][\w$]*)\s*[(<]", re.M)
_NO_SIM = {"if", "for", "while", "switch", "catch", "return", "constructor"}


def candidatos_edicion(feature_context: str, task: str) -> list[tuple[int, str, str]]:
    """(score, path:line, símbolo) de los snippets literales, mejor primero.
    El servicio de negocio gana al controlador homónimo; los tests pierden."""
    pal = palabras_tarea(task)
    out = []
    for m in _SNIPPET_RE.finditer(feature_context or ""):
        path, line, cola, body = m.groups()
        sym = None
        mc = re.search(r"`([A-Za-z_$][\w$.]*)`", cola)
        if mc:
            sym = mc.group(1)
        else:
            for ms in _SYM_RE.finditer(body):
                cand = ms.group(1) or ms.group(2)
                if cand and cand not in _NO_SIM:
                    sym = cand
                    break
        sym = sym or os.path.basename(path)
        hay = (sym + " " + path).lower()
        score = sum(3 if w in sym.lower() else 1 for w in pal if w in hay)
        capa = capa_de_ruta(path)
        if capa == DOMINIO:
            score += 2
        elif capa == "test":
            score -= 3
        out.append((score, f"{path}:{line}", sym))
    out.sort(key=lambda x: -x[0])
    return out


_CATS = {
    "naming": r"naming|camelcase|pascalcase|snake_case|sufijo|suffix",
    "errores": r"exception|throw |raise |httpexception|notfound|badrequest",
    "validación": r"class-validator|@is[A-Z]\w+|zod|pydantic|validat",
    "DTOs": r"\bdto\b|partialtype|mapper",
    "persistencia": r"typeorm|prisma|sqlalchemy|supabase|repository|transaction|eloquent|doctrine",
    "inyección": r"@inject|constructor\(|provider|depends",
    "logging": r"logger|pino|winston|structlog",
    "tests": r"jest|pytest|vitest|describe\(|mock|fixture",
}


_CLAVES = {
    "naming": r"NAMING_\w*:", "errores": r"(?:MANEJO_)?ERRORES?\w*:", "validación": r"VALIDACION\w*:",
    "DTOs": r"DTOS?\w*:", "persistencia": r"(?:PERSISTENCIA|ORM|BASE_DATOS|DB|ARQUITECTURA_CAPAS|REPOSITORIOS)\w*:",
    "inyección": r"INYECCION\w*:", "logging": r"LOG\w*:", "tests": r"TESTS?\w*:",
}


def convenciones_por_categoria(feature_context: str) -> str:
    lineas = [l.strip() for l in (feature_context or "").splitlines()
              if l.strip() and not l.strip().startswith(("```", "#")) and len(l.strip()) < 300]
    ini = next((i for i, l in enumerate(lineas) if re.search(r"(?i)convenci|conventions", l)), 0)
    fuente = lineas[ini:] + lineas[:ini]
    res = []
    for cat, rx in _CATS.items():
        # Primero las líneas del catálogo cuya CLAVE es la categoría
        # (`MANEJO_ERRORES: ...`); la regex suelta solo si no hay clave.
        clave = _CLAVES.get(cat)
        hits = [l for l in fuente if clave and re.match(clave, l.lstrip("- "), re.I)][:2]
        if not hits:
            hits = [l for l in fuente if re.search(rx, l, re.I)
                    and not re.match(r"[A-Z_]{4,}:", l.lstrip("- "))][:2]
        res.append(f"- **{cat}:** " + (" · ".join(hits) if hits else
                   "NO_DATA en el contexto (no inventar; lanzar `conventions` del proyecto)."))
    return "\n".join(res)


def orden_de_proyectos(primary: str, impact: str, related: list[str] | None = None,
                       evidencia: dict[str, str] | None = None) -> str:
    """Orden de edición: proveedores de `primary` → `primary` → sus consumidores.

    Se lee de los bloques `📂 P:` del mapa de cruces: en el bloque de P, una
    línea `➜ atiende Q` significa que P llama a Q (Q es proveedor de P)."""
    llama: dict[str, set[str]] = {}
    actual = None
    for linea in (impact or "").splitlines():
        m = re.match(r"\s*📂 ([\w.\-]+):", linea)
        if m:
            actual = m.group(1)
            continue
        m = re.search(r"➜ atiende ([\w.\-]+)", linea)
        if m and actual:
            llama.setdefault(actual, set()).add(m.group(1))
    prov = sorted(q for q in llama.get(primary, ()) if q != primary)
    cons = sorted(p for p, qs in llama.items() if primary in qs and p != primary)
    pasos = [f"`{q}` — atiende llamadas de `{primary}`: si su contrato cambia, va y se despliega primero."
             for q in prov]
    pasos.append(f"`{primary}` — el cambio principal."
                 + (" Si altera la forma de la respuesta, mantén compatibilidad hasta migrar a sus consumidores."
                    if cons else ""))
    pasos += [f"`{c}` — consume `{primary}` (llamada HTTP indexada): adaptarlo después y desplegarlo cuando el "
              "contrato nuevo esté publicado." for c in cons]
    sin_ev = [r for r in (related or []) if r not in prov and r not in cons and r != primary]
    for r in sin_ev:
        rol = (evidencia or {}).get(r)
        if rol:
            pasos.append(f"`{r}` — {rol} (ver 🎯 Proyectos a tocar y el mapa de propagación).")
        else:
            pasos.append(f"`{r}` — relacionado en la consulta, pero sin llamada HTTP indexada hacia/desde "
                         f"`{primary}`: revisar a mano si comparte el contrato (no hay evidencia de orden).")
    return "\n".join(f"{i}. {t}" for i, t in enumerate(pasos, 1))


def plantilla(task: str, primary: str, feature_context: str, consumers: str,
              test_paths: list[str], reuse: str, test_plan: str, impact: str,
              related: list[str] | None = None,
              candidatos: list[tuple[int, str, str]] | None = None,
              reglas: list[str] | None = None,
              evidencia: dict[str, str] | None = None,
              impact_tecnico: bool = False) -> str:
    cands = candidatos if candidatos else candidatos_edicion(feature_context, task)
    relevantes = [c for c in cands if c[0] > 0]
    if relevantes:
        top = relevantes[0]
        principal = f"`{top[2]}` en `{top[1]}` — capa: {capa_de_ruta(top[1].rsplit(':', 1)[0])}"
        empate = [c for c in relevantes[1:4] if c[0] == top[0] and c[2] != top[2]]
        if empate:
            principal += ("\n\n⚠️ **AMBIGÜEDAD:** con la misma evidencia también encajan "
                          + ", ".join(f"`{c[2]}` (`{c[1]}`)" for c in empate)
                          + ". Confirma cuál antes de editar.")
    else:
        principal = ("**No es un cambio de código en estos proyectos**: ningún método coincide; ver la sección "
                     "⚙️ (¿Código, configuración o infraestructura?) para saber si es solo infra/AWS o "
                     "configuración nueva." if "## ⚙️" in feature_context or impact_tecnico else
                     "NO_DATA: ningún snippet literal coincide con la tarea. Lanzar "
                     f"`analyze_feature(\"<NombreExacto>\", projects=[\"{primary}\"])`.")
    rutas = list(dict.fromkeys(c[1].rsplit(":", 1)[0] for c in relevantes))[:8]
    modificar = "\n".join(f"- `{r}` — {capa_de_ruta(r)}" for r in rutas) or "- NO_DATA."
    crear = ("- Ninguno obligatorio: el símbolo principal ya existe. Un endpoint/DTO/test nuevo va junto a "
             "sus homólogos de la lista anterior." if relevantes else
             "- Probablemente sí: ningún símbolo cubre la tarea; ubícalo en la capa de dominio junto al servicio más cercano.")
    capas = {capa_de_ruta(r) for r in rutas}
    capa_txt = ("La lógica va en la capa **dominio/aplicación**; el adapter-in (controlador) solo delega y "
                "la persistencia va en el adapter-out (repositorio)." if DOMINIO in capas else
                "No se recuperó fichero de dominio: no metas lógica de negocio en el controlador sin confirmarlo.")
    tests_txt = ("Tests existentes: " + ", ".join(f"`{t}`" for t in test_paths[:6])) if test_paths else \
        "NO_DATA: no hay tests indexados para esta tarea; créalos junto al símbolo principal."
    return (
        "## 🗺️ Plan de implementación\n\n"
        f"**1. Resumen:** {task}\n\n"
        f"**2. Símbolo principal a editar:** {principal}\n\n"
        f"**3. Archivos a modificar:**\n{modificar}\n\n"
        f"**4. Archivos a crear:**\n{crear}\n\n"
        f"**5. Convenciones a seguir:**\n"
        f"{chr(10).join(reglas) if reglas else convenciones_por_categoria(feature_context)}\n\n"
        f"**6. Lógica a implementar / reutilizar:** {capa_txt}\n{reuse}\n\n"
        f"**7. Impacto y regresiones:**\n{consumers}\n\n"
        f"**8. Tests sugeridos:** {tests_txt}\n{test_plan}\n\n"
        f"**9. Pasos en orden:**\n{orden_de_proyectos(primary, impact, related, evidencia)}\n"
    )
