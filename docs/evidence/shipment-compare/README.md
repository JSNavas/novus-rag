# Shipment task: with and without RAG — raw evidence

This folder holds the inputs and outputs of the comparison described in
[`docs/COMPARATIVE.md`](../../COMPARATIVE.md). It is public so a reader can check the
quality claims without trusting a summary.

- `prompt-with-rag.txt` and `prompt-without-rag.txt`: the exact prompts. They differ only
  in the access sentence.
- `answer-with-rag.txt` and `answer-without-rag.txt`: the final answer of each run.
- `metrics.json`: wall clock, token counts, tool calls, files read, quality checks, commits
  and the index/cache conditions.

The runs used `opencode-go/deepseek-v4.1-flash` in OpenCode 2.4.3, one run per side, plan-only.
The repositories are the three demo projects (`bench-web`, `bench-gateway`, `bench-api`) at
the commits recorded in `metrics.json`. The index was prebuilt and the guide was warm; those
costs are not included in the wall clock (see the limits section of `COMPARATIVE.md`).
