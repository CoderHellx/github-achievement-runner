from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from achievement_runner.runners import galaxy_brain as gb
from achievement_runner.state import StateStore
from fakes import FakeGitHub

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def disc(number: int, **overrides: Any) -> dict[str, Any]:
    d = {
        "id": f"D_{number}",
        "number": number,
        "title": f"How do I configure thing {number}?",
        "url": f"https://github.com/org/proj/discussions/{number}",
        "body": "question body",
        "bodyText": "question body about asyncio",
        "createdAt": (NOW - timedelta(days=2)).isoformat().replace("+00:00", "Z"),
        "locked": False,
        "author": {"login": "asker"},
        "category": {"name": "Q&A", "isAnswerable": True},
        "answer": None,
        "comments": {"totalCount": 0, "nodes": []},
    }
    d.update(overrides)
    return d


def repo_handler(discussions: list[dict[str, Any]]):
    def handler(query: str, variables: dict[str, Any]) -> dict[str, Any]:
        if "discussions(first" in query:
            return {"repository": {"nameWithOwner": "org/proj", "hasDiscussionsEnabled": True,
                                   "discussions": {"nodes": discussions}}}
        if "starredRepositories" in query:
            return {"viewer": {
                "starredRepositories": {"nodes": [{"nameWithOwner": "org/proj", "hasDiscussionsEnabled": True},
                                                  {"nameWithOwner": "org/nodisc", "hasDiscussionsEnabled": False}]},
                "repositoriesContributedTo": {"nodes": []},
            }}
        raise AssertionError(query)
    return handler


def test_parse_discussion_url() -> None:
    assert gb.parse_discussion_url("https://github.com/o/r/discussions/12") == ("o", "r", 12)
    assert gb.parse_discussion_url("https://github.com/o/r/discussions/12#discussioncomment-1") == ("o", "r", 12)
    with pytest.raises(gb.GalaxyBrainError):
        gb.parse_discussion_url("https://github.com/o/r/issues/12")


def test_discover_filters(fake: FakeGitHub) -> None:
    fake.login = "me"
    discussions = [
        disc(1),
        disc(2, locked=True),
        disc(3, answer={"id": "x"}),
        disc(4, category={"name": "General", "isAnswerable": False}),
        disc(5, createdAt=(NOW - timedelta(days=90)).isoformat()),
        disc(6, author={"login": "me"}),
        disc(7, comments={"totalCount": 1, "nodes": [{"author": {"login": "ME"}}]}),
        disc(8, comments={"totalCount": 25, "nodes": []}),
        disc(9, comments={"totalCount": 2, "nodes": [{"author": {"login": "x"}}, {"author": None}]}),
    ]
    fake.graphql_handler = repo_handler(discussions)
    found = gb.discover(fake.client(), None, now=NOW)
    assert [c.number for c in found] == [1, 9]  # fewest replies first


