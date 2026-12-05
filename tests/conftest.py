from __future__ import annotations

from pathlib import Path

import pytest

from achievement_runner.runners.base import RunnerContext
from achievement_runner.state import StateStore
from fakes import FakeGitHub


@pytest.fixture
def fake() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture
def store(tmp_path: Path) -> StateStore:
    return StateStore(tmp_path / "state.json", repo="me/sandbox")


@pytest.fixture
def ctx(fake: FakeGitHub, store: StateStore) -> RunnerContext:
    return RunnerContext(client=fake.client(), owner="me", repo="sandbox", store=store, delay=0)
