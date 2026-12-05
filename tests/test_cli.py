from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from achievement_runner import cli
from fakes import FakeGitHub

runner = CliRunner()


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeGitHub:
    monkeypatch.chdir(tmp_path)  # no stray .env is picked up
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    monkeypatch.setenv("TARGET_OWNER", "me")
    monkeypatch.setenv("TARGET_REPO", "sandbox")
    monkeypatch.setenv("COAUTHOR_NAME", "Jane")
    monkeypatch.setenv("COAUTHOR_EMAIL", "1+jane@users.noreply.github.com")
    monkeypatch.setenv("RUNNER_STATE_FILE", str(tmp_path / "state.json"))
    fake = FakeGitHub()
    monkeypatch.setattr(cli, "_client", lambda settings, dry_run=False: fake.client(dry_run=dry_run))
    return fake


def test_run_all_dry_run_sends_nothing(env: FakeGitHub, tmp_path: Path) -> None:
    result = runner.invoke(cli.app, ["run", "--badge", "all", "--tier", "bronze", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "DRY RUN" in result.output
    assert "none sent" in result.output
    assert env.mutations() == []
    assert not (tmp_path / "state.json").exists()


def test_run_refuses_wrong_owner(env: FakeGitHub, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TARGET_OWNER", "someone-else")
    result = runner.invoke(cli.app, ["run", "--badge", "quickdraw", "--yes"])
    assert result.exit_code == 1
    assert "Refused" in result.output
    assert env.mutations() == []


def test_run_quickdraw_for_real(env: FakeGitHub) -> None:
    result = runner.invoke(cli.app, ["run", "--badge", "quickdraw", "--yes"])
    assert result.exit_code == 0, result.output
    assert env.issues[1]["state"] == "closed"


def test_pull_shark_plan_counts_existing_merged_prs(env: FakeGitHub) -> None:
    env.search_totals = {"author:me": 15}
    result = runner.invoke(cli.app, ["run", "--badge", "pull-shark", "--tier", "bronze", "--yes"])
    assert result.exit_code == 0, result.output
    assert len(env.pulls) == 1  # 16 needed, 15 already merged


def test_default_tier_is_next(env: FakeGitHub) -> None:
    env.search_totals = {"author:me": 3}  # base (2) reached, bronze needs 16
    result = runner.invoke(cli.app, ["run", "--badge", "pull-shark", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "bronze (16)" in result.output
    assert "would repeat this cycle 12 more time" in result.output  # 13 needed, 1 planned


def test_next_reports_nothing_to_do_when_all_tiers_done(env: FakeGitHub) -> None:
    env.search_totals = {"author:me": 2000}
    result = runner.invoke(cli.app, ["run", "--badge", "pull-shark", "--yes"])
    assert result.exit_code == 0, result.output
    assert "all tiers done" in result.output
    assert env.mutations() == []


def test_extra_merged_prs_is_added_to_search_count(env: FakeGitHub, monkeypatch: pytest.MonkeyPatch) -> None:
    env.search_totals = {"author:me": 16}
    monkeypatch.setenv("EXTRA_MERGED_PRS", "20")
    result = runner.invoke(cli.app, ["run", "--badge", "pull-shark", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "36" in result.output and "silver (128)" in result.output
    assert "would repeat this cycle 91 more time" in result.output  # 92 needed, 1 planned


@pytest.mark.parametrize("value", ["abc", "-5"])
def test_extra_merged_prs_must_be_non_negative_number(env: FakeGitHub, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("EXTRA_MERGED_PRS", value)
    result = runner.invoke(cli.app, ["run", "--badge", "pull-shark", "--dry-run"])
    assert result.exit_code == 1
    assert "EXTRA_MERGED_PRS" in result.output or "extra_merged_prs" in result.output


def test_missing_token_is_config_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    result = runner.invoke(cli.app, ["status"])
    assert result.exit_code == 1
    assert "GITHUB_TOKEN" in result.output


# ---------------------------------------------------------------------- discover picker

from datetime import datetime, timedelta, timezone  # noqa: E402

ANSWER_TEXT = "Here is a real, careful answer written by a person. " * 3


def _discussion(number: int) -> dict:
    return {
        "id": f"D_{number}", "number": number, "title": f"Question {number}",
        "url": f"https://github.com/org/proj/discussions/{number}",
        "body": "How do I do this?", "bodyText": "How do I do this?",
        "createdAt": (datetime.now(timezone.utc) - timedelta(days=number)).isoformat(),  # #1 newest, listed first
        "locked": False, "author": {"login": "asker"},
        "category": {"name": "Q&A", "isAnswerable": True}, "answer": None,
        "comments": {"totalCount": 0, "nodes": []},
    }


@pytest.fixture
def gb_env(env: FakeGitHub, monkeypatch: pytest.MonkeyPatch) -> dict:
    seen: dict = {"posted": []}
    threads = {1: _discussion(1), 2: _discussion(2)}

    def handler(query: str, variables: dict) -> dict:
        if "addDiscussionComment" in query:
            seen["posted"].append(variables)
            return {"addDiscussionComment": {"comment": {"id": "DC_1", "url": "https://github.com/org/proj/discussions/2#c"}}}
        if "discussion(number" in query:
            return {"repository": {"discussion": threads[variables["number"]]}}
        if "discussions(first" in query:
            return {"repository": {"nameWithOwner": "org/proj", "hasDiscussionsEnabled": True,
                                   "discussions": {"nodes": list(threads.values())}}}
        raise AssertionError(query)

    env.graphql_handler = handler
    monkeypatch.setattr(cli, "_edit", lambda template: ANSWER_TEXT + template)
    return seen


def test_discover_pick_answers_chosen_question(gb_env: dict) -> None:
    result = runner.invoke(cli.app, ["discover", "--repo", "org/proj", "--min-gap", "0"], input="2\ny\n")
    assert result.exit_code == 0, result.output
    assert "Posted:" in result.output
    assert gb_env["posted"] == [{"discussionId": "D_2", "body": ANSWER_TEXT.strip()}]


def test_discover_enter_skips(gb_env: dict) -> None:
    result = runner.invoke(cli.app, ["discover", "--repo", "org/proj"], input="\n")
    assert result.exit_code == 0, result.output
    assert "Skipped" in result.output
    assert gb_env["posted"] == []


def test_discover_bad_number_posts_nothing(gb_env: dict) -> None:
    result = runner.invoke(cli.app, ["discover", "--repo", "org/proj"], input="7\n")
    assert result.exit_code == 1
    assert "isn't a number from 1 to 2" in result.output
    assert gb_env["posted"] == []


def test_discover_pick_declined_at_confirm_posts_nothing(gb_env: dict) -> None:
    result = runner.invoke(cli.app, ["discover", "--repo", "org/proj"], input="1\nn\n")
    assert result.exit_code != 0
    assert gb_env["posted"] == []


def test_discover_no_pick_only_lists(gb_env: dict) -> None:
    result = runner.invoke(cli.app, ["discover", "--repo", "org/proj", "--no-pick"])
    assert result.exit_code == 0, result.output
    assert "runner answer <URL>" in result.output
    assert gb_env["posted"] == []


def test_discover_pick_dry_run_posts_nothing(gb_env: dict) -> None:
    result = runner.invoke(cli.app, ["discover", "--repo", "org/proj", "--dry-run"], input="1\ny\n")
    assert result.exit_code == 0, result.output
    assert "Dry run: nothing was posted" in result.output
    assert "Posted:" not in result.output
    assert gb_env["posted"] == []
