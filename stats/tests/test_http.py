import httpx
import pytest
import respx

from mystats.core.http import ApiClient, ApiError, GraphQLError, RateLimitError

BASE = "https://api.github.com"


@pytest.fixture
def client():
    sleeps: list[float] = []
    api = ApiClient(BASE, "token", sleep=sleeps.append, clock=lambda: 1000.0, max_retries=3)
    api.sleeps = sleeps
    yield api
    api.close()


@respx.mock
def test_paginate_follows_link_headers(client):
    route = respx.get(f"{BASE}/items").mock(
        side_effect=[
            httpx.Response(
                200, json=[1, 2], headers={"Link": f'<{BASE}/items?page=2>; rel="next"'}
            ),
            httpx.Response(200, json=[3]),
        ]
    )
    assert list(client.paginate("items", {"per_page": 2})) == [1, 2, 3]
    assert route.calls[0].request.url.params["per_page"] == "2"
    assert route.calls[1].request.url.params["page"] == "2"
    assert route.calls[0].request.headers["authorization"] == "Bearer token"


@respx.mock
def test_empty_page_yields_nothing(client):
    respx.get(f"{BASE}/items").mock(return_value=httpx.Response(200, json=[]))
    assert list(client.paginate("items")) == []


@respx.mock
def test_retries_server_errors_with_backoff(client):
    respx.get(f"{BASE}/x").mock(
        side_effect=[httpx.Response(502), httpx.Response(503), httpx.Response(200, json={"ok": 1})]
    )
    assert client.get_json("x") == {"ok": 1}
    assert client.sleeps == [2.0, 4.0]


@respx.mock
def test_retries_transport_errors(client):
    respx.get(f"{BASE}/x").mock(
        side_effect=[httpx.ConnectError("boom"), httpx.Response(200, json={"ok": 1})]
    )
    assert client.get_json("x") == {"ok": 1}


@respx.mock
def test_gives_up_after_max_retries(client):
    respx.get(f"{BASE}/x").mock(return_value=httpx.Response(503))
    with pytest.raises(ApiError) as error:
        client.get_json("x")
    assert error.value.status == 503
    assert len(client.sleeps) == 3


@respx.mock
def test_waits_for_primary_rate_limit_reset(client):
    limited = httpx.Response(
        403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1030"}
    )
    respx.get(f"{BASE}/x").mock(side_effect=[limited, httpx.Response(200, json=[])])
    assert client.get_json("x") == []
    assert client.sleeps == [31.0]


@respx.mock
def test_honours_retry_after_for_secondary_limits(client):
    respx.get(f"{BASE}/x").mock(
        side_effect=[
            httpx.Response(429, headers={"retry-after": "5"}),
            httpx.Response(200, json=[]),
        ]
    )
    client.get_json("x")
    assert client.sleeps == [5.0]


@respx.mock
def test_forbidden_without_rate_limit_is_not_retried(client):
    respx.get(f"{BASE}/x").mock(return_value=httpx.Response(403, json={"message": "nope"}))
    with pytest.raises(ApiError) as error:
        client.get_json("x")
    assert error.value.status == 403
    assert client.sleeps == []


@respx.mock
def test_not_found_raises(client):
    respx.get(f"{BASE}/x").mock(return_value=httpx.Response(404, json={"message": "Not Found"}))
    with pytest.raises(ApiError, match="Not Found"):
        client.get_json("x")


@respx.mock
def test_graphql_errors_raise(client):
    respx.post(f"{BASE}/graphql").mock(
        return_value=httpx.Response(200, json={"errors": [{"message": "bad field"}]})
    )
    with pytest.raises(GraphQLError, match="bad field"):
        client.graphql("query { x }")


@respx.mock
def test_graphql_cursor_pagination(client):
    def page(nodes, more, cursor=None):
        return httpx.Response(
            200,
            json={
                "data": {
                    "a": {
                        "b": {
                            "nodes": nodes,
                            "pageInfo": {"hasNextPage": more, "endCursor": cursor},
                        }
                    }
                }
            },
        )

    route = respx.post(f"{BASE}/graphql").mock(
        side_effect=[page([{"n": 1}], True, "c1"), page([{"n": 2}], False)]
    )
    nodes = list(client.graphql_paginate("query", {"login": "x"}, ["a", "b"]))
    assert nodes == [{"n": 1}, {"n": 2}]
    import json

    assert json.loads(route.calls[1].request.content)["variables"]["cursor"] == "c1"


@respx.mock
def test_graphql_missing_connection_is_empty(client):
    respx.post(f"{BASE}/graphql").mock(return_value=httpx.Response(200, json={"data": {"a": None}}))
    assert list(client.graphql_paginate("query", {}, ["a", "b"])) == []


SECONDARY_LIMIT = {"message": "You have exceeded a secondary rate limit."}


@respx.mock
def test_waits_for_secondary_rate_limit_without_retry_headers(client):
    limited = httpx.Response(403, headers={"x-ratelimit-remaining": "900"}, json=SECONDARY_LIMIT)
    respx.get(f"{BASE}/x").mock(side_effect=[limited, limited, httpx.Response(200, json=[])])
    assert client.get_json("x") == []
    assert client.sleeps == [60.0, 120.0]


@respx.mock
def test_persistent_rate_limit_raises_rate_limit_error(client):
    respx.get(f"{BASE}/x").mock(return_value=httpx.Response(403, json=SECONDARY_LIMIT))
    with pytest.raises(RateLimitError):
        client.get_json("x")


@respx.mock
def test_other_forbidden_responses_are_not_retried(client):
    respx.get(f"{BASE}/x").mock(
        return_value=httpx.Response(403, json={"message": "Resource not accessible"})
    )
    with pytest.raises(ApiError) as error:
        client.get_json("x")
    assert not isinstance(error.value, RateLimitError)
    assert client.sleeps == []
