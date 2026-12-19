"""Settings loaded from an optional ``mystats.toml`` and environment variables."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

from pydantic import BaseModel, Field

DEFAULT_CONFIG = Path("mystats.toml")

# Presentation and training repositories excluded from the old README cards.
DEFAULT_EXCLUDED_REPOS = (
    "cjrace/20200914-rap-champions-presentation",
    "cjrace/introduction-to-rap-2",
    "cjrace/introduction-to-rap",
    "cjrace/dc2021-standardising-open-data",
    "dfe-analytical-services/stats-production-guidance-copy",
)


class Settings(BaseModel):
    username: str = "cjrace"
    display_name: str = "Cam Race"
    timezone: str = "Europe/London"
    excluded_repos: tuple[str, ...] = DEFAULT_EXCLUDED_REPOS
    cache_dir: Path = Path(".cache/mystats")
    api_url: str = "https://api.github.com"
    token: str | None = Field(default=None, repr=False)
    denylist: tuple[str, ...] = ()
    top_languages: int = 10

    def is_excluded(self, name_with_owner: str) -> bool:
        target = name_with_owner.lower()
        for repo in self.excluded_repos:
            full = repo if "/" in repo else f"{self.username}/{repo}"
            if full.lower() == target:
                return True
        return False

    @classmethod
    def load(cls, path: Path | None = None, **overrides: object) -> Settings:
        """Combine defaults, ``[github]`` in the TOML file, environment and overrides.

        Environment variables: ``GITHUB_TOKEN``, ``MYSTATS_USERNAME``,
        ``MYSTATS_CACHE_DIR`` and ``MYSTATS_DENYLIST`` (comma separated).
        """
        values: dict[str, object] = {}
        config_path = path or DEFAULT_CONFIG
        if config_path.exists():
            with config_path.open("rb") as fh:
                values.update(tomllib.load(fh).get("github", {}))

        env = os.environ
        if env.get("GITHUB_TOKEN"):
            values["token"] = env["GITHUB_TOKEN"]
        if env.get("MYSTATS_USERNAME"):
            values["username"] = env["MYSTATS_USERNAME"]
        if env.get("MYSTATS_CACHE_DIR"):
            values["cache_dir"] = env["MYSTATS_CACHE_DIR"]
        if env.get("MYSTATS_DENYLIST"):
            values["denylist"] = tuple(
                s.strip() for s in env["MYSTATS_DENYLIST"].split(",") if s.strip()
            )

        values.update({k: v for k, v in overrides.items() if v is not None})
        return cls.model_validate(values)
