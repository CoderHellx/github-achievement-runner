"""Settings loaded from the environment / .env (SPEC.md section 4)."""

from __future__ import annotations

import os
import re
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field, SecretStr, field_validator

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ConfigError(Exception):
    """Missing or invalid configuration."""


class Settings(BaseModel):
    github_token: SecretStr
    target_owner: str | None = None
    target_repo: str | None = None
    coauthor_name: str | None = None
    coauthor_email: str | None = None
    state_file: Path = Field(default=Path("state.json"))
    # Merged PRs GitHub search can't see (private repos the token can't read, deleted repos).
    extra_merged_prs: int = Field(default=0, ge=0)

    @field_validator("target_owner", "target_repo", "coauthor_name", "coauthor_email", mode="before")
    @classmethod
    def _blank_is_none(cls, v: object) -> object:
        if isinstance(v, str) and not v.strip():
            return None
        return v.strip() if isinstance(v, str) else v

    @field_validator("coauthor_email")
    @classmethod
    def _check_email(cls, v: str | None) -> str | None:
        if v is not None and not _EMAIL_RE.match(v):
            raise ValueError("COAUTHOR_EMAIL does not look like an email address")
        return v

    # ---- helpers -------------------------------------------------------

    def require_target(self) -> tuple[str, str]:
        if not self.target_owner or not self.target_repo:
            raise ConfigError("TARGET_OWNER and TARGET_REPO must be set for this command.")
        return self.target_owner, self.target_repo

    def require_coauthor(self) -> tuple[str, str]:
        if not self.coauthor_name or not self.coauthor_email:
            raise ConfigError("COAUTHOR_NAME and COAUTHOR_EMAIL must be set for the pair badge.")
        return self.coauthor_name, self.coauthor_email

    @property
    def coauthor_is_noreply(self) -> bool:
        return bool(self.coauthor_email and self.coauthor_email.lower().endswith("@users.noreply.github.com"))


def load_settings(env_file: str | os.PathLike[str] | None = ".env") -> Settings:
    if env_file and Path(env_file).exists():
        load_dotenv(env_file, override=False)
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise ConfigError("GITHUB_TOKEN is not set. Copy .env.example to .env and add a token.")
    try:
        return Settings(
            github_token=SecretStr(token),
            target_owner=os.environ.get("TARGET_OWNER"),
            target_repo=os.environ.get("TARGET_REPO"),
            coauthor_name=os.environ.get("COAUTHOR_NAME"),
            coauthor_email=os.environ.get("COAUTHOR_EMAIL"),
            state_file=Path(os.environ.get("RUNNER_STATE_FILE") or "state.json"),
            extra_merged_prs=_int_env("EXTRA_MERGED_PRS"),
        )
    except ValueError as exc:  # pydantic ValidationError subclasses ValueError
        raise ConfigError(str(exc)) from exc


def _int_env(name: str) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return 0
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a whole number, got {raw!r}") from None
