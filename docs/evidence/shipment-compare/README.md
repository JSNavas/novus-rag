# Shipment task: with and without RAG — raw evidence

This folder holds the inputs and outputs of a small comparison of the same task with and
without RAG: exposing the shipment status and tracking number in the order detail, through
the gateway, on the three demo projects (`bench-web`, `bench-gateway`, `bench-api`). It is
public so a reader can check the claims without trusting a summary.

- `prompt-with-rag.txt` and `prompt-without-rag.txt`: the exact prompts. They differ only
  in the access sentence.
- `answer-with-rag.txt` and `answer-without-rag.txt`: the final answer of each run.
- `metrics.json`: wall clock, token counts, tool calls, files read, quality checks, commits
  and the index/cache conditions.

The runs used `opencode-go/deepseek-v4.1-flash` in OpenCode 2.4.3, plan-only, with three
runs per side (`runs_per_side: 3`, with three entries per side in `metrics.json`). Both
sides reached the same quality (`5/5`), so this sample does not claim better quality from
RAG. It is one task with three runs per side, a small sample. The guide was cached (a cold
guide on the same task took 28 s), and the prebuilt index is not included in the wall
clock.
