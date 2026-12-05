# github-achievement-runner

A rate-limit-aware command-line tool that earns five free GitHub profile achievements
**on a sandbox repo you own**, while staying inside GitHub's
[Terms of Service](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service) and
[Acceptable Use Policies](https://docs.github.com/en/site-policy/acceptable-use-policies/github-acceptable-use-policies).

| Badge | What it takes | How this tool does it |
|---|---|---|
| **Quickdraw** | Close an issue or PR within 5 minutes of opening it | Opens and closes an issue in your sandbox repo |
| **YOLO** | Merge a pull request without a review | Merges a sandbox PR without review |
| **Pull Shark** | Merged pull requests (2 / 16 / 128 / 1024) | Branch → commit → PR → merge → delete branch, in your sandbox repo |
| **Pair Extraordinaire** | Merged PRs with co-authored commits (1 / 10 / 24 / 48) | Same pipeline, with a `Co-authored-by:` trailer for a real collaborator |
| **Galaxy Brain** | Accepted answers in Discussions (2 / 8 / 16 / 32) | **You write every answer.** The tool finds questions, opens your editor, and tracks progress |

> Achievements are for fun. This project is not affiliated with or endorsed by GitHub.

---

## Contents

- [Why this tool is built the way it is](#why-this-tool-is-built-the-way-it-is)
- [Quick start](#quick-start)
- [Commands](#commands)
- [Galaxy Brain: solo and co-op](#galaxy-brain-solo-and-co-op)
- [Rate limits and pacing](#rate-limits-and-pacing)
- [Resume and progress tracking](#resume-and-progress-tracking)
- [Engineering design](#engineering-design)
- [Development](#development)
- [FAQ](#faq)
- [License](#license)

---

## Why this tool is built the way it is

Lots of "achievement unlocker" scripts exist. Many of them do things that can get an account
flagged: second "sockpuppet" accounts answering each other, fake co-authors, auto-generated
discussion posts, or hammering the API. This tool is designed around a few rules instead:

1. **Your repo, your token, one account.** The automated runners refuse to start unless
   `TARGET_OWNER` is the same user the token belongs to. There is no support for a second
   account's token anywhere in the code.
2. **No generated content in public spaces.** Galaxy Brain questions and answers are written by a
   person, in their own editor, and posted only after they confirm. There is no flag to skip that,
   and no AI writing step. People asking questions on GitHub want a human answer; if they wanted an
   AI answer they'd ask an AI.
3. **Real co-authors.** Pair Extraordinaire credits a real person you worked with, via their own
   GitHub noreply email. The co-author doesn't need to do anything or share any access.
4. **Polite pacing.** Every write is sequential and spaced out, well under GitHub's secondary rate
   limits, and the tool backs off automatically when GitHub asks it to.

### What the AUP says, in short

GitHub's Acceptable Use Policies prohibit, among other things, **inauthentic activity**
(fake accounts, coordinated fake interactions), **spam**, and **excessive automated bulk activity**
that burdens the service. Practically, that means:

| ✅ Fine | ❌ Not fine |
|---|---|
| Automating commits, PRs and issues in **your own** sandbox repo, at a gentle pace | Opening PRs/issues on other people's repos to farm counts |
| Crediting a real person who helped you as a co-author | Inventing co-authors, or using a second account of your own as "co-author" |
| Answering real questions yourself, with the tool saving you the searching | Posting AI-generated or template answers |
| Taking turns asking and answering real questions with a friend who agrees to it | Creating a second account to ask questions your main account answers |

The automated runners are safe to use at any tier, but think about the high Pull Shark tiers:
1,024 merged PRs is a lot of activity even when it's paced and confined to your own repo.
Don't run it on a repo other people depend on.

---

## Quick start

### 1. Make a sandbox repo

Create a new repository you own, for example `achievement-sandbox`. Public or private both work.
Initialize it with a README so it has a default branch. If you want to use co-op Galaxy Brain,
turn on **Settings → General → Features → Discussions**.

### 2. Create a fine-grained token

At <https://github.com/settings/personal-access-tokens>, create a token:

- **Repository access:** Only select repositories → your sandbox repo
- **Permissions:** Contents (read/write), Issues (read/write), Pull requests (read/write),
  Metadata (read), and Discussions (read/write) if you'll use co-op mode

To **answer questions in other people's public repos** (solo Galaxy Brain), you need a separate
**classic** token with the `public_repo` scope
(<https://github.com/settings/tokens>, "Generate new token (classic)", short expiry). Fine-grained
tokens can't write to repos owned by someone else unless you're a member. Don't put it in `.env`:
set it only in the terminal where you run `discover` / `answer`, e.g. in PowerShell
`$env:GITHUB_TOKEN = "ghp_..."`. A value set in the terminal wins over `.env`.

### 3. Install

Requires Python 3.10+.

```bash
git clone https://github.com/CoderHellx/github-achievement-runner.git
cd github-achievement-runner
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .
```

### 4. Configure

```bash
cp .env.example .env    # Windows PowerShell: Copy-Item .env.example .env
```

```dotenv
GITHUB_TOKEN=github_pat_...
TARGET_OWNER=your-username
TARGET_REPO=achievement-sandbox
COAUTHOR_NAME=Jane Doe
COAUTHOR_EMAIL=12345678+janedoe@users.noreply.github.com
```

To find a co-author's noreply email, open `https://api.github.com/users/<their-username>`, take
the `id` field, and write `<id>+<username>@users.noreply.github.com`. The email has to belong to a
real GitHub account, or the commit won't count as co-authored.

### 5. Try it safely first

```bash
runner status
runner run --badge all --dry-run
```

`--dry-run` prints every write the tool would make without sending any.

### 6. Run

```bash
runner run --badge quickdraw
runner run --badge yolo
runner run --badge pull-shark
runner run --badge pair
```

With no `--tier`, the tool checks how far you already are and aims for your **next** tier.
Run the same command again later to go for the tier after that.

Achievements can take a few minutes to show up on your profile.

---

## Commands

### `runner status`

Shows a table of every badge: current count, tier reached, next tier, and how many more are needed.
Pull Shark uses your total merged PRs across GitHub (that's what the badge counts), so PRs you
merged elsewhere already count.

### `runner run`

```
runner run --badge [quickdraw|yolo|pull-shark|pair|all]
           --tier  [next|base|bronze|silver|gold] (default: next)
           --delay 18                             (seconds between cycles, min 5)
           --dry-run                              (plan only, send nothing)
           --yes                                  (skip the "Start?" prompt)
```

Before doing anything, it counts where you are and prints a plan like this, asks for
confirmation, then shows a progress bar:

```
Badge                Have  Goal             Cycles  Writes  Est. time
Quickdraw            1     all tiers done   0       0       –
Pull Shark           19    silver (128)     109     545     ~55m
Pair Extraordinaire  3     bronze (10)      7       35      ~3m 25s
```

- **`--tier next`** (the default) picks the first tier you haven't reached for each badge and does
  exactly that many cycles. Badges with every tier done are skipped.
- **`--tier bronze`** (or any tier) aims for that tier, doing nothing if you're already past it.
- **Where "Have" comes from:** Pull Shark uses every merged PR you've authored on GitHub, so PRs
  from your real projects count. Pair and Quickdraw count what this tool made (by title tag), since
  co-authored PRs elsewhere can't be counted reliably. GitHub has no API for achievements
  themselves, so the tool works from these counts.
- **If "Have" is too low for Pull Shark**, see [Pull Shark shows fewer PRs than I have](#pull-shark-shows-fewer-prs-than-i-have).

`--badge all` runs Quickdraw, then Pull Shark (which also earns YOLO), then Pair.
Galaxy Brain is never part of `run`.

Estimated time at the default delay:

| Target | Cycles | Approx. time |
|---|---|---|
| Pull Shark bronze (16) | 16 | ~8 min |
| Pull Shark silver (128) | 128 | ~1 h |
| Pull Shark gold (1024) | 1024 | ~9–10 h, best spread across days |
| Pair gold (48) | 48 | ~25 min |

Stop any time with **Ctrl+C**. Run the same command again to pick up where you left off.

### `runner discover`

```
runner discover [--repo owner/name ...] [--keyword TEXT] [--max-age 30] [--limit 20]
                [--pick/--no-pick] [--min-gap 30] [--dry-run]
```

Lists unanswered Q&A discussions you could answer. By default it searches repos you've starred or
contributed to, because those are projects you know. It skips threads that are locked, already
answered, older than `--max-age` days, started by you, already replied to by you, or very busy.

The list is numbered. Afterwards it asks **"Answer which one?"**: type a number to go straight into
the same flow as `runner answer` (question shown, editor opens, preview, confirm), or press Enter
to skip. You still write and approve every answer; the number only saves copying the URL.
`--no-pick` just prints the list, and `--dry-run` runs the whole flow without posting.

### `runner answer <discussion-url>`

Shows the question and existing replies, opens your editor (`$VISUAL`/`$EDITOR`, Notepad on
Windows), then previews your answer and asks before posting. Answers under 80 characters are
rejected. Posts are spaced at least `--min-gap` seconds apart (default 30), and after 20 posts in an
hour it asks you to confirm you're still writing real answers. There's no daily limit.

### `runner ask --repo owner/name`

Co-op: write a real question in your editor and post it to a Discussions-enabled repo's Q&A category.

### `runner accept <discussion-url>`

Co-op: on a discussion you started, pick which reply answered your question.

All commands that write accept `--dry-run`.

---

## Galaxy Brain: solo and co-op

Galaxy Brain needs someone **else** to accept your answer to **their** question. Answering your own
question doesn't count, and using a second account to do it is exactly the kind of inauthentic
activity the AUP prohibits. So the tool supports two honest ways:

### Solo: help real people

```bash
runner discover --keyword asyncio     # pick a number from the list to answer it
runner answer https://github.com/some-org/some-project/discussions/1234   # or answer by URL
runner status        # later: see which answers were accepted
```

The tool removes the busywork (finding fresh, unanswered questions in projects you know, and
tracking acceptance), but the knowledge and the writing are yours. Gold is 32 accepted answers.

### Co-op: two people, two installs

You and a friend each run the tool with **your own** token. Take turns:

```bash
# Alex asks a real question in Sam's sandbox (Discussions enabled)
runner ask --repo sam/achievement-sandbox --title "How should I structure retries with httpx?"

# Sam answers it with their own install
runner answer https://github.com/sam/achievement-sandbox/discussions/3

# Alex accepts Sam's answer
runner accept https://github.com/sam/achievement-sandbox/discussions/3
```

Then swap roles. Each install only ever holds its owner's token, and every post is written by a
person.

---

## Rate limits and pacing

GitHub enforces several limits ([docs](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)):

| Limit | Value | How the tool handles it |
|---|---|---|
| Primary REST | 5,000 requests/hour | Reads `x-ratelimit-remaining`; at 0, sleeps until `x-ratelimit-reset` + jitter |
| GraphQL | 5,000 points/hour | Same headers; `RATE_LIMITED` errors are retried |
| Secondary: content creation | ~80/minute, ~500/hour | ≥1 s between writes, `--delay` between cycles, and an hourly guard that pauses at **400** writes per rolling hour |
| Secondary: abuse detection | Undocumented | On `403`/`429`, waits `retry-after` if given, else exponential backoff `60s · 2ⁿ` (max 15 min) + jitter; gives up after 5 tries |

Each Pull Shark/Pair cycle makes 5 writes (create branch, commit, open PR, merge, delete branch).
At the default 18-second delay plus call latency, that's roughly 80–120 cycles an hour, and the
hourly guard keeps it under 400 writes even if you lower `--delay`.

Everything runs sequentially: one HTTP request at a time, no threads, no async fan-out.

---

## Resume and progress tracking

Progress is saved in `state.json` (path configurable with `RUNNER_STATE_FILE`) after every completed
cycle, written atomically so a crash can't corrupt it.

- Before each Pull Shark/Pair cycle starts, the branch name and PR number are saved as `in_flight`.
  If the run is interrupted, the next run finishes that cycle (merges the PR if it's still open) and
  deletes the branch.
- On startup, the tool also asks GitHub how many tool-made PRs and issues already exist (each has a
  `[pull-shark]`, `[pair]` or `[quickdraw]` title tag). The higher of local and remote counts wins,
  so you never redo finished work even if `state.json` is deleted.
- Galaxy Brain answers you posted are recorded, and `runner status` checks which were accepted.

`state.json` never contains your token.

---

## Engineering design

```
src/achievement_runner/
├── cli.py              typer + rich commands
├── config.py           pydantic Settings from .env
├── client.py           GitHubClient: REST + GraphQL, pacing, rate limits, dry-run
├── state.py            state.json checkpoint + remote progress
├── tiers.py            badge tiers
├── planner.py          --tier next → cycles per badge
└── runners/
    ├── base.py         owner check + shared PR pipeline + resume
    ├── quickdraw.py
    ├── pull_shark.py   (also YOLO)
    ├── pair_extraordinaire.py
    └── galaxy_brain.py discover / ask / answer / accept, human-written only
```

- **One choke point for HTTP.** Every request goes through `GitHubClient`, so pacing, backoff,
  token handling and dry-run apply everywhere. Runners only describe the order of calls.
- **Writes are explicit.** Mutations use `client.mutate(...)` / `client.graphql_mutation(...)` with a
  `dry_run_result`, so dry-run can walk the whole pipeline without sending anything.
- **Testable time.** `sleep` and `clock` are injected, so backoff and hourly-guard logic are tested
  without waiting.
- **Merge commits, not squash.** PRs are merged with `merge_method: "merge"` so the co-authored commit
  and its trailer reach the default branch unchanged.
- **Only one file is touched.** Runners append a line to `sandbox/log.txt` on branches under
  `achievement-runner/`.

The full design, including every endpoint used, is in [SPEC.md](SPEC.md).

---

## Development

```bash
pip install -e ".[dev]"
pytest
```

Tests never touch the network: HTTP is served by an in-memory fake GitHub (`tests/fakes.py`) through
`httpx.MockTransport`. Contributor and AI-assistant guidelines are in [CLAUDE.md](CLAUDE.md).
Behaviour changes start in `SPEC.md`.

Contributions are welcome, but PRs that add second-account support or generated discussion content
won't be accepted.

---

## FAQ

**Will this get my account banned?**
The automated part only touches a repo you own, at a pace far below GitHub's limits, and Galaxy
Brain only posts what you write. That keeps it inside the AUP as written. GitHub still has the final
say on what it considers abuse, so use reasonable tiers and don't point it at shared repos.

**Does the co-author need to do anything?**
No. They don't log in, approve anything, or share a token. Just ask them first, since their name
will show up on the commits.

**Can I use my own second account as the co-author?**
The tool can't stop you, but it's not recommended: a co-author credit is meant to say that person
worked on the commit. Use a real collaborator.

**YOLO didn't show up.**
GitHub hasn't documented the exact rule. Some reports say a review has to be requested and then
skipped. Check again after a few minutes; if it's still missing, open an issue.

### Pull Shark shows fewer PRs than I have

GitHub search only finds merged PRs in repos your token can read. A token scoped to your sandbox
can't see private repos, and PRs in **deleted** repos can't be found by any token, even though
they still count toward your badge. Two fixes:

- Use a token that can read your other repos (fewer missing, but deleted repos still won't show up).
- Add the missing number to `.env`, and the tool adds it to what search finds:

  ```dotenv
  EXTRA_MERGED_PRS=20
  ```

  `runner status` shows both numbers separately. The tool can't verify this number, so use
  your own best count.

**I deleted `state.json`.**
That's fine. Counts are rebuilt from the `[pull-shark]` / `[pair]` / `[quickdraw]` title tags on
GitHub. Galaxy Brain answer history is lost, but accepted answers still count on your profile.

---

## License

[MIT](LICENSE) © 2026 CoderHellx
