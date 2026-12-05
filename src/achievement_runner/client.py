"""GitHub REST + GraphQL client with pacing, rate-limit handling and dry-run (SPEC.md sections 6-7).

Every HTTP call in the project goes through `GitHubClient`. It is deliberately synchronous:
one request at a time, so mutations can never run concurrently.
"""

from __future__ import annotations

import json as _json
import random
import time
from collections import deque
from typing import Any, Callable

import httpx

API_URL = "https://api.github.com"
USER_AGENT = "github-achievement-runner"

LogFn = Callable[[str], None]


class GitHubAPIError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class RateLimitError(GitHubAPIError):
    """Still rate limited after every retry."""


def _noop_log(_: str) -> None:
    pass


class GitHubClient:
    def __init__(
        self,
        token: str,
        *,
        base_url: str = API_URL,
        dry_run: bool = False,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        rng: random.Random | None = None,
        mutation_gap: float = 1.0,
        hourly_mutation_cap: int = 400,
        max_retries: int = 5,
        max_backoff: float = 900.0,
        log: LogFn | None = None,
    ) -> None:
        self.dry_run = dry_run
        self._sleep = sleep
        self._clock = clock
        self._rng = rng or random.Random()
        self.mutation_gap = mutation_gap
        self.hourly_mutation_cap = hourly_mutation_cap
        self.max_retries = max_retries
        self.max_backoff = max_backoff
        self.log: LogFn = log or _noop_log
        self._mutation_times: deque[float] = deque()
        self._last_mutation: float | None = None
        self.mutations_sent = 0
        self.dry_run_calls: list[tuple[str, str, Any]] = []
        self._login: str | None = None
        self._http = httpx.Client(
            base_url=base_url,
            transport=transport,
            timeout=30.0,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": USER_AGENT,
            },
        )

    # ------------------------------------------------------------------ lifecycle

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> GitHubClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------------ public API

    def get(self, path: str, *, params: dict[str, Any] | None = None, allow_404: bool = False) -> Any:
        resp = self._send("GET", path, params=params)
        if allow_404 and resp.status_code == 404:
            return None
        return self._json_or_raise(resp)

    def mutate(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        dry_run_result: Any = None,
        allow_404: bool = False,
    ) -> Any:
        """Send a write. In dry-run mode, log it and return `dry_run_result` instead."""
        method = method.upper()
        if self.dry_run:
            self._record_dry_run(method, path, json)
            return dry_run_result if dry_run_result is not None else {}
        self._pace_mutation()
        resp = self._send(method, path, json=json)
        self._after_mutation()
        if allow_404 and resp.status_code == 404:
            return None
        return self._json_or_raise(resp)

    def graphql(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self._send("POST", "/graphql", json={"query": query, "variables": variables or {}})
        return self._graphql_data(resp)

    def graphql_mutation(
        self, query: str, variables: dict[str, Any] | None = None, *, dry_run_result: Any = None
    ) -> dict[str, Any]:
        if self.dry_run:
            self._record_dry_run("GRAPHQL", _first_word_after(query, "mutation"), variables)
            return dry_run_result if dry_run_result is not None else {}
        self._pace_mutation()
        resp = self._send("POST", "/graphql", json={"query": query, "variables": variables or {}})
        self._after_mutation()
        return self._graphql_data(resp)

    def viewer_login(self) -> str:
        if self._login is None:
            self._login = self.get("/user")["login"]
        return self._login

    def search_count(self, query: str) -> int:
        data = self.get("/search/issues", params={"q": query, "per_page": 1})
        return int(data.get("total_count", 0))

    def pause(self, seconds: float) -> None:
        """Delay between cycles. Skipped in dry-run so plans print instantly."""
        if seconds > 0 and not self.dry_run:
            self._sleep(seconds)

    # ------------------------------------------------------------------ internals

    def _record_dry_run(self, method: str, path: str, payload: Any) -> None:
        self.dry_run_calls.append((method, path, payload))
        summary = ""
        if isinstance(payload, dict):
            summary = " " + ", ".join(f"{k}={_short(v)}" for k, v in payload.items())
        self.log(f"[dry-run] {method} {path}{summary}")

    def _pace_mutation(self) -> None:
        now = self._clock()
        if self._last_mutation is not None:
            wait = self.mutation_gap - (now - self._last_mutation)
            if wait > 0:
                self._sleep(wait)
                now = self._clock()
        while self._mutation_times and now - self._mutation_times[0] >= 3600:
            self._mutation_times.popleft()
        if len(self._mutation_times) >= self.hourly_mutation_cap:
            wait = self._mutation_times[0] + 3600 - now + 1
            self.log(
                f"Hourly guard: {len(self._mutation_times)} writes in the last hour, "
                f"pausing {wait:.0f}s to stay under GitHub's content limits."
            )
            self._sleep(wait)
            now = self._clock()
            while self._mutation_times and now - self._mutation_times[0] >= 3600:
                self._mutation_times.popleft()

    def _after_mutation(self) -> None:
        now = self._clock()
        self._last_mutation = now
        self._mutation_times.append(now)
        self.mutations_sent += 1

    def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        for attempt in range(self.max_retries + 1):
            resp = self._http.request(method, path, **kwargs)
            if self._is_rate_limited(resp):
                if attempt == self.max_retries:
                    raise RateLimitError(
                        f"Still rate limited after {self.max_retries} retries ({method} {path}).",
                        resp.status_code,
                    )
                wait = self._backoff_seconds(resp, attempt)
                self.log(f"Rate limited on {method} {path} (HTTP {resp.status_code}); waiting {wait:.0f}s.")
                self._sleep(wait)
                continue
            self._respect_primary_limit(resp)
            return resp
        raise AssertionError("unreachable")  # pragma: no cover

    def _is_rate_limited(self, resp: httpx.Response) -> bool:
        if resp.status_code == 429:
            return True
        if resp.status_code == 403:
            if resp.headers.get("retry-after") or resp.headers.get("x-ratelimit-remaining") == "0":
                return True
            return "rate limit" in resp.text.lower()
        if resp.status_code == 200 and resp.request.url.path.endswith("/graphql"):
            try:
                errors = resp.json().get("errors") or []
            except ValueError:
                return False
            return any(e.get("type") == "RATE_LIMITED" for e in errors if isinstance(e, dict))
        return False

    def _jitter(self) -> float:
        return self._rng.uniform(1.0, 5.0)

    def _backoff_seconds(self, resp: httpx.Response, attempt: int) -> float:
        retry_after = resp.headers.get("retry-after")
        if retry_after:
            try:
                return float(retry_after) + self._jitter()
            except ValueError:
                pass
        if resp.headers.get("x-ratelimit-remaining") == "0" and resp.headers.get("x-ratelimit-reset"):
            until_reset = float(resp.headers["x-ratelimit-reset"]) - self._clock()
            return max(until_reset, 0.0) + self._jitter()
        return min(60.0 * (2**attempt), self.max_backoff) + self._jitter()

    def _respect_primary_limit(self, resp: httpx.Response) -> None:
        if resp.headers.get("x-ratelimit-remaining") != "0":
            return
        reset = resp.headers.get("x-ratelimit-reset")
        if not reset:
            return
        wait = float(reset) - self._clock()
        if wait > 0:
            wait += self._jitter()
            self.log(f"Primary rate limit used up; sleeping {wait:.0f}s until reset.")
            self._sleep(wait)

    @staticmethod
    def _json_or_raise(resp: httpx.Response) -> Any:
        if resp.status_code >= 400:
            try:
                message = resp.json().get("message", resp.text)
            except ValueError:
                message = resp.text
            raise GitHubAPIError(
                f"{resp.request.method} {resp.request.url.path} failed: HTTP {resp.status_code}: {message}",
                resp.status_code,
            )
        if resp.status_code == 204 or not resp.content:
            return {}
        return resp.json()

    def _graphql_data(self, resp: httpx.Response) -> dict[str, Any]:
        body = self._json_or_raise(resp)
        if body.get("errors"):
            messages = "; ".join(e.get("message", str(e)) for e in body["errors"])
            raise GitHubAPIError(f"GraphQL error: {messages}", resp.status_code)
        return body.get("data") or {}


def _short(value: Any, limit: int = 60) -> str:
    text = value if isinstance(value, str) else _json.dumps(value, default=str)
    text = text.replace("\n", "\\n")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _first_word_after(query: str, keyword: str) -> str:
    """Name of the first mutation field, for dry-run logs (e.g. 'addDiscussionComment')."""
    body = query.split("{", 1)[1] if "{" in query else query
    word = body.strip().split("(", 1)[0].split("{", 1)[0].strip()
    return word or keyword
