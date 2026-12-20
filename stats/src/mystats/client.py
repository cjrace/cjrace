"""GitHub API client: retries, rate limits and pagination."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx

BASE_URL = "https://api.github.com"
RETRY_STATUSES = {500, 502, 503, 504}
MAX_RETRIES = 4
MAX_RATE_LIMIT_WAIT = 3600.0


class ApiError(Exception):
    """A request failed. The message never includes the URL, which can name a private repository."""

    def __init__(self, status: int) -> None:
        super().__init__(f"the GitHub API returned HTTP {status}")
        self.status = status


class RateLimitError(Exception):
    """Still rate limited after waiting. Never means the resource is unreadable."""


class GraphQLError(Exception):
    """GraphQL returned errors in the response body."""


def _graphql_rate_limited(response: httpx.Response) -> bool:
    """GraphQL can report a used up limit as an error in a successful response."""
    if response.status_code != 200 or response.request.url.path != "/graphql":
        return False
    errors = response.json().get("errors") or []
    return any(e.get("type") in ("RATE_LIMITED", "RATE_LIMIT") for e in errors)


class Client:
    def __init__(
        self,
        token: str,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._client = httpx.Client(
            base_url=BASE_URL,
            timeout=30.0,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "User-Agent": "mystats",
            },
        )
        self._sleep = sleep
        self._clock = clock

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *exc: object) -> None:
        self._client.close()

    def _rate_limit_wait(self, response: httpx.Response, attempt: int) -> float | None:
        """Seconds to wait before retrying, or None if this is not a rate limit."""
        graphql_limited = _graphql_rate_limited(response)
        if response.status_code not in (403, 429) and not graphql_limited:
            return None
        headers = response.headers
        if "retry-after" in headers:
            return max(float(headers["retry-after"]), 1.0)
        if headers.get("x-ratelimit-remaining") == "0" and "x-ratelimit-reset" in headers:
            return max(float(headers["x-ratelimit-reset"]) - self._clock(), 0.0) + 1.0
        # A secondary limit can arrive with neither header; GitHub asks for at
        # least a minute, increasing each time.
        if graphql_limited or response.status_code == 429 or "rate limit" in response.text.lower():
            return 60.0 * 2**attempt
        return None

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        attempt = 0
        while True:
            last_attempt = attempt >= MAX_RETRIES
            wait = 2.0 * 2**attempt
            try:
                response = self._client.request(method, url, **kwargs)
            except httpx.TransportError:
                if last_attempt:
                    raise
            else:
                limited = self._rate_limit_wait(response, attempt)
                if limited is not None:
                    if last_attempt or limited > MAX_RATE_LIMIT_WAIT:
                        raise RateLimitError("still rate limited by GitHub; try again later")
                    wait = limited
                elif response.status_code not in RETRY_STATUSES or last_attempt:
                    if response.status_code >= 400:
                        raise ApiError(response.status_code)
                    return response
            self._sleep(wait)
            attempt += 1

    def get(self, url: str) -> Any:
        return self.request("GET", url).json()

    def paginate(self, url: str, params: dict[str, Any] | None = None) -> Iterator[Any]:
        """Yield items from a REST list, following ``Link: rel=next``."""
        next_url: str | None = url
        next_params = {"per_page": 100, **(params or {})}
        while next_url:
            # The next link already carries the query string.
            response = self.request("GET", next_url, params=next_params)
            yield from response.json()
            next_url = response.links.get("next", {}).get("url")
            next_params = None

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        body = self.request(
            "POST", "/graphql", json={"query": query, "variables": variables}
        ).json()
        if body.get("errors"):
            raise GraphQLError("; ".join(e.get("message", "unknown") for e in body["errors"]))
        return body["data"]
