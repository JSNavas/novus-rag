"""Next.js App Router markers and prompts shared by the pack and indexer."""

from pathlib import Path

from .base import StackExtractor

CONFIG_FILES = ("next.config.js", "next.config.mjs", "next.config.ts")


def has_config(root=".") -> bool:
    return any((Path(root) / name).is_file() for name in CONFIG_FILES)


def router_stack(root=".") -> str:
    """Choose a router only after a Next.js dependency or config was found."""
    for directory in (Path(root) / "app", Path(root) / "src" / "app"):
        if directory.is_dir() and any(
            (directory / f"{stem}.{ext}").is_file()
            for stem in ("layout", "page")
            for ext in ("tsx", "jsx", "js", "ts")
        ):
            return "nextjs-app"
    return "nextjs"


def _exported_names(statement):
    """Runtime bindings only, using the public name of an aliased export."""
    for child in statement.named_children:
        if child.type == "function_declaration":
            yield child.child_by_field_name("name")
        elif child.type == "export_clause":
            for spec in child.named_children:
                if spec.type == "export_specifier" and spec.children[0].type != "type":
                    yield spec.child_by_field_name("alias") or spec.child_by_field_name("name")
        elif child.type in ("lexical_declaration", "variable_declaration"):
            for decl in child.named_children:
                name = decl.child_by_field_name("name")
                if name and name.type == "object_pattern":
                    yield from (n for n in name.named_children if n.type == "shorthand_property_identifier_pattern")
                elif name and name.type == "identifier":
                    yield name


def route_handlers(path, root):
    """Read named HTTP exports from the existing tree, keeping Next's dynamic segments."""
    parts = Path(str(path).replace("\\", "/")).parts
    if parts[:1] == ("src",):
        parts = parts[1:]
    if not parts or parts[0] != "app" or parts[-1] not in ("route.ts", "route.js"):
        return
    segments = parts[1:-1]
    if any(s.startswith(("_", "@", "(.")) for s in segments):
        return
    # Route groups organize the tree but are absent from the public URL.
    url = "/" + "/".join(s for s in segments if not (s.startswith("(") and s.endswith(")")))
    for node in root.named_children:
        if node.type != "export_statement" or any(c.type in ("type", "default") for c in node.children):
            continue
        for name in _exported_names(node):
            # Only the verbs understood by the ROUTES contract readers.
            if name and name.text in (b"GET", b"POST", b"PUT", b"PATCH", b"DELETE"):
                yield name.start_point[0] + 1, name.text.decode(), url


def convention_buckets(candidates):
    """Reserve a sample per convention before repeated pages fill the ten slots."""
    special = ("layout", "page", "route", "loading", "error", "not-found")
    buckets = {name: [] for name in (*special, "client", "other")}
    for path, content in candidates:
        file = Path(path.replace("\\", "/"))
        if file.stem in special and file.as_posix().startswith(("app/", "src/app/")):
            key = file.stem
        elif content.lstrip().startswith(('"use client"', "'use client'")):
            key = "client"
        else:
            key = "other"
        buckets[key].append((path, content))
    return buckets


NAME = "nextjs-app"
GRAPH_PROMPT = (
    "Resume la responsabilidad de este módulo de Next.js App Router en 2-3 frases técnicas. "
    "Identifica su segmento, page/layout, Route Handler (route.ts) o componente y explica "
    'la frontera entre Server Components y entradas "use client" cuando sea visible.'
)
CONVENTIONS_PROMPT = """Analiza estos archivos de Next.js App Router y describe solo patrones observados.
Responde en este formato exacto:
IDIOMA_VARIABLES: [inglés/español/mixto — con ejemplo]
IDIOMA_FUNCIONES: [inglés/español/mixto — con ejemplo]
ESTRUCTURA_RUTAS: [segmentos en app/ o src/app/, page.tsx y layout.tsx — con ejemplo de ruta]
ROUTE_HANDLERS: [métodos HTTP exportados en route.ts — método y archivo]
BOUNDARY_SERVER: [Server Components y entradas con "use client" — ejemplo de la frontera]
FETCHING: [fetch en servidor, Server Actions o datos en cliente — con ejemplo]
ESTADO: [patrón de estado en cliente — con ejemplo]
MANEJO_ERRORES: [loading.tsx, error.tsx y not-found.tsx — segmento y comportamiento observados]
NAMING_COMPONENTES: [convención — con ejemplo]
NAMING_ARCHIVOS: [convención — con ejemplo]
PROPOSITO: [qué hace el proyecto y para quién según su código y rutas]
LOGGING: [librería y ejemplo con archivo, o 'sin logging']
TESTS: [framework, ubicación y ejemplo con archivo, o 'sin tests']
No inventes. Solo lo que puedas confirmar del código."""
CONVENTIONS_FILES = [".tsx", ".ts", ".jsx", ".js"]

EXTRACTOR = StackExtractor(
    name=NAME,
    graph_prompt=GRAPH_PROMPT,
    conventions_prompt=CONVENTIONS_PROMPT,
    conventions_files=list(CONVENTIONS_FILES),
)
