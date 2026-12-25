When a skill-compatible client is configured, setup installs the `novus-rag` skill by default alongside that client, respecting existing customizations: a personal skill or a custom configuration is never silently overwritten. Repeating the installation is idempotent.

For an explicit destination, `novus-rag skill install --to <destino>` copies or exports the skill only to that destination, writing nowhere else. Installation never edits `AGENTS.md`, `CLAUDE.md`, `.cursorrules`, custom client configurations or the user's personal skill.

If the client does not support skills, the destination is ambiguous or there is no write permission, installation does not write blindly: the MCP stays functional with `novus_rag_contract()` as fallback and a brief notice is shown.
