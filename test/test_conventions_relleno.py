import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo raiz: los tests viven en test/
#!/usr/bin/env python3
"""V11.9.102 — un campo con la plantilla dentro no es un campo.

El portón de calidad de las convenciones contaba CABECERAS, no contenido. Un
modelo que devuelve el formato sin rellenarlo pasaba limpio: 6 campos >= 5, ni
reintento ni cartel de INCOMPLETAS. El caso [1] es el chunk REAL que el RAG
servía como catálogo de NOVUS-STACK.

Las funciones viven dentro de `index_conventions`, que es async y hace red. Se
extraen por código fuente —compilando solo los helpers— para probarlas sin
llamar al proveedor.
"""
import ast
import re
import sys
import textwrap

_FUENTE = "index_project.py"


def _cargar_idioma():
    """Carga `_es_castellano` y su vocabulario, sin tocar la red."""
    src = open(_FUENTE, encoding="utf-8").read()
    arbol = ast.parse(src)
    fn = next(n for n in ast.walk(arbol)
              if isinstance(n, ast.AsyncFunctionDef)
              and n.name == "index_conventions")
    ns = {"re": re}
    for nodo in fn.body:
        if isinstance(nodo, ast.Assign) and any(
                getattr(t, "id", "") in ("_ES_PALABRAS", "_ES_SUFIJOS")
                for t in nodo.targets):
            exec(textwrap.dedent(ast.get_source_segment(src, nodo)), ns)
        if isinstance(nodo, ast.FunctionDef) and nodo.name == "_es_castellano":
            exec(textwrap.dedent(ast.get_source_segment(src, nodo)), ns)
    return ns["_es_castellano"]


def _cargar_helpers(stack_prompt: str):
    """Compila los helpers de `index_conventions` con una plantilla dada."""
    arbol = ast.parse(open(_FUENTE, encoding="utf-8").read())
    fn = next(n for n in ast.walk(arbol)
              if isinstance(n, ast.AsyncFunctionDef)
              and n.name == "index_conventions")
    quiero = {"_norm_campo", "_es_plantilla", "_campos_rellenos", "_campos",
              "_marcar_sin_rellenar"}
    trozos, asignaciones = [], []
    for nodo in fn.body:
        if isinstance(nodo, ast.FunctionDef) and nodo.name in quiero:
            trozos.append(ast.get_source_segment(
                open(_FUENTE, encoding="utf-8").read(), nodo))
        if isinstance(nodo, ast.Assign) and any(
                getattr(t, "id", "") == "_PLANTILLA" for t in nodo.targets):
            asignaciones.append(ast.get_source_segment(
                open(_FUENTE, encoding="utf-8").read(), nodo))
    assert trozos, "no se hallaron los helpers en index_conventions"
    ns = {"re": re, "print": print, "_plantilla": stack_prompt}
    codigo = "\n".join(textwrap.dedent(t) for t in trozos[:1])
    # _PLANTILLA depende de _norm_campo, así que va entre medias.
    exec(textwrap.dedent(trozos[0]), ns)
    for a in asignaciones:
        exec(textwrap.dedent(a), ns)
    for t in trozos[1:]:
        exec(textwrap.dedent(t), ns)
    return ns


GENERICO = (
    "Analiza estos archivos y extrae SOLO los patrones observados. "
    "Responde en este formato exacto:\n"
    "IDIOMA_VARIABLES: [inglés/español/mixto — con ejemplo]\n"
    "IDIOMA_FUNCIONES: [inglés/español/mixto — con ejemplo]\n"
    "ESTRUCTURA: [cómo se organizan los archivos — ruta patrón]\n"
    "MANEJO_ERRORES: [throw / return null / Result pattern — con ejemplo]\n"
    "NAMING_CLASES: [PascalCase / snake_case — con ejemplo]\n"
    "NAMING_ARCHIVOS: [convención observada — con ejemplo]\n"
    "No inventes. Solo lo que puedas confirmar del código."
)

# El chunk que el RAG servía de verdad para NOVUS-STACK (V11.9.101).
REAL = (
    "IDIOMA_VARIABLES: [inglés — `_INDEXER_PATH`, `spec`, `mod` … (+69 más)\n"
    "IDIOMA_FUNCIONES: [español — `_load_indexer`, `_strip_part_header` … (+21 más)\n"
    "ESTRUCTURA: [cómo se organizan los archivos — ruta patrón]\n"
    "MANEJO_ERRORES: [throw / return null / Result pattern — con ejemplo]\n"
    "NAMING_CLASES: [PascalCase / snake_case — con ejemplo]\n"
    "NAMING_ARCHIVOS: [convención observada — con ejemplo]"
)

SANO = (
    "IDIOMA_VARIABLES: inglés — `userId`, `amount`\n"
    "IDIOMA_FUNCIONES: inglés — `getUser`\n"
    "ESTRUCTURA: src/<feature>/<feature>.service.ts\n"
    "MANEJO_ERRORES: throw HttpException — `throw new NotFoundException()`\n"
    "NAMING_CLASES: PascalCase con sufijo — `UserService`\n"
    "NAMING_ARCHIVOS: kebab-case — `user.service.ts`"
)


