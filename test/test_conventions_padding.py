import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: the tests live in test/
#!/usr/bin/env python3
"""V11.9.102 — a field with the template inside it is not a field.

The conventions quality gate counted HEADERS, not content. A model that returns
the format without filling it in passed clean: 6 fields >= 5, neither a retry
nor an INCOMPLETAS notice. Case [1] is the REAL chunk the RAG served as the
example-app catalogue.

The functions live inside `index_conventions`, which is async and does network.
They are extracted from source —compiling only the helpers— to test them
without calling the provider.
"""
import ast
import re
import sys
import textwrap

_SOURCE = "index_project.py"


def _load_language():
    """Loads `_es_castellano` and its vocabulary, without touching the network."""
    src = open(_SOURCE, encoding="utf-8").read()
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.AsyncFunctionDef)
              and n.name == "index_conventions")
    ns = {"re": re}
    for node in fn.body:
        if isinstance(node, ast.Assign) and any(
                getattr(t, "id", "") in ("_ES_PALABRAS", "_ES_SUFIJOS")
                for t in node.targets):
            exec(textwrap.dedent(ast.get_source_segment(src, node)), ns)
        if isinstance(node, ast.FunctionDef) and node.name == "_es_castellano":
            exec(textwrap.dedent(ast.get_source_segment(src, node)), ns)
    return ns["_es_castellano"]


def _load_helpers(stack_prompt: str):
    """Compiles the helpers of `index_conventions` with a given template."""
    tree = ast.parse(open(_SOURCE, encoding="utf-8").read())
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.AsyncFunctionDef)
              and n.name == "index_conventions")
    wanted = {"_normalize_field", "_es_plantilla", "_campos_rellenos", "_campos",
              "_marcar_sin_rellenar"}
    pieces, assignments = [], []
    for node in fn.body:
        if isinstance(node, ast.FunctionDef) and node.name in wanted:
            pieces.append(ast.get_source_segment(
                open(_SOURCE, encoding="utf-8").read(), node))
        if isinstance(node, ast.Assign) and any(
                getattr(t, "id", "") == "_TEMPLATE" for t in node.targets):
            assignments.append(ast.get_source_segment(
                open(_SOURCE, encoding="utf-8").read(), node))
    assert pieces, "the helpers were not found in index_conventions"
    ns = {"re": re, "print": print, "_plantilla": stack_prompt}
    # _TEMPLATE depends on _normalize_field, so it goes in between.
    exec(textwrap.dedent(pieces[0]), ns)
    for a in assignments:
        exec(textwrap.dedent(a), ns)
    for t in pieces[1:]:
        exec(textwrap.dedent(t), ns)
    return ns


GENERIC = (
    "Analiza estos archivos y extrae SOLO los patterns observados. "
    "Responde en este formato exacto:\n"
    "IDIOMA_VARIABLES: [inglés/español/mixto — con ejemplo]\n"
    "IDIOMA_FUNCIONES: [inglés/español/mixto — con ejemplo]\n"
    "ESTRUCTURA: [cómo se organizan los archivos — ruta patrón]\n"
    "MANEJO_ERRORES: [throw / return null / Result pattern — con ejemplo]\n"
    "NAMING_CLASES: [PascalCase / snake_case — con ejemplo]\n"
    "NAMING_ARCHIVOS: [convención observada — con ejemplo]\n"
    "No inventes. Solo lo que puedas confirmar del código."
)

# The chunk the RAG really served for example-app (V11.9.101).
REAL = (
    "IDIOMA_VARIABLES: [inglés — `_INDEXER_PATH`, `spec`, `mod` … (+69 más)\n"
    "IDIOMA_FUNCIONES: [español — `_load_indexer`, `_strip_part_header` … (+21 más)\n"
    "ESTRUCTURA: [cómo se organizan los archivos — ruta patrón]\n"
    "MANEJO_ERRORES: [throw / return null / Result pattern — con ejemplo]\n"
    "NAMING_CLASES: [PascalCase / snake_case — con ejemplo]\n"
    "NAMING_ARCHIVOS: [convención observada — con ejemplo]"
)

HEALTHY = (
    "IDIOMA_VARIABLES: inglés — `userId`, `amount`\n"
    "IDIOMA_FUNCIONES: inglés — `getUser`\n"
    "ESTRUCTURA: src/<feature>/<feature>.service.ts\n"
    "MANEJO_ERRORES: throw HttpException — `throw new NotFoundException()`\n"
    "NAMING_CLASES: PascalCase con sufijo — `UserService`\n"
    "NAMING_ARCHIVOS: kebab-case — `user.service.ts`"
)


