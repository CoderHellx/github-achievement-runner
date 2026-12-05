"""Pull Shark (merged PRs) and YOLO (merge without review)."""

from __future__ import annotations

from achievement_runner.runners.base import ProgressFn, RunnerContext, run_pr_cycle, run_until
from achievement_runner.tiers import Badge


def commit_message(n: int) -> str:
    return f"achievement-runner: pull-shark cycle {n}"


def cycle(ctx: RunnerContext) -> int:
    n = ctx.store.state.count(Badge.PULL_SHARK) + 1
    return run_pr_cycle(ctx, Badge.PULL_SHARK, commit_message(n))


def run(ctx: RunnerContext, target: int, on_progress: ProgressFn | None = None) -> int:
    return run_until(ctx, Badge.PULL_SHARK, target, lambda: cycle(ctx), on_progress)


def run_yolo(ctx: RunnerContext, on_progress: ProgressFn | None = None) -> int:
    """YOLO only needs one PR merged without a review; any Pull Shark PR does that."""
    return run(ctx, 1, on_progress)
