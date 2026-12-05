from __future__ import annotations

from achievement_runner.planner import NEXT, build_plan
from achievement_runner.tiers import Badge, Tier


def one(badge: Badge, tier, local: dict[str, int] | None = None, merged_total: int = 0):
    return build_plan([badge], tier, local or {}, merged_total)[0]


def test_next_pull_shark_uses_global_merged_prs() -> None:
    item = one(Badge.PULL_SHARK, NEXT, {"pull-shark": 4}, merged_total=19)
    assert (item.current, item.tier, item.target, item.remaining) == (19, Tier.SILVER, 128, 109)
    assert item.local_target == 4 + 109


def test_next_from_zero_is_base() -> None:
    item = one(Badge.PULL_SHARK, NEXT)
    assert (item.tier, item.target, item.remaining) == (Tier.BASE, 2, 2)


def test_next_on_exact_boundary_moves_up() -> None:
    item = one(Badge.PAIR, NEXT, {"pair": 10})
    assert (item.tier, item.target, item.remaining) == (Tier.SILVER, 24, 14)


def test_next_when_everything_is_done() -> None:
    item = one(Badge.PAIR, NEXT, {"pair": 60})
    assert item.all_done and item.remaining == 0 and item.tier is Tier.GOLD


def test_next_single_tier_badges() -> None:
    assert one(Badge.QUICKDRAW, NEXT).remaining == 1
    assert one(Badge.QUICKDRAW, NEXT, {"quickdraw": 1}).all_done
    assert one(Badge.YOLO, NEXT).remaining == 1
    assert one(Badge.YOLO, NEXT, {"pair": 1}).all_done


def test_explicit_tier_still_works() -> None:
    item = one(Badge.PULL_SHARK, Tier.BRONZE, merged_total=15)
    assert (item.tier, item.target, item.remaining) == (Tier.BRONZE, 16, 1)
    assert one(Badge.PULL_SHARK, Tier.BRONZE, merged_total=40).remaining == 0


def test_explicit_high_tier_on_single_tier_badge_means_base() -> None:
    item = one(Badge.QUICKDRAW, Tier.GOLD)
    assert (item.tier, item.target, item.remaining) == (Tier.BASE, 1, 1)


def test_local_count_wins_when_search_lags() -> None:
    item = one(Badge.PULL_SHARK, NEXT, {"pull-shark": 3}, merged_total=1)
    assert item.current == 3 and item.target == 16
