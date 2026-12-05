# CLAUDE.md

Guidance for AI assistants and contributors working in this repo.

## What this is

`github-achievement-runner`: a Python CLI that earns GitHub achievements on the user's own sandbox
repo (Quickdraw, YOLO, Pull Shark, Pair Extraordinaire) and helps a human earn Galaxy Brain by
answering real questions. `SPEC.md` is the source of truth: change the spec first, then the code.

## Commands

```bash
pip install -e ".[dev]"     # install with test deps
pytest                      # run tests (no network)
runner --help               # CLI
```

## Rules that must not be broken

1. **No generated discussion content.** Galaxy Brain questions and answers come only from the
   user's editor and need an explicit confirmation. Never add an LLM, template, or flag that posts
   text a human did not write.
2. **One token per install.** Never add support for a second account's token.
3. **Owner check before runner mutations.** `TARGET_OWNER` must match `GET /user`.login.
4. **Sequential writes only.** No threads, no `asyncio.gather`, no parallel mutations.
5. **All HTTP goes through `GitHubClient`** (`src/achievement_runner/client.py`) so pacing,
   rate-limit handling and dry-run apply everywhere. Mutations use `client.mutate(...)` /
   `client.graphql_mutation(...)` with a `dry_run_result`.
6. **Never log or persist the token.**
7. **Tests never hit the network.** Use `httpx.MockTransport` and inject `sleep`/`clock`.

## Layout

- `src/achievement_runner/client.py`: REST/GraphQL client, rate limits, dry-run
- `src/achievement_runner/state.py`: `state.json` checkpoint + remote progress counts
- `src/achievement_runner/tiers.py`: badges and tier targets
- `src/achievement_runner/planner.py`: turns current counts + `--tier` into cycles per badge
- `src/achievement_runner/runners/`: one module per badge; `base.py` holds the PR pipeline
- `src/achievement_runner/cli.py`: typer commands
- `tests/`: pytest; `tests/fakes.py` has the fake GitHub used by tests

## Style

- Python 3.10+, type hints, `from __future__ import annotations`.
- Keep runners small: they describe the call sequence, the client handles everything else.
- User-facing output goes through `rich`; library code returns values or raises, it doesn't print
  (runners take an optional `log` callback).
