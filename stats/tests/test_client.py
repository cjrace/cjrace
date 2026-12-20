import httpx
import pytest
import respx

from mystats.client import BASE_URL, ApiError, Client, GraphQLError, RateLimitError

SECONDARY_LIMIT = {"message": "You have exceeded a secondary rate limit."}


@pytest.fixture
def sleeps() -> list[float]:
    return []


@pytest.fixture
def client(sleeps):
    with Client("token", sleep=sleeps.append, clock=lambda: 1000.0) as client:
        yield client


@pytest.fixture
def route():
    with respx.mock:
        yield respx.get(f"{BASE_URL}/x")


def test_paginate_follows_link_headers(client, route):
    route.side_effect = [
        httpx.Response(200, json=[1, 2], headers={"Link": f'<{BASE_URL}/x?page=2>; rel="next"'}),
        httpx.Response(200, json=[3]),
    ]
    assert list(client.paginate("/x", {"author": "me"})) == [1, 2, 3]
    first, second = (call.request for call in route.calls)
    assert dict(first.url.params) == {"per_page": "100", "author": "me"}
    assert dict(second.url.params) == {"page": "2"}
    assert first.headers["authorization"] == "Bearer token"


def test_retries_server_and_connection_errors_with_backoff(client, route, sleeps):
    route.side_effect = [
        httpx.Response(502),
        httpx.ConnectError("boom"),
        httpx.Response(200, json={"ok": 1}),
    ]
    assert client.get("/x") == {"ok": 1}
    assert sleeps == [2.0, 4.0]


def test_gives_up_on_persistent_server_errors(client, route, sleeps):
    route.return_value = httpx.Response(503)
    with pytest.raises(ApiError) as error:
        client.get("/x")
    assert error.value.status == 503
    assert len(sleeps) == 4


@pytest.mark.parametrize(
    ("limited", "wait"),
    [
        (
            httpx.Response(
                403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1030"}
            ),
            31.0,
        ),
        (httpx.Response(429, headers={"retry-after": "5"}), 5.0),
        (httpx.Response(403, headers={"x-ratelimit-remaining": "9"}, json=SECONDARY_LIMIT), 60.0),
    ],
)
def test_waits_out_rate_limits(client, route, sleeps, limited, wait):
    route.side_effect = [limited, httpx.Response(200, json=[])]
    assert client.get("/x") == []
    assert sleeps == [wait]


def test_persistent_rate_limit_is_not_an_ordinary_api_error(client, route, sleeps):
    route.return_value = httpx.Response(403, json=SECONDARY_LIMIT)
    with pytest.raises(RateLimitError):
        client.get("/x")
    assert sleeps == [60.0, 120.0, 240.0, 480.0]


@pytest.mark.parametrize("status", [403, 404])
def test_unreadable_resources_fail_at_once_without_naming_the_url(client, route, sleeps, status):
    route.return_value = httpx.Response(status, json={"message": "Not accessible"})
    with pytest.raises(ApiError) as error:
        client.get("/x")
    assert str(error.value) == f"the GitHub API returned HTTP {status}"
    assert sleeps == []


@respx.mock
def test_graphql_errors_raise(client):
    respx.post(f"{BASE_URL}/graphql").mock(
        return_value=httpx.Response(200, json={"errors": [{"message": "bad field"}]})
    )
    with pytest.raises(GraphQLError, match="bad field"):
        client.graphql("query { x }", {})


@respx.mock
def test_waits_out_a_graphql_rate_limit_reported_as_success(client, sleeps):
    limited = httpx.Response(
        200,
        headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1030"},
        json={"errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]},
    )
    respx.post(f"{BASE_URL}/graphql").mock(
        side_effect=[limited, httpx.Response(200, json={"data": {"x": 1}})]
    )
    assert client.graphql("query { x }", {}) == {"x": 1}
    assert sleeps == [31.0]
