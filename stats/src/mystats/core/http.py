"""HTTP client with retries, rate-limit handling and pagination.

Every source module builds on :class:`ApiClient` so that retry and rate-limit
behaviour is consistent across integrations.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx

RETRY_STATUSES = {500, 502, 503, 504}
MAX_RATE_LIMIT_WAIT = 3600.0


class ApiError(Exception):
    """A request failed with a status the caller needs to handle."""

    def __init__(self, status: int, url: str, message: str = "") -> None:
        super().__init__(f"{status} for {url}: {message}".strip())
        self.status = status
        self.url = url


class RateLimitError(ApiError):
    """Still rate limited after waiting. Never means the resource is unreadable."""


class GraphQLError(ApiError):
    """GraphQL returned errors in the response body."""


class ApiClient:
    """Thin wrapper around :class:`httpx.Client`.

    Handles authentication, retries on transient failures, GitHub-style primary
    rate limits (``x-ratelimit-remaining``/``x-ratelimit-reset``) and secondary
    rate limits (``retry-after``), and both REST ``Link`` and GraphQL cursor
    pagination.
    """

    def __init__(
        self,
        base_url: str,
        token: str | None = None,
        *,
        client: httpx.Client | None = None,
        max_retries: int = 4,
        backoff: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        user_agent: str = "mystats",
    ) -> None:
        headers = {"User-Agent": user_agent, "Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=30.0)
        self._headers = headers
        self.max_retries = max_retries
        self.backoff = backoff
        self._sleep = sleep
        self._clock = clock

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> ApiClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _url(self, url: str) -> str:
        return url if url.startswith("http") else f"{self.base_url}/{url.lstrip('/')}"

    def _rate_limit_wait(self, response: httpx.Response, attempt: int) -> float | None:
        """Seconds to wait before retrying, or None if this is not a rate limit."""
        if response.status_code not in (403, 429):
            return None
        retry_after = response.headers.get("retry-after")
        if retry_after is not None:
            try:
                return max(float(retry_after), 1.0)
            except ValueError:
                return 60.0
        if response.headers.get("x-ratelimit-remaining") == "0":
            reset = response.headers.get("x-ratelimit-reset")
            if reset is not None:
                return max(float(reset) - self._clock(), 0.0) + 1.0
            return 60.0
        if response.status_code == 429:
            return 60.0
        # A secondary limit can arrive with neither header; GitHub asks for at
        # least a minute, increasing each time.
        if "rate limit" in _message(response).lower():
            return 60.0 * 2**attempt
        return None

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        full_url = self._url(url)
        headers = {**self._headers, **kwargs.pop("headers", {})}
        attempt = 0
        while True:
            try:
                response = self._client.request(method, full_url, headers=headers, **kwargs)
            except httpx.TransportError:
                if attempt >= self.max_retries:
                    raise
                self._sleep(self.backoff * 2**attempt)
                attempt += 1
                continue

            wait = self._rate_limit_wait(response, attempt)
            if wait is not None:
                if wait > MAX_RATE_LIMIT_WAIT or attempt >= self.max_retries:
                    raise RateLimitError(response.status_code, full_url, "rate limit exceeded")
                self._sleep(wait)
                attempt += 1
                continue

            if response.status_code in RETRY_STATUSES and attempt < self.max_retries:
                self._sleep(self.backoff * 2**attempt)
                attempt += 1
                continue

            return response

    def get(self, url: str, params: dict[str, Any] | None = None) -> httpx.Response:
        response = self.request("GET", url, params=params)
        if response.status_code >= 400:
            raise ApiError(response.status_code, str(response.request.url), _message(response))
        return response

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        return self.get(url, params).json()

    def paginate(self, url: str, params: dict[str, Any] | None = None) -> Iterator[Any]:
        """Yield items from a REST list endpoint, following ``Link: rel=next``."""
        next_url: str | None = url
        next_params = params
        while next_url:
            response = self.get(next_url, next_params)
            payload = response.json()
            if isinstance(payload, list):
                yield from payload
            elif payload:
                yield payload
            next_url = response.links.get("next", {}).get("url")
            next_params = None  # the next link already carries the query string

    def graphql(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        response = self.request(
            "POST", "graphql", json={"query": query, "variables": variables or {}}
        )
        if response.status_code >= 400:
            raise ApiError(response.status_code, str(response.request.url), _message(response))
        body = response.json()
        if body.get("errors"):
            messages = "; ".join(e.get("message", "unknown error") for e in body["errors"])
            raise GraphQLError(200, str(response.request.url), messages)
        return body.get("data") or {}

    def graphql_paginate(
        self, query: str, variables: dict[str, Any], path: list[str]
    ) -> Iterator[dict[str, Any]]:
        """Yield nodes from a GraphQL connection.

        ``path`` locates the connection in the response, and the query must take a
        ``$cursor: String`` variable and select ``pageInfo { hasNextPage endCursor }``.
        """
        cursor: str | None = None
        while True:
            data = self.graphql(query, {**variables, "cursor": cursor})
            connection: Any = data
            for key in path:
                connection = (connection or {}).get(key)
            if not connection:
                return
            yield from connection.get("nodes") or []
            page = connection.get("pageInfo") or {}
            if not page.get("hasNextPage"):
                return
            cursor = page.get("endCursor")


def _message(response: httpx.Response) -> str:
    try:
        return str(response.json().get("message", ""))
    except (ValueError, AttributeError):
        return response.text[:200]
