"""NOVUS RAG command menu (`novus-rag` / `novus-rag help`), in the configured language.

NOTE: the name `SECCIONES` is kept because test/test_novus_help.py reads it. Its
Spanish column is user-facing content shown when output.language = "es".
"""
import sys

import novus_config
from _version import NOVUS_RAG_VERSION
from novus_banner import display

# Spanish placeholders in the command column are translated once for every entry
# when the menu is rendered in English.
EN_PLACEHOLDERS = {
    "[proyecto]": "[project]",
    "<pregunta>": "<question>",
    "<tarea>": "<task>",
    "<fichero>": "<file>",
    "[consulta]": "[query]",
    "<clave>": "<key>",
    "RUTA": "PATH",
    "<cliente>": "<client>",
    "<destino>": "<destination>",
    "<directorio>": "<directory>",
    "DESTINO": "DESTINATION",
    "[rutas]": "[paths]",
}

# (command, description es, description en) per section. Single source: if a subcommand is added to
# the CLI, it is added here and shows up in both languages.
SECCIONES = [
    (("Uso diario", "Daily use"), [
        ("novus-rag demo [--dir <directorio>]",
         "probarlo en un proyecto de ejemplo, sin claves",
         "try it on a sample project, no keys"),
        ("novus-rag init [--defaults] [--no-skill]",
         "primer uso real: asistente de idioma, LLM y claves",
         "first real use: language, LLM and keys"),
        ("novus-rag sync [proyecto] [--force|--wait|--no-hints|--structure-only]",
         "indexar este proyecto (necesita `init` antes)",
         "index this project (needs `init` first)"),
        ("novus-rag status [proyecto] [--all]",
         "¿está listo este proyecto? (--all: todo el detalle)",
         "is this project ready? (--all: every detail)"),
        ("novus-rag mcp-config <cliente> [--home] [--no-skill]",
         "registrar el MCP en tu cliente (claude, codex…)",
         "register the MCP in your client (claude, codex…)"),
        ("novus-rag mcp",
         "servidor MCP por stdio (lo lanza tu cliente)",
         "MCP server over stdio (your client launches it)"),
        ('novus-rag task "<tarea>" -p a,b',
         "dónde cambiar el código para una tarea",
         "where to change the code for a task"),
        ('novus-rag ask "<pregunta>" [-p a,b]',
         "preguntar sobre el proyecto con el índice + LLM",
         "ask about the project with the index + LLM"),
        ("novus-rag review [--staged | --base <ref>] [rutas]",
         "revisar compilador y patrones sin llamar al modelo",
         "check compiler and patterns with no model calls"),
        ("novus-rag help",
         "mostrar este menú de comandos",
         "show this command menu"),
        ("novus-rag update",
         "actualizar solo los archivos cambiados",
         "update only the changed files"),
        ("novus-rag review-checks",
         "comprobaciones de la revisión y reglas propias",
         "review checks and your own rules"),
        ("novus-rag review-msg <fichero>",
         "revisar un mensaje de commit contra el estilo",
         "check a commit message against the repo style"),
        ("novus-rag relang <ext>",
         "reprocesar extensiones tras cambiar su extractor",
         "reprocess extensions after changing their extractor"),
        ("novus-rag graph",
         "rehacer el grafo y sus comunidades",
         "rebuild the graph and its communities"),
        ("novus-rag watch",
         "actualizar el índice mientras editas",
         "keep the index updated while you edit"),
        ("novus-rag list",
         "proyectos, ramas y chunks de la base activa",
         "projects, branches and chunks in the active base"),
    ]),
    (("Configuración", "Configuration"), [
        ("novus-rag config show | get <clave> | set <clave> <v>",
         "leer o cambiar un valor de la configuración",
         "read or change a configuration value"),
        ("novus-rag config set accounts.account N",
         "fijar la cuenta de OpenCode para LLM y embeddings",
         "pin the OpenCode account for LLM and embeddings"),
        ("novus-rag config set accounts.mode pinned",
         "usar siempre esa cuenta, sin rotación (auto rota)",
         "always use that account, no rotation (auto rotates)"),
        ("novus-rag config --exclude|--remove RUTA",
         "añadir o quitar una ruta de [index] exclude",
         "add or remove a path in [index] exclude"),
        ("novus-rag telemetry [show|reset|record] [--kind K] [--project P]",
         "telemetría local del cumplimiento del contrato",
         "local telemetry of RAG contract compliance"),
        ("novus-rag hooks install|status|uninstall|repo",
         "hooks de git globales o del proyecto",
         "global or per-repo git hooks"),
        ("novus-rag indexed [--any-branch]",
         "¿está indexado este proyecto y rama?",
         "is this project and branch indexed?"),
        ("novus-rag skill install --to <destino>",
         "copiar la skill a la carpeta de destino exacta",
         "copy the skill to the exact destination folder"),
        ("novus-rag eval",
         "tests y evaluaciones del proyecto",
         "project tests and evaluations"),
        ("novus-rag doctor",
         "revisar el entorno y el estado de la skill",
         "check the environment and skill state"),
    ]),
    (("Mantenimiento", "Maintenance"), [
        ("novus-rag restart [--cliente PID]",
         "detener el MCP (se relanza en la próxima consulta)",
         "stop the MCP (it restarts on the next query)"),
        ("novus-rag stats",
         "tokens del pack actual",
         "tokens of the current pack"),
        ("novus-rag clean",
         "borrar artefactos locales del proyecto",
         "delete local project artifacts"),
        ("novus-rag clean-cache",
         "borrar cachés sin tocar el índice",
         "delete caches, keep the index"),
        ("novus-rag clean-db --yes",
         "DESTRUCTIVO: borrar la base activa",
         "DESTRUCTIVE: delete the active base"),
    ]),
    (("Grafo y empaquetado", "Graph and packing"), [
        ("novus-rag graph-build",
         "extraer el grafo con graphify",
         "extract the graph with graphify"),
        ("novus-rag pack [--dry-run]",
         "generar el pack (o ver qué entraría)",
         "build the pack (or preview it)"),
    ]),
]

