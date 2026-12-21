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

from agent.core.b2b import (
    ApolloAPI,
    HTTPFailure,
    ProspeoAPI,
    ProviderError,
    ProviderStopped,
    send,
)
from agent.core.http import http_client
from agent.core.models import EmailStatus

log = logging.getLogger(__name__)

HUNTER_URL = "https://api.hunter.io/v2"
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


# One lookup failed for this lead (the next lead is tried normally), or the
# provider is stopped for the run (key rejected or credits used up).
EnrichError = ProviderError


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
    # Their current employer as the provider lists it (name lookups check it).
    company: str | None = None
    company_domain: str | None = None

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

    def name_finder(self, full_name: str, company: str) -> Person | None:
        """The email of a named person at a company we have no website for,
        with the employer the provider lists (the caller checks it), or None.
        One credit when found."""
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


def _get(client: httpx.Client, provider: str, url: str, params: dict[str, str]) -> Any:
    """Hunter / MillionVerifier: 401, 403 and 429 stop the provider."""
    try:
        return send(client, provider, "GET", url, params=params)
    except HTTPFailure as exc:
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
        return self._find({"domain": domain, "full_name": full_name})

    def name_finder(self, full_name: str, company: str) -> Person | None:
        return self._find({"company": company, "full_name": full_name})

    def _find(self, params: dict[str, str]) -> Person | None:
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
        return Person.model_validate(
            {**row, "confidence": row.get("score"), "company_domain": row.get("domain")}
        )

    def reveal(self, person: Person) -> Person | None:
        return person  # Hunter lists people with their emails

    def company_domain(self, company: str) -> tuple[str | None, str | None]:
        """The domain Hunter knows for a company name, and the organization
        name it lists there (callers check it matches). Domain Search by
        company; one credit when it returns an email."""
        params = {"company": company, "limit": "1"}
        data = _get(self._client, "Hunter", f"{HUNTER_URL}/domain-search", params)
        row = data.get("data") or {}
        domain, organization = row.get("domain"), row.get("organization")
        return (
            domain.strip() if isinstance(domain, str) and domain.strip() else None,
            organization.strip()
            if isinstance(organization, str) and organization.strip()
            else None,
        )


class Apollo:
    """People search (no credits, no emails), then People Enrichment by id
    (one credit per person matched). Parameters go in the query string."""

    name = "apollo"

    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        self._api = ApolloAPI(api_key, transport)

    @property
    def api(self) -> ApolloAPI:
        """The client, for company lookups by name (agent/enrich/website.py)."""
        return self._api

    def _post(self, path: str, params: list[tuple[str, str]]) -> Any:
        return self._api.post(path, params)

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

    def name_finder(self, full_name: str, company: str) -> Person | None:
        return self._match([("name", full_name), ("organization_name", company)])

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
        org = row.get("organization") if isinstance(row.get("organization"), dict) else {}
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
            company=org.get("name"),
            company_domain=org.get("primary_domain") or org.get("website_url"),
        )


class Prospeo:
    """Search Person (one credit per page with results, no emails), then
    Enrich Person by person_id (one credit per email found). Only verified
    emails are asked for, so a person without one costs nothing."""

    name = "prospeo"

    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        self._api = ProspeoAPI(api_key, transport)

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any] | None:
        """The answer, or None for "no match" / "no results" (not charged)."""
        return self._api.post(path, body)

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

    def name_finder(self, full_name: str, company: str) -> Person | None:
        return self._enrich({"full_name": full_name, "company_name": company})

    def reveal(self, person: Person) -> Person | None:
        return self._enrich({"person_id": person.ref}) if person.ref else None

    def _enrich(self, data: dict[str, Any]) -> Person | None:
        answer = self._post("/enrich-person", {"only_verified_email": True, "data": data})
        row = (answer or {}).get("person")
        if not isinstance(row, dict):
            return None
        email = _clean_email((row.get("email") or {}).get("email"))
        if not email:
            return None
        company = (answer or {}).get("company")
        company = company if isinstance(company, dict) else {}
        return self._person(row, email=email).model_copy(
            update={
                "company": company.get("name"),
                "company_domain": company.get("domain") or company.get("website"),
            }
        )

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
