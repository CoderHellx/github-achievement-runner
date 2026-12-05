"""Pair Extraordinaire: merged PRs whose commit carries a Co-authored-by trailer."""

from __future__ import annotations

from achievement_runner.runners.base import ProgressFn, RunnerContext, run_pr_cycle, run_until
from achievement_runner.tiers import Badge


def commit_message(n: int, coauthor_name: str, coauthor_email: str) -> str:
    # The blank line before the trailer is required for GitHub to parse it.
    return f"achievement-runner: pair cycle {n}\n\nCo-authored-by: {coauthor_name} <{coauthor_email}>"


def cycle(ctx: RunnerContext, coauthor_name: str, coauthor_email: str) -> int:
    n = ctx.store.state.count(Badge.PAIR) + 1
    return run_pr_cycle(ctx, Badge.PAIR, commit_message(n, coauthor_name, coauthor_email))


def run(
    ctx: RunnerContext,
    target: int,
    coauthor_name: str,
    coauthor_email: str,
    on_progress: ProgressFn | None = None,
) -> int:
    return run_until(ctx, Badge.PAIR, target, lambda: cycle(ctx, coauthor_name, coauthor_email), on_progress)
