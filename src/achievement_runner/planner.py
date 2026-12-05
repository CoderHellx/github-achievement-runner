"""Work out how many cycles each badge needs (SPEC.md section 9, `--tier`)."""

from __future__ import annotations

from dataclasses import dataclass

from achievement_runner.tiers import TIER_TARGETS, Badge, Tier, highest_tier, next_tier, target_for

NEXT = "next"


@dataclass(frozen=True)
class PlanItem:
    badge: Badge
    current: int          # count the badge is based on
    tier: Tier | None     # tier being aimed for (or highest reached, if all done)
    target: int | None    # count needed for `tier`; None when every tier is done
    remaining: int        # cycles to run
    local_target: int     # value the runner's local counter must reach

    @property
    def all_done(self) -> bool:
        return self.target is None


def badge_counts(local: dict[str, int], merged_total: int) -> dict[Badge, int]:
    """What each badge is measured by.

    Pull Shark counts every merged PR you authored on GitHub; the others can only be
    measured by what this tool made (title tags) or recorded locally.
    """
    pull_shark_local = local.get(Badge.PULL_SHARK.value, 0)
    pair_local = local.get(Badge.PAIR.value, 0)
    return {
        Badge.QUICKDRAW: local.get(Badge.QUICKDRAW.value, 0),
        Badge.YOLO: 1 if (pull_shark_local or pair_local) else 0,
        Badge.PULL_SHARK: max(merged_total, pull_shark_local),
        Badge.PAIR: pair_local,
    }


def build_plan(
    badges: list[Badge],
    tier: Tier | str,
    local: dict[str, int],
    merged_total: int,
) -> list[PlanItem]:
    """One PlanItem per badge. `tier` is a Tier or "next" (first tier not yet reached)."""
    counts = badge_counts(local, merged_total)
    plan: list[PlanItem] = []
    for badge in badges:
        current = counts[badge]
        counter = Badge.PULL_SHARK if badge is Badge.YOLO else badge
        local_now = local.get(counter.value, 0)

        if tier == NEXT:
            nxt = next_tier(badge, current)
            if nxt is None:
                plan.append(PlanItem(badge, current, highest_tier(badge, current), None, 0, local_now))
                continue
            goal_tier, target = nxt
        else:
            goal_tier = Tier(tier)
            if goal_tier not in TIER_TARGETS[badge]:
                goal_tier = Tier.BASE  # single-tier badges
            target = target_for(badge, goal_tier)

        remaining = max(0, target - current)
        plan.append(PlanItem(badge, current, goal_tier, target, remaining, local_now + remaining))
    return plan

