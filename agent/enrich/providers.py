"""API clients for contact finding (Hunter.io, Apollo, Prospeo) and email
verification (MillionVerifier). Error messages never include the request URL or
key: MillionVerifier takes its key as a query parameter, and errors end up in
agent_runs.errors.

Each contact finder offers `find_person` (a named person's email at a domain)
and `search_domain` (the people at a domain, with emails). Either may return
nothing; the enricher tries the finders in order."""

import logging
from collections.abc import Callable
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ValidationError

from agent.core.http import http_client, request_with_retry
from agent.core.models import EmailStatus
from agent.enrich.ranking import title_tier

log = logging.getLogger(__name__)

HUNTER_URL = "https://api.hunter.io/v2"
APOLLO_URL = "https://api.apollo.io/api/v1"
PROSPEO_URL = "https://api.prospeo.io"
MILLIONVERIFIER_URL = "https://api.millionverifier.com/api/v3/"
# Seconds MillionVerifier may spend on one address before answering "unknown".
VERIFY_TIMEOUT = 20
DOMAIN_SEARCH_LIMIT = 10  # one credit covers up to 10 results
# Apollo: people revealed (one credit each) per domain search.
APOLLO_REVEALS_PER_SEARCH = 2
# Apollo seniorities that can buy development work.
APOLLO_SENIORITIES = ["owner", "founder", "c_suite", "partner", "vp", "head", "director"]


class EnrichError(Exception):
    """One lookup failed for this lead; the next lead is tried normally."""


class ProviderStopped(EnrichError):
    """Key rejected or credits used up: every later call would fail too."""


class Person(BaseModel):
    """One person with an email, as Hunter returns them."""

    email: str
    first_name: str | None = None
    last_name: str | None = None
    position: str | None = None
    seniority: str | None = None  # junior / senior / executive
    department: str | None = None
    type: str | None = None  # personal / generic
    confidence: int | None = None
    linkedin: str | None = None
    twitter: str | None = None
    phone_number: str | None = None

    @property
    def full_name(self) -> str | None:
        name = " ".join(p.strip() for p in (self.first_name, self.last_name) if p and p.strip())
        return name or None


class Verification(BaseModel):
    status: EmailStatus
    result: str  # MillionVerifier's own verdict, kept on the signal


# MillionVerifier `result` -> our email_status. "error" means no verdict.
VERDICTS = {
    "ok": EmailStatus.VALID,
    "catch_all": EmailStatus.CATCH_ALL,
    "unknown": EmailStatus.RISKY,
    "disposable": EmailStatus.INVALID,
    "invalid": EmailStatus.INVALID,
}


ErrorDetail = Callable[[httpx.Response], str | None]


def _request(
    client: httpx.Client,
    provider: str,
    method: str,
    url: str,
    *,
    params: dict[str, str] | None = None,
    json: Any = None,
    detail: ErrorDetail | None = None,
) -> Any:
    try:
        response = request_with_retry(client, method, url, params=params, json=json, label=provider)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        text = (detail or _hunter_error)(exc.response)
        message = f"{provider} returned HTTP {status}" + (f": {text}" if text else "")
        if status in (401, 402, 403, 429) or _credits_gone(text):
            raise ProviderStopped(message) from None
        raise EnrichError(message) from None
    except httpx.HTTPError as exc:
        raise EnrichError(f"{provider} request failed: {type(exc).__name__}") from None
    try:
        return response.json()
    except ValueError:
        raise EnrichError(f"{provider} returned invalid JSON") from None


def _get(client: httpx.Client, provider: str, url: str, params: dict[str, str]) -> Any:
    return _request(client, provider, "GET", url, params=params)


def _credits_gone(text: str | None) -> bool:
    lowered = (text or "").lower()
    return "credit" in lowered or "insufficient" in lowered


