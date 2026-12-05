"""Local checkpoint (state.json) and remote progress counts (SPEC.md section 8)."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from achievement_runner.client import GitHubClient
from achievement_runner.tiers import Badge

STATE_VERSION = 1

# Title prefixes the runners use, so progress can be recovered from GitHub itself.
TITLE_TAGS: dict[Badge, str] = {
    Badge.QUICKDRAW: "[quickdraw]",
    Badge.PULL_SHARK: "[pull-shark]",
    Badge.PAIR: "[pair]",
}


class InFlight(BaseModel):
    badge: str
    branch: str
    pr_number: int | None = None


class GalaxyAnswer(BaseModel):
    comment_id: str
    discussion_url: str
    posted_at: str
    accepted: bool = False


class GalaxyState(BaseModel):
    answers: list[GalaxyAnswer] = Field(default_factory=list)
    post_times: list[str] = Field(default_factory=list)


class State(BaseModel):
    version: int = STATE_VERSION
    repo: str | None = None
    counts: dict[str, int] = Field(default_factory=dict)
    in_flight: InFlight | None = None
    galaxy_brain: GalaxyState = Field(default_factory=GalaxyState)

    def count(self, badge: Badge) -> int:
        return self.counts.get(badge.value, 0)


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class StateStore:
    """Loads and atomically saves state.json. Disabled (never writes) in dry-run."""

    def __init__(self, path: Path, *, repo: str | None = None, read_only: bool = False) -> None:
        self.path = Path(path)
        self.read_only = read_only
        self.state = self._load()
        if repo is not None and self.state.repo not in (None, repo):
            # Different sandbox repo: runner counts don't carry over, Galaxy Brain history does.
            self.state = State(repo=repo, galaxy_brain=self.state.galaxy_brain)
        elif repo is not None:
            self.state.repo = repo

    def _load(self) -> State:
        if not self.path.exists():
            return State()
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return State.model_validate(data)

    def save(self) -> None:
        if self.read_only:
            return
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(self.state.model_dump_json(indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    # ---- runner counters ----------------------------------------------

    def increment(self, badge: Badge) -> int:
        self.state.counts[badge.value] = self.state.count(badge) + 1
        self.save()
        return self.state.count(badge)

    def raise_to(self, badge: Badge, remote: int) -> None:
        """Remote search can lag, so it may only raise the local count."""
        if remote > self.state.count(badge):
            self.state.counts[badge.value] = remote
            self.save()

    def set_in_flight(self, in_flight: InFlight | None) -> None:
        self.state.in_flight = in_flight
        self.save()

    # ---- galaxy brain --------------------------------------------------

    def record_post(self) -> None:
        self.state.galaxy_brain.post_times.append(utcnow_iso())
        self.state.galaxy_brain.post_times = self.state.galaxy_brain.post_times[-200:]
        self.save()

    def record_answer(self, comment_id: str, discussion_url: str) -> None:
        self.state.galaxy_brain.answers.append(
            GalaxyAnswer(comment_id=comment_id, discussion_url=discussion_url, posted_at=utcnow_iso())
        )
        self.save()


# ---------------------------------------------------------------------- remote progress


def remote_counts(client: GitHubClient, owner: str, repo: str) -> dict[str, Any]:
    """Read-only progress from GitHub search (may lag a minute or two)."""
    login = client.viewer_login()
    slug = f"{owner}/{repo}"
    return {
        "merged_prs_total": client.search_count(f"is:pr is:merged author:{login}"),
        Badge.PULL_SHARK.value: client.search_count(
            f'repo:{slug} is:pr is:merged in:title "{TITLE_TAGS[Badge.PULL_SHARK]}"'
        ),
        Badge.PAIR.value: client.search_count(f'repo:{slug} is:pr is:merged in:title "{TITLE_TAGS[Badge.PAIR]}"'),
        Badge.QUICKDRAW.value: client.search_count(
            f'repo:{slug} is:issue is:closed in:title "{TITLE_TAGS[Badge.QUICKDRAW]}"'
        ),
    }


def reconcile(store: StateStore, remote: dict[str, Any]) -> None:
    for badge in (Badge.QUICKDRAW, Badge.PULL_SHARK, Badge.PAIR):
        store.raise_to(badge, int(remote.get(badge.value, 0)))


ACCEPTED_QUERY = """
query($ids: [ID!]!) {
  nodes(ids: $ids) { ... on DiscussionComment { id isAnswer } }
}
"""


def refresh_galaxy_answers(client: GitHubClient, store: StateStore) -> tuple[int, int]:
    """Update which recorded answers were accepted. Returns (accepted, pending)."""
    answers = store.state.galaxy_brain.answers
    pending_ids = [a.comment_id for a in answers if not a.accepted]
    for i in range(0, len(pending_ids), 100):
        data = client.graphql(ACCEPTED_QUERY, {"ids": pending_ids[i : i + 100]})
        accepted_ids = {n["id"] for n in data.get("nodes", []) if n and n.get("isAnswer")}
        for a in answers:
            if a.comment_id in accepted_ids:
                a.accepted = True
    store.save()
    accepted = sum(1 for a in answers if a.accepted)
    return accepted, len(answers) - accepted
