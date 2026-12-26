# Which project name goes where

Three different names look alike and are not interchangeable. Calling a tool with the wrong
one produces `project not found`; that is a naming problem, not a missing index or a RAG failure.

| Name | Where it comes from | Where to use it | How to discover it |
|---|---|---|---|
| GitHub repository | URL / `git remote` (for example `JSNavas/novus-rag`) | `git clone`, issues, PRs, links | `git remote -v` |
| Indexed project | Name given to `novus-rag sync`, usually the directory name | `projects=[...]` and `project=` on every Novus RAG tool | `list_indexed_projects()` |
| Engram memory project | Namespace used by the memory tool | `project_memory(project=...)`, `remember(project=...)` | `project_memory()` with no project |

The indexed name is **not necessarily** the GitHub repository name. A repo cloned as `novus-rag`
may be indexed as a different project name; the RAG only accepts the indexed one.

## Correct sequence for an agent

1. `list_indexed_projects()` — get exact names and branches.
2. `analyze_feature("<feature>", projects=["<indexed name>"])` for a whole feature, or
   `analyze_implementation_task("<task text>", projects=[...])` for a real task.
3. `search_novus_knowledge("<plain question or exact symbols>", projects=[...])`. Plain language
   is valid: it runs as free search and the detected type decides the section. A keyword or
   explicit `type_filter` forces one section; naming a route or lifecycle hook resolves to the
   literal handler code.
4. `project_memory(project="<indexed name>")` for decisions, not for code structure; project memory is opt-in and disabled by default (`[memory] enabled = false`), so it returns a notice until enabled.
5. `review_change(paths, project=None, root=None, probe=None)` reviews edited files with a validated root and no external record; with `probe` or a saved `__voluntary__` probe it also runs it, records `✅ SONDA OK` / `❌ SONDA FALLIDA` and counts a failure as information only through a local consecutive-failure counter that has no cap and never blocks retries, and it returns findings without storing plans or external records or writing memory. `verify_task(probe=None, checks=None, project=None, root=None)` runs an optional probe with `probe` as an optional local identifier and PASS / FAIL / SKIP-style evidence.

If a tool answers `project not found`, the message lists the valid candidates. Use one of those;
do not retry with the GitHub URL or with the memory namespace. An error from a memory tool is an
Engram error, not a Novus RAG error.
