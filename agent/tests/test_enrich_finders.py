"""Apollo and Prospeo contact finders, and the finder waterfall, with saved
responses."""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from agent import main as cli
from agent.core.config import Settings
from agent.core.db import MemoryRepository
from agent.core.models import ContactIn, EmailStatus, LeadAssessment, LeadCandidate, Service
from agent.core.runs import RunRecorder
from agent.enrich.enricher import Enricher
from agent.enrich.providers import Apollo, Hunter, MillionVerifier, Prospeo

from .conftest import make_candidate

FIXTURES = Path(__file__).parent / "fixtures" / "enrich"
APOLLO_KEY, PROSPEO_KEY, HUNTER_KEY, MV_KEY = "apollo-k", "prospeo-k", "hunter-k", "mv-k"


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text())


class FakeAPIs:
    """Answers by host + path from `routes` (fixture name, or (status, fixture))."""

    def __init__(self, routes: dict[str, Any], verify: str = "millionverifier_ok") -> None:
        self.routes = routes
        self.verify = verify
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = request.url.host
        if host == "api.millionverifier.com":
            email = request.url.params["email"]
            return httpx.Response(200, json={**fixture(self.verify), "email": email})
        if host == "api.apollo.io":
            assert request.headers["x-api-key"] == APOLLO_KEY
        elif host == "api.prospeo.io":
            assert request.headers["X-KEY"] == PROSPEO_KEY
        elif host == "api.hunter.io":
            assert request.headers["X-API-KEY"] == HUNTER_KEY
        route = self.routes[self.key(request)]
        if callable(route):
            route = route(request)
        status, name = route if isinstance(route, tuple) else (200, route)
        return httpx.Response(status, json=fixture(name))

    @staticmethod
    def key(request: httpx.Request) -> str:
        path = request.url.path
        short = {"api.apollo.io": "apollo", "api.prospeo.io": "prospeo", "api.hunter.io": "hunter"}
        return f"{short[request.url.host]}:{path.rsplit('/', 1)[-1]}"

    @property
    def calls(self) -> list[str]:
        return [
            "verify" if r.url.host == "api.millionverifier.com" else self.key(r)
            for r in self.requests
        ]

    def bodies(self, key: str) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests if self.key_or_none(r) == key]

    def key_or_none(self, request: httpx.Request) -> str | None:
        return None if request.url.host == "api.millionverifier.com" else self.key(request)


Errors = list[tuple[str, dict[str, Any]]]


def make_enricher(apis: FakeAPIs, finders: list[str], errors: Errors | None = None) -> Enricher:
    transport = httpx.MockTransport(apis)
    built = {
        "hunter": lambda: Hunter(HUNTER_KEY, transport),
        "apollo": lambda: Apollo(APOLLO_KEY, transport),
        "prospeo": lambda: Prospeo(PROSPEO_KEY, transport),
    }
    sink = errors if errors is not None else []
    return Enricher(
        [built[name]() for name in finders],
        MillionVerifier(MV_KEY, transport),
        is_blocked=lambda _email: False,
        report_error=lambda message, **context: sink.append((message, context)),
    )


def scored(candidate: LeadCandidate | None = None) -> LeadCandidate:
    assessment = LeadAssessment(
        fit_score=8, score_reason="r", service_fit=[Service.MVP], pain_point="p"
    )
    return (candidate or make_candidate()).model_copy(update={"assessment": assessment})


def with_founder(name: str = "Priya Shah") -> LeadCandidate:
    founder = ContactIn(full_name=name, role="Founder", found_via="funding:round")
    return scored(make_candidate().model_copy(update={"contacts": [founder]}))


def match_by_id(request: httpx.Request) -> str:
    person_id = json.loads(request.content)["id"]
    return {"64a1-ceo": "apollo_match_ceo", "64a1-eng": "apollo_match_eng"}[person_id]


APOLLO_ROUTES: dict[str, Any] = {
    "apollo:api_search": "apollo_people_search",
    "apollo:match": match_by_id,
}


def test_apollo_search_reveals_the_most_senior_person_first() -> None:
    apis = FakeAPIs(APOLLO_ROUTES)
    result = make_enricher(apis, ["apollo"])(scored())

    # The CEO outranks the engineer; Kim has no email so is never revealed.
    assert apis.calls == ["apollo:api_search", "apollo:match", "apollo:match", "verify"]
    search, *_ = apis.bodies("apollo:api_search")
    assert search["q_organization_domains_list"] == ["acme.com"]
    assert "founder" in search["person_seniorities"]
    assert [b["id"] for b in apis.bodies("apollo:match")] == ["64a1-ceo", "64a1-eng"]
    assert all(b["reveal_personal_emails"] is False for b in apis.bodies("apollo:match"))

    (contact,) = result.contacts
    assert (contact.email, contact.full_name, contact.role) == (
        "dana@acme.com",
        "Dana Lee",
        "Co-Founder & CEO",
    )
    assert contact.email_status is EmailStatus.VALID  # from MillionVerifier, not Apollo
    assert contact.found_via == "apollo:domain_search"
    assert contact.linkedin_url == "http://www.linkedin.com/in/danalee"
    assert contact.x_url == "https://twitter.com/danalee"


