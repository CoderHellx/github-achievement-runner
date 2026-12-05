"""Galaxy Brain: human-written answers to real questions (SPEC.md sections 1, 5, 9).

This module never produces discussion text. It finds threads, checks whether answering is
allowed, and posts text that the CLI collected from the user's own editor.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from achievement_runner.client import GitHubClient
from achievement_runner.state import StateStore

MIN_ANSWER_CHARS = 80
MIN_QUESTION_CHARS = 30
DEFAULT_MIN_GAP = 30.0
HOURLY_CHECK_IN = 20
MAX_REPLIES_FOR_DISCOVER = 10

_URL_RE = re.compile(r"^https?://github\.com/([^/\s]+)/([^/\s]+)/discussions/(\d+)/?(?:[#?].*)?$")


class GalaxyBrainError(Exception):
    """Answering, asking or accepting is not allowed for this thread."""


@dataclass
class Candidate:
    repo: str
    number: int
    title: str
    url: str
    created_at: datetime
    replies: int
    author: str | None


def parse_discussion_url(url: str) -> tuple[str, str, int]:
    match = _URL_RE.match(url.strip())
    if not match:
        raise GalaxyBrainError(f"Not a GitHub discussion URL: {url}")
    return match.group(1), match.group(2), int(match.group(3))


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# ---------------------------------------------------------------------- discover

CANDIDATE_REPOS_QUERY = """
query {
  viewer {
    starredRepositories(first: 50, orderBy: {field: STARRED_AT, direction: DESC}) {
      nodes { nameWithOwner hasDiscussionsEnabled }
    }
    repositoriesContributedTo(first: 50, includeUserRepositories: false,
                              contributionTypes: [COMMIT, PULL_REQUEST, ISSUE]) {
      nodes { nameWithOwner hasDiscussionsEnabled }
    }
  }
}
"""

REPO_DISCUSSIONS_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    nameWithOwner
    hasDiscussionsEnabled
    discussions(first: 50, orderBy: {field: CREATED_AT, direction: DESC}) {
      nodes {
        number title url createdAt locked bodyText
        author { login }
        category { name isAnswerable }
        answer { id }
        comments(first: 50) { totalCount nodes { author { login } } }
      }
    }
  }
}
"""


def candidate_repos(client: GitHubClient) -> list[str]:
    data = client.graphql(CANDIDATE_REPOS_QUERY)["viewer"]
    seen: dict[str, None] = {}
    for group in ("repositoriesContributedTo", "starredRepositories"):
        for node in data[group]["nodes"]:
            if node and node.get("hasDiscussionsEnabled"):
                seen.setdefault(node["nameWithOwner"], None)
    return list(seen)


def discover(
    client: GitHubClient,
    repos: list[str] | None = None,
    *,
    keyword: str | None = None,
    max_age_days: int = 30,
    limit: int = 20,
    now: datetime | None = None,
) -> list[Candidate]:
    """Unanswered, unlocked, recent Q&A threads the user hasn't joined yet."""
    login = client.viewer_login().lower()
    now = now or datetime.now(timezone.utc)
    oldest = now - timedelta(days=max_age_days)
    kw = keyword.lower() if keyword else None
    results: list[Candidate] = []

    for slug in repos or candidate_repos(client):
        owner, _, name = slug.partition("/")
        repo = client.graphql(REPO_DISCUSSIONS_QUERY, {"owner": owner, "name": name}).get("repository")
        if not repo or not repo.get("hasDiscussionsEnabled"):
            continue
        for d in repo["discussions"]["nodes"]:
            if not d or d["locked"] or d["answer"] is not None:
                continue
            if not (d.get("category") or {}).get("isAnswerable"):
                continue
            created = _parse_time(d["createdAt"])
            if created < oldest:
                continue
            author = (d.get("author") or {}).get("login")
            if author and author.lower() == login:
                continue
            commenters = {((c or {}).get("author") or {}).get("login", "").lower() for c in d["comments"]["nodes"]}
            if login in commenters:
                continue
            if d["comments"]["totalCount"] > MAX_REPLIES_FOR_DISCOVER:
                continue
            if kw and kw not in d["title"].lower() and kw not in (d.get("bodyText") or "").lower():
                continue
            results.append(
                Candidate(
                    repo=repo["nameWithOwner"], number=d["number"], title=d["title"], url=d["url"],
                    created_at=created, replies=d["comments"]["totalCount"], author=author,
                )
            )

    results.sort(key=lambda c: (c.replies, -c.created_at.timestamp()))
    return results[:limit]


# ---------------------------------------------------------------------- one discussion

