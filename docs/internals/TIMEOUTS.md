# Model responses have no deadline by default

Novus Rag does **not** impose a time limit on the configured model's response,
neither on the **MCP query path** (search, triage, analyze, the summarizer, the
guide builder and the CLI `ask` calls) nor while **indexing** (file intent
summaries, graph/community summaries and conventions). The model may take as
long as it needs to answer. Novus Rag does not adapt a deadline to the query size,
the prompt length, the file count, the provider or the retry count: there is no
`wait_for` timer around a model call and no socket deadline on the chat clients
by default.

This is a deliberate correction of an earlier design that scaled finite
deadlines with the work. A slow model was cut off at the client socket before
its own deadline was reached, and the cutoff was reported as a generic quota
error. There is no such cutoff on either path now.

## What still ends a call

| Cause | Outcome |
| --- | --- |
| **Client cancellation** (`task.cancel()`, MCP disconnect, Ctrl-C) | `asyncio.CancelledError` reaches the caller. It is never rewritten as a timeout, a "no data" answer or a fake success. Semaphores are released in `finally`; a shared guide build survives cancellation via `shield()` but the cancelled caller does not start a second one. If the *builder* is cancelled or raises, it resolves its shared future with a failed build and drops its `_GUIA_EN_CURSO` entry in `finally`: waiters wake, check the cache and retry (or fail explicitly) instead of hanging on an orphan future. |
| **Provider / client error** (HTTP 401/402/403/429/5xx, connection refused, socket timeout set by the provider or the user, malformed body) | Classified by narrow cause (`timeout`, `rate`, `quota`, `auth`, ...). Triage declares low confidence instead of claiming relevance; the summarizer says the section was not generated; nothing is cached. |
| **Explicit user deadline** | Honoured as a finite limit. This is opt-in: see below. |
| **Output token cap** (`max_tokens`) | Can still produce `finish=length`. A cut or empty answer is declared as cut/empty and is never cached as a complete one. |

No answer is fabricated from a partial result. A timed-out or failed model never
becomes "NO_DATA" (missing index data) or a quota error unless that is the
actual classified cause.

## Explicit, opt-in deadlines

The only finite deadlines are values **the user wrote**. Defaults are empty, so
absence of configuration means "no deadline", not a hidden finite one.

```toml
# .novus-rag.toml in the project root, or ~/.novus-rag/config.toml
[mcp]
query_timeout = 600          # whole query, every subquery and each model call

[llm]
primary_timeout = 900        # one attempt in the endpoint/fallback chain

[indexing]                   # optional; indexing has no deadline without these
api_timeout = 600            # community summaries
intent_timeout = 600         # file summaries (legacy env: NOVUS_INTENT_TIMEOUT)
conventions_timeout = 600    # conventions (legacy env: NOVUS_CONVENTIONS_TIMEOUT)
```

```bash
export NOVUS_RAG_QUERY_TIMEOUT=600     # same as [mcp] query_timeout
export NOVUS_LLM_PRIMARY_TIMEOUT=900   # same as [llm] primary_timeout
export NOVUS_INDEXING_API_TIMEOUT=600  # same as [indexing] api_timeout
export NOVUS_INTENT_TIMEOUT=600        # same as [indexing] intent_timeout
export NOVUS_CONVENTIONS_TIMEOUT=600   # same as [indexing] conventions_timeout
```

Precedence is environment > project `.novus-rag.toml` > workspace TOML >
user `~/.novus-rag/config.toml`. A malformed or non-positive value means no
deadline rather than a crash. A value with quotes and an inline comment uses
the first number, as in the rest of the configuration. **Both values share one
parser**: a negative `primary_timeout` cannot become a positive deadline.

The project TOML layer is read from the **process cwd**, which is the primary
indexed project root for the MCP server: a `[mcp]`/`[llm]` section in that
project's `.novus-rag.toml` really is honoured. Support limit: from a non-cwd
entry point (server launched from another directory, or the package used as a
library) the query path does not know an index name's on-disk root, so it
cannot read another project's TOML there. Pass `project_dir` to
`novus_deadlines.query_timeout()`/`attempt_timeout()` explicitly, or use an
env var or the workspace/user config. This is a real lookup, not a documented
approximation, for the cwd project.

`query_timeout`, when set, bounds the single/multi search wrapper, the analyze
subqueries, triage, the quick business-query helper, the summarizer and the
CLI `ask` answer/rephrase calls, and is passed to the chat client as its socket
deadline. `primary_timeout`, when set, bounds **every** endpoint attempt,
including the last or the only model in the chain, and reserves half of a
caller's deadline for the remaining fallbacks. Neither has a default.

The removed `[timeouts]` section (`provider_factor`, `triage_max`,
`summarizer_socket`, `guide_wait`, ...) and its `NOVUS_RAG_*` variables no
longer exist: setting them has no effect and must not be relied on. The guide
in-progress wait, the multi-project count, the indexed file count and the
prompt size do not create a deadline. Local safety limits (semaphores,
embeddings, probes, git/subprocess calls) are not model responses and stay
finite.

## Provider and client limits (precise)

Removing Novus Rag timers does not remove limits owned by other layers. What can
still stop a request:

* **OpenAI-compatible chat clients** (`openai.AsyncOpenAI`, used for
  OpenRouter/OpenAI-compatible endpoints): the SDK default request timeout is
  **600 s total with a 5 s connect timeout** when no timeout is supplied. Both
  the query path and indexing supply `timeout=None`, which disables the SDK
  timer; the provider's own server-side timeout still applies and is not
  knowable from the client.
