## ES

En el árbol fuente, la skill `novus-rag` vive en `skills/novus-rag/` con su `SKILL.md` y sus `references/`, y viaja como recurso del propio paquete, incluida en el sdist y el wheel mediante los datos de paquete de `pyproject.toml`. Esa ruta de fuente no es necesariamente la ruta del recurso instalado: dentro del wheel, del sdist o de la instalación, el recurso puede quedar en otra ubicación interna, así que no asumas que la ruta interna del wheel coincide con `skills/novus-rag/` del árbol fuente; localízalo por los datos de paquete declarados y por el mecanismo de recursos del paquete. Al distribuir el paquete, la skill llega con él sin pasos de copia manuales.

La configuración de clientes compatibles la instala por defecto durante la configuración explícita —nunca en un `postinstall` ni en el arranque del MCP—, y su presencia por sí sola no altera el contrato del MCP ni los flujos de quien lo usa. El comportamiento de instalación detallado está en `installation.md`.

## EN

In the source tree, the `novus-rag` skill lives at `skills/novus-rag/` with its `SKILL.md` and `references/`, and ships as a resource of the package itself, included in the sdist and wheel through the package data in `pyproject.toml`. That source path is not necessarily the path of the installed resource: inside the wheel, the sdist or the installation, the resource may sit at a different internal location, so do not assume the wheel's internal path matches the source tree's `skills/novus-rag/`; locate it through the declared package data and the package's resource mechanism. Distributing the package carries the skill with it, with no manual copying steps.

Compatible-client setup installs it by default during explicit configuration —never in a `postinstall` or at MCP startup—, and its presence on its own does not alter the MCP contract or the user's flows. Detailed installation behavior is in `installation.md`.
