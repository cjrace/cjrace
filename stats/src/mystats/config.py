"""Whose profile this is, and what to leave out."""

from zoneinfo import ZoneInfo

USERNAME = "cjrace"
DISPLAY_NAME = "Cam Race"
TIMEZONE = ZoneInfo("Europe/London")
TOP_LANGUAGES = 10

# Presentation and training repositories: counted as activity, but not in languages.
EXCLUDED_REPOS = {
    "cjrace/20200914-rap-champions-presentation",
    "cjrace/introduction-to-rap-2",
    "cjrace/introduction-to-rap",
    "cjrace/dc2021-standardising-open-data",
    "dfe-analytical-services/stats-production-guidance-copy",
}


def is_excluded(repo: str) -> bool:
    return repo.lower() in EXCLUDED_REPOS
