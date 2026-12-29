[← Volver al README](../README.es.md)

# Para qué existe Novus Rag

Un agente que no conoce un proyecto adivina: edita el fichero equivocado, olvida un consumidor o rompe algo que funcionaba. Novus Rag existe para que un agente de código pueda planificar como si hubiera creado el proyecto.

## Qué busca

1. **Conocimiento.** Cómo funciona el proyecto: rutas, llamadas, tablas, reglas de negocio, tests y convenciones, en todos sus repositorios.
2. **Contexto para planificar.** Qué editar, qué patrones seguir y qué depende de ello, con `ruta:línea` como evidencia.
3. **Menos regresiones.** Los llamadores, los tests y los consumidores de otros repositorios se ven antes de editar, no después del fallo.
4. **Convenciones y buenas prácticas.** El resultado se revisa contra las reglas medidas en el propio código del proyecto.
5. **Más de los modelos pequeños.** Con el contexto ya reunido y ordenado, un modelo pequeño y barato puede planificar cambios que de otro modo pedirían uno mayor. Lo medido está en [BENCHMARK.md](BENCHMARK.md).

La revisión es una de sus herramientas, no todo el producto. Todo parte de un índice completo: `novus-rag init` y después `novus-rag sync`.

## Qué no promete

- No garantiza código sin bugs. Da al agente la información que ayuda a evitarlos.
- No sustituye al compilador, al linter, a los tests ni a una revisión humana.
- No decide por el agente. Cuando falta evidencia, lo dice.

## Para quien contribuye y sus agentes

Comprueba cada cambio contra estos objetivos. Si una petición, un trozo de código o un documento va en contra, dilo en el issue o la pull request antes de seguir: qué has visto, dónde y por qué choca.
