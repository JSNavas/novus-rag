## ES

Antes de una búsqueda en varios proyectos, llama `list_indexed_projects()` para obtener los nombres exactos y las ramas indexadas de cada proyecto; cada proyecto conserva una snapshot por rama indexada.

Con esos nombres exactos, limita la consulta a los proyectos que necesitas con `projects=[...]`:

- `list_indexed_projects()`
- `search_novus_knowledge("architecture of the billing flow", projects=["payments-api", "payments-web"])`

## EN

Before a multi-project search, call `list_indexed_projects()` to get each project's exact name and indexed branch; each project keeps one snapshot per indexed branch.

With those exact names, scope the query to the projects you need with `projects=[...]`:

- `list_indexed_projects()`
- `search_novus_knowledge("architecture of the billing flow", projects=["payments-api", "payments-web"])`
