"""API clients for contact finding (Apollo, Prospeo, Hunter) and email
verification (MillionVerifier). Error messages never include the request URL or
a key: MillionVerifier takes its key as a query parameter, and errors end up in
agent_runs.errors.

Each contact finder offers the same three calls (`ContactFinder`): find a named
person's email, list people at a domain, and reveal the email of someone listed.
Hunter lists people with their emails; Apollo and Prospeo list people without
them, and `reveal` spends the credit for one email, so the enricher can rank
the list first and pay only for the people it tries."""

import logging
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ValidationError

from agent.core.http import http_client, request_with_retry
from agent.core.models import EmailStatus

log = logging.getLogger(__name__)

HUNTER_URL = "https://api.hunter.io/v2"
APOLLO_URL = "https://api.apollo.io/api/v1"
PROSPEO_URL = "https://api.prospeo.io"
MILLIONVERIFIER_URL = "https://api.millionverifier.com/api/v3/"
# Seconds MillionVerifier may spend on one address before answering "unknown".
VERIFY_TIMEOUT = 20
DOMAIN_SEARCH_LIMIT = 10  # Hunter: one credit covers up to 10 results; Apollo: one page

# People worth emailing about development work. Apollo and Prospeo search with
# these (titles are ranked afterwards by the enricher).
APOLLO_SENIORITIES = ("owner", "founder", "c_suite", "partner", "vp", "head", "director")
PROSPEO_SENIORITIES = ("Founder/Owner", "C-Suite", "Partner", "Vice President", "Head", "Director")

# Provider seniority -> Hunter's scale (executive / senior / junior), which the
# enricher ranks on.
_EXECUTIVE = {"owner", "founder", "c_suite", "partner", "vp",
              "founder/owner", "c-suite", "vice president"}  # fmt: skip
_SENIOR = {"head", "director", "manager", "senior"}


def seniority_level(value: str | None) -> str | None:
    level = (value or "").strip().lower()
    if level in _EXECUTIVE:
        return "executive"
    if level in _SENIOR:
        return "senior"
    return "junior" if level else None


class EnrichError(Exception):
    """One lookup failed for this lead; the next lead is tried normally."""


class ProviderStopped(EnrichError):
    """Key rejected or credits used up: every later call would fail too."""


class Person(BaseModel):
    """One person at a company. `email` is None until revealed (Apollo and
    Prospeo search results); `ref` is the provider's id used to reveal it."""

    email: str | None = None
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
    ref: str | None = None

    @property
    def full_name(self) -> str | None:
        name = " ".join(p.strip() for p in (self.first_name, self.last_name) if p and p.strip())
        return name or None


class ContactFinder(Protocol):
    name: str

    def email_finder(self, domain: str, full_name: str) -> Person | None:
        """The email of a named person at `domain`, or None."""
        ...

    def domain_search(self, domain: str) -> list[Person]:
        """People at `domain`, in any order, with or without emails."""
        ...

    def reveal(self, person: Person) -> Person | None:
        """`person` with their email (may cost a credit), or None."""
        ...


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


class _Failure(Exception):
    """A non-2xx answer, for the provider to classify."""

    def __init__(self, status: int, body: Any) -> None:
        self.status = status
        self.body = body if isinstance(body, dict) else {}


def _send(client: httpx.Client, provider: str, method: str, url: str, **kwargs: Any) -> Any:
    """JSON from a 2xx answer. Raises _Failure for other statuses (after
    retries for 429 / 5xx) and EnrichError for network errors."""
    try:
        response = request_with_retry(client, method, url, label=provider, **kwargs)
    except httpx.HTTPStatusError as exc:
        try:
            body = exc.response.json()
        except ValueError:
            body = None
        raise _Failure(exc.response.status_code, body) from None
    except httpx.HTTPError as exc:
        raise EnrichError(f"{provider} request failed: {type(exc).__name__}") from None
    try:
        return response.json()
    except ValueError:
        raise EnrichError(f"{provider} returned invalid JSON") from None


def _get(client: httpx.Client, provider: str, url: str, params: dict[str, str]) -> Any:
    """Hunter / MillionVerifier: 401, 403 and 429 stop the provider."""
    try:
        return _send(client, provider, "GET", url, params=params)
    except _Failure as exc:
        detail = _hunter_error(exc.body)
        message = f"{provider} returned HTTP {exc.status}" + (f": {detail}" if detail else "")
        if exc.status in (401, 403, 429):
            raise ProviderStopped(message) from None
        raise EnrichError(message) from None


def _hunter_error(body: dict[str, Any]) -> str | None:
    try:
        errors = body.get("errors") or []
        return "; ".join(str(e.get("details") or e.get("id")) for e in errors) or None
    except AttributeError:
        return None


def _clean_email(value: Any) -> str | None:
    """A usable address, or None (missing, or masked like "dana.*****@acme.com")."""
    if not isinstance(value, str) or "@" not in value or "*" in value:
        return None
    return value.strip()


class Hunter:
    name = "hunter"

    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        self._client = http_client(transport)
        self._client.headers["X-API-KEY"] = api_key

    def domain_search(self, domain: str) -> list[Person]:
        """People with an email at `domain`. One credit when anything is found."""
        params = {"domain": domain, "limit": str(DOMAIN_SEARCH_LIMIT)}
        data = _get(self._client, "Hunter", f"{HUNTER_URL}/domain-search", params)
        people = []
        for row in (data.get("data") or {}).get("emails") or []:
            row = {**row, "email": row.get("value")}
            try:
                person = Person.model_validate(row)
            except ValidationError:
                log.debug("Hunter: skipping unreadable result for %s", domain)
                continue
            if person.email:
                people.append(person)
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

    def reveal(self, person: Person) -> Person | None:
        return person  # Hunter lists people with their emails