def _hunter_error(response: httpx.Response) -> str | None:
    try:
        errors = response.json().get("errors") or []
        return "; ".join(str(e.get("details") or e.get("id")) for e in errors) or None
    except (ValueError, AttributeError):
        return None


class Finder(Protocol):
    """A contact finder. `name` is recorded in contacts.found_via."""

    name: str

    def find_person(self, domain: str, full_name: str) -> Person | None: ...

    def search_domain(self, domain: str) -> list[Person]: ...


class Hunter:
    name = "hunter"

    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        self._client = http_client(transport)
        self._client.headers["X-API-KEY"] = api_key

    def domain_search(self, domain: str) -> list[Person]:
        """People with an email at `domain`, most senior first. One credit when
        anything is found."""
        params = {"domain": domain, "limit": str(DOMAIN_SEARCH_LIMIT)}
        data = _get(self._client, "Hunter", f"{HUNTER_URL}/domain-search", params)
        people = []
        for row in (data.get("data") or {}).get("emails") or []:
            row = {**row, "email": row.get("value")}
            try:
                people.append(Person.model_validate(row))
            except ValidationError:
                log.debug("Hunter: skipping unreadable result for %s", domain)
        return people

    def email_finder(self, domain: str, full_name: str) -> Person | None:
        """The most likely email of a named person. One credit when found."""
        params = {"domain": domain, "full_name": full_name}
        try:
            data = _get(self._client, "Hunter", f"{HUNTER_URL}/email-finder", params)
        except EnrichError as exc:
            # 451: the person asked Hunter not to process their data.
            if "HTTP 451" in str(exc):
                return None
            raise
        row = data.get("data") or {}
        if not row.get("email"):
            return None
        return Person.model_validate({**row, "confidence": row.get("score")})

    def find_person(self, domain: str, full_name: str) -> Person | None:
        return self.email_finder(domain, full_name)

    def search_domain(self, domain: str) -> list[Person]:
        return self.domain_search(domain)


def _apollo_error(response: httpx.Response) -> str | None:
    try:
        data = response.json()
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    return str(data.get("error") or data.get("message") or "") or None


def _apollo_email(value: Any) -> str | None:
    """A work email Apollo revealed. It answers "email_not_unlocked@domain.com"
    for emails it won't reveal."""
    if not isinstance(value, str) or "@" not in value:
        return None
    return None if value.lower().startswith("email_not_unlocked") else value


class Apollo:
    """Apollo.io. The people search is free but hides emails; revealing one
    (people/match) costs a credit."""

    name = "apollo"

    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        self._client = http_client(transport)
        self._client.headers["x-api-key"] = api_key
        self._client.headers["Cache-Control"] = "no-cache"

    def _post(self, path: str, body: dict[str, Any]) -> Any:
        return _request(
            self._client, "Apollo", "POST", f"{APOLLO_URL}/{path}", json=body, detail=_apollo_error
        )

    def search_people(self, domain: str) -> list[dict[str, Any]]:
        """Senior people at `domain`, without emails. No credits."""
        body = {
            "q_organization_domains_list": [domain],
            "person_seniorities": APOLLO_SENIORITIES,
            "page": 1,
            "per_page": DOMAIN_SEARCH_LIMIT,
        }
        data = self._post("mixed_people/api_search", body)
        people = data.get("people") if isinstance(data, dict) else None
        return [p for p in people or [] if isinstance(p, dict)]

    def match(self, **identifiers: str) -> Person | None:
        """Reveal one person's work email (one credit when found)."""
        data = self._post("people/match", {**identifiers, "reveal_personal_emails": False})
        row = data.get("person") if isinstance(data, dict) else None
        if not isinstance(row, dict) or not (email := _apollo_email(row.get("email"))):
            return None
        return Person(
            email=email,
            first_name=row.get("first_name"),
            last_name=row.get("last_name"),
            position=row.get("title"),
            seniority=_apollo_seniority(row.get("seniority")),
            type="personal",
            linkedin=row.get("linkedin_url"),
            twitter=row.get("twitter_url"),
        )

    def find_person(self, domain: str, full_name: str) -> Person | None:
        return self.match(name=full_name, domain=domain)

    def search_domain(self, domain: str) -> list[Person]:
        """Rank the free search by title, then reveal the best few."""
        people = [p for p in self.search_people(domain) if p.get("id") and p.get("has_email", True)]
        people.sort(key=lambda p: title_tier(str(p.get("title") or "")))
        found = []
        for row in people[:APOLLO_REVEALS_PER_SEARCH]:
            if person := self.match(id=str(row["id"])):
                found.append(person)
        return found