def main():
    H = _load_helpers(GENERIC)
    fields, mark = H["_campos"], H["_marcar_sin_rellenar"]
    print("=" * 60)
    print("CONVENTIONS: THE TEMPLATE DOES NOT COUNT AS AN ANSWER")
    print("=" * 60)
    res = []

    print("\n[1] The real example-app chunk (4 fields in template)")
    n = fields(REAL)
    ok = n == 2
    print(f"  {'✅' if ok else '❌'} counts 2 useful fields, not 6 (it counted 6)")
    print(f"      _campos={n} → {'retry + INCOMPLETAS' if n < 5 else 'PASSES THE GATE'}")
    res.append(ok)

    marked = mark(REAL)
    ok2 = (marked.count("NO_DATA") == 4
           and "ruta patrón" not in marked
           and "con ejemplo]" not in marked)
    print(f"  {'✅' if ok2 else '❌'} the 4 placeholders come out as NO_DATA, with no template text")
    res.append(ok2)

    ok3 = "IDIOMA_VARIABLES: inglés — `_INDEXER_PATH`" in marked
    print(f"  {'✅' if ok3 else '❌'} and the filled field loses its orphan `[`")
    print(f"      {marked.splitlines()[0]}")
    res.append(ok3)

    ok4 = fields(marked) == 2
    print(f"  {'✅' if ok4 else '❌'} marking does not inflate the count (NO_DATA is not a field)")
    res.append(ok4)

    print("\n[2] A healthy chunk is not touched")
    n2 = fields(HEALTHY)
    ok5 = n2 == 6 and mark(HEALTHY) == HEALTHY
    print(f"  {'✅' if ok5 else '❌'} 6 useful fields and intact text (no false positives)")
    print(f"      _campos={n2}")
    res.append(ok5)

    print("\n[3] ANOTHER stack's template (nestjs) against a generic answer")
    H2 = _load_helpers(
        "IDIOMA_VARIABLES: [inglés/español/mixto — ejemplo del NOMBRE]\n"
        "NAMING_ARCHIVOS: [kebab-case con sufijo — ejemplo: orders.service.ts]\n")
    # A body that keeps offering alternatives and asking for an example did not choose.
    suspicious = "MANEJO_ERRORES: [throw / return null / Result pattern — con ejemplo]"
    ok6 = H2["_campos"](suspicious) == 0
    print(f"  {'✅' if ok6 else '❌'} the safety net catches it even if it is not its template")
    res.append(ok6)

    print("\n[4] Empty field")
    ok7 = fields("ESTRUCTURA:   \nNAMING_CLASES: PascalCase — `Foo`") == 1
    print(f"  {'✅' if ok7 else '❌'} a header with no body does not count")
    res.append(ok7)

    print("\n[5] The Spanish detector (basis of the language verdict)")
    # V11.9.102 — the live chunk said `IDIOMA_FUNCIONES: inglés — _huella_build`,
    # and that `inglés` was IMPOSED by the V11.9.100 corrector: `huella` was not
    # in its 60-word business vocabulary. The corrector that exists so a field
    # does not contradict its examples signed one that contradicts them.
    esc = _load_language()
    must_be_es = ["_huella_build", "reseat_branch", "purgar_proyecto",
                  "firmas", "diferencias", "reindexar", "empezar_corrida",
                  "_campos_rellenos", "cantidadVisible", "montoTotal"]
    failing = [i for i in must_be_es if not esc(i)]
    ok8 = not failing
    print(f"  {'✅' if ok8 else '❌'} recognises the {len(must_be_es)} Spanish identifiers"
          + (f" — failing: {failing}" if failing else ""))
    res.append(ok8)

    # What really protects this list is NOT widening it too much: a false
    # positive marks an English project as Spanish and the verdict goes to the
    # other extreme, which is the V11.9.99 error the other way around.
    must_be_en = ["_mcp_log", "get_file_hash", "process_file", "userId",
                  "header", "filter", "parser", "buffer", "clear", "user",
                  "grid", "upload", "valid", "_load_indexer", "getUserById",
                  "totalAmount", "_INDEXER_PATH", "spec", "mod", "handler",
                  "render", "loader", "counter", "linear", "tablet",
                  "pipeline", "rutina", "number", "string", "table", "line",
                  "word", "route", "paths", "level", "step", "wide", "long",
                  "short", "users", "headers", "filters", "tables", "lines"]
    false_positives = [i for i in must_be_en if esc(i)]
    ok9 = not false_positives
    print(f"  {'✅' if ok9 else '❌'} and not one of the {len(must_be_en)} English ones gives a false positive"
          + (f" — false: {false_positives}" if false_positives else ""))
    res.append(ok9)

    print("\n" + "=" * 60)
    if all(res):
        print(f"✅ ALL {len(res)} FILL CASES PASS")
        return 0
    print(f"❌ {res.count(False)} of {len(res)} CASES FAIL")
    return 1


if __name__ == "__main__":
    sys.exit(main())
