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
