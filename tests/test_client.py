from __future__ import annotations

import random

import httpx
import pytest

from achievement_runner.client import GitHubAPIError, GitHubClient, RateLimitError


class Clock:
    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def make(handler, clock: Clock | None = None, **kwargs) -> tuple[GitHubClient, Clock]:
    clock = clock or Clock()
    client = GitHubClient(
        "secret-token",
        transport=httpx.MockTransport(handler),
        sleep=clock.sleep,
        clock=clock,
        rng=random.Random(0),
        **kwargs,
    )
    return client, clock


def test_sends_auth_and_version_headers() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.headers)
        return httpx.Response(200, json={"login": "me"})

    client, _ = make(handler)
    assert client.viewer_login() == "me"
    assert seen["authorization"] == "Bearer secret-token"
    assert seen["x-github-api-version"] == "2022-11-28"


def test_secondary_limit_uses_retry_after_then_succeeds() -> None:
    responses = iter([
        httpx.Response(403, headers={"retry-after": "60"}, json={"message": "You have exceeded a secondary rate limit"}),
        httpx.Response(200, json={"ok": True}),
    ])
    client, clock = make(lambda r: next(responses))
    assert client.get("/x") == {"ok": True}
    assert len(clock.sleeps) == 1
    assert 61 <= clock.sleeps[0] <= 65  # retry-after + 1..5s jitter


def test_429_without_headers_backs_off_exponentially() -> None:
    responses = iter([httpx.Response(429), httpx.Response(429), httpx.Response(200, json={})])
    client, clock = make(lambda r: next(responses))
    client.get("/x")
    assert 61 <= clock.sleeps[0] <= 65
    assert 121 <= clock.sleeps[1] <= 125


def test_gives_up_after_max_retries() -> None:
    client, clock = make(lambda r: httpx.Response(429), max_retries=2)
    with pytest.raises(RateLimitError):
        client.get("/x")
    assert len(clock.sleeps) == 2


def test_backoff_is_capped() -> None:
    client, clock = make(lambda r: httpx.Response(429), max_retries=6, max_backoff=900)
    with pytest.raises(RateLimitError):
        client.get("/x")
    assert max(clock.sleeps) <= 905


def test_primary_limit_exhausted_sleeps_until_reset() -> None:
    clock = Clock()
    reset = int(clock.now) + 120
    client, _ = make(
        lambda r: httpx.Response(200, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset)}, json={}),
        clock=clock,
    )
    client.get("/x")
    assert len(clock.sleeps) == 1 and 121 <= clock.sleeps[0] <= 125


def test_403_rate_limit_with_reset_header_waits_for_reset() -> None:
    clock = Clock()
    reset = int(clock.now) + 300
    responses = iter([
        httpx.Response(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset)}, json={"message": "API rate limit exceeded"}),
        httpx.Response(200, json={}),
    ])
    client, _ = make(lambda r: next(responses), clock=clock)
    client.get("/x")
    assert 301 <= clock.sleeps[0] <= 305


def test_plain_403_is_an_error_not_a_retry() -> None:
    client, clock = make(lambda r: httpx.Response(403, json={"message": "Resource not accessible by integration"}))
    with pytest.raises(GitHubAPIError) as info:
        client.get("/x")
    assert info.value.status == 403
    assert clock.sleeps == []


def test_graphql_rate_limited_error_is_retried() -> None:
    responses = iter([
        httpx.Response(200, json={"errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]}),
        httpx.Response(200, json={"data": {"viewer": {"login": "me"}}}),
    ])
    client, clock = make(lambda r: next(responses))
    assert client.graphql("query { viewer { login } }") == {"viewer": {"login": "me"}}
    assert len(clock.sleeps) == 1


def test_graphql_errors_raise() -> None:
    client, _ = make(lambda r: httpx.Response(200, json={"errors": [{"message": "Could not resolve"}]}))
    with pytest.raises(GitHubAPIError, match="Could not resolve"):
        client.graphql("query { x }")


def test_mutations_are_spaced_by_gap() -> None:
    client, clock = make(lambda r: httpx.Response(201, json={}), mutation_gap=1.0)
    client.mutate("POST", "/a")
    client.mutate("POST", "/b")
    assert clock.sleeps == [1.0]


def test_hourly_guard_pauses_at_cap() -> None:
    client, clock = make(lambda r: httpx.Response(201, json={}), mutation_gap=0.0, hourly_mutation_cap=3)
    for _ in range(3):
        client.mutate("POST", "/a")
    assert clock.sleeps == []
    client.mutate("POST", "/a")
    assert len(clock.sleeps) == 1 and clock.sleeps[0] > 3500
    assert client.mutations_sent == 4


def test_dry_run_never_sends_mutations_but_still_reads() -> None:
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.method)
        return httpx.Response(200, json={"login": "me"})

    logs: list[str] = []
    client, _ = make(handler, dry_run=True, log=logs.append)
    assert client.viewer_login() == "me"
    assert client.mutate("POST", "/repos/me/sandbox/issues", json={"title": "t"}, dry_run_result={"number": 0}) == {"number": 0}
    assert client.graphql_mutation("mutation($id: ID!) { markDiscussionCommentAsAnswer(input: {id: $id}) { x } }", {"id": "1"}) == {}
    assert sent == ["GET"]
    assert any("[dry-run] POST /repos/me/sandbox/issues" in line for line in logs)
    assert any("markDiscussionCommentAsAnswer" in line for line in logs)


def test_error_message_never_contains_token() -> None:
    client, _ = make(lambda r: httpx.Response(500, json={"message": "boom"}))
    with pytest.raises(GitHubAPIError) as info:
        client.get("/x")
    assert "secret-token" not in str(info.value)
