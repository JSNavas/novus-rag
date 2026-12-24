# Brief de cliente — NOVUS RAG (ES)

## 1. Objetivo

Este brief define cómo un cliente pide evidencia a NOVUS RAG con la mínima recuperación. Es una referencia de uso: el cliente decide cuándo consultar, cuánto contexto reutilizar y cuándo aceptar un GAP. El MCP y la skill NOVUS no imponen límites operativos ni planes de trabajo; cualquier límite o control pertenece al cliente o a T3.

## 2. Archivos permitidos y símbolos

El cambio de ejemplo se limita a los archivos que el cliente enumera explícitamente. Para este brief el archivo permitido es `src/ejemplo/servicio.py` y el símbolo es `Servicio.validar`; cualquier otro archivo, tabla, ruta o contrato debe confirmarse con evidencia indexada antes de nombrarlo.

## 3. Contrato y evidencia mínima

Contrato: mantener la firma pública de `Servicio.validar` y devolver un error explícito.
Evidencia mínima: la definición de `Servicio.validar`, sus llamadores directos y una prueba existente, cada uno con ruta y línea (`ruta/archivo.py:123`). Si un elemento necesario no lo entrega la evidencia indexada, márcalo como inferencia o GAP; no lo inventes.

## 4. Identificadores de contexto

Usa `context_id` devuelto antes por una herramienta de análisis (formato `ctx_...`) solo si ya aparece en la conversación. Si no existe un `context_id`, no lo inventes: omite el paso de caché y continúa con el siguiente paso de prioridad.

## 5. Orden de prioridad de la evidencia

Sigue este orden y detente en el primer paso que aporte la evidencia necesaria:

1. Evidencia ya entregada en la conversación.
2. Caché parcial o completa mediante `get_cached_context(context_id=..., sections=..., symbols=..., max_tokens=...)`.
3. Búsqueda literal con ruta o símbolo conocido mediante `search_novus_knowledge(..., literal=True)`.
4. Consulta acotada con una sola intención declarada y parámetros explícitos.
5. Guía nueva excepcional, solo si los pasos anteriores no bastan.

## 6. Reglas y conteos

- Con evidencia suficiente ya entregada: 0 llamadas MCP adicionales de recuperación y 0 generaciones.
- Con evidencia parcial que requiere caché: 1 llamada MCP de recuperación (`get_cached_context`) y 0 generaciones.
- Consulta literal con ruta o símbolo conocido: 0 generaciones.
- Solicitudes concurrentes idénticas comparten 1 generación.
- La revisión se contabiliza como operación separada y no se descuenta de esas cifras.
- `CACHE_MISS` es una respuesta estructurada válida. No autoriza a regenerar nada de forma implícita ni a ejecutar búsquedas ocultas; el cliente decide la siguiente consulta acotada o acepta el GAP.
- Un GAP incluye la consulta pendiente exacta, el alcance probado y la limitación. No se repite la misma consulta en bucle ni se inventan rutas, tablas o contratos.
- Los límites y controles operativos (incluidas proporciones fijas como 15/5/2) pertenecen al cliente o a T3; nunca son controles del MCP ni de la skill NOVUS. Este brief no reparte trabajo, no exige ningún plan ni fija plazos.

## 7. Ejemplo de brief para un cambio acotado

```text
Objetivo. Añadir una validación acotada en un proyecto de ejemplo.
Archivos permitidos. src/ejemplo/servicio.py
Símbolos. Servicio.validar
Contrato. Mantener la firma pública y devolver un error explícito.
Evidencia mínima. Definición, llamadores directos y prueba existente con ruta y línea.
IDs. Usar context_id solo si ya existe en la conversación.
Prioridad. Evidencia entregada, luego caché, luego literal, luego consulta acotada, luego guía nueva excepcional.
Tope de tokens. max_tokens=4000 para la lectura en caché.
Consulta 1. get_cached_context(context_id="ctx_ejemplo", sections=["code"], symbols=["Servicio.validar"], max_tokens=4000)
Consulta 2. search_novus_knowledge(query="Servicio.validar", type_filter="code", projects=["ejemplo"], candidates=10, depth="normal", literal=True, max_bytes=24000, offset=0, limit=5, full=False)
Verificación. Ejecutar la prueba del módulo y revisar que el contrato se conserva.
GAP. Si falta la prueba, devolver la consulta pendiente exacta y no repetirla sin una nueva decisión del cliente.
```

## 8. Plantilla de respuesta

Devuelve una respuesta que distinga:

- Evidencia citada: `ruta/archivo.py:123` más el fragmento indexado devuelto para esa cita.
- Estado de caché: hit, fallo de caché o no usada, con el `context_id` consultado y el motivo de `CACHE_MISS` cuando exista.
- Frescura: la insignia o sello del índice y si coincide con el índice actual.
- Inferencia: conclusiones derivadas de la evidencia, marcadas explícitamente como inferencia no verificada.
- GAP: consulta pendiente exacta, alcance probado y limitación cuando falte evidencia.

```text
Evidencia citada: `src/ejemplo/servicio.py:42` — <fragmento indexado>
Estado de caché: hit | CACHE_MISS (<motivo>) | no usada; context_id=...
Frescura: <insignia del índice> — vigente/desactualizada
Inferencia (no verificada): <conclusión derivada de la evidencia citada>
GAP: consulta pendiente `<consulta exacta>`; alcance probado: <...>; limitación: <...>
```