def test_discover_keyword(fake: FakeGitHub) -> None:
    fake.graphql_handler = repo_handler([disc(1), disc(2, title="Other", bodyText="nothing")])
    found = gb.discover(fake.client(), ["org/proj"], keyword="ASYNCIO", now=NOW)
    assert [c.number for c in found] == [1]


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"locked": True}, "locked"),
        ({"category": {"name": "General", "isAnswerable": False}}, "Q&A"),
        ({"answer": {"id": "a"}}, "already has an accepted answer"),
        ({"author": {"login": "Me"}}, "your own discussion"),
        ({"comments": {"totalCount": 1, "nodes": [{"author": {"login": "me"}}]}}, "already replied"),
    ],
)
def test_check_can_answer_refusals(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(gb.GalaxyBrainError, match=message):
        gb.check_can_answer(disc(1, **overrides), "me")


def test_check_can_answer_allows_normal_thread() -> None:
    gb.check_can_answer(disc(1), "me")


def test_validate_text() -> None:
    with pytest.raises(gb.GalaxyBrainError, match="No answer"):
        gb.validate_text(None, 80)
    with pytest.raises(gb.GalaxyBrainError, match="at least 80"):
        gb.validate_text("too short\n#~ " + "x" * 200, 80)
    text = "A real answer. " * 10 + "\n#~ instruction line"
    assert gb.validate_text(text, 80) == ("A real answer. " * 10).strip()


def test_post_gap_and_hourly_count(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "s.json")
    assert gb.seconds_until_allowed(store, 30, now=NOW) == 0
    store.state.galaxy_brain.post_times = [
        (NOW - timedelta(hours=2)).isoformat(),
        (NOW - timedelta(minutes=10)).isoformat(),
        (NOW - timedelta(seconds=10)).isoformat(),
    ]
    assert gb.seconds_until_allowed(store, 30, now=NOW) == pytest.approx(20)
    assert gb.posts_in_last_hour(store, now=NOW) == 2


def test_post_answer_records_it(fake: FakeGitHub, tmp_path: Path) -> None:
    store = StateStore(tmp_path / "s.json")
    sent: list[dict[str, Any]] = []

    def handler(query: str, variables: dict[str, Any]) -> dict[str, Any]:
        sent.append(variables)
        return {"addDiscussionComment": {"comment": {"id": "DC_9", "url": "https://github.com/org/proj/discussions/1#c"}}}

    fake.graphql_handler = handler
    comment = gb.post_answer(fake.client(), store, disc(1), "my answer")
    assert comment["id"] == "DC_9"
    assert sent == [{"discussionId": "D_1", "body": "my answer"}]
    assert store.state.galaxy_brain.answers[0].comment_id == "DC_9"
    assert len(store.state.galaxy_brain.post_times) == 1


def test_post_answer_dry_run_records_nothing(fake: FakeGitHub, tmp_path: Path) -> None:
    store = StateStore(tmp_path / "s.json", read_only=True)
    fake.graphql_handler = lambda q, v: pytest.fail("dry run must not call GraphQL")
    gb.post_answer(fake.client(dry_run=True), store, disc(1), "my answer")
    assert store.state.galaxy_brain.answers == []


def test_find_answerable_category_prefers_qa(fake: FakeGitHub) -> None:
    fake.graphql_handler = lambda q, v: {"repository": {"id": "R_1", "hasDiscussionsEnabled": True, "discussionCategories": {
        "nodes": [{"id": "C_gen", "name": "General", "isAnswerable": False},
                  {"id": "C_help", "name": "Help", "isAnswerable": True},
                  {"id": "C_qa", "name": "Q&A", "isAnswerable": True}]}}}
    assert gb.find_answerable_category(fake.client(), "o", "r") == ("R_1", "C_qa")


def test_find_answerable_category_requires_discussions(fake: FakeGitHub) -> None:
    fake.graphql_handler = lambda q, v: {"repository": {"id": "R", "hasDiscussionsEnabled": False,
                                                         "discussionCategories": {"nodes": []}}}
    with pytest.raises(gb.GalaxyBrainError, match="Discussions enabled"):
        gb.find_answerable_category(fake.client(), "o", "r")


def test_acceptable_comments_only_for_author() -> None:
    d = disc(1, author={"login": "me"}, comments={"totalCount": 2, "nodes": [
        {"id": "c1", "author": {"login": "friend"}, "body": "answer"},
        {"id": "c2", "author": {"login": "me"}, "body": "thanks"},
    ]})
    assert [c["id"] for c in gb.acceptable_comments(d, "me")] == ["c1"]
    with pytest.raises(gb.GalaxyBrainError, match="Only the discussion's author"):
        gb.acceptable_comments(d, "friend")


def test_no_module_generates_text() -> None:
    """Guard for CLAUDE.md rule 1: no LLM / text generation dependency sneaks in."""
    src = Path(gb.__file__).read_text(encoding="utf-8").lower()
    for word in ("openai", "anthropic", "llm", "generate_answer"):
        assert word not in src
