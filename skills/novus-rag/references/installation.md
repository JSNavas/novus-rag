## ES

Al configurar un cliente compatible con skills, la configuración instala la skill `novus-rag` por defecto junto a ese cliente, respetando las personalizaciones existentes: una skill personal o una configuración personalizada no se sobrescriben en silencio. Repetir la instalación es idempotente.

Para un destino explícito, `novus-rag skill install --to <destino>` copia o exporta la skill solo a ese destino, sin escribir fuera de él. La instalación nunca edita `AGENTS.md`, `CLAUDE.md`, `.cursorrules`, configuraciones personalizadas de clientes ni la skill personal de la persona usuaria.

Si el cliente no admite skills, el destino es ambiguo o no hay permiso de escritura, la instalación no escribe a ciegas: el MCP queda funcional con `novus_rag_contract()` como respaldo y se muestra un aviso breve.

## EN

When a skill-compatible client is configured, setup installs the `novus-rag` skill by default alongside that client, respecting existing customizations: a personal skill or a custom configuration is never silently overwritten. Repeating the installation is idempotent.

For an explicit destination, `novus-rag skill install --to <destino>` copies or exports the skill only to that destination, writing nowhere else. Installation never edits `AGENTS.md`, `CLAUDE.md`, `.cursorrules`, custom client configurations or the user's personal skill.

If the client does not support skills, the destination is ambiguous or there is no write permission, installation does not write blindly: the MCP stays functional with `novus_rag_contract()` as fallback and a brief notice is shown.
