"""NOVUS RAG command menu (`novus-rag` / `novus-rag help`), in the configured language.

NOTE: the name `SECCIONES` is kept because test/test_novus_help.py reads it. Its
Spanish column is user-facing content shown when output.language = "es".
"""
import sys

import novus_config
from _version import NOVUS_RAG_VERSION
from novus_banner import display

# (command, description es, description en) per section. Single source: if a subcommand is added to
# the CLI, it is added here and shows up in both languages.
SECCIONES = [
    (("Uso diario", "Daily use"), [
        ("novus-rag help", "mostrar este menú de comandos", "show this command menu"),
        ("novus-rag sync [proyecto] [--force|--wait|--no-hints]", "indexar el proyecto y la rama actuales", "index the current project and branch"),
        ("novus-rag update", "actualizar solo los archivos cambiados", "update only the changed files"),
        ('novus-rag ask "<pregunta>"', "respuestas libres sobre el proyecto con el índice + LLM",
         "free questions about the project with the index + LLM"),
        ('novus-rag task "<tarea>" -p a,b', "dónde cambiar el código para una tarea (lo mismo que ve el agente)",
         "where to change the code for a task (what the agent sees)"),
        ("novus-rag review [paths|--staged]", "revisar compilador y patrones del proyecto (lo que hace el pre-commit)",
         "check the compiler and the project's patterns (what the pre-commit does)"),
        ("novus-rag review-checks", "las comprobaciones de la revisión: cuáles están activas y las reglas propias",
         "the review checks: which are on, and your own rules"),
        ("novus-rag review-msg <fichero>", "revisar el mensaje de commit contra el estilo del repo (hook commit-msg)",
         "check a commit message against the repo's style (the commit-msg hook)"),
        ("novus-rag memory [consulta]", "memoria: show|add|done|forget|close-merged|push-state",
         "memory: show|add|done|forget|close-merged|push-state"),
        ("novus-rag relang <ext>", "reprocesar un lenguaje (tras cambiar su extractor)", "reprocess one language (after changing its extractor)"),
        ("novus-rag graph", "rehacer el grafo y sus comunidades", "rebuild the graph and its communities"),
        ("novus-rag watch", "actualizar el índice mientras editas", "keep the index updated while you edit"),
        ("novus-rag list", "proyectos, ramas y chunks de la base activa", "projects, branches and chunks in the active base"),
    ]),
    (("Configuración", "Configuration"), [
        ("novus-rag status", "configuración efectiva, herramientas y claves", "effective configuration, tools and keys"),
        ("novus-rag telemetry [show|reset|record]", "telemetría local del cumplimiento del contrato del RAG", "local telemetry of RAG contract compliance"),
        ("novus-rag init [--defaults] [--no-skill]", "assistant: idioma, proveedor, claves, embeddings; --no-skill desactiva la skill (se recuerda)", "wizard: language, provider, keys, embeddings; --no-skill disables the skill (remembered)"),
        ("novus-rag config show | get <clave> | set <clave> <v>", "leer o cambiar un valor de la configuración", "read or change a configuration value"),
        ("novus-rag config set accounts.account N", "fijar cuenta de OpenCode para LLM y embeddings (o NOVUS_ACCOUNT=N)", "pin the OpenCode account for LLM and embeddings (or NOVUS_ACCOUNT=N)"),
        ("novus-rag config set accounts.mode pinned", "usar siempre esa cuenta, sin rotación (auto la rota)", "always use that account, no rotation (auto rotates)"),
        ("novus-rag config --exclude|--remove RUTA", "añadir/quitar una ruta de [index] exclude del proyecto", "add/remove a path in the project's [index] exclude"),
        ("novus-rag hooks install|status|uninstall|repo", "hooks globales o del propio proyecto (revisión y reindexado)", "global or per-repo git hooks (review and re-index)"),
        ("novus-rag indexed [--any-branch]", "¿está indexado este proyecto y rama? (lo usan los hooks)", "is this project and branch indexed? (used by the hooks)"),
        ("novus-rag mcp-config <cliente> [--home] [--no-skill]", "registro del MCP (claude, codex, opencode, cursor, antigravity, gemini…); instala la skill por defecto en clientes compatibles; --no-skill no la instala (se recuerda)", "MCP registration (claude, codex, opencode, cursor, antigravity, gemini…); installs the skill by default for compatible clients; --no-skill skips install (remembered)"),
        ("novus-rag skill install --to <destination>",
         "copiar la skill a la carpeta de destino exacta (sin subdirectorio; no reescribe copias idénticas y conserva el contenido personalizado)",
         "copy the skill to the exact destination folder (no subdirectory added; identical copies are not rewritten and customized content is preserved)"),
        ("novus-rag eval", "tests y evaluaciones (control de regresiones)", "tests and evaluations (regression check)"),
        ("novus-rag doctor", "verifica el entorno (Python, venvs, repomix, graphify, Ollama, .env) y muestra el estado de la skill por cliente (solo lectura)", "check the environment (Python, venvs, repomix, graphify, Ollama, .env) and show the skill state per client (read-only)"),
        ("novus-rag demo [--dir NEW_DIRECTORY]", "crea una demo aislada en un directorio nuevo y la analiza con tus proveedores configurados (puede consumir cuota)", "create an isolated demo in a new directory and analyze it with your configured providers (provider charges may apply)"),
    ]),
    (("Mantenimiento", "Maintenance"), [
        ("novus-rag restart [--cliente PID]", "detener el MCP (se relanza en la próxima consulta)", "stop the MCP (it restarts on the next query)"),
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
    display()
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