def test_apollo_locked_email_counts_as_not_found() -> None:
    apis = FakeAPIs(
        {"apollo:api_search": "apollo_people_search", "apollo:match": "apollo_match_locked"}
    )
    result = make_enricher(apis, ["apollo"])(scored())
    assert result.contacts == []
    assert result.signal.metadata["enrichment"] == {
        "provider": "apollo",
        "method": "domain_search",
        "found": False,
    }


def test_apollo_named_founder_is_matched_by_name_and_domain() -> None:
    apis = FakeAPIs({"apollo:match": "apollo_match_ceo"})
    result = make_enricher(apis, ["apollo"])(with_founder("Dana Lee"))
    assert apis.calls == ["apollo:match", "verify"]
    (body,) = apis.bodies("apollo:match")
    assert (body["name"], body["domain"]) == ("Dana Lee", "acme.com")
    (contact,) = result.contacts
    assert contact.email == "dana@acme.com" and contact.found_via == "apollo:email_finder"


def test_prospeo_finds_a_named_founder() -> None:
    apis = FakeAPIs({"prospeo:enrich-person": "prospeo_enrich"})
    result = make_enricher(apis, ["prospeo"])(with_founder())
    assert apis.calls == ["prospeo:enrich-person", "verify"]
    (body,) = apis.bodies("prospeo:enrich-person")
    assert body == {"data": {"full_name": "Priya Shah", "company_website": "acme.com"}}
    (contact,) = result.contacts
    assert (contact.full_name, contact.email, contact.role) == (
        "Priya Shah",
        "priya@acme.com",
        "Founder",
    )
    assert contact.found_via == "prospeo:email_finder"


@pytest.mark.parametrize("status", [200, 400])
def test_prospeo_no_match_is_not_an_error(status: int) -> None:
    errors: Errors = []
    apis = FakeAPIs({"prospeo:enrich-person": (status, "prospeo_no_match")})
    result = make_enricher(apis, ["prospeo"], errors)(with_founder())
    assert errors == [] and [c.email for c in result.contacts] == [None]
    assert result.signal.metadata["enrichment"]["found"] is False


def test_prospeo_without_a_name_makes_no_call() -> None:
    apis = FakeAPIs({})
    result = make_enricher(apis, ["prospeo"])(scored())
    assert apis.requests == [] and result.contacts == []


def test_waterfall_falls_through_to_the_next_finder() -> None:
    apis = FakeAPIs({"hunter:domain-search": "hunter_domain_search_empty", **APOLLO_ROUTES})
    result = make_enricher(apis, ["hunter", "apollo", "prospeo"])(scored())
    assert apis.calls[:2] == ["hunter:domain-search", "apollo:api_search"]
    assert result.contacts[0].found_via == "apollo:domain_search"
    note = result.signal.metadata["enrichment"]
    assert note["provider"] == "apollo" and note["found"] is True
    assert note["tried"] == [{"provider": "hunter", "method": "domain_search", "found": False}]


def test_stopped_finder_is_skipped_for_the_rest_of_the_run() -> None:
    errors: Errors = []
    apis = FakeAPIs(
        {
            "apollo:match": (401, "apollo_bad_key"),
            "prospeo:enrich-person": "prospeo_enrich",
        }
    )
    enrich = make_enricher(apis, ["apollo", "prospeo"], errors)
    first = enrich(with_founder())
    second = enrich(with_founder())

    # Apollo is asked by name (match) and rejects the key once.
    assert first.contacts[0].found_via == "prospeo:email_finder"
    assert second.contacts[0].found_via == "prospeo:email_finder"
    assert [m for m, _ in errors] == [
        "enrichment stopped for this run: Apollo returned HTTP 401: Invalid access credentials."
    ]
    assert apis.calls.count("apollo:match") == 1


def test_prospeo_out_of_credits_stops_it() -> None:
    errors: Errors = []
    apis = FakeAPIs({"prospeo:enrich-person": "prospeo_no_credits"})
    enrich = make_enricher(apis, ["prospeo"], errors)
    enrich(with_founder())
    second = enrich(with_founder())
    assert second.signal.metadata["enrichment"] == {"skipped": "provider stopped"}
    assert [m for m, _ in errors] == [
        "enrichment stopped for this run: Prospeo: INSUFFICIENT_CREDITS"
    ]


def test_finders_follow_the_keys_that_are_set() -> None:
    settings = Settings(_env_file=None, apollo_api_key="a", prospeo_api_key="p")
    assert [f.name for f in cli.build_finders(settings)] == ["apollo", "prospeo"]
    settings = Settings(_env_file=None, hunter_api_key="h", prospeo_api_key=" ")
    assert [f.name for f in cli.build_finders(settings)] == ["hunter"]


def test_apollo_key_alone_turns_enrichment_on() -> None:
    repo = MemoryRepository()
    with RunRecorder(repo, "job_posting") as run:
        settings = Settings(_env_file=None, apollo_api_key="a")
        enricher = cli.build_enricher(settings, repo, run, dry_run=False, enrich=False)
        assert enricher is not None and [f.name for f in enricher.finders] == ["apollo"]
