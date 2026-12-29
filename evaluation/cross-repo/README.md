# Real changes on public repositories

The same change request, with and without Novus Rag, on two repositories that belong together: an API and the web client that calls it. The agent edits the code and a script checks the result. The request never mentions the web client.

The results and what they mean are in [Benchmark](../../docs/BENCHMARK.md). This page explains how to repeat them.

## Projects

All of them implement the public [RealWorld](https://github.com/gothinkster/realworld) specification and were written by different people. The script clones each one at a fixed commit; no code of theirs is redistributed here.

| Set | API | Web client |
|---|---|---|
| `nest-vue` | [NestJS](https://github.com/lujakob/nestjs-realworld-example-app) `c1c2cc4e` | [Vue](https://github.com/realworld-apps/vue-realworld-example-app) `d4610644` |
| `fastapi-react` | [FastAPI](https://github.com/nsidnev/fastapi-realworld-example-app) `029eb778` | [React + TypeScript](https://github.com/angelguzmaning/ts-redux-react-realworld-example-app) `cb397562` |
| `laravel-next` | [Laravel](https://github.com/gothinkster/laravel-realworld-example-app) `e45c37c8` | [Next.js](https://github.com/reck1ess/next-realworld-example-app) `be9ef569` |

Each set has six tasks: rename or remove a field, or move an endpoint. The exact text is in `SETS`, in [cross_repo.py](cross_repo.py).

## Arms

| Arm | What the agent has |
|---|---|
| `without` | Only the repository of the API, and the web client in the folder next to it |
| `with` | The same, and Novus Rag named in the request |
| `told` | The same as `without`, and one line that says where the web client is |

`without` and `told` run with an empty OpenCode configuration, so none of your servers or skills takes part. `with` uses your own.

## Requirements

`git`, Node.js, [`uv`](https://docs.astral.sh/uv/) and [OpenCode](https://opencode.ai) with a model configured. `laravel-next` also needs Composer and Docker: its API runs in a container without network. The `with` arm needs Novus Rag connected to OpenCode (`novus-rag mcp-config opencode`).

The agent runs without asking for permission. Use a machine or a user where that is acceptable.

## Run it

```bash
W=~/cross-repo                                  # any empty folder
python3 cross_repo.py setup $W                  # clones, and installs what the checks need

for p in laravel-realworld-example-app next-realworld-example-app; do
  (cd $W/laravel-next/$p && novus-rag sync --wait)
done

for arm in without with told; do
  python3 cross_repo.py run   $W laravel-next $arm --parallel 3
  python3 cross_repo.py score $W laravel-next $arm
done
```

`--reps` sets the runs per task (3) and `--model` the model (`opencode-go/deepseek-v4.1-flash`). For the larger model, run `without` with `--model opencode-go/deepseek-v4-pro` after saving the first results.

Index only the pair you are measuring: the six repositories share the same routes, so an index with all of them links each client to the three APIs.

## What the checks look at

- **API:** Laravel is migrated in memory and every route is called; FastAPI generates its OpenAPI document; NestJS is compiled and its routes, fields and entities are read from the code.
- **Database:** the column, and the migration where the project uses them.
- **Web client:** every call and every field that had to change, and that it still compiles or builds.

A change counts as complete only when every check passes. The checks do not use Novus Rag. They are textual for the web client, so a correct change written in an unusual way can be marked as incomplete: read the `diff` before drawing conclusions from one run.