def _apollo_seniority(value: Any) -> str | None:
    if value in ("owner", "founder", "c_suite", "partner", "vp"):
        return "executive"
    if value in ("head", "director", "manager", "senior"):
        return "senior"
    return None


# Prospeo error codes that mean every later call would fail too.
PROSPEO_STOP = ("INVALID_API_KEY", "INSUFFICIENT_CREDITS", "RATE_LIMITED", "ACCOUNT")


def _prospeo_error(response: httpx.Response) -> str | None:
    try:
        data = response.json()
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    return str(data.get("error_code") or data.get("message") or "") or None


class Prospeo:
    """Prospeo.io enrich-person: a named person's email at a company. Prospeo
    can't list a company's people here, so it only helps when a name is known."""

    name = "prospeo"

    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        self._client = http_client(transport)
        self._client.headers["X-KEY"] = api_key

    def find_person(self, domain: str, full_name: str) -> Person | None:
        body = {"data": {"full_name": full_name, "company_website": domain}}
        try:
            data = _request(
                self._client,
                "Prospeo",
                "POST",
                f"{PROSPEO_URL}/enrich-person",
                json=body,
                detail=_prospeo_error,
            )
        except EnrichError as exc:
            if "NO_MATCH" in str(exc):
                return None
            if any(code in str(exc) for code in PROSPEO_STOP):
                raise ProviderStopped(str(exc)) from None
            raise
        if not isinstance(data, dict):
            raise EnrichError("Prospeo returned an unexpected answer")
        if data.get("error"):
            code = str(data.get("error_code") or "unknown error")
            if code == "NO_MATCH":
                return None
            message = f"Prospeo: {code}"
            if any(stop in code for stop in PROSPEO_STOP):
                raise ProviderStopped(message)
            raise EnrichError(message)
        row = data.get("person")
        if not isinstance(row, dict):
            return None
        email_field = row.get("email")
        email = email_field.get("email") if isinstance(email_field, dict) else email_field
        if not isinstance(email, str) or "@" not in email:
            return None
        return Person(
            email=email,
            first_name=row.get("first_name"),
            last_name=row.get("last_name"),
            position=row.get("current_job_title") or row.get("job_title"),
            type="personal",
            linkedin=row.get("linkedin_url"),
        )

    def search_domain(self, domain: str) -> list[Person]:
        return []


class MillionVerifier:
    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        self._key = api_key
        self._client = http_client(transport)

    def verify(self, email: str) -> Verification | None:
        """The verifier's verdict, or None when it couldn't decide (no status
        is ever set without one)."""
        params = {"api": self._key, "email": email, "timeout": str(VERIFY_TIMEOUT)}
        data = _get(self._client, "MillionVerifier", MILLIONVERIFIER_URL, params)
        if error := data.get("error"):
            # Errors come back as HTTP 200 with `error` set.
            stop = ("apikey", "credits", "suspended", "not_found")
            if any(word in str(error).lower() for word in stop):
                raise ProviderStopped(f"MillionVerifier: {error}")
            raise EnrichError(f"MillionVerifier: {error}")
        result = str(data.get("result") or "")
        status = VERDICTS.get(result)
        return Verification(status=status, result=result) if status else None
