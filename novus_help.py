"""NOVUS RAG command menu (`novus-rag` / `novus-rag help`), in the configured language.

NOTE: the name `SECCIONES` is kept because test/test_novus_help.py reads it. Its
Spanish column is user-facing content shown when output.language = "es".
"""
import sys

import novus_config
from _version import NOVUS_RAG_VERSION
from novus_banner import imprimir

# (command, description es, description en) per section. Single source: if a subcommand is added to
# the CLI, it is added here and shows up in both languages.
SECCIONES = [
    (("Uso diario", "Daily use"), [
        ("novus-rag sync", "indexar el proyecto y la rama actuales", "index the current project and branch"),
        ("novus-rag update", "actualizar solo los archivos cambiados", "update only the changed files"),
        ('novus-rag ask "<pregunta>"', "respuestas libres sobre el proyecto con el índice + LLM",
         "free questions about the project with the index + LLM"),
        ('novus-rag task "<tarea>" -p a,b', "dónde cambiar el código para una tarea (lo mismo que ve el agente)",
         "where to change the code for a task (what the agent sees)"),
        ("novus-rag review --staged", "revisar compilador y patrones del proyecto (lo que hace el pre-commit)",
         "check the compiler and the project's patterns (what the pre-commit does)"),
        ("novus-rag review-checks", "las comprobaciones de la revisión: cuáles están activas y las reglas propias",
         "the review checks: which are on, and your own rules"),
        ("novus-rag review-msg <fichero>", "revisar el mensaje de commit contra el estilo del repo (hook commit-msg)",
         "check a commit message against the repo's style (the commit-msg hook)"),
        ("novus-rag memory [consulta]", "la memoria del proyecto: tareas, decisiones, conventions",
         "the project memory: tasks, decisions, conventions"),
        ("novus-rag relang <ext>", "reprocesar un lenguaje (tras cambiar su extractor)", "reprocess one language (after changing its extractor)"),
        ("novus-rag graph", "rehacer el grafo y sus comunidades", "rebuild the graph and its communities"),
        ("novus-rag watch", "actualizar el índice mientras editas", "keep the index updated while you edit"),
        ("novus-rag list", "proyectos, ramas y chunks de la base activa", "projects, branches and chunks in the active base"),
    ]),
    (("Configuración", "Configuration"), [
        ("novus-rag status", "configuración efectiva, herramientas y claves", "effective configuration, tools and keys"),
        ("novus-rag telemetry", "telemetría local del cumplimiento del contrato del RAG", "local telemetry of RAG contract compliance"),
        ("novus-rag init", "assistant: idioma, proveedor, claves, embeddings", "wizard: language, provider, keys, embeddings"),
        ("novus-rag config set <s.clave> <v>", "cambiar un valor (p. ej. output.language en)", "change one value (e.g. output.language en)"),
        ("novus-rag hooks install|status", "hooks de git globales (revisión y reindexado)", "global git hooks (review and re-index)"),
        ("novus-rag indexed", "¿está indexado este proyecto y rama? (lo usan los hooks)", "is this project and branch indexed? (used by the hooks)"),
        ("novus-rag mcp-config <cliente>", "registro del MCP (claude, codex, opencode, cursor, cline, antigravity, gemini…)", "MCP registration (claude, codex, opencode, cursor, cline, antigravity, gemini…)"),
        ("novus-rag eval", "tests y evaluaciones (control de regresiones)", "tests and evaluations (regression check)"),
        ("novus-rag doctor", "verifica el entorno (Python, venvs, repomix, graphify, Ollama, .env)", "check the environment (Python, venvs, repomix, graphify, Ollama, .env)"),
        ("novus-rag demo [--dir NEW_DIRECTORY]", "crea una demo aislada en un directorio nuevo y la analiza con tus proveedores configurados (puede consumir cuota)", "create an isolated demo in a new directory and analyze it with your configured providers (provider charges may apply)"),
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

TEXTS = {
    "es": {
        "tagline": "Tu índice de código y conocimiento",
        "footer": ("Ejecuta los comandos de indexación desde el directorio del proyecto, en la rama que quieras\n"
                   "indexar. Configuración: ~/.novus-rag/config.toml (idioma: [output] language = \"es\" | \"en\")."),
        "usage": "Uso: novus-rag [comando]   ·   novus-rag <comando> --help",
    },
    "en": {
        "tagline": "Your code and knowledge index",
        "footer": ("Run the indexing commands from the project directory, on the branch you want to index.\n"
                   "Configuration: ~/.novus-rag/config.toml (language: [output] language = \"es\" | \"en\")."),
        "usage": "Usage: novus-rag [command]   ·   novus-rag <command> --help",
    },
}


def main() -> int:
    lang = novus_config.output_language()
    t = TEXTS[lang]
    if len(sys.argv) > 1 and sys.argv[1:] not in (["--help"], ["-h"]):
        print(t["usage"], file=sys.stderr)
        return 2
    imprimir()
    print(f"  {t['tagline']}   {NOVUS_RAG_VERSION}\n")
    width = max(len(c) for _s, cmds in SECCIONES for c, _es, _en in cmds) + 2
    for (title_es, title_en), cmds in SECCIONES:
        print(f"{title_es if lang == 'es' else title_en}:")
        for cmd, es, en in cmds:
            print(f"  {cmd.ljust(width)}{es if lang == 'es' else en}")
        print()
    print(t["footer"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