* **Anthropic-compatible clients** (`anthropic.AsyncAnthropic`, used when
  `NOVUS_LLM_BASE_URL` speaks the Messages API): the SDK also defaults to
  **600 s per request**. The query path passes `timeout=None` to disable it;
  a proxy or the upstream service may still close the connection.
* **`llm.complete` endpoint chain**: with no explicit `primary_timeout` there
  is no per-attempt and no whole-chain deadline, on the query path or during
  indexing. Circuit breakers for quota, auth, rate and observed provider
  timeouts still apply, and a caller can cancel at any time.
* **OpenCode direct path** (`urllib` in a worker thread): `timeout=None` means
  no socket read deadline; only the OS/provider can end a stalled connection.
  A cancelled caller marks the worker's late ledger row as not consumed by the
  caller instead of hiding its spent tokens.
* **Server-side provider limits**: maximum output tokens, request size, rate
  limits and maintenance windows are decided by the provider, not by Novus Rag.

## Indexing (same policy, its own opt-in keys)

`novus_deadlines` governs indexing too. The indexer (`index_project.py`) used
to impose 90 s on community summaries, 45/120 s on file summaries and 90/180 s
on conventions; those defaults are **gone**. All three chat phases now await
the configured model with no Novus Rag timer and no socket deadline:

| Phase | Old imposed deadline | Now |
| --- | --- | --- |
| Community summaries | `API_TIMEOUT = 90 s` (socket + `llm.complete`) | none by default; opt in with `[indexing] api_timeout` / `NOVUS_INDEXING_API_TIMEOUT` |
| File summaries / intents | 45/120 s (`NOVUS_INTENT_TIMEOUT`) + `wait_for(+2 s)` | none by default; opt in with `[indexing] intent_timeout` / `NOVUS_INTENT_TIMEOUT` |
| Conventions | 90/180 s (`NOVUS_CONVENTIONS_TIMEOUT`) + 429 pauses | none by default; opt in with `[indexing] conventions_timeout` / `NOVUS_CONVENTIONS_TIMEOUT` |

An explicit value is passed both to `llm.complete` and, through a per-call
`client.with_options(timeout=...)`, to the chat client; the intent call keeps
the `+2 s` outer `wait_for` **only** when such a deadline was set, so SDK retries
cannot make the user's limit meaningless. With no explicit deadline there is no
outer timer, and cancellation, provider errors and the 429 retry pauses work as
before. The shared chat client keeps `timeout=None`; one caller's explicit
limit never leaks into another call.

A cut summary (`finish=length`) is not stored as a completed summary: the file
keeps an empty hash and the next sync asks for it again. A failed or cancelled
phase never writes a record that claims model output which was not produced.
`[mcp] query_timeout` and `[llm] primary_timeout` do not set indexing deadlines;
an explicit `primary_timeout` can still bound an endpoint attempt more tightly.

## Local safety limits (unchanged)

These are not waits on a model response and stay finite so a local fault cannot
hang the server:

* summarizer semaphore queue wait: 240 s (local lock, not provider latency);
* indexing file/intent and community semaphores (local locks, never a model wait);
* embedding calls: 60 s (retrieval, not a chat answer);
* probes: 120 s default per `command` check and 300 s per `index`/`answer` runner wait unless the check sets `timeout`; a failure never blocks a later attempt;
* verification: 60 s for each `verify_file` check;
* git/subprocess calls in indexing, hooks and CLI: 3–30 s each.

## Cancellation, errors and caches

`asyncio.CancelledError` is always re-raised at every query and indexing
boundary. Failures and truncated results are never cached. The explicit-deadline
policy is part of
the cache identity of the multi-project and single-project answer caches, the summarizer
cache, the triage score cache, the analyze report cache and the generated-guide
cache: removing or changing a user-set deadline invalidates an answer produced
under it instead of serving a possibly cut answer as complete. With no explicit
deadlines the tag is a stable constant.

Successful calls still report output tokens in `TRIAGE_USAGE`/`TRIAGE_RESULT`
and the analyze trace. A timeout, a busy queue and a failed provider report
`tokens=0` with the reason; an abandoned provider request keeps its spent
tokens in the usage ledger but is marked as not consumed by the caller.

`llm.Completion` also exposes provider-reported **input tokens** in its fourth field,
`prompt_tokens` (default `None`, so existing callers are unaffected). Harnesses can record both
`prompt_tokens` and `completion_tokens` per call; the public A/B fixture in
`evaluation/novus-ab/` does so. Context bytes must never be used as a token estimate, and no price
is derived from them.

## Evidence and limitations

`novus_deadlines.py` ships as a top-level module in the wheel and sdist. The
offline suite in `test/test_no_model_deadline.py` drives the real triage,
summarizer and search boundaries with a controlled clock: a fake model that
"takes" 4000 s (far beyond the removed 600/900 s ceilings) returns a complete
answer without a single `wait_for` deadline, while explicit cancellation,
provider failures, retries, caches and concurrent tasks keep their behaviour.
`test/test_indexing_no_model_deadline.py` does the same for `process_file`,
`index_graph_semantically` and `index_conventions`, including a large index,
EN/ES inputs, explicit opt-in, cancellation, retries and the finite embedding
limit. The historical query evidence was written as JSON by a harness that is not part of the public checkout. The public tests above are the reproducible check. You can inspect or adapt them to record your own evidence for your setup.

These tests use no credentials, no provider and no real index. They prove that
**Novus Rag itself** adds no deadline on either path; they cannot prove that a
specific provider will answer an arbitrarily slow request. No live provider
measurement is claimed. A live check would need a real isolated account and its
keys; that is deliberately out of scope here because no secret or real state is
used.
