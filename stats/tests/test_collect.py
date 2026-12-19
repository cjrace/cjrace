import json
from datetime import UTC, datetime

import httpx
import pytest
import respx

from mystats.core.cache import ResponseCache
from mystats.core.config import Settings
from mystats.core.http import ApiClient, RateLimitError
from mystats.sources.github.api import GitHubApi
from mystats.sources.github.collect import collect, year_windows

BASE = "https://api.github.com"
NOW = datetime(2026, 1, 10, tzinfo=UTC)
OWN = {"nameWithOwner": "cjrace/pkg", "owner": {"__typename": "User", "login": "cjrace"}}
PRIVATE = {
    "nameWithOwner": "acme/private-thing",
    "isPrivate": True,
    "owner": {"__typename": "Organization", "login": "acme"},
}


def graphql_handler(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    query, variables = body["query"], body["variables"]
    year = variables.get("from", "")[:4]
    if "createdAt } }" in query:
        return httpx.Response(200, json={"data": {"user": {"createdAt": "2025-11-01T09:00:00Z"}}})
    collection: dict = {}
    if "contributionCalendar" in query:
        day = "2025-12-01" if year == "2025" else "2026-01-02"
        collection = {
            "restrictedContributionsCount": 3 if year == "2025" else 0,
            "contributionCalendar": {
                "weeks": [{"contributionDays": [{"date": day, "contributionCount": 4}]}]
            },
            "commitContributionsByRepository": [
                {"repository": OWN, "contributions": {"totalCount": 2}},
                {"repository": PRIVATE, "contributions": {"totalCount": 1}},
            ]
            if year == "2025"
            else [],
        }
    elif "pullRequestContributions" in query:
        nodes = []
        if year == "2025":
            nodes = [
                {
                    "pullRequest": {
                        "number": 1,
                        "createdAt": "2025-12-01T10:00:00Z",
                        "mergedAt": "2025-12-02T10:00:00Z",
                        "mergeCommit": {"oid": "squash1"},
                        "repository": OWN,
                    }
                }
            ]
        collection = {
            "pullRequestContributions": {
                "nodes": nodes,
                "pageInfo": {"hasNextPage": False, "endCursor": None},
            }
        }
    elif "pullRequestReviewContributions" in query:
        collection = {
            "pullRequestReviewContributions": {
                "nodes": [],
                "pageInfo": {"hasNextPage": False, "endCursor": None},
            }
        }
    return httpx.Response(200, json={"data": {"user": {"contributionsCollection": collection}}})


def commit(sha: str, date: str, parents: int = 1) -> dict:
    return {"sha": sha, "commit": {"author": {"date": date}}, "parents": [{}] * parents}


def mock_github(router: respx.Router) -> dict[str, respx.Route]:
    router.post(f"{BASE}/graphql").mock(side_effect=graphql_handler)
    router.get(f"{BASE}/repos/cjrace/pkg/commits").mock(
        return_value=httpx.Response(
            200,
            json=[
                commit("direct1", "2025-11-20T09:00:00Z"),
                commit("merge1", "2025-11-21T09:00:00Z", parents=2),
                commit("squash1", "2025-12-02T10:00:00Z"),
            ],
        )
    )
    router.get(f"{BASE}/repos/acme/private-thing/commits").mock(
        return_value=httpx.Response(404, json={"message": "Not Found"})
    )
    details = {
        name: router.get(f"{BASE}/repos/cjrace/pkg/commits/{name}").mock(
            return_value=httpx.Response(
                200, json={"files": [{"filename": "R/a.R", "additions": 5, "deletions": 1}]}
            )
        )
        for name in ("direct1", "squash1")
    }
    details["files"] = router.get(f"{BASE}/repos/cjrace/pkg/pulls/1/files").mock(
        return_value=httpx.Response(
            200, json=[{"filename": "R/b.R", "additions": 10, "deletions": 2}]
        )
    )
    router.get(f"{BASE}/repos/cjrace/pkg/pulls/1/commits").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "sha": "branch1",
                    "commit": {"author": {"date": "2025-12-01T09:00:00Z"}},
                    "author": {"login": "cjrace"},
                }
            ],
        )
    )
    return details


def run(cache_dir, window=None) -> tuple:
    settings = Settings(token="t")
    with ApiClient(BASE, "t", sleep=lambda _: None) as client:
        api = GitHubApi(client, "cjrace", ResponseCache(cache_dir))
        return collect(api, settings, now=NOW, window=window), api


def test_year_windows_split_on_calendar_years():
    windows = year_windows(datetime(2024, 6, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC))
    assert [(s.date().isoformat(), e.date().isoformat()) for s, e in windows] == [
        ("2024-06-01", "2024-12-31"),
        ("2025-01-01", "2025-12-31"),
        ("2026-01-01", "2026-02-01"),
    ]


def test_collect_end_to_end(tmp_path):
    with respx.mock(assert_all_called=False) as router:
        mock_github(router)
        snapshot, _ = run(tmp_path)

    assert [d.date.isoformat() for d in snapshot.calendar] == ["2025-12-01", "2026-01-02"]
    assert snapshot.restricted_contributions == {2025: 3}
    assert {c.sha for c in snapshot.commits} == {"direct1", "squash1"}  # merge commit skipped
    assert snapshot.commits[0].files[0].filename == "R/a.R"
    pr = snapshot.pull_requests[0]
    assert pr.files[0].filename == "R/b.R"
    assert pr.commits[0].sha == "branch1"
    assert snapshot.repositories["acme/private-thing"].owner_type == "org"
    assert snapshot.coverage.counts["inaccessible_repositories"] == 1
    assert snapshot.coverage.complete is False


def test_second_run_uses_cache(tmp_path):
    with respx.mock(assert_all_called=False) as router:
        details = mock_github(router)
        first, _ = run(tmp_path)
        calls = {name: route.call_count for name, route in details.items()}
        second, api = run(tmp_path)
        assert {name: route.call_count for name, route in details.items()} == calls
    assert api.cache.hits >= 3
    assert first.model_dump(exclude={"coverage"}) == second.model_dump(exclude={"coverage"})


def test_disabled_cache_still_works(tmp_path):
    with respx.mock(assert_all_called=False) as router:
        mock_github(router)
        snapshot, api = run(None)
    assert api.cache.hits == 0
    assert len(snapshot.commits) == 2


@pytest.mark.parametrize(
    "path",
    ["commits", "commits/direct1", "pulls/1/files"],
)
def test_persistent_rate_limit_fails_the_run(path):
    """A rate limit must never be mistaken for a repository we cannot read."""
    with respx.mock(assert_all_called=False) as router:
        mock_github(router)
        router.get(f"{BASE}/repos/cjrace/pkg/{path}").mock(
            return_value=httpx.Response(
                403, json={"message": "You have exceeded a secondary rate limit."}
            )
        )
        with pytest.raises(RateLimitError):
            run(None)
