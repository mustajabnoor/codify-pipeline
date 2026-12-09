"""Low-level clients for the B2B data providers (Apollo, Prospeo), shared by
contact finding (agent/enrich) and database search (agent/sources/database.py),
so both stop a provider for the same reasons. Error messages never include the
request URL or a key: errors end up in agent_runs.errors."""

from typing import Any

import httpx

from agent.core.http import http_client, request_with_retry

APOLLO_URL = "https://api.apollo.io/api/v1"
PROSPEO_URL = "https://api.prospeo.io"


class ProviderError(Exception):
    """One call failed; the next one may work. `code` is the provider's error
    code when it gave one (e.g. Prospeo's PLAN_REQUIRED)."""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class ProviderStopped(ProviderError):
    """Key rejected, credits used up, endpoint not in the plan or rate limited:
    every later call this run would fail too."""


class HTTPFailure(Exception):
    """A non-2xx answer, for the provider to classify."""

    def __init__(self, status: int, body: Any) -> None:
        self.status = status
        self.body = body if isinstance(body, dict) else {}


def send(client: httpx.Client, provider: str, method: str, url: str, **kwargs: Any) -> Any:
    """JSON from a 2xx answer. Raises HTTPFailure for other statuses (after
    retries for 429 / 5xx) and ProviderError for network errors."""
    try:
        response = request_with_retry(client, method, url, label=provider, **kwargs)
    except httpx.HTTPStatusError as exc:
        try:
            body = exc.response.json()
        except ValueError:
            body = None
        raise HTTPFailure(exc.response.status_code, body) from None
    except httpx.HTTPError as exc:
        raise ProviderError(f"{provider} request failed: {type(exc).__name__}") from None
    try:
        return response.json()
    except ValueError:
        raise ProviderError(f"{provider} returned invalid JSON") from None


Params = list[tuple[str, str]]


class ApolloAPI:
    """Apollo takes its parameters in the query string, even on POST."""

    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        self._client = http_client(transport)
        self._client.headers["x-api-key"] = api_key

    def call(self, method: str, path: str, params: Params) -> Any:
        try:
            return send(self._client, "Apollo", method, f"{APOLLO_URL}{path}", params=params)
        except HTTPFailure as exc:
            details = exc.body.get("error_details")
            details = details if isinstance(details, dict) else {}
            # "error" names the cause ("Cannot access advanced filters … on
            # free plan"); error_details.message is generic. Apollo plans to
            # drop "error" in 2027, so fall back to the generic one.
            specific = exc.body.get("error")
            detail = (specific if isinstance(specific, str) and specific else None) or (
                details.get("message") or exc.body.get("message")
            )
            code = details.get("code") or exc.body.get("error_code")
            message = f"Apollo returned HTTP {exc.status}" + (f": {detail}" if detail else "")
            # 401 bad key, 402 / "credits" used up, 403 endpoint not in the
            # plan or key, 429 rate limit (after retries).
            stop = exc.status in (401, 402, 403, 429) or "credit" in str(detail).lower()
            error = ProviderStopped if stop else ProviderError
            raise error(message, str(code) if code else None) from None

    def post(self, path: str, params: Params) -> Any:
        return self.call("POST", path, params)

    def get(self, path: str, params: Params) -> Any:
        return self.call("GET", path, params)


class ProspeoAPI:
    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        self._client = http_client(transport)
        self._client.headers["X-KEY"] = api_key

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any] | None:
        """The answer, or None for "no match" / "no results" (not charged)."""
        try:
            data = send(self._client, "Prospeo", "POST", f"{PROSPEO_URL}{path}", json=body)
        except HTTPFailure as exc:
            code = str(exc.body.get("error_code") or "")
            if code in ("NO_MATCH", "NO_RESULTS"):
                return None
            detail = code or exc.body.get("message")
            if extra := exc.body.get("filter_error"):
                detail = f"{detail} ({extra})"
            message = f"Prospeo returned HTTP {exc.status}" + (f": {detail}" if detail else "")
            stop = exc.status == 429 or code in (
                "INVALID_API_KEY",
                "INSUFFICIENT_CREDITS",
                "PLAN_REQUIRED",
            )
            raise (ProviderStopped if stop else ProviderError)(message, code or None) from None
        if not isinstance(data, dict):
            raise ProviderError("Prospeo returned an unexpected answer")
        if data.get("error"):
            raise ProviderError(f"Prospeo returned an error: {data.get('error_code')}")
        return data
