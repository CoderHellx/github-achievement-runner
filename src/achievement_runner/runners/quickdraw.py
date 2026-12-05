"""Quickdraw: close an issue within 5 minutes of opening it."""

from __future__ import annotations

from achievement_runner.runners.base import ProgressFn, RunnerContext, run_until
from achievement_runner.state import TITLE_TAGS
from achievement_runner.tiers import Badge


def cycle(ctx: RunnerContext) -> int:
    n = ctx.store.state.count(Badge.QUICKDRAW) + 1
    issue = ctx.client.mutate(
        "POST", f"{ctx.repo_path}/issues",
        json={
            "title": f"{TITLE_TAGS[Badge.QUICKDRAW]} sandbox issue #{n}",
            "body": "Opened and closed right away by github-achievement-runner.",
        },
        dry_run_result={"number": 0},
    )
    number = int(issue["number"])
    ctx.log(f"Opened issue #{number}")
    ctx.client.mutate(
        "PATCH", f"{ctx.repo_path}/issues/{number}",
        json={"state": "closed", "state_reason": "completed"},
        dry_run_result={"state": "closed"},
    )
    ctx.log(f"Closed issue #{number}")
    return ctx.store.increment(Badge.QUICKDRAW)


def run(ctx: RunnerContext, target: int = 1, on_progress: ProgressFn | None = None) -> int:
    return run_until(ctx, Badge.QUICKDRAW, target, lambda: cycle(ctx), on_progress)
