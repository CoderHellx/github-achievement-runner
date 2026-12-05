"""Shared runner context, safety checks and the PR pipeline (SPEC.md sections 5 and 10).

PR pipeline: branch → commit to sandbox/log.txt → open PR → merge (no review) → delete branch.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from achievement_runner.client import GitHubAPIError, GitHubClient
from achievement_runner.state import InFlight, StateStore, TITLE_TAGS
from achievement_runner.tiers import Badge

SANDBOX_FILE = "sandbox/log.txt"
BRANCH_PREFIX = "achievement-runner/"
MERGE_RETRIES = 3

LogFn = Callable[[str], None]
ProgressFn = Callable[[int], None]


class SafetyError(Exception):
    """A safety rule refused the run."""


@dataclass
class RunnerContext:
    client: GitHubClient
    owner: str
    repo: str
    store: StateStore
    delay: float = 18.0
    log: LogFn = field(default=lambda _msg: None)
    _default_branch: str | None = None

    @property
    def repo_path(self) -> str:
        return f"/repos/{self.owner}/{self.repo}"

    @property
    def dry_run(self) -> bool:
        return self.client.dry_run

    def default_branch(self) -> str:
        if self._default_branch is None:
            self._default_branch = self.client.get(self.repo_path)["default_branch"]
        return self._default_branch


def ensure_owner(client: GitHubClient, owner: str) -> str:
    """Refuse to run unless the token belongs to TARGET_OWNER."""
    login = client.viewer_login()
    if login.lower() != owner.lower():
        raise SafetyError(
            f"TARGET_OWNER is '{owner}' but the token belongs to '{login}'. "
            "The runners only work on a repo you own."
        )
    return login


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")


def run_pr_cycle(ctx: RunnerContext, badge: Badge, commit_message: str) -> int:
    """One full branch → commit → PR → merge → cleanup cycle. Returns the new count for `badge`."""
    client, rp = ctx.client, ctx.repo_path
    n = ctx.store.state.count(badge) + 1
    base = ctx.default_branch()
    base_sha = client.get(f"{rp}/git/ref/heads/{base}")["object"]["sha"]
    branch = f"{BRANCH_PREFIX}{badge.value}-{_timestamp()}-{n}"

    ctx.store.set_in_flight(InFlight(badge=badge.value, branch=branch))
    ctx.log(f"Creating branch {branch}")
    client.mutate(
        "POST", f"{rp}/git/refs",
        json={"ref": f"refs/heads/{branch}", "sha": base_sha},
        dry_run_result={"ref": f"refs/heads/{branch}"},
    )

    # Read from the base branch: the new branch was just created from it, so the content matches.
    existing = client.get(f"{rp}/contents/{SANDBOX_FILE}", params={"ref": base}, allow_404=True)
    old_text = base64.b64decode(existing["content"]).decode("utf-8") if existing else ""
    new_text = old_text + f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {badge.value} #{n}\n"
    put_body: dict[str, object] = {
        "message": commit_message,
        "content": base64.b64encode(new_text.encode("utf-8")).decode("ascii"),
        "branch": branch,
    }
    if existing:
        put_body["sha"] = existing["sha"]
    client.mutate("PUT", f"{rp}/contents/{SANDBOX_FILE}", json=put_body, dry_run_result={"commit": {"sha": "dry"}})

    title = f"{TITLE_TAGS[badge]} sandbox update #{n}"
    pr = client.mutate(
        "POST", f"{rp}/pulls",
        json={
            "title": title,
            "head": branch,
            "base": base,
            "body": "Automated sandbox change made by github-achievement-runner.",
        },
        dry_run_result={"number": 0},
    )
    pr_number = int(pr["number"])
    ctx.store.set_in_flight(InFlight(badge=badge.value, branch=branch, pr_number=pr_number))
    ctx.log(f"Opened PR #{pr_number}: {title}")

    _merge(ctx, pr_number)
    client.mutate("DELETE", f"{rp}/git/refs/heads/{branch}", allow_404=True)
    ctx.store.set_in_flight(None)
    return ctx.store.increment(badge)


def _merge(ctx: RunnerContext, pr_number: int) -> None:
    """Merge with a plain merge commit so co-authored commits keep their trailers."""
    for attempt in range(MERGE_RETRIES + 1):
        try:
            ctx.client.mutate(
                "PUT", f"{ctx.repo_path}/pulls/{pr_number}/merge",
                json={"merge_method": "merge"},
                dry_run_result={"merged": True},
            )
            ctx.log(f"Merged PR #{pr_number}")
            return
        except GitHubAPIError as exc:
            # 405/409 right after opening usually means GitHub is still computing mergeability.
            if exc.status in (405, 409) and attempt < MERGE_RETRIES:
                ctx.log(f"PR #{pr_number} not mergeable yet, retrying in 3s")
                ctx.client.pause(3.0)
                continue
            raise


def recover_in_flight(ctx: RunnerContext) -> None:
    """Finish or clean up a cycle that was interrupted (Ctrl+C, crash)."""
    inflight = ctx.store.state.in_flight
    if inflight is None or ctx.dry_run:
        return
    ctx.log(f"Recovering interrupted {inflight.badge} cycle on {inflight.branch}")
    badge = Badge(inflight.badge)
    if inflight.pr_number:
        pr = ctx.client.get(f"{ctx.repo_path}/pulls/{inflight.pr_number}", allow_404=True)
        if pr and pr.get("state") == "open":
            _merge(ctx, inflight.pr_number)
            ctx.store.increment(badge)
        elif pr and pr.get("merged"):
            ctx.store.increment(badge)
    ctx.client.mutate("DELETE", f"{ctx.repo_path}/git/refs/heads/{inflight.branch}", allow_404=True)
    ctx.store.set_in_flight(None)


def run_until(
    ctx: RunnerContext,
    badge: Badge,
    target: int,
    cycle: Callable[[], int],
    on_progress: ProgressFn | None = None,
) -> int:
    """Repeat `cycle` until the badge count reaches `target`. Dry-run plans a single cycle."""
    count = ctx.store.state.count(badge)
    first = True
    while count < target:
        if not first:
            ctx.client.pause(ctx.delay)
        first = False
        count = cycle()
        if on_progress:
            on_progress(count)
        if ctx.dry_run:
            remaining = target - count
            if remaining > 0:
                ctx.log(f"[dry-run] …would repeat this cycle {remaining} more time(s).")
            break
    return count
