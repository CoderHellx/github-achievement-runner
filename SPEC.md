# github-achievement-runner — Specification

Status: v0.1 (spec-first; code must follow this document, and changes to behaviour start here).

## 1. Purpose

A rate-limit-aware Python CLI that helps one person earn five free GitHub profile achievements
**without breaking GitHub's Terms of Service or Acceptable Use Policy (AUP)**:

| Badge | How | Automated? |
|---|---|---|
| Quickdraw | Open and close an issue within 5 minutes, in the user's own sandbox repo | Fully |
| YOLO | Merge a PR without a review, in the sandbox repo | Fully |
| Pull Shark | Merged pull requests, in the sandbox repo | Fully |
| Pair Extraordinaire | Merged PRs containing a commit with a `Co-authored-by:` trailer for a real person | Fully |
| Galaxy Brain | Answers accepted in GitHub Discussions | **Human-in-the-loop only** |

### Non-goals (hard rules)

- The tool never writes discussion content itself. Every question and answer is written by a human
  in their own editor and confirmed before posting. There is no flag to skip this.
- No install ever needs or holds a second account's token. There is no `SECONDARY_GITHUB_TOKEN`.
  Co-op Galaxy Brain means two people, each running the tool with their own token.
- The automated runners (Quickdraw, YOLO, Pull Shark, Pair) only touch a repo owned by the
  authenticated user (`TARGET_OWNER` must equal the token's login).
- No concurrency on mutating calls. All writes happen one at a time.

## 2. Badge tiers

| Badge | base | bronze | silver | gold |
|---|---|---|---|---|
| Quickdraw | 1 | – | – | – |
| YOLO | 1 | – | – | – |
| Pull Shark | 2 | 16 | 128 | 1024 |
| Pair Extraordinaire | 1 | 10 | 24 | 48 |
| Galaxy Brain | 2 | 8 | 16 | 32 |

Quickdraw and YOLO have a single tier; asking for a higher tier is treated as `base`.

## 3. Architecture

```
src/achievement_runner/
├── __init__.py          version
├── __main__.py          `python -m achievement_runner`
├── cli.py               typer app: status, run, discover, ask, answer, accept
├── config.py            Settings (pydantic) loaded from env / .env
├── client.py            GitHubClient: REST + GraphQL, pacing, rate-limit handling, dry-run
├── state.py             StateStore (state.json checkpoint) + remote progress queries
├── tiers.py             Badge / Tier enums and tier targets
├── planner.py           --tier next / explicit tier → cycles per badge
└── runners/
    ├── __init__.py
    ├── base.py          shared PR pipeline: branch → commit → PR → merge → delete branch
    ├── quickdraw.py     issue open → close
    ├── pull_shark.py    PR pipeline (also earns YOLO)
    ├── pair_extraordinaire.py  PR pipeline with Co-authored-by trailer
    └── galaxy_brain.py  discover / ask / answer / accept (human-written content only)
tests/                   pytest, HTTP mocked with httpx.MockTransport
```

Data flow for `run`: `cli` → load `Settings` → build `GitHubClient` → verify owner → `StateStore`
reconciles local checkpoint with remote counts → runner loops cycles until the tier target is met,
saving the checkpoint after every completed cycle.

## 4. Configuration (`.env`)

| Variable | Required | Meaning |
|---|---|---|
| `GITHUB_TOKEN` | yes | Fine-grained PAT. For runners: scoped to the sandbox repo with Contents, Issues, Pull requests (read/write) and Metadata (read). For co-op Galaxy Brain in your own sandbox: add Discussions (read/write). For answering in other people's public repos: a classic token with `public_repo`, set only in the shell (an environment variable overrides `.env`), because fine-grained tokens can't write to repos the user isn't a member of. |
| `TARGET_OWNER` | for runners | Owner of the sandbox repo. Must equal the token's login. |
| `TARGET_REPO` | for runners | Sandbox repo name. |
| `COAUTHOR_NAME` | for `pair` | Co-author display name. |
| `COAUTHOR_EMAIL` | for `pair` | An email linked to the co-author's GitHub account; prefer `ID+login@users.noreply.github.com`. |
| `RUNNER_STATE_FILE` | no | Path to the checkpoint, default `state.json`. |
| `EXTRA_MERGED_PRS` | no | Whole number ≥ 0, default 0. Merged PRs GitHub search can't see (private repos the token can't read, deleted repos); added to the Pull Shark count. Not verified: it's the user's own figure. |

The token is never logged, never written to `state.json`, and redacted from error messages.

## 5. API endpoints

All REST calls go to `https://api.github.com` with headers
`Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`, `Authorization: Bearer <token>`.

