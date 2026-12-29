[← Volver al README](../README.es.md) · [Instalación](INSTALL.md) · [Proveedores](PROVIDERS.md) · [Solución de problemas](TROUBLESHOOTING.md)

# 🧩 Clientes MCP y registro

`novus-rag mcp-config <cliente>` imprime el registro exacto para tu máquina (con tus rutas ya
puestas). Clientes: `claude`, `codex`, `opencode`, `cursor`, `antigravity`, `gemini`,
`claude-desktop`, `pi`. **No** hace falta incrustar variables de entorno: el MCP lee
`~/.novus-rag/config.toml` y `~/.novus-rag/.env` por su cuenta, aunque el cliente se abra desde el Dock sin
shell. Las variables `NOVUS_*` en un registro siguen funcionando y ganan al fichero.

En clientes compatibles (`codex`, `claude`, `opencode`), `mcp-config` instala la skill preferente
`novus-rag` por defecto en la ruta exacta del cliente sin sobrescribir personalizaciones ni
modificar tus flujos; `--no-skill` la omite y guarda esa preferencia. Una skill previa con contenido
distinto nunca se sobrescribe: `novus-rag skill install --to <destino>` exporta la copia exacta a una
carpeta de destino nueva. La skill viene de una fuente única versionada en inglés para la skill, el brief
`client-brief.md`, las instrucciones, las descripciones MCP y `novus_rag_contract` por sección
cuando falte o esté desfasada; `novus_rag_contract()` sin argumentos devuelve el overview y
`section='all'` el manual completo. Las guías humanas siguen en ES/EN y los mensajes a la persona
usuaria en su idioma, y la fuente operativa única evita cargar traducciones duplicadas. Los
clientes sin skills usan `novus_rag_contract()` como respaldo; una versión desfasada entre
skill, manual y contrato se avisa como obsoleta.

La instalación de la skill nunca se ejecuta en un postinstall ni al arrancar el MCP, y nunca edita
`AGENTS.md`, `CLAUDE.md`, `.cursorrules`, configuraciones personalizadas de clientes ni tu skill
personal.

**Usa `novus-rag mcp-config <cliente>`** y deja que imprima el intérprete y la ruta del servidor exactos para tu instalación. Los ejemplos manuales `PY`/`SRV` de abajo son para un clon del repo (`install.sh`); con `uv tool install` / `uvx` no hay checkout ni venv local: uv guarda el entorno en `~/.local/share/uv/tools/novus-rag/`. El empaquetador nativo es el único empaquetador; no hace falta Node.js ni Repomix.

Un cliente que instale desde el registro MCP, o que solo acepte un paquete, puede usar `uvx` como comando y `novus-rag mcp` como argumentos. Ejecuta `novus-rag init` una vez antes de la primera consulta.

## Cuándo lo usa tu agente

Conectar el servidor no hace que el agente lo llame. Elige una forma:

- **Siempre (recomendado).** Añade esta línea al `AGENTS.md` del proyecto, o a `CLAUDE.md` con Claude Code. Novus Rag nunca edita esos ficheros; `mcp-config` imprime la línea para que la copies.

  ```text
  Plan every change with Novus Rag before editing, and review the result with it before finishing.
  ```

- **Solo a veces.** No toques `AGENTS.md` y nómbralo en la petición: «Planifícalo primero con Novus Rag y luego…». Conviene para cambios complejos; uno pequeño es más rápido y barato sin él.

[Qué se midió con cada una](BENCHMARK.md).

## Claude Code

```bash
claude mcp add novus-rag --scope user -- PY -u SRV
```

Para no aprobar cada llamada, permite las tools en `~/.claude/settings.json` → `permissions.allow`
(`mcp__novus-rag__analyze_implementation_task`, `mcp__novus-rag__review_change`, …).

## Codex — `~/.codex/config.toml`

```toml
[mcp_servers.novus-rag]
command = "PY"
args = ["-u", "SRV"]
```

## OpenCode (v2)

```bash
opencode mcp add --global novus-rag -- PY -u SRV
```

Escribe `~/.config/opencode/opencode.json` con el servidor dentro de `mcp.servers`:

```json
{ "mcp": { "servers": { "novus-rag": { "type": "local", "command": ["PY", "-u", "SRV"] } } } }
```

