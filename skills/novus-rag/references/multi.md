Before a multi-project search, call `list_indexed_projects()` to get each project's exact name and indexed branch; each project keeps one snapshot per indexed branch.

With those exact names, scope the query to the projects you need with `projects=[...]`:

- `list_indexed_projects()`
- `search_novus_knowledge("architecture of the billing flow", projects=["payments-api", "payments-web"])`