### Startup
| Call | Purpose |
|---|---|
| `GET /user` | Authenticated login (owner check). |
| `GET /repos/{owner}/{repo}` | Default branch; repo exists. |

### Quickdraw
| Call | Purpose |
|---|---|
| `POST /repos/{owner}/{repo}/issues` | Create issue titled `[quickdraw] …`. |
| `PATCH /repos/{owner}/{repo}/issues/{issue_number}` | `{"state": "closed"}` immediately. |

### PR pipeline (Pull Shark, YOLO, Pair)
| # | Call | Purpose |
|---|---|---|
| 1 | `GET /repos/{owner}/{repo}/git/ref/heads/{default_branch}` | Base SHA. |
| 2 | `POST /repos/{owner}/{repo}/git/refs` | Create `refs/heads/achievement-runner/{badge}-{timestamp}`. |
| 3 | `GET /repos/{owner}/{repo}/contents/sandbox/log.txt?ref={branch}` | Current file SHA and content (404 = new file). |
| 4 | `PUT /repos/{owner}/{repo}/contents/sandbox/log.txt` | Append one line; commit message carries the co-author trailer for Pair. |
| 5 | `POST /repos/{owner}/{repo}/pulls` | Open PR titled `[pull-shark] …` or `[pair] …`. |
| 6 | `PUT /repos/{owner}/{repo}/pulls/{pull_number}/merge` | `merge_method: "merge"` (keeps the co-authored commit intact). |
| 7 | `DELETE /repos/{owner}/{repo}/git/refs/heads/{branch}` | Clean up. |

Co-author trailer format (blank line before it is mandatory):

```
achievement-runner: pair cycle 3

Co-authored-by: Jane Doe <12345678+janedoe@users.noreply.github.com>
```

### Progress queries (REST search, read-only)
| Query | Counts |
|---|---|
| `GET /search/issues?q=is:pr is:merged author:{login}` | Merged PRs anywhere (what Pull Shark counts). |
| `GET /search/issues?q=repo:{o}/{r} is:pr is:merged in:title "[pull-shark]"` | Tool-made Pull Shark PRs. |
| `GET /search/issues?q=repo:{o}/{r} is:pr is:merged in:title "[pair]"` | Tool-made Pair PRs. |
| `GET /search/issues?q=repo:{o}/{r} is:issue is:closed in:title "[quickdraw]"` | Quickdraw issues. |

Search results can lag by a minute or two, so local state is the authority for "done" and remote
counts can only raise it (`done = max(local, remote)`).

### Galaxy Brain (GraphQL, `POST /graphql`)
| Operation | Purpose |
|---|---|
| `viewer { starredRepositories, repositoriesContributedTo }` | Candidate repos for `discover`. |
| `repository { discussions(first, orderBy: UPDATED_AT) { … category { isAnswerable } answer { id } locked comments { author } } }` | Unanswered, unlocked Q&A threads. |
| `repository { discussion(number) { … } }` | Show one thread for `answer` / `accept`. |
| `repository { discussionCategories }` | Find the answerable (`Q&A`) category for `ask`. |
| `createDiscussion` | `ask`: post a human-written question. |
| `addDiscussionComment` | `answer`: post a human-written answer. |
| `markDiscussionCommentAsAnswer` | `accept`: discussion author accepts an answer. |
| `node(id) { … on DiscussionComment { isAnswer } }` | `status`: check which of the user's answers were accepted. |

## 6. Rate limits and pacing

GitHub limits that matter:

- Primary REST: 5,000 requests/hour per user token. Tracked via `x-ratelimit-remaining` / `x-ratelimit-reset`.
- GraphQL: 5,000 points/hour, same headers.
- Secondary (content creation): roughly 80 content-generating requests/minute and 500/hour, plus
  undocumented abuse heuristics. Signalled by `403` or `429`, often with `retry-after`.

Budget per cycle:

| Runner | Mutations / cycle | Default delay | Max cycles / hour | Mutations / hour |
|---|---|---|---|---|
| Quickdraw | 2 | 18 s | 200 | 400 |
| Pull Shark / Pair | 5 (ref, file, PR, merge, delete) | 18 s | ≤ 200 (≈ 80–120 in practice incl. call latency) | ≤ 1000 → paced below 500 by the hourly guard |

To stay below the 500/hour content limit, `GitHubClient` enforces:

1. `--delay` (default **18.0 s**) between full cycles, plus a fixed **1.0 s** gap between consecutive mutations.
2. A rolling one-hour window of mutation timestamps; if a mutation would be the **400th** in the
   past hour (80 % of 500), the client sleeps until the oldest one leaves the window.