OpenCode solo arranca sus servidores MCP al iniciar su servicio: reinícialo después de añadirlo y
tras actualizar Novus Rag (`novus-rag restart` para los servidores, pero OpenCode no los relanza
hasta reiniciar su servicio).

## Cursor, Antigravity, Gemini CLI, Claude Desktop, Pi y Gentle Shell

Comparten la forma `mcpServers`; solo cambia el fichero:

| Cliente | Fichero |
|---|---|
| Cursor | `~/.cursor/mcp.json` |
| Antigravity | `~/.gemini/antigravity/mcp_config.json` (MCP → Manage → View raw config) |
| Gemini CLI | `~/.gemini/settings.json` |
| Claude Desktop | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Pi | `~/.pi/agent/mcp.json` |
| Gentle Shell | `~/.gentle-shell/agent/mcp.json` (`~/.pi/agent/mcp.json` con `--link`) |

```json
{ "mcpServers": { "novus-rag": { "command": "PY", "args": ["-u", "SRV"] } } }
```

Se verificó [Gentle Shell](https://github.com/Gentleman-Programming/gentle-shell#readme) con Pi 1.12 y Gentle Shell 5.6 usando perfiles separados. Pi lee `~/.pi/agent/mcp.json`. Gentle Shell lee `~/.gentle-shell/agent/mcp.json` por defecto, o `~/.pi/agent/mcp.json` si se lanzó con `--link`. Ejecuta `novus-rag mcp-config pi` para imprimir el JSON exacto con los valores `PY` y `SRV` reales de tu instalación. La entrada tiene la forma `mcpServers` → `novus-rag` → `command` `PY` y `args` `["-u", "SRV"]` mostrada arriba.

Añade solo la clave `novus-rag` dentro del objeto `mcpServers` que ya existe y conserva los demás servidores. No reemplaces el fichero. Reinicia Gentle Shell después de registrar. Verifica con `pi mcp list` y `gentle-shell mcp list --json`. Ambas exponen las 9 tools de novus-rag vía codemode por defecto. Para probar el servidor, pregunta a novus-rag qué afecta cambiar el endpoint de pedidos. Novus Rag nunca escribe en Engram, y solo lo lee si lo activas ([ENGRAM.md](ENGRAM.md)), así que un Engram existente en Gentle Shell sigue siendo independiente.

## Cualquier otro cliente compatible con MCP

Cualquier cliente que soporte MCP por stdio puede usar el RAG: añade una entrada `novus-rag` a su
configuración `mcpServers` con el intérprete y la ruta del servidor que resuelve
`novus-rag mcp-config`. La entrada tiene la misma forma que el JSON de arriba; solo cambia el fichero
del cliente.

```json
{ "mcpServers": { "novus-rag": { "command": "PY", "args": ["-u", "SRV"] } } }
```

## Varias cuentas del mismo agente

Dos cuentas de un agente (dos cuentas de OpenCode, dos perfiles de Claude o de Codex) suelen
correr con **otro `HOME`** o carpeta de config, por ejemplo la que ya use tu segunda cuenta
(`<account-config-dir>`). De ahí salen dos cosas:

1. **Cada cuenta tiene su propio config**: registra el MCP en cada cuenta, dentro del `HOME` de esa
   cuenta (en OpenCode: `HOME=<ese home> opencode mcp add --global …`).
2. **El servidor tiene que ver tu `HOME` real**: si no, busca `~/.novus` y tu índice dentro
   de la carpeta de la cuenta y no encuentra nada. Pasa `HOME=$HOME` en el entorno del
   servidor. `novus-rag mcp-config <cliente> --home <ese home>` lo imprime ya puesto:

```bash
novus-rag mcp-config opencode --home <account-config-dir>
# opencode mcp add --global --env HOME=$HOME novus-rag -- PY -u SRV
```

Así todas las cuentas comparten un solo índice.

> **Por qué `-u`**: `stdout`/`stderr` sin buffer. Sin él, Python acumula las respuestas largas y el
> cliente muestra `MCP error -32000: Connection closed`.

> **Tras cambiar de proveedor o modelo**, un cliente ya abierto conserva el proceso viejo en memoria:
> `novus-rag restart` lo detiene y cada cliente relanza el suyo en la siguiente consulta.
