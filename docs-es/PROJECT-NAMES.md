# Qué nombre de proyecto va en cada sitio

Tres nombres distintos se parecen y **no son intercambiables**. Llamar a una herramienta con el
equivalente erróneo produce `project not found`; eso es un problema de nombres, no un índice
faltante ni un fallo del RAG.

| Nombre | De dónde sale | Dónde usarlo | Cómo descubrirlo |
|---|---|---|---|
| Repositorio de GitHub | URL / `git remote` (p. ej. `JSNavas/novus-rag`) | `git clone`, issues, PRs, enlaces | `git remote -v` |
| Proyecto indexado | Nombre dado a `novus-rag sync`, normalmente el del directorio | `projects=[...]` y `project=` en las tools de Novus RAG | `list_indexed_projects()` |
| Proyecto de memoria de Engram | Namespace de la herramienta de memoria | `project_memory(project=...)`, `remember(project=...)` | `project_memory()` sin proyecto |

El nombre indexado **no tiene por qué ser** el nombre del repo en GitHub. Un repo clonado como
`novus-rag` puede estar indexado con otro nombre; el RAG solo acepta el nombre indexado.

## Secuencia correcta para un agente

1. `list_indexed_projects()` — nombres y ramas exactos.
2. `analyze_feature("<feature>", projects=["<nombre indexado>"])` para una feature completa, o
   `analyze_implementation_task("<texto de tarea>", projects=[...])` para una tarea real.
3. `search_novus_knowledge("<pregunta normal o símbolos exactos>", projects=[...])` para una
   sección suelta. El lenguaje natural es válido: se busca libremente y el tipo detectado decide
   la sección. Una keyword o un `type_filter` explícito fuerzan una sección; nombrar una ruta o un
   hook de ciclo de vida resuelve al código literal del handler.
4. `project_memory(project="<nombre indexado>")` para decisiones, no para estructura de código; la memoria de proyecto es opt-in y está desactivada por defecto (`[memory] enabled = false`), así que devuelve un aviso hasta activarla.
5. `review_change(paths, project=None, root=None, probe=None)` revisa ficheros editados con una raíz validada y sin registro externo; con `probe` o una sonda guardada `__voluntary__` también la ejecuta, registra `✅ SONDA OK` / `❌ SONDA FALLIDA` y cuenta un fallo solo como información mediante un contador local de fallos consecutivos que no tiene tope y nunca bloquea reintentos, y devuelve hallazgos sin guardar planes ni registros externos ni escribir memoria. `verify_task(probe=None, checks=None, project=None, root=None)` ejecuta una sonda opcional con `probe` como identificador local opcional y evidencia tipo PASS / FAIL / SKIP.

Si una herramienta responde `project not found`, el mensaje lista los candidatos válidos. Usa uno
de ellos; no reintentes con la URL de GitHub ni con el namespace de memoria. Un error de una
herramienta de memoria es de Engram, no del RAG de Novus.
