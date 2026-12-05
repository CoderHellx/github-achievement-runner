"""Badges and tier targets (SPEC.md section 2)."""

from __future__ import annotations

from enum import Enum


class Badge(str, Enum):
    QUICKDRAW = "quickdraw"
    YOLO = "yolo"
    PULL_SHARK = "pull-shark"
    PAIR = "pair"
    GALAXY_BRAIN = "galaxy-brain"


class Tier(str, Enum):
    BASE = "base"
    BRONZE = "bronze"
    SILVER = "silver"
    GOLD = "gold"


TIER_TARGETS: dict[Badge, dict[Tier, int]] = {
    Badge.QUICKDRAW: {Tier.BASE: 1},
    Badge.YOLO: {Tier.BASE: 1},
    Badge.PULL_SHARK: {Tier.BASE: 2, Tier.BRONZE: 16, Tier.SILVER: 128, Tier.GOLD: 1024},
    Badge.PAIR: {Tier.BASE: 1, Tier.BRONZE: 10, Tier.SILVER: 24, Tier.GOLD: 48},
    Badge.GALAXY_BRAIN: {Tier.BASE: 2, Tier.BRONZE: 8, Tier.SILVER: 16, Tier.GOLD: 32},
}

BADGE_TITLES: dict[Badge, str] = {
    Badge.QUICKDRAW: "Quickdraw",
    Badge.YOLO: "YOLO",
    Badge.PULL_SHARK: "Pull Shark",
    Badge.PAIR: "Pair Extraordinaire",
    Badge.GALAXY_BRAIN: "Galaxy Brain",
}


def target_for(badge: Badge, tier: Tier) -> int:
    """Count needed for `tier`. Single-tier badges treat every tier as base."""
    targets = TIER_TARGETS[badge]
    return targets.get(tier, targets[Tier.BASE])


def next_tier(badge: Badge, count: int) -> tuple[Tier, int] | None:
    """The first tier not yet reached, with its target; None if every tier is done."""
    for tier, target in TIER_TARGETS[badge].items():
        if count < target:
            return tier, target
    return None


def highest_tier(badge: Badge, count: int) -> Tier | None:
    reached = [t for t, target in TIER_TARGETS[badge].items() if count >= target]
    return reached[-1] if reached else None