def main():
    H = _cargar_helpers(GENERICO)
    campos, marcar = H["_campos"], H["_marcar_sin_rellenar"]
    print("=" * 60)
    print("CONVENCIONES: LA PLANTILLA NO CUENTA COMO RESPUESTA")
    print("=" * 60)
    res = []

    print("\n[1] El chunk real de NOVUS-STACK (4 campos en plantilla)")
    n = campos(REAL)
    ok = n == 2
    print(f"  {'✅' if ok else '❌'} cuenta 2 campos útiles, no 6 (contaba 6)")
    print(f"      _campos={n} → {'reintento + INCOMPLETAS' if n < 5 else 'PASA EL PORTÓN'}")
    res.append(ok)

    marcado = marcar(REAL)
    ok2 = (marcado.count("NO_DATA") == 4
           and "ruta patrón" not in marcado
           and "con ejemplo]" not in marcado)
    print(f"  {'✅' if ok2 else '❌'} los 4 placeholders salen como NO_DATA, sin texto de plantilla")
    res.append(ok2)

    ok3 = "IDIOMA_VARIABLES: inglés — `_INDEXER_PATH`" in marcado
    print(f"  {'✅' if ok3 else '❌'} y al campo relleno se le quita el `[` huérfano")
    print(f"      {marcado.splitlines()[0]}")
    res.append(ok3)

    ok4 = campos(marcado) == 2
    print(f"  {'✅' if ok4 else '❌'} marcar no infla el recuento (NO_DATA no es un campo)")
    res.append(ok4)

    print("\n[2] Un chunk sano no se toca")
    n2 = campos(SANO)
    ok5 = n2 == 6 and marcar(SANO) == SANO
    print(f"  {'✅' if ok5 else '❌'} 6 campos útiles y texto intacto (sin falsos positivos)")
    print(f"      _campos={n2}")
    res.append(ok5)

    print("\n[3] Plantilla de OTRO stack (nestjs) contra respuesta genérica")
    H2 = _cargar_helpers(
        "IDIOMA_VARIABLES: [inglés/español/mixto — ejemplo del NOMBRE]\n"
        "NAMING_ARCHIVOS: [kebab-case con sufijo — ejemplo: orders.service.ts]\n")
    # Un cuerpo que sigue ofreciendo alternativas y pidiendo ejemplo no eligió.
    sospechoso = "MANEJO_ERRORES: [throw / return null / Result pattern — con ejemplo]"
    ok6 = H2["_campos"](sospechoso) == 0
    print(f"  {'✅' if ok6 else '❌'} la red de seguridad lo caza aunque no sea su plantilla")
    res.append(ok6)

    print("\n[4] Campo vacío")
    ok7 = campos("ESTRUCTURA:   \nNAMING_CLASES: PascalCase — `Foo`") == 1
    print(f"  {'✅' if ok7 else '❌'} una cabecera sin cuerpo no cuenta")
    res.append(ok7)

    print("\n[5] El detector de castellano (base del veredicto de idioma)")
    # V11.9.102 — el chunk vivo decía `IDIOMA_FUNCIONES: inglés — _huella_build`,
    # y ese `inglés` lo IMPUSO el corrector de V11.9.100: `huella` no estaba en
    # su vocabulario de 60 palabras de negocio. El corrector que existe para que
    # un campo no contradiga a sus ejemplos firmó uno que los contradice.
    esc = _cargar_idioma()
    deben_ser_es = ["_huella_build", "resellar_rama", "purgar_proyecto",
                    "firmas", "diferencias", "reindexar", "empezar_corrida",
                    "_campos_rellenos", "cantidadVisible", "montoTotal"]
    fallan = [i for i in deben_ser_es if not esc(i)]
    ok8 = not fallan
    print(f"  {'✅' if ok8 else '❌'} reconoce los {len(deben_ser_es)} identificadores castellanos"
          + (f" — fallan: {fallan}" if fallan else ""))
    res.append(ok8)

    # Lo que de verdad protege esta lista es NO ensancharse de más: un falso
    # positivo marca de castellano un proyecto inglés y el veredicto se va al
    # otro extremo, que es el error de V11.9.99 por el otro lado.
    deben_ser_en = ["_mcp_log", "get_file_hash", "process_file", "userId",
                    "header", "filter", "parser", "buffer", "clear", "user",
                    "grid", "upload", "valid", "_load_indexer", "getUserById",
                    "totalAmount", "_INDEXER_PATH", "spec", "mod", "handler",
                    "render", "loader", "counter", "linear", "tablet",
                    "pipeline", "rutina", "number", "string", "table", "line",
                    "word", "route", "paths", "level", "step", "wide", "long",
                    "short", "users", "headers", "filters", "tables", "lines"]
    falsos = [i for i in deben_ser_en if esc(i)]
    ok9 = not falsos
    print(f"  {'✅' if ok9 else '❌'} y ni uno de los {len(deben_ser_en)} ingleses da falso positivo"
          + (f" — falsos: {falsos}" if falsos else ""))
    res.append(ok9)

    print("\n" + "=" * 60)
    if all(res):
        print(f"✅ LOS {len(res)} CASOS DE RELLENO PASAN")
        return 0
    print(f"❌ {res.count(False)} de {len(res)} CASOS FALLAN")
    return 1


if __name__ == "__main__":
    sys.exit(main())
