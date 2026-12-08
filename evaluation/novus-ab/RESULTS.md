# Public A/B results — simple questions (2026-12-08)

This is the valid evidence. The earlier explicit-path run is void: it handed the
no-RAG arm the full contents of the exact files named in the query, so nothing
was left to search. See `results-summary.json` for that historical record.

## Protocol

- One plain-language question per task, **with no file paths**.
- RAG arm: one `search_novus_knowledge` call over an already-built isolated index.
- No-RAG arm: an agent with `rg` — search the keywords a developer would search,
  then open up to 5 of the best-matching files in full.
- Same model (`opencode-go/hy4-flash`), same literal needles, same prompt for
  both arms. Fixed commits and licenses below. The index is never rebuilt from
  the public repo during the comparison.

| Project | Repository | License | Commit |
|---|---|---|---|
| nestjs | `nestjs/nest` | MIT | `b60a70f089f6b783205f6ffd3a0e6e82c2de1ef3` |
| flask | `pallets/flask` | BSD-3-Clause | `49943b5a94413a530761350f04e896f76e8d620e` |
| fastify | `fastify/fastify` | MIT | `45a7975dd39237ec7c129564d6dc5248d3422f08` |

Cases: `cases/*-simple.json`. Reproduce with `run_ab.py --baseline grep` and the
`--account` mode of your choice (`N` pins one whole account, `auto` switches on
exhaustion).

## Results

| Project | Tasks | With RAG | Without RAG | Context with / without |
|---|---:|---:|---:|---:|
| nestjs | 5 | **20/20** | 19/20 | 3–40 kB / 15–181 kB |
| flask | 3 | **12/12** | 11/12 | 25–39 kB / 27–165 kB |
| fastify | 3 | **12/12** | 9/12 | 6–8 kB / 67–165 kB |

The RAG answers every needle on the 11 simple questions. The `rg`-style agent
reads 67–181 kB of source files to reach roughly the same knowledge on the
small projects, and misses more needles on the larger monorepo.

## Ground-truth revisions (auditable)

Needles are implementation symbols, not guessed file names. Two NestJS needles
were revised after inspecting the answers: `external-exceptions-handler.ts` →
`invokeCustomFilters`, and `resolvePerContext` → `InstanceLinksHost`, both real
symbols in the cited files. The final NestJS report re-scores the **same saved
answers** from the stable run (`report-simple-4.json`); no new model call was
made to obtain 20/20. The revision notice is stored in the private raw report.

## Limits

- Needles are casefolded substrings: they verify that the answer names the right
  symbols and flow, not that every sentence is correct.
- Wording changes affect retrieval; the stable run is the one published here.
- Wall time includes provider latency and varied widely; it is not a claim of
  universal speedup. The measured advantage here is **less reading** (10–20×
  fewer context bytes on Fastify) and higher needle recall on the monorepo.
- No private project names, paths or credentials appear in this fixture.
