from __future__ import annotations

import json
from pathlib import Path

import pytest

from achievement_runner.config import ConfigError, load_settings
from achievement_runner.state import StateStore, reconcile, refresh_galaxy_answers, remote_counts
from achievement_runner.tiers import Badge, Tier, highest_tier, next_tier, target_for
from fakes import FakeGitHub


def test_state_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    store = StateStore(path, repo="me/sandbox")
    store.increment(Badge.PULL_SHARK)
    store.increment(Badge.PULL_SHARK)
    again = StateStore(path, repo="me/sandbox")
    assert again.state.count(Badge.PULL_SHARK) == 2
    assert json.loads(path.read_text())["repo"] == "me/sandbox"
    assert not (tmp_path / "state.json.tmp").exists()


def test_different_repo_resets_runner_counts_but_keeps_answers(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    store = StateStore(path, repo="me/sandbox")
    store.increment(Badge.PAIR)
    store.record_answer("DC_1", "https://github.com/a/b/discussions/1")
    other = StateStore(path, repo="me/other")
    assert other.state.count(Badge.PAIR) == 0
    assert len(other.state.galaxy_brain.answers) == 1


def test_reconcile_only_raises_counts(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "s.json", repo="me/sandbox")
    store.state.counts["pair"] = 5
    reconcile(store, {"pair": 3, "pull-shark": 7, "quickdraw": 1})
    assert store.state.count(Badge.PAIR) == 5
    assert store.state.count(Badge.PULL_SHARK) == 7


def test_remote_counts_queries(fake: FakeGitHub) -> None:
    fake.search_totals = {"author:me": 40, '"[pull-shark]"': 12, '"[pair]"': 3, '"[quickdraw]"': 1}
    counts = remote_counts(fake.client(), "me", "sandbox")
    assert counts == {"merged_prs_total": 40, "pull-shark": 12, "pair": 3, "quickdraw": 1}


def test_refresh_galaxy_answers(fake: FakeGitHub, tmp_path: Path) -> None:
    store = StateStore(tmp_path / "s.json")
    store.record_answer("DC_1", "u1")
    store.record_answer("DC_2", "u2")
    fake.graphql_handler = lambda q, v: {"nodes": [{"id": "DC_1", "isAnswer": True}, {"id": "DC_2", "isAnswer": False}]}
    assert refresh_galaxy_answers(fake.client(), store) == (1, 1)


def test_tiers() -> None:
    assert target_for(Badge.PULL_SHARK, Tier.GOLD) == 1024
    assert target_for(Badge.QUICKDRAW, Tier.GOLD) == 1
    assert target_for(Badge.GALAXY_BRAIN, Tier.GOLD) == 32
    assert next_tier(Badge.PAIR, 10) == (Tier.SILVER, 24)
    assert next_tier(Badge.PAIR, 48) is None
    assert highest_tier(Badge.PULL_SHARK, 1) is None
    assert highest_tier(Badge.PULL_SHARK, 16) is Tier.BRONZE


def test_settings_require_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    with pytest.raises(ConfigError, match="GITHUB_TOKEN"):
        load_settings(env_file=None)


def test_settings_reject_bad_coauthor_email(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("COAUTHOR_EMAIL", "not-an-email")
    with pytest.raises(ConfigError, match="COAUTHOR_EMAIL"):
        load_settings(env_file=None)


def test_settings_blank_values_are_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_supersecret")
    monkeypatch.setenv("TARGET_OWNER", "  ")
    monkeypatch.delenv("COAUTHOR_EMAIL", raising=False)
    settings = load_settings(env_file=None)
    assert settings.target_owner is None
    with pytest.raises(ConfigError):
        settings.require_target()
    assert "supersecret" not in repr(settings)