3. After every response: if `x-ratelimit-remaining == 0`, sleep until `x-ratelimit-reset` + jitter (1–5 s).
4. On `429`, or `403` whose body mentions a rate limit: sleep `retry-after` if present, otherwise
   `60 · 2^attempt` seconds (capped at 15 min) + jitter, then retry. Give up after 5 attempts.
5. Sequential execution only: one sync `httpx.Client`, no threads, no `asyncio.gather`.

Galaxy Brain has **no daily cap** (a person writes every post), but posts are spaced by
`--min-gap` (default 30 s), and after 20 posts in one rolling hour the CLI asks the user to
confirm they are still writing real answers before continuing.

## 7. Dry run

`--dry-run` makes every mutation (non-GET REST call, GraphQL mutation) log its method, path and a
summary of the payload, then return a placeholder response instead of sending it. Reads still
happen so the plan is realistic. Dry runs never write `state.json`.

## 8. State and resume (`state.json`)

```json
{
  "version": 1,
  "repo": "owner/sandbox",
  "counts": {"quickdraw": 1, "pull-shark": 14, "pair": 3},
  "in_flight": {"badge": "pair", "branch": "achievement-runner/pair-20261205T120000", "pr_number": 42},
  "galaxy_brain": {
    "answers": [{"comment_id": "DC_x", "discussion_url": "https://github.com/o/r/discussions/7", "posted_at": "…"}],
    "post_times": ["…"]
  }
}
```

- Written atomically (temp file + replace) after every completed cycle.
- `in_flight` is set before a PR pipeline starts and cleared after cleanup. On the next run, an
  in-flight cycle is recovered: if its PR is open it is merged, then the branch is deleted (404 is fine).
- `Ctrl+C` stops after the current call; the checkpoint is already saved.
- If `repo` in the file differs from the configured repo, counts are not reused.

## 9. CLI

Entry point: `runner` (also `python -m achievement_runner`).

```
runner status
runner run --badge [quickdraw|yolo|pull-shark|pair|all] [--tier next|base|bronze|silver|gold]
           [--delay 18] [--dry-run] [--yes]
runner discover [--repo owner/name ...] [--keyword TEXT] [--max-age 30] [--limit 20]
                [--pick/--no-pick] [--min-gap 30] [--dry-run]
runner ask --repo owner/name [--title TEXT] [--dry-run]
runner answer <discussion-url> [--min-gap 30] [--dry-run]
runner accept <discussion-url> [--dry-run]
```

- `status`: table of each badge, current count, next tier, and remaining; plus pending/accepted Galaxy Brain answers.
- `--tier next` (default): for each badge, read its current count, pick the first tier not yet
  reached, and run exactly the cycles needed for it. A badge with every tier done is skipped.
  An explicit tier runs `max(0, target - current)` cycles. "Current" means: Pull Shark = merged PRs
  you authored anywhere on GitHub (the higher of that and the local count); Pair and Quickdraw = this
  tool's tagged PRs/issues and local count (Pull Shark also adds `EXTRA_MERGED_PRS`); YOLO = 1 once any tool PR was merged. GitHub has no API
  for achievements themselves, so the planner works from these counts (`planner.py`).
- `run`: prints the plan (current count, goal tier, cycles, estimated duration, mutation count), asks for confirmation unless `--yes`, then shows a rich progress bar. `all` runs quickdraw → pull-shark (covers YOLO) → pair. Galaxy Brain is never part of `run`.
- `discover`: numbered table, then (unless `--no-pick`) prompts for a number; a valid number runs the same flow as `answer` on that URL, Enter skips, anything else is refused. It never posts without the editor + confirm steps below.
- `answer` / `ask`: show context, open `$VISUAL`/`$EDITOR` (Notepad on Windows), show a preview, require an explicit `y` before posting. Content shorter than 80 characters (answers) or 30 characters (question body) is rejected. A thread the user already commented on is refused.
- `accept`: only works on discussions the user authored; lists comments and asks which to mark.

Exit codes: 0 success, 1 config/safety error, 2 GitHub API error, 130 interrupted.

## 10. Safety checks

- Owner check before any runner mutation: `GET /user`.login must equal `TARGET_OWNER` (case-insensitive).
- Runners only write to `sandbox/log.txt` and to branches under `achievement-runner/`.
- `COAUTHOR_EMAIL` must look like an email; the CLI warns if it is not a `users.noreply.github.com` address.

## 11. Testing

- `pytest`, no network. `httpx.MockTransport` routes requests to fake handlers.
- Sleep and clock are injected into `GitHubClient` so backoff is tested without waiting.
- Required coverage: owner check, rate-limit header handling, secondary-limit backoff, hourly
  guard, dry-run never sending mutations, each runner's call sequence, co-author trailer format,
  state save/load/resume, Galaxy Brain filtering and refusal rules.