TEXTS = {
    "es": {
        "tagline": "Tu índice de código y conocimiento",
        "footer": ("Ejecuta los comandos de indexación desde el directorio del proyecto, en la rama que quieras\n"
                   "indexar. Configuración: ~/.novus-rag/config.toml (idioma: [output] language = \"es\" | \"en\")."),
        "usage": "Uso: novus-rag [comando]   ·   novus-rag <comando> --help",
        "reference": "Referencia completa: https://github.com/JSNavas/novus-rag/blob/main/docs-es/COMMANDS.md",
    },
    "en": {
        "tagline": "Your code and knowledge index",
        "footer": ("Run the indexing commands from the project directory, on the branch you want to index.\n"
                   "Configuration: ~/.novus-rag/config.toml (language: [output] language = \"es\" | \"en\")."),
        "usage": "Usage: novus-rag [command]   ·   novus-rag <command> --help",
        "reference": "Full reference: https://github.com/JSNavas/novus-rag/blob/main/docs/COMMANDS.md",
    },
}

COMMAND_WIDTH = 46
DESCRIPTION_INDENT = 2 + COMMAND_WIDTH + 1


def command_for_language(cmd: str, lang: str) -> str:
    """Localize the command-column placeholders once for every menu entry."""
    if lang != "en":
        return cmd
    for es, en in EN_PLACEHOLDERS.items():
        cmd = cmd.replace(es, en)
    return cmd


def main() -> int:
    lang = novus_config.output_language()
    t = TEXTS[lang]
    if len(sys.argv) > 1 and sys.argv[1:] not in (["--help"], ["-h"]):
        print(t["usage"], file=sys.stderr)
        return 2
    display()
    print(f"  {t['tagline']}   {NOVUS_RAG_VERSION}\n")
    for (title_es, title_en), cmds in SECCIONES:
        print(f"{title_es if lang == 'es' else title_en}:")
        for cmd, es, en in cmds:
            command = command_for_language(cmd, lang)
            description = es if lang == "es" else en
            if len(command) <= COMMAND_WIDTH:
                print(f"  {command.ljust(COMMAND_WIDTH)} {description}")
            else:
                print(f"  {command}")
                print(f"{' ' * DESCRIPTION_INDENT}{description}")
        print()
    print(t["footer"])
    print(t["reference"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
