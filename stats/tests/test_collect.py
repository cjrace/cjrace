import json
from datetime import UTC, date, datetime

import httpx
import pytest
import respx

from mystats.client import Client, RateLimitError
from mystats.collect import RESTRICTED_NOTE, UNREADABLE_NOTE, collect, year_windows
from mystats.models import DetailWindow

BASE = "https://api.github.com"
NOW = datetime(2026, 1, 10, tzinfo=UTC)
OWN = {"nameWithOwner": "cjrace/pkg", "owner": {"__typename": "User", "login": "cjrace"}}
PRIVATE = {
    "nameWithOwner": "acme/private-thing",
    "owner": {"__typename": "Organization", "login": "acme"},
}


def graphql_handler(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    query, variables = body["query"], body["variables"]
    year = variables.get("from", "")[:4]
    if "createdAt } }" in query:
        return httpx.Response(200, json={"data": {"user": {"createdAt": "2025-11-01T09:00:00Z"}}})
    if "search(" in query:
        page = {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}
        return httpx.Response(200, json={"data": {"search": page}})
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
    router.get(f"{BASE}/user/repos").mock(return_value=httpx.Response(200, json=[]))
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


def run(window=DetailWindow()):  # noqa: B008
    with Client("t", sleep=lambda _: None) as client:
        return collect(client, window, now=NOW)


def test_year_windows_split_on_calendar_years():
    windows = year_windows(datetime(2024, 6, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC))
    assert [(s.date().isoformat(), e.date().isoformat()) for s, e in windows] == [
        ("2024-06-01", "2024-12-31"),
        ("2025-01-01", "2025-12-31"),
        ("2026-01-01", "2026-02-01"),
    ]


def test_collect_end_to_end():
    with respx.mock(assert_all_called=False) as router:
        mock_github(router)
        snapshot = run()

    assert snapshot.calendar == {date(2025, 12, 1): 4, date(2026, 1, 2): 4}
    assert snapshot.restricted_contributions == {2025: 3}
    assert {c.sha for c in snapshot.commits} == {"direct1", "squash1"}  # merge commit skipped
    assert snapshot.commits[0].files[0].filename == "R/a.R"
    pr = snapshot.pull_requests[0]
    assert pr.files[0].filename == "R/b.R"
    assert pr.commits[0].sha == "branch1"
    assert snapshot.repositories == {"acme/private-thing": "org", "cjrace/pkg": "own"}
    assert snapshot.notes == [UNREADABLE_NOTE, RESTRICTED_NOTE]


def test_old_detail_is_listed_but_not_read():
    since = datetime(2026, 1, 1, tzinfo=UTC)
    with respx.mock(assert_all_called=False) as router:
        details = mock_github(router)
        snapshot = run(DetailWindow(files_since=since, pr_commits_since=since))
        assert all(route.call_count == 0 for route in details.values())
    assert len(snapshot.commits) == 2
    assert len(snapshot.pull_requests) == 1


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
            run()


def test_pull_requests_and_reviews_are_read_from_every_page():
    """Two pages of each, where the first also has an entry that can't be seen."""
    cursors = []

    def two_pages(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "cursor" not in body["variables"] or "search" in body["variables"]:
            return graphql_handler(request)
        cursor = body["variables"]["cursor"]
        cursors.append(cursor)
        number = 2 if cursor else 1
        pr = {
            "number": number,
            "createdAt": f"2026-01-0{number}T10:00:00Z",
            "mergedAt": None,
            "mergeCommit": None,
            "repository": OWN,
        }
        page = {
            "nodes": [{"occurredAt": pr["createdAt"], "pullRequest": pr}]
            + ([] if cursor else [None, {"pullRequest": None}]),
            "pageInfo": {"hasNextPage": not cursor, "endCursor": None if cursor else "page2"},
        }
        kinds = ("pullRequestContributions", "pullRequestReviewContributions")
        collection = {kind: page for kind in kinds if f"{kind}(" in body["query"]}
        return httpx.Response(200, json={"data": {"user": {"contributionsCollection": collection}}})

    with respx.mock(assert_all_called=False) as router:
        mock_github(router)
        router.post(f"{BASE}/graphql").mock(side_effect=two_pages)
        snapshot = run()
    years = 2
    assert cursors == [None, "page2"] * 2 * years
    assert [pr.number for pr in snapshot.pull_requests] == [1, 2] * years
    assert [review.submitted_at.day for review in snapshot.reviews] == [1, 2] * years


def private_pull_request(number: int, repo: dict, reviewed: str | None = None) -> dict:
    return {
        "number": number,
        "createdAt": "2025-12-05T10:00:00Z",
        "mergedAt": "2025-12-06T10:00:00Z",
        "mergeCommit": None,
        "repository": repo,
        "reviews": {"nodes": [{"submittedAt": reviewed}] if reviewed else []},
    }


@pytest.fixture
def hidden_work():
    """Private work that GitHub counts but leaves out of its contribution lists."""
    hidden = {"nameWithOwner": "cjrace/hidden", "owner": {"__typename": "User"}}
    team = {"nameWithOwner": "acme/team", "owner": {"__typename": "Organization"}}
    searches = []
    pages = {
        ("is:pr is:private author:cjrace", None): [private_pull_request(7, hidden)],
        # GitHub's own list already includes work in this repository.
        ("is:pr is:private author:cjrace", "page2"): [private_pull_request(1, OWN)],
        ("is:pr is:private reviewed-by:cjrace -author:cjrace", None): [
            private_pull_request(8, team, reviewed="2025-12-07T10:00:00Z")
        ],
        ("is:pr is:private reviewed-by:cjrace -author:cjrace", "page2"): [
            private_pull_request(1, OWN, reviewed="2025-12-07T10:00:00Z")
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        variables = json.loads(request.content)["variables"]
        if "search" not in variables:
            return graphql_handler(request)
        search, cursor = variables["search"], variables["cursor"]
        searches.append((search, cursor))
        page = {
            "nodes": pages[search, cursor],
            "pageInfo": {"hasNextPage": not cursor, "endCursor": None if cursor else "page2"},
        }
        return httpx.Response(200, json={"data": {"search": page}})

    with respx.mock(assert_all_called=False) as router:
        mock_github(router)
        router.post(f"{BASE}/graphql").mock(side_effect=handler)
        repos = router.get(f"{BASE}/user/repos").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {"full_name": "cjrace/hidden", "owner": {"type": "User"}},
                    {"full_name": "cjrace/empty", "owner": {"type": "User"}},
                ],
            )
        )
        router.get(f"{BASE}/repos/acme/private-thing/commits").respond(json=[])
        router.get(f"{BASE}/repos/acme/team/commits").respond(json=[])
        router.get(f"{BASE}/repos/cjrace/empty/commits").respond(409)
        router.get(f"{BASE}/repos/cjrace/hidden/commits").respond(
            json=[commit("secret1", "2025-12-04T09:00:00Z")]
        )
        router.get(f"{BASE}/repos/cjrace/hidden/commits/secret1").respond(
            json={"files": [{"filename": "a.py", "additions": 3, "deletions": 0}]}
        )
        router.get(f"{BASE}/repos/cjrace/hidden/pulls/7/commits").respond(json=[])
        router.get(f"{BASE}/repos/cjrace/hidden/pulls/7/files").respond(json=[])
        yield router
        assert dict(repos.calls.last.request.url.params)["visibility"] == "private"
        assert searches == list(pages)


def test_private_work_is_found_even_when_github_does_not_list_it(hidden_work):
    snapshot = run()
    assert snapshot.repositories["cjrace/hidden"] == "own"
    assert snapshot.repositories["acme/team"] == "org"
    found = next(c for c in snapshot.commits if c.repo == "cjrace/hidden")
    assert found.files[0].filename == "a.py"
    assert sorted((pr.repo, pr.number) for pr in snapshot.pull_requests) == [
        ("cjrace/hidden", 7),
        ("cjrace/pkg", 1),
    ]
    assert [review.repo for review in snapshot.reviews] == ["acme/team"]
    # GitHub counted three private contributions, and all three were found.
    assert snapshot.restricted_contributions == {}
    assert snapshot.notes == []  # an empty repository is not a problem


@pytest.mark.parametrize("path", ["commits/secret1", "pulls/7/commits", "pulls/7/files"])
def test_detail_that_cannot_be_read_is_reported_without_names(hidden_work, path):
    hidden_work.get(f"{BASE}/repos/cjrace/hidden/{path}").respond(403)
    snapshot = run()
    assert snapshot.notes == [UNREADABLE_NOTE]
    assert "hidden" not in UNREADABLE_NOTE
