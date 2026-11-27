#!/usr/bin/env python3
"""Menú de comandos de NOVUS RAG (`novus-rag` / `novus-rag help`), en el idioma configurado."""
import sys

import novus_config
from _version import NOVUS_RAG_VERSION
from novus_banner import imprimir

# (comando, descripción es, descripción en) por sección. Fuente única: si se añade un subcomando a
# la CLI, se añade aquí y sale en los dos idiomas.
SECCIONES = [
    (("Uso diario", "Daily use"), [
        ("novus-rag sync", "indexar el proyecto y la rama actuales", "index the current project and branch"),
        ("novus-rag update", "actualizar solo los archivos cambiados", "update only the changed files"),
        ("novus-rag relang <ext>", "reprocesar un lenguaje (tras cambiar su extractor)", "reprocess one language (after changing its extractor)"),
        ("novus-rag graph", "rehacer el grafo y sus comunidades", "rebuild the graph and its communities"),
        ("novus-rag watch", "actualizar el índice mientras editas", "keep the index updated while you edit"),
        ("novus-list", "proyectos, ramas y chunks de la base activa", "projects, branches and chunks in the active base"),
    ]),
    (("Configuración", "Configuration"), [
        ("novus-rag status", "configuración efectiva, herramientas y claves", "effective configuration, tools and keys"),
        ("novus-rag init", "asistente: idioma, proveedor, claves, embeddings", "wizard: language, provider, keys, embeddings"),
        ("novus-rag config set <s.clave> <v>", "cambiar un valor (p. ej. output.language en)", "change one value (e.g. output.language en)"),
        ("novus-rag mcp-config <cliente>", "registro del MCP (claude | codex | opencode)", "MCP registration (claude | codex | opencode)"),
        ("novus-rag eval", "tests y evaluaciones (control de regresiones)", "tests and evaluations (regression check)"),
    ]),
    (("Mantenimiento", "Maintenance"), [
        ("novus-rag restart", "detener el MCP (se relanza en la próxima consulta)", "stop the MCP (it restarts on the next query)"),
        ("novus-rag stats", "tokens del pack actual", "tokens of the current pack"),
        ("novus-rag clean", "borrar artefactos locales del proyecto", "delete local project artifacts"),
        ("novus-rag clean-cache", "borrar cachés sin tocar el índice", "delete caches, keep the index"),
        ("novus-rag clean-db --yes", "DESTRUCTIVO: borrar la base activa", "DESTRUCTIVE: delete the active base"),
    ]),
    (("Grafo y empaquetado", "Graph and packing"), [
        ("novus-rag graph-build", "extraer el grafo con graphify", "extract the graph with graphify"),
        ("novus-rag pack [--dry-run]", "generar el pack (o ver qué entraría)", "build the pack (or preview it)"),
    ]),
]

TEXTOS = {
    "es": {
        "lema": "Tu índice de código y conocimiento",
        "pie": ("Ejecuta los comandos de indexación desde el directorio del proyecto, en la rama que quieras\n"
                "indexar. Configuración: ~/.novus/config.toml (idioma: [output] language = \"es\" | \"en\")."),
        "uso": "Uso: novus-rag [comando]   ·   novus-rag <comando> --help",
    },
    "en": {
        "lema": "Your code and knowledge index",
        "pie": ("Run the indexing commands from the project directory, on the branch you want to index.\n"
                "Configuration: ~/.novus/config.toml (language: [output] language = \"es\" | \"en\")."),
        "uso": "Usage: novus-rag [command]   ·   novus-rag <command> --help",
    },
}


def main() -> int:
    idioma = novus_config.output_language()
    t = TEXTOS[idioma]
    if len(sys.argv) > 1 and sys.argv[1:] not in (["--help"], ["-h"]):
        print(t["uso"], file=sys.stderr)
        return 2
    imprimir()
    print(f"  {t['lema']}   {NOVUS_RAG_VERSION}\n")
    ancho = max(len(c) for _s, cmds in SECCIONES for c, _es, _en in cmds) + 2
    for (titulo_es, titulo_en), cmds in SECCIONES:
        print(f"{titulo_es if idioma == 'es' else titulo_en}:")
        for cmd, es, en in cmds:
            print(f"  {cmd.ljust(ancho)}{es if idioma == 'es' else en}")
        print()
    print(t["pie"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