DISCUSSION_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    discussion(number: $number) {
      id number title url body locked createdAt
      author { login }
      category { name isAnswerable }
      answer { id }
      comments(first: 50) {
        totalCount
        nodes { id url body createdAt isAnswer author { login } }
      }
    }
  }
}
"""


def fetch_discussion(client: GitHubClient, url: str) -> dict[str, Any]:
    owner, name, number = parse_discussion_url(url)
    data = client.graphql(DISCUSSION_QUERY, {"owner": owner, "name": name, "number": number})
    discussion = (data.get("repository") or {}).get("discussion")
    if not discussion:
        raise GalaxyBrainError(f"Discussion not found or not visible to your token: {url}")
    return discussion


def check_can_answer(discussion: dict[str, Any], login: str) -> None:
    login = login.lower()
    if discussion["locked"]:
        raise GalaxyBrainError("This discussion is locked.")
    if not (discussion.get("category") or {}).get("isAnswerable"):
        raise GalaxyBrainError("This discussion is not in a Q&A category, so answers can't be accepted.")
    if discussion.get("answer"):
        raise GalaxyBrainError("This discussion already has an accepted answer.")
    if ((discussion.get("author") or {}).get("login") or "").lower() == login:
        raise GalaxyBrainError("This is your own discussion; answering it yourself doesn't count.")
    for comment in discussion["comments"]["nodes"]:
        if ((comment.get("author") or {}).get("login") or "").lower() == login:
            raise GalaxyBrainError("You already replied in this discussion.")


def validate_text(text: str | None, min_chars: int, what: str = "answer") -> str:
    """Strip the editor's instruction lines and enforce a minimum length."""
    if text is None:
        raise GalaxyBrainError(f"No {what} written; nothing was posted.")
    lines = [line for line in text.splitlines() if not line.startswith("#~")]
    cleaned = "\n".join(lines).strip()
    if len(cleaned) < min_chars:
        raise GalaxyBrainError(
            f"The {what} is {len(cleaned)} characters; at least {min_chars} are needed. Nothing was posted."
        )
    return cleaned


# ---------------------------------------------------------------------- pacing


def seconds_until_allowed(store: StateStore, min_gap: float, now: datetime | None = None) -> float:
    times = store.state.galaxy_brain.post_times
    if not times:
        return 0.0
    now = now or datetime.now(timezone.utc)
    elapsed = (now - _parse_time(times[-1])).total_seconds()
    return max(0.0, min_gap - elapsed)


def posts_in_last_hour(store: StateStore, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    return sum(1 for t in store.state.galaxy_brain.post_times if now - _parse_time(t) < timedelta(hours=1))


# ---------------------------------------------------------------------- mutations

ADD_COMMENT = """
mutation($discussionId: ID!, $body: String!) {
  addDiscussionComment(input: {discussionId: $discussionId, body: $body}) {
    comment { id url }
  }
}
"""

CATEGORIES_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    id hasDiscussionsEnabled
    discussionCategories(first: 25) { nodes { id name isAnswerable } }
  }
}
"""

CREATE_DISCUSSION = """
mutation($repositoryId: ID!, $categoryId: ID!, $title: String!, $body: String!) {
  createDiscussion(input: {repositoryId: $repositoryId, categoryId: $categoryId, title: $title, body: $body}) {
    discussion { id url number }
  }
}
"""

MARK_ANSWER = """
mutation($id: ID!) {
  markDiscussionCommentAsAnswer(input: {id: $id}) { discussion { id url } }
}
"""


def post_answer(client: GitHubClient, store: StateStore, discussion: dict[str, Any], body: str) -> dict[str, Any]:
    data = client.graphql_mutation(
        ADD_COMMENT, {"discussionId": discussion["id"], "body": body},
        dry_run_result={"addDiscussionComment": {"comment": {"id": "DRY_RUN", "url": discussion["url"]}}},
    )
    comment = data["addDiscussionComment"]["comment"]
    if not client.dry_run:
        store.record_post()
        store.record_answer(comment["id"], discussion["url"])
    return comment


def find_answerable_category(client: GitHubClient, owner: str, name: str) -> tuple[str, str]:
    """(repository id, Q&A category id). Prefers a category literally named 'Q&A'."""
    repo = client.graphql(CATEGORIES_QUERY, {"owner": owner, "name": name}).get("repository")
    if not repo or not repo.get("hasDiscussionsEnabled"):
        raise GalaxyBrainError(f"{owner}/{name} doesn't have Discussions enabled.")
    answerable = [c for c in repo["discussionCategories"]["nodes"] if c["isAnswerable"]]
    if not answerable:
        raise GalaxyBrainError(f"{owner}/{name} has no Q&A (answerable) discussion category.")
    preferred = next((c for c in answerable if c["name"].lower() == "q&a"), answerable[0])
    return repo["id"], preferred["id"]


def create_question(
    client: GitHubClient, store: StateStore, owner: str, name: str, title: str, body: str
) -> dict[str, Any]:
    repo_id, category_id = find_answerable_category(client, owner, name)
    data = client.graphql_mutation(
        CREATE_DISCUSSION,
        {"repositoryId": repo_id, "categoryId": category_id, "title": title, "body": body},
        dry_run_result={"createDiscussion": {"discussion": {"id": "DRY_RUN", "url": "(dry-run)", "number": 0}}},
    )
    if not client.dry_run:
        store.record_post()
    return data["createDiscussion"]["discussion"]


def acceptable_comments(discussion: dict[str, Any], login: str) -> list[dict[str, Any]]:
    """Comments the discussion author may accept. Raises if the user isn't the author."""
    author = ((discussion.get("author") or {}).get("login") or "").lower()
    if author != login.lower():
        raise GalaxyBrainError("Only the discussion's author can accept an answer here.")
    if not (discussion.get("category") or {}).get("isAnswerable"):
        raise GalaxyBrainError("This discussion is not in a Q&A category.")
    return [
        c for c in discussion["comments"]["nodes"]
        if ((c.get("author") or {}).get("login") or "").lower() != login.lower()
    ]


def accept_answer(client: GitHubClient, comment_id: str) -> dict[str, Any]:
    data = client.graphql_mutation(
        MARK_ANSWER, {"id": comment_id},
        dry_run_result={"markDiscussionCommentAsAnswer": {"discussion": {"id": "DRY_RUN", "url": "(dry-run)"}}},
    )
    return data["markDiscussionCommentAsAnswer"]["discussion"]
