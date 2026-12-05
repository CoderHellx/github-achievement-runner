from __future__ import annotations

import pytest

from achievement_runner.runners import pair_extraordinaire, pull_shark, quickdraw
from achievement_runner.runners.base import RunnerContext, SafetyError, ensure_owner, recover_in_flight
from achievement_runner.state import InFlight, StateStore
from achievement_runner.tiers import Badge
from fakes import FakeGitHub

RP = "/repos/me/sandbox"


def test_owner_check_refuses_other_owner(fake: FakeGitHub) -> None:
    with pytest.raises(SafetyError, match="token belongs to 'me'"):
        ensure_owner(fake.client(), "someone-else")


def test_owner_check_is_case_insensitive(fake: FakeGitHub) -> None:
    assert ensure_owner(fake.client(), "ME") == "me"


def test_quickdraw_opens_then_closes(ctx: RunnerContext, fake: FakeGitHub) -> None:
    assert quickdraw.run(ctx, 1) == 1
    assert fake.mutations() == [("POST", f"{RP}/issues"), ("PATCH", f"{RP}/issues/1")]
    issue = fake.issues[1]
    assert issue["state"] == "closed"
    assert issue["title"].startswith("[quickdraw]")


def test_pull_shark_cycle_call_sequence(ctx: RunnerContext, fake: FakeGitHub) -> None:
    assert pull_shark.run(ctx, 1) == 1
    muts = fake.mutations()
    assert [m for m, _ in muts] == ["POST", "PUT", "POST", "PUT", "DELETE"]
    assert muts[0][1] == f"{RP}/git/refs"
    assert muts[1][1] == f"{RP}/contents/sandbox/log.txt"
    assert muts[2][1] == f"{RP}/pulls"
    assert muts[3][1] == f"{RP}/pulls/1/merge"
    assert muts[4][1].startswith(f"{RP}/git/refs/heads/achievement-runner/pull-shark-")
    assert fake.pulls[1]["merged"] is True
    assert fake.pulls[1]["title"].startswith("[pull-shark]")
    assert set(fake.refs) == {"main"}  # temp branch deleted
    assert ctx.store.state.in_flight is None


def test_pull_shark_runs_until_target_and_updates_file(ctx: RunnerContext, fake: FakeGitHub) -> None:
    assert pull_shark.run(ctx, 3) == 3
    assert len(fake.pulls) == 3
    assert fake.file is not None and fake.file["content"].count("pull-shark") == 3


def test_existing_file_sha_is_sent(ctx: RunnerContext, fake: FakeGitHub) -> None:
    fake.file = {"content": "old\n", "sha": "abc"}
    pull_shark.run(ctx, 1)
    put = next(b for m, p, b in fake.bodies if m == "PUT" and p.endswith("log.txt"))
    assert put["sha"] == "abc"
    assert fake.file["content"].startswith("old\n")


def test_resume_skips_completed_cycles(ctx: RunnerContext, fake: FakeGitHub) -> None:
    ctx.store.state.counts["pull-shark"] = 2
    assert pull_shark.run(ctx, 2) == 2
    assert fake.mutations() == []


def test_merge_retries_when_not_mergeable_yet(ctx: RunnerContext, fake: FakeGitHub) -> None:
    fake.merge_failures = 2
    assert pull_shark.run(ctx, 1) == 1
    assert fake.pulls[1]["merged"] is True


def test_pair_commit_has_trailer_after_blank_line(ctx: RunnerContext, fake: FakeGitHub) -> None:
    pair_extraordinaire.run(ctx, 1, "Jane Doe", "1+jane@users.noreply.github.com")
    put = next(b for m, p, b in fake.bodies if m == "PUT" and p.endswith("log.txt"))
    assert put["message"] == (
        "achievement-runner: pair cycle 1\n\nCo-authored-by: Jane Doe <1+jane@users.noreply.github.com>"
    )
    merge = next(b for m, p, b in fake.bodies if p.endswith("/merge"))
    assert merge == {"merge_method": "merge"}
    assert fake.pulls[1]["title"].startswith("[pair]")
    assert ctx.store.state.count(Badge.PAIR) == 1


def test_yolo_needs_one_merged_pr(ctx: RunnerContext, fake: FakeGitHub) -> None:
    assert pull_shark.run_yolo(ctx) == 1
    assert pull_shark.run_yolo(ctx) == 1  # second call does nothing
    assert len(fake.pulls) == 1


def test_dry_run_sends_no_writes_and_saves_nothing(fake: FakeGitHub, tmp_path) -> None:
    logs: list[str] = []
    store = StateStore(tmp_path / "state.json", repo="me/sandbox", read_only=True)
    ctx = RunnerContext(client=fake.client(dry_run=True), owner="me", repo="sandbox", store=store, log=logs.append)
    pull_shark.run(ctx, 16)
    assert fake.mutations() == []
    assert not (tmp_path / "state.json").exists()
    assert len(ctx.client.dry_run_calls) == 5  # one planned cycle
    assert any("would repeat this cycle 15 more time" in line for line in logs)


def test_recover_merges_open_pr_and_deletes_branch(ctx: RunnerContext, fake: FakeGitHub) -> None:
    fake.refs["achievement-runner/pair-x-1"] = "basesha"
    fake.pulls[7] = {"number": 7, "state": "open", "merged": False}
    ctx.store.set_in_flight(InFlight(badge="pair", branch="achievement-runner/pair-x-1", pr_number=7))
    recover_in_flight(ctx)
    assert fake.pulls[7]["merged"] is True
    assert "achievement-runner/pair-x-1" not in fake.refs
    assert ctx.store.state.in_flight is None
    assert ctx.store.state.count(Badge.PAIR) == 1


def test_recover_tolerates_missing_branch(ctx: RunnerContext, fake: FakeGitHub) -> None:
    ctx.store.set_in_flight(InFlight(badge="pull-shark", branch="achievement-runner/gone"))
    recover_in_flight(ctx)
    assert ctx.store.state.in_flight is None
