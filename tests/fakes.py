"""An in-memory fake of the GitHub endpoints the runners use. No network."""

from __future__ import annotations

import base64
import json
from typing import Any, Callable

import httpx

from achievement_runner.client import GitHubClient

GraphQLHandler = Callable[[str, dict[str, Any]], dict[str, Any]]


class FakeGitHub:
    def __init__(self, login: str = "me", owner: str = "me", repo: str = "sandbox") -> None:
        self.login = login
        self.owner = owner
        self.repo = repo
        self.calls: list[tuple[str, str]] = []
        self.bodies: list[tuple[str, str, Any]] = []
        self.refs: dict[str, str] = {"main": "basesha"}
        self.file: dict[str, str] | None = None  # {"content": str, "sha": str}
        self.pulls: dict[int, dict[str, Any]] = {}
        self.issues: dict[int, dict[str, Any]] = {}
        self.search_totals: dict[str, int] = {}
        self.graphql_handler: GraphQLHandler | None = None
        self.merge_failures = 0  # respond 405 this many times before merging
        self._next = 1

    # ------------------------------------------------------------------ plumbing

    def client(self, **kwargs: Any) -> GitHubClient:
        kwargs.setdefault("sleep", lambda s: None)
        kwargs.setdefault("mutation_gap", 0.0)
        return GitHubClient("test-token", transport=httpx.MockTransport(self.handle), **kwargs)

    def _num(self) -> int:
        n = self._next
        self._next += 1
        return n

    def handle(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        body = json.loads(request.content) if request.content else None
        self.calls.append((method, path))
        self.bodies.append((method, path, body))
        rp = f"/repos/{self.owner}/{self.repo}"

        if path == "/user":
            return httpx.Response(200, json={"login": self.login})
        if path == "/graphql":
            assert self.graphql_handler, "no GraphQL handler configured"
            return httpx.Response(200, json={"data": self.graphql_handler(body["query"], body.get("variables") or {})})
        if path == "/search/issues":
            q = request.url.params["q"]
            total = next((v for k, v in self.search_totals.items() if k in q), 0)
            return httpx.Response(200, json={"total_count": total, "items": []})
        if path == rp:
            return httpx.Response(200, json={"default_branch": "main", "full_name": f"{self.owner}/{self.repo}"})
        if path.startswith(f"{rp}/git/ref/heads/") and method == "GET":
            name = path.removeprefix(f"{rp}/git/ref/heads/")
            if name not in self.refs:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, json={"object": {"sha": self.refs[name]}})
        if path == f"{rp}/git/refs" and method == "POST":
            self.refs[body["ref"].removeprefix("refs/heads/")] = body["sha"]
            return httpx.Response(201, json={"ref": body["ref"]})
        if path.startswith(f"{rp}/git/refs/heads/") and method == "DELETE":
            name = path.removeprefix(f"{rp}/git/refs/heads/")
            if self.refs.pop(name, None) is None:
                return httpx.Response(404, json={"message": "Reference does not exist"})
            return httpx.Response(204)
        if path == f"{rp}/contents/sandbox/log.txt":
            if method == "GET":
                if self.file is None:
                    return httpx.Response(404, json={"message": "Not Found"})
                encoded = base64.b64encode(self.file["content"].encode()).decode()
                return httpx.Response(200, json={"content": encoded, "sha": self.file["sha"]})
            if method == "PUT":
                if self.file is not None and body.get("sha") != self.file["sha"]:
                    return httpx.Response(409, json={"message": "sha mismatch"})
                self.file = {"content": base64.b64decode(body["content"]).decode(), "sha": f"filesha{len(self.calls)}"}
                return httpx.Response(200, json={"commit": {"sha": "c1", "message": body["message"]}})
        if path == f"{rp}/pulls" and method == "POST":
            n = self._num()
            self.pulls[n] = {"number": n, "state": "open", "merged": False, **body}
            return httpx.Response(201, json=self.pulls[n])
        if path.startswith(f"{rp}/pulls/"):
            parts = path.removeprefix(f"{rp}/pulls/").split("/")
            pr = self.pulls.get(int(parts[0]))
            if pr is None:
                return httpx.Response(404, json={"message": "Not Found"})
            if len(parts) == 2 and parts[1] == "merge" and method == "PUT":
                if self.merge_failures:
                    self.merge_failures -= 1
                    return httpx.Response(405, json={"message": "Pull Request is not mergeable"})
                pr.update(state="closed", merged=True)
                return httpx.Response(200, json={"merged": True})
            return httpx.Response(200, json=pr)
        if path == f"{rp}/issues" and method == "POST":
            n = self._num()
            self.issues[n] = {"number": n, "state": "open", **body}
            return httpx.Response(201, json=self.issues[n])
        if path.startswith(f"{rp}/issues/") and method == "PATCH":
            issue = self.issues[int(path.rsplit("/", 1)[1])]
            issue.update(body)
            return httpx.Response(200, json=issue)
        return httpx.Response(404, json={"message": f"fake has no route for {method} {path}"})

    # ------------------------------------------------------------------ helpers

    def mutations(self) -> list[tuple[str, str]]:
        return [(m, p) for m, p in self.calls if m != "GET" and p not in ("/graphql",)]