class Apollo:
    """People search (no credits, no emails), then People Enrichment by id
    (one credit per person matched). Parameters go in the query string."""

    name = "apollo"

    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        self._client = http_client(transport)
        self._client.headers["x-api-key"] = api_key

    def _post(self, path: str, params: list[tuple[str, str]]) -> Any:
        try:
            return _send(self._client, "Apollo", "POST", f"{APOLLO_URL}{path}", params=params)
        except _Failure as exc:
            details = exc.body.get("error_details")
            details = details if isinstance(details, dict) else {}
            detail = details.get("message") or exc.body.get("error") or exc.body.get("message")
            message = f"Apollo returned HTTP {exc.status}" + (f": {detail}" if detail else "")
            # 401 bad key, 402 / "credits" used up, 403 endpoint not in the
            # plan or key, 429 rate limit (after retries).
            stop = exc.status in (401, 402, 403, 429) or "credit" in str(detail).lower()
            raise (ProviderStopped if stop else EnrichError)(message) from None

    def domain_search(self, domain: str) -> list[Person]:
        params = [
            ("q_organization_domains_list[]", domain),
            *(("person_seniorities[]", s) for s in APOLLO_SENIORITIES),
            ("per_page", str(DOMAIN_SEARCH_LIMIT)),
            ("page", "1"),
        ]
        data = self._post("/mixed_people/api_search", params)
        people = []
        for row in data.get("people") or []:
            if not row.get("id") or row.get("has_email") is False:
                continue  # nothing to reveal
            people.append(
                Person(
                    first_name=row.get("first_name"),
                    # The search masks last names ("Hu***n"); reveal fills it in.
                    position=row.get("title"),
                    seniority=seniority_level(row.get("seniority")),
                    type="personal",
                    ref=str(row["id"]),
                )
            )
        return people

    def email_finder(self, domain: str, full_name: str) -> Person | None:
        return self._match([("name", full_name), ("domain", domain)])

    def reveal(self, person: Person) -> Person | None:
        return self._match([("id", person.ref)]) if person.ref else None

    def _match(self, params: list[tuple[str, str]]) -> Person | None:
        data = self._post("/people/match", params)
        row = data.get("person")
        if not isinstance(row, dict):
            return None  # no match
        email = _clean_email(row.get("email"))
        if email is None:
            return None
        return Person(
            email=email,
            first_name=row.get("first_name"),
            last_name=row.get("last_name"),
            position=row.get("title"),
            seniority=seniority_level(row.get("seniority")),
            type="personal",
            linkedin=row.get("linkedin_url"),
            twitter=row.get("twitter_url"),
            ref=row.get("id"),
        )


class Prospeo:
    """Search Person (one credit per page with results, no emails), then
    Enrich Person by person_id (one credit per email found). Only verified
    emails are asked for, so a person without one costs nothing."""

    name = "prospeo"

    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        self._client = http_client(transport)
        self._client.headers["X-KEY"] = api_key

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any] | None:
        """The answer, or None for "no match" / "no results" (not charged)."""
        try:
            data = _send(self._client, "Prospeo", "POST", f"{PROSPEO_URL}{path}", json=body)
        except _Failure as exc:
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
            raise (ProviderStopped if stop else EnrichError)(message) from None
        if not isinstance(data, dict):
            raise EnrichError("Prospeo returned an unexpected answer")
        if data.get("error"):
            raise EnrichError(f"Prospeo returned an error: {data.get('error_code')}")
        return data

    def domain_search(self, domain: str) -> list[Person]:
        filters = {
            "company": {"websites": {"include": [domain]}},
            "person_seniority": {"include": list(PROSPEO_SENIORITIES)},
        }
        data = self._post("/search-person", {"page": 1, "filters": filters})
        people = []
        for result in (data or {}).get("results") or []:
            row = (result or {}).get("person") or {}
            email = row.get("email") or {}
            if not row.get("person_id") or email.get("status") != "VERIFIED":
                continue  # enriching it would answer NO_MATCH
            people.append(self._person(row, email=None))
        return people

    def email_finder(self, domain: str, full_name: str) -> Person | None:
        return self._enrich({"full_name": full_name, "company_website": domain})

    def reveal(self, person: Person) -> Person | None:
        return self._enrich({"person_id": person.ref}) if person.ref else None

    def _enrich(self, data: dict[str, Any]) -> Person | None:
        answer = self._post("/enrich-person", {"only_verified_email": True, "data": data})
        row = (answer or {}).get("person")
        if not isinstance(row, dict):
            return None
        email = _clean_email((row.get("email") or {}).get("email"))
        return self._person(row, email=email) if email else None

    @staticmethod
    def _person(row: dict[str, Any], *, email: str | None) -> Person:
        current = next(
            (j for j in row.get("job_history") or [] if isinstance(j, dict) and j.get("current")),
            {},
        )
        return Person(
            email=email,
            first_name=row.get("first_name"),
            last_name=row.get("last_name"),
            position=row.get("current_job_title") or current.get("title"),
            seniority=seniority_level(current.get("seniority")),
            type="personal",
            linkedin=row.get("linkedin_url"),
            ref=row.get("person_id"),
        )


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
