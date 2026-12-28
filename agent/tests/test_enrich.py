"""Contact finding and verification, with saved Apollo / Prospeo / Hunter /
MillionVerifier responses (shaped like each API's documented examples)."""

import io
import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest

from agent import main as cli
from agent.ai.assess import Assessor
from agent.core.config import Settings
from agent.core.db import DryRunRepository, MemoryRepository, needs_email_search
from agent.core.models import (
    Channel,
    ContactIn,
    EmailStatus,
    LeadAssessment,
    LeadCandidate,
    OutreachDraft,
    RunStatus,
    Service,
)
from agent.core.pipeline import process_candidate
from agent.core.runs import RunRecorder
from agent.enrich.enricher import Enricher, pick_people
from agent.enrich.providers import Apollo, ContactFinder, Hunter, MillionVerifier, Person, Prospeo

from .conftest import FakeAI, make_candidate

FIXTURES = Path(__file__).parent / "fixtures" / "enrich"
HUNTER_KEY = "hunter-test-key"
APOLLO_KEY = "apollo-test-key"
PROSPEO_KEY = "prospeo-test-key"
MV_KEY = "mv-test-key"
KEY_HEADERS = {
    "api.hunter.io": ("X-API-KEY", HUNTER_KEY),
    "api.apollo.io": ("x-api-key", APOLLO_KEY),
    "api.prospeo.io": ("X-KEY", PROSPEO_KEY),
}


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text())


# A route answers with a fixture name, a JSON body, (status, fixture name), or
# a function of the request returning one of those.
Answer = str | dict[str, Any] | tuple[int, str]
Route = Answer | Callable[[httpx.Request], Answer]

DEFAULT_ROUTES: dict[str, Route] = {
    # Hunter
    "domain-search": "hunter_domain_search",
    "email-finder": "hunter_email_finder",
    # Apollo
    "api_search": "apollo_search",
    "match": "apollo_match_dana",
    # Prospeo
    "search-person": "prospeo_search",
    "enrich-person": "prospeo_enrich_dana",
}


class FakeAPIs:
    """Routes each API call (by the last part of its path) to a saved
    response, checks the provider's key header, and records each call."""

    def __init__(
        self,
        *,
        domain_search: Route = "hunter_domain_search",
        email_finder: Route = "hunter_email_finder",
        verify: Callable[[str], Any] | str = "millionverifier_ok",
        hunter_status: int = 200,
        **routes: Route,
    ) -> None:
        # Keyword names use "_" (search_person) for paths with "-" (search-person).
        dashed = {name: name.replace("_", "-") for name in routes}
        self.routes = {
            **DEFAULT_ROUTES,
            "domain-search": domain_search,
            "email-finder": email_finder,
            **{(d if d in DEFAULT_ROUTES else n): r for n, d, r in
               ((n, dashed[n], r) for n, r in routes.items())},
        }  # fmt: skip
        self.verify = verify
        self.hunter_status = hunter_status
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = request.url.host
        if host in KEY_HEADERS:
            header, key = KEY_HEADERS[host]
            assert request.headers[header] == key
            if host == "api.hunter.io" and self.hunter_status != 200:
                return httpx.Response(self.hunter_status, json=fixture("hunter_auth_failed"))
            route = self.routes[request.url.path.rsplit("/", 1)[-1]]
            answer = route(request) if callable(route) else route
            status, body = answer if isinstance(answer, tuple) else (200, answer)
            return httpx.Response(status, json=fixture(body) if isinstance(body, str) else body)
        assert request.url.params["api"] == MV_KEY
        email = request.url.params["email"]
        name = self.verify if isinstance(self.verify, str) else self.verify(email)
        return httpx.Response(200, json={**fixture(name), "email": email})

    @property
    def calls(self) -> list[str]:
        return [
            r.url.path.rsplit("/", 1)[-1] if r.url.host in KEY_HEADERS else "verify"
            for r in self.requests
        ]

    def bodies(self, call: str) -> list[Any]:
        return [json.loads(r.content) for r in self.requests if r.url.path.endswith(f"/{call}")]

    def params(self, call: str) -> list[httpx.QueryParams]:
        return [r.url.params for r in self.requests if r.url.path.endswith(f"/{call}")]


class Errors:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, message: str, **context: Any) -> None:
        self.calls.append((message, context))


def finders(transport: httpx.BaseTransport, names: Sequence[str]) -> list[ContactFinder]:
    make = {
        "apollo": lambda: Apollo(APOLLO_KEY, transport),
        "prospeo": lambda: Prospeo(PROSPEO_KEY, transport),
        "hunter": lambda: Hunter(HUNTER_KEY, transport),
    }
    return [make[name]() for name in names]


def make_enricher(
    apis: FakeAPIs,
    *,
    providers: Sequence[str] = ("hunter",),
    verifier: bool = True,
    blocked: frozenset[str] = frozenset(),
    errors: Errors | None = None,
    max_lookups: dict[str, int] | int = 10,
) -> Enricher:
    transport = httpx.MockTransport(apis)
    return Enricher(
        finders(transport, providers),
        MillionVerifier(MV_KEY, transport) if verifier else None,
        is_blocked=lambda email: email in blocked,
        report_error=errors or Errors(),
        max_lookups=max_lookups,
    )


def scored(candidate: LeadCandidate | None = None, score: int = 8) -> LeadCandidate:
    assessment = LeadAssessment(
        fit_score=score, score_reason="r", service_fit=[Service.MVP], pain_point="p"
    )
    return (candidate or make_candidate()).model_copy(update={"assessment": assessment})


def test_picks_founder_over_engineer_and_generic_inbox() -> None:
    people = [Person.model_validate({**p, "email": p["value"]}) for p in
              fixture("hunter_domain_search")["data"]["emails"]]  # fmt: skip
    assert [p.email for p in pick_people(people)] == [
        "dana@acme.com",
        "lee@partner-agency.com",
        "sam@acme.com",
        "info@acme.com",
    ]


def test_domain_search_finds_and_verifies_the_decision_maker() -> None:
    apis = FakeAPIs()
    result = make_enricher(apis)(scored())

    assert apis.calls == ["domain-search", "verify"]
    (contact,) = result.contacts
    assert contact.email == "dana@acme.com"
    assert (contact.full_name, contact.role) == ("Dana Lee", "Co-Founder & CEO")
    assert contact.email_status is EmailStatus.VALID
    assert contact.is_primary and contact.found_via == "hunter:domain_search"
    assert contact.x_url == "https://x.com/danalee"
    assert result.signal.metadata["enrichment"] == {
        "provider": "hunter",
        "method": "domain_search",
        "verified": {"dana@acme.com": "ok"},
        "found": True,
    }


def test_invalid_email_falls_back_to_the_next_person() -> None:
    apis = FakeAPIs(
        verify=lambda e: "millionverifier_invalid" if e == "dana@acme.com" else "millionverifier_ok"
    )
    result = make_enricher(apis)(scored())
    # lee@partner-agency.com is at another domain, so the engineer is next.
    (contact,) = result.contacts
    assert (contact.email, contact.email_status) == ("sam@acme.com", EmailStatus.VALID)
    assert result.signal.metadata["enrichment"]["verified"] == {
        "dana@acme.com": "invalid",
        "sam@acme.com": "ok",
    }


def test_only_invalid_emails_saves_no_contact() -> None:
    result = make_enricher(FakeAPIs(verify="millionverifier_invalid"))(scored())
    assert result.contacts == []
    assert result.signal.metadata["enrichment"]["found"] is False


def test_named_founder_uses_email_finder_and_fills_that_contact() -> None:
    founder = ContactIn(full_name="Priya Shah", role="Founder", found_via="funding:round")
    apis = FakeAPIs()
    result = make_enricher(apis)(
        scored(make_candidate().model_copy(update={"contacts": [founder]}))
    )

    assert apis.calls == ["email-finder", "verify"]
    (contact,) = result.contacts
    assert (contact.full_name, contact.role, contact.email) == (
        "Priya Shah",
        "Founder",
        "priya@acme.com",
    )
    assert contact.is_primary and contact.email_status is EmailStatus.VALID


def test_email_finder_miss_falls_back_to_domain_search() -> None:
    founder = ContactIn(full_name="Priya Shah", role="CEO")
    apis = FakeAPIs(email_finder="hunter_email_finder_none")
    result = make_enricher(apis)(
        scored(make_candidate().model_copy(update={"contacts": [founder]}))
    )
    assert apis.calls == ["email-finder", "domain-search", "verify"]
    assert [c.full_name for c in result.contacts] == ["Priya Shah", "Dana Lee"]
    assert [c.is_primary for c in result.contacts] == [False, True]


def test_without_verifier_email_stays_unverified() -> None:
    apis = FakeAPIs()
    result = make_enricher(apis, verifier=False)(scored())
    assert apis.calls == ["domain-search"]
    (contact,) = result.contacts
    assert contact.email_status is EmailStatus.UNVERIFIED


def test_do_not_contact_email_is_never_used() -> None:
    apis = FakeAPIs()
    result = make_enricher(apis, blocked=frozenset({"dana@acme.com"}))(scored())
    assert apis.calls == ["domain-search", "verify"]  # dana is never verified
    assert [c.email for c in result.contacts] == ["sam@acme.com"]


@pytest.mark.parametrize(
    ("candidate", "reason"),
    [
        (
            scored(make_candidate(company="u/someone", website=None, source="social")),
            "no company",
        ),
        (scored(make_candidate(contacts=[{"email": "a@acme.com"}])), "email already known"),
    ],
)
def test_skips_cost_no_lookups(candidate: LeadCandidate, reason: str) -> None:
    apis = FakeAPIs()
    result = make_enricher(apis)(candidate)
    assert apis.requests == []
    assert result.signal.metadata["enrichment"] == {"skipped": reason}


def test_run_limit_caps_lookups() -> None:
    apis = FakeAPIs(verify="millionverifier_ok")
    enrich = make_enricher(apis, max_lookups=1)
    enrich(scored())
    second = enrich(scored(make_candidate(website="https://beta.io", url="https://j.example/2")))
    assert apis.calls.count("domain-search") == 1
    assert second.signal.metadata["enrichment"] == {"skipped": "run limit reached"}


def test_rejected_hunter_key_stops_lookups_for_the_run() -> None:
    apis, errors = FakeAPIs(hunter_status=401), Errors()
    enrich = make_enricher(apis, errors=errors)
    first = enrich(scored())
    second = enrich(scored(make_candidate(website="https://beta.io", url="https://j.example/2")))

    assert apis.calls == ["domain-search"]
    assert first.contacts == [] and second.contacts == []
    assert second.signal.metadata["enrichment"] == {"skipped": "provider stopped"}
    ((message, _),) = errors.calls
    assert "HTTP 401" in message and "No user found" in message
    assert HUNTER_KEY not in message


def test_rejected_verifier_key_keeps_emails_unverified() -> None:
    apis, errors = FakeAPIs(verify="millionverifier_bad_key"), Errors()
    enrich = make_enricher(apis, errors=errors)
    first = enrich(scored())
    second = enrich(scored(make_candidate(url="https://j.example/2")))

    assert apis.calls == ["domain-search", "verify", "domain-search"]
    assert first.contacts[0].email_status is EmailStatus.UNVERIFIED
    assert second.contacts[0].email_status is EmailStatus.UNVERIFIED
    ((message, _),) = errors.calls
    assert "apikey_not_found" in message and MV_KEY not in message


def test_server_error_is_recorded_without_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agent.core.http.time.sleep", lambda _: None)
    errors = Errors()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.hunter.io":
            return httpx.Response(200, json=fixture("hunter_domain_search"))
        return httpx.Response(500)

    transport = httpx.MockTransport(handler)
    enrich = Enricher(
        [Hunter(HUNTER_KEY, transport)],
        MillionVerifier(MV_KEY, transport),
        is_blocked=lambda _: False,
        report_error=errors,
    )
    result = enrich(scored())
    assert result.contacts == []
    ((message, context),) = errors.calls
    assert message == "enrichment failed: MillionVerifier returned HTTP 500"
    assert MV_KEY not in json.dumps(result.signal.metadata)
    assert context["domain"] == "acme.com"


DANA = ContactIn(full_name="Dana Lee", role="Co-Founder & CEO")


def test_apollo_searches_free_then_reveals_only_the_best_pick() -> None:
    apis = FakeAPIs()
    result = make_enricher(apis, providers=["apollo"])(scored())

    assert apis.calls == ["api_search", "match", "verify"]
    (search,) = apis.params("api_search")
    assert search.get_list("q_organization_domains_list[]") == ["acme.com"]
    assert "founder" in search.get_list("person_seniorities[]")
    # Dana (CEO) is revealed by id; Sam (engineering) and Kim (no email) aren't.
    (match,) = apis.params("match")
    assert dict(match) == {"id": "6650a1b2c3d4e5f6a7b8c902"}
    (contact,) = result.contacts
    assert (contact.full_name, contact.role, contact.email) == (
        "Dana Lee",
        "Co-Founder & CEO",
        "dana@acme.com",
    )
    assert contact.email_status is EmailStatus.VALID
    assert contact.found_via == "apollo:domain_search"
    assert contact.linkedin_url == "http://www.linkedin.com/in/dana-lee-example"
    assert contact.x_url == "https://twitter.com/danalee"
    assert result.signal.metadata["enrichment"] == {
        "provider": "apollo",
        "method": "domain_search",
        "verified": {"dana@acme.com": "ok"},
        "found": True,
    }


def test_apollo_finds_a_named_founder_by_name_and_domain() -> None:
    apis = FakeAPIs()
    result = make_enricher(apis, providers=["apollo"])(scored(make_candidate(contacts=[DANA])))
    assert apis.calls == ["match", "verify"]
    (match,) = apis.params("match")
    assert dict(match) == {"name": "Dana Lee", "domain": "acme.com"}
    assert result.contacts[0].found_via == "apollo:email_finder"


def test_apollo_name_without_a_match_falls_back_to_its_search() -> None:
    def match(request: httpx.Request) -> Answer:
        return "apollo_match_none" if "name" in request.url.params else "apollo_match_dana"

    apis = FakeAPIs(match=match)
    result = make_enricher(apis, providers=["apollo"])(scored(make_candidate(contacts=[DANA])))
    assert apis.calls == ["match", "api_search", "match", "verify"]
    assert result.contacts[0].found_via == "apollo:domain_search"


def test_apollo_match_at_another_company_is_not_used() -> None:
    # Apollo also matches people who used to work at the domain.
    moved = fixture("apollo_match_dana")
    moved["person"]["email"] = "dana@newco.io"
    apis = FakeAPIs(match=moved)
    result = make_enricher(apis, providers=["apollo"])(scored())
    assert apis.calls == ["api_search", "match", "match"]  # Dana, then Sam: no verification
    assert result.contacts == []
    assert result.signal.metadata["enrichment"]["found"] is False


def test_prospeo_reveals_only_verified_people_by_id() -> None:
    apis = FakeAPIs()
    result = make_enricher(apis, providers=["prospeo"])(scored())

    assert apis.calls == ["search-person", "enrich-person", "verify"]
    (search,) = apis.bodies("search-person")
    assert search["filters"]["company"] == {"websites": {"include": ["acme.com"]}}
    assert "C-Suite" in search["filters"]["person_seniority"]["include"]
    (enrich,) = apis.bodies("enrich-person")
    assert enrich == {
        "only_verified_email": True,
        "data": {"person_id": "aaaa00000000000000000002"},
    }
    (contact,) = result.contacts
    assert (contact.email, contact.found_via) == ("dana@acme.com", "prospeo:domain_search")


def test_prospeo_no_match_falls_back_to_its_search() -> None:
    def enrich(request: httpx.Request) -> Answer:
        named = "full_name" in json.loads(request.content)["data"]
        return (400, "prospeo_no_match") if named else "prospeo_enrich_dana"

    apis = FakeAPIs(enrich_person=enrich)
    result = make_enricher(apis, providers=["prospeo"])(scored(make_candidate(contacts=[DANA])))
    assert apis.calls == ["enrich-person", "search-person", "enrich-person", "verify"]
    assert apis.bodies("enrich-person")[0]["data"] == {
        "full_name": "Dana Lee",
        "company_website": "acme.com",
    }
    assert result.contacts[0].email == "dana@acme.com"


def test_masked_prospeo_email_is_not_used() -> None:
    masked = fixture("prospeo_enrich_dana")
    masked["person"]["email"]["email"] = "dana.*****@acme.com"
    apis = FakeAPIs(enrich_person=masked)
    result = make_enricher(apis, providers=["prospeo"])(scored())
    assert "verify" not in apis.calls and result.contacts == []


def test_next_provider_is_asked_when_one_finds_nothing() -> None:
    apis = FakeAPIs(api_search={"total_entries": 0, "people": []})
    result = make_enricher(apis, providers=["apollo", "prospeo", "hunter"])(scored())

    assert apis.calls == ["api_search", "search-person", "enrich-person", "verify"]
    assert result.contacts[0].found_via == "prospeo:domain_search"
    assert result.signal.metadata["enrichment"] == {
        "provider": "prospeo",
        "method": "domain_search",
        "verified": {"dana@acme.com": "ok"},
        "found": True,
        "attempts": [
            {"provider": "apollo", "method": "domain_search", "found": False},
            {"provider": "prospeo", "method": "domain_search", "found": True},
        ],
    }


def test_an_email_rejected_by_one_provider_is_not_verified_again() -> None:
    def verify(email: str) -> str:
        return "millionverifier_invalid" if email == "dana@acme.com" else "millionverifier_ok"

    dana_only = {"people": [fixture("apollo_search")["people"][1]]}
    apis = FakeAPIs(api_search=dana_only, verify=verify)
    result = make_enricher(apis, providers=["apollo", "hunter"])(scored())
    # Hunter lists Dana too; she is skipped and Sam is verified instead.
    assert apis.calls == ["api_search", "match", "verify", "domain-search", "verify"]
    assert result.contacts[0].email == "sam@acme.com"
    assert result.signal.metadata["enrichment"]["verified"] == {
        "dana@acme.com": "invalid",
        "sam@acme.com": "ok",
    }


def test_out_of_credits_stops_that_provider_only() -> None:
    errors = Errors()
    apis = FakeAPIs(search_person=(400, "prospeo_no_credits"))
    enrich = make_enricher(apis, providers=["prospeo", "hunter"], errors=errors)
    first = enrich(scored())
    second = enrich(scored(make_candidate(url="https://j.example/2")))

    assert apis.calls == ["search-person", "domain-search", "verify", "domain-search", "verify"]
    assert first.contacts[0].found_via == "hunter:domain_search"
    assert first.signal.metadata["enrichment"]["attempts"][0] == {
        "provider": "prospeo",
        "error": "Prospeo returned HTTP 400: INSUFFICIENT_CREDITS",
    }
    assert "attempts" not in second.signal.metadata["enrichment"]  # only Hunter left
    ((message, _),) = errors.calls
    assert message.startswith("enrichment stopped for this run: Prospeo")
    assert PROSPEO_KEY not in message


def test_rejected_apollo_key_is_reported_without_the_key() -> None:
    errors = Errors()
    apis = FakeAPIs(api_search=(401, "apollo_auth_failed"))
    result = make_enricher(apis, providers=["apollo"], errors=errors)(scored())
    assert result.signal.metadata["enrichment"] == {
        "error": "Apollo returned HTTP 401: This API key is not valid."
    }
    ((message, _),) = errors.calls
    assert "HTTP 401" in message and APOLLO_KEY not in message


def test_each_provider_has_its_own_run_limit() -> None:
    apis = FakeAPIs()
    enrich = make_enricher(apis, providers=["apollo", "hunter"], max_lookups={"apollo": 1})
    enrich(scored())
    second = enrich(scored(make_candidate(website="https://beta.io", url="https://j.example/2")))
    assert apis.calls.count("api_search") == 1
    assert second.signal.metadata["enrichment"]["provider"] == "hunter"


def test_providers_are_used_in_order_when_they_have_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, key in (("HUNTER", HUNTER_KEY), ("APOLLO", APOLLO_KEY), ("PROSPEO", PROSPEO_KEY)):
        monkeypatch.setenv(f"{name}_API_KEY", key)
    repo = MemoryRepository()
    with RunRecorder(repo, "job_posting") as run:
        enricher = cli.build_enricher(
            Settings(_env_file=None), repo, run, dry_run=False, enrich=False
        )
    assert enricher is not None
    assert [f.name for f in enricher.finders] == ["apollo", "prospeo", "hunter"]
    assert enricher.lookups_left == {"apollo": 20, "prospeo": 20, "hunter": 10}


def test_apollo_contact_lookups_come_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Settings page's "Contact lookups per run" (app_settings) caps Apollo;
    0 leaves Apollo out and the other providers still run."""
    for name, key in (("HUNTER", HUNTER_KEY), ("APOLLO", APOLLO_KEY)):
        monkeypatch.setenv(f"{name}_API_KEY", key)
    repo = MemoryRepository()
    repo.apollo_contacts = 35
    with RunRecorder(repo, "job_posting") as run:
        enricher = cli.build_enricher(
            Settings(_env_file=None), repo, run, dry_run=False, enrich=False
        )
        assert enricher is not None and enricher.lookups_left["apollo"] == 35

        repo.apollo_contacts = 0
        enricher = cli.build_enricher(
            Settings(_env_file=None), repo, run, dry_run=False, enrich=False
        )
        assert enricher is not None and [f.name for f in enricher.finders] == ["hunter"]

        monkeypatch.delenv("HUNTER_API_KEY")
        assert (
            cli.build_enricher(Settings(_env_file=None), repo, run, dry_run=False, enrich=False)
            is None
        )


def run_pipeline(ai: FakeAI, enrich: Enricher, repo: MemoryRepository) -> None:
    with RunRecorder(repo, "job_posting") as run:
        process_candidate(make_candidate(), repo, run, Assessor(ai, run.add_tokens, enrich))


def test_pipeline_enriches_before_drafting() -> None:
    # FakeAI extracts "Dana Lee (CTO)"; Hunter can't find her by name, the
    # domain search can, and her contact is filled in rather than duplicated.
    repo, ai = MemoryRepository(), FakeAI(score=8)
    apis = FakeAPIs(email_finder="hunter_email_finder_none")
    run_pipeline(ai, make_enricher(apis), repo)
    assert apis.calls == ["email-finder", "domain-search", "verify"]

    # The draft prompt knows the contact found.
    draft_prompt = next(user for task, user in ai.calls if task == "draft")
    assert "Contact email known: yes" in draft_prompt
    (dana,) = repo.contacts
    assert (dana["email"], dana["role"], dana["email_status"]) == ("dana@acme.com", "CTO", "valid")
    assert dana["is_primary"] is True
    (draft,) = repo.outreach
    assert draft["contact_id"] == dana["id"]


def test_rejected_lead_is_searched_and_drafted() -> None:
    """No score gate: a low scorer gets a contact and a draft, and stays rejected."""
    repo, apis = MemoryRepository(), FakeAPIs(email_finder="hunter_email_finder_none")
    run_pipeline(FakeAI(score=2), make_enricher(apis), repo)
    assert "domain-search" in apis.calls
    (lead,) = repo.leads.values()
    assert lead["status"] == "rejected"
    assert [c["email"] for c in repo.contacts if c["email"]] == ["dana@acme.com"]
    assert len(repo.outreach) == 1


def test_dry_run_needs_enrich_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HUNTER_API_KEY", HUNTER_KEY)
    repo = MemoryRepository()
    with RunRecorder(repo, "fixture") as run:
        settings = Settings(_env_file=None)
        assert cli.build_enricher(settings, repo, run, dry_run=True, enrich=False) is None
        enricher = cli.build_enricher(settings, repo, run, dry_run=True, enrich=True)
        assert enricher is not None and enricher.verifier is None  # no MillionVerifier key
        assert cli.build_enricher(settings, repo, run, dry_run=False, enrich=False) is not None


def test_no_provider_key_turns_enrichment_off() -> None:
    repo = MemoryRepository()
    with RunRecorder(repo, "job_posting") as run:
        settings = Settings(_env_file=None)
        assert cli.build_enricher(settings, repo, run, dry_run=False, enrich=False) is None
    (row,) = repo.runs.values()
    assert row["status"] == RunStatus.SUCCESS.value


# --- leads without a website ----------------------------------------------------


def apollo_company_routes(found: bool) -> dict[str, Route]:
    org = {"id": "org1", "name": "Acme, Inc.", "primary_domain": "acme.com", "city": "Austin"}
    return {
        "search": {"organizations": [org] if found else []},
        "enrich": {"organization": {**org, "industry": "software"}},
    }


def no_website(**extra: Any) -> LeadCandidate:
    return scored(make_candidate(website=None, **extra))


def test_website_by_name_then_the_usual_search() -> None:
    """A job post without a link: Apollo finds the company's website by its
    exact name, then the domain search finds the contact."""
    apis = FakeAPIs(**apollo_company_routes(found=True))
    result = make_enricher(apis, providers=["apollo"])(no_website())
    assert result.domain == "acme.com" and result.website == "https://acme.com"
    assert apis.calls[:2] == ["search", "enrich"]
    note = result.signal.metadata["enrichment"]
    assert note["domain_from"] == "apollo:company_name" and note["found"] is True
    assert [c.email for c in result.contacts] == ["dana@acme.com"]


def test_named_person_by_name_and_company() -> None:
    """No website anywhere: the named CEO is looked up by name + company; the
    email is kept because Apollo lists Acme as her employer, and its domain
    becomes the lead's website."""
    apis = FakeAPIs(**apollo_company_routes(found=False))
    lead = no_website(contacts=[{"full_name": "Dana Lee", "role": "CEO"}])
    result = make_enricher(apis, providers=["apollo"])(lead)
    match = apis.params("match")[-1]
    assert (match["name"], match["organization_name"]) == ("Dana Lee", "Acme")
    assert result.domain == "acme.com"
    (dana,) = result.contacts
    assert (dana.email, dana.found_via, dana.email_status) == (
        "dana@acme.com",
        "apollo:name_finder",
        EmailStatus.VALID,
    )
    note = result.signal.metadata["enrichment"]
    assert note["domain_from"] == "apollo:name_finder" and note["method"] == "name_finder"


def test_name_match_at_another_employer_is_refused() -> None:
    apis = FakeAPIs(**apollo_company_routes(found=False))
    lead = no_website(company="Globex", contacts=[{"full_name": "Dana Lee", "role": "CEO"}])
    result = make_enricher(apis, providers=["apollo"])(lead)
    assert result.domain is None
    assert not result.emails
    assert result.signal.metadata["enrichment"]["found"] is False


def test_free_mail_from_a_name_match_is_refused() -> None:
    person = fixture("apollo_match_dana")
    person["person"]["email"] = "dana.lee@gmail.com"
    apis = FakeAPIs(**apollo_company_routes(found=False), match=person)
    lead = no_website(contacts=[{"full_name": "Dana Lee", "role": "CEO"}])
    result = make_enricher(apis, providers=["apollo"])(lead)
    assert result.domain is None and not result.emails
    assert result.signal.metadata["enrichment"]["verified"] == {"dana.lee@gmail.com": "free_mail"}


def test_next_provider_is_asked_by_name() -> None:
    """Apollo knows nobody; Hunter's email finder by company name does."""
    apis = FakeAPIs(
        **apollo_company_routes(found=False),
        match="apollo_match_none",
        domain_search=lambda r: (
            {"data": {}} if "company" in r.url.params else "hunter_domain_search"
        ),
    )
    lead = no_website(contacts=[{"full_name": "Priya Shah", "role": "Founder"}])
    result = make_enricher(apis, providers=["apollo", "hunter"])(lead)
    finder = apis.params("email-finder")[-1]
    assert (finder["company"], finder["full_name"]) == ("Acme", "Priya Shah")
    assert result.domain == "acme.com"
    assert result.contacts[0].found_via == "hunter:name_finder"


def test_form_d_leads_skip_the_website_lookup() -> None:
    """The Form D source already looked the company up by name."""
    apis = FakeAPIs()
    lead = no_website(contacts=[{"full_name": "Dana Lee", "role": "Executive Officer"}])
    lead = lead.model_copy(
        update={"signal": lead.signal.model_copy(update={"platform": "sec_form_d"})}
    )
    result = make_enricher(apis, providers=["apollo"])(lead)
    assert "search" not in apis.calls
    assert result.domain == "acme.com"


def test_no_website_and_nobody_named() -> None:
    apis = FakeAPIs(**apollo_company_routes(found=False))
    result = make_enricher(apis, providers=["apollo"])(no_website())
    assert result.signal.metadata["enrichment"] == {"skipped": "no website or named person"}


def test_website_budget_used_up_is_retried_later() -> None:
    apis = FakeAPIs(**apollo_company_routes(found=False))
    enricher = make_enricher(apis, providers=["apollo"])
    enricher.website_lookups_left = {"apollo": 0, "hunter": 0}
    result = enricher(no_website())
    assert apis.requests == []
    assert result.signal.metadata["enrichment"] == {"skipped": "run limit reached"}


APOLLO_NO_CREDITS = (422, {"error": "You have insufficient credits! Upgrade your plan."})


def test_website_lookup_without_credits_is_retried_later() -> None:
    """Apollo is out of credits: the company wasn't looked up, so the lead is
    searched again on a later run rather than marked as having no website."""
    apis = FakeAPIs(search=APOLLO_NO_CREDITS)
    errors = Errors()
    result = make_enricher(apis, providers=["apollo"], errors=errors)(no_website())
    assert result.signal.metadata["enrichment"] == {"skipped": "run limit reached"}
    assert "website lookup stopped" in errors.calls[0][0]


def test_website_found_for_a_stored_company_merges_into_it() -> None:
    """The name lookup finds acme.com, already a lead: the new post becomes a
    signal of that lead instead of a second Acme."""
    repo = MemoryRepository()
    existing = repo.create_lead(make_candidate(url="https://jobs.example.com/old"))
    apis = FakeAPIs(**apollo_company_routes(found=False))
    post = make_candidate(
        website=None, url="https://jobs.example.com/new",
        contacts=[{"full_name": "Dana Lee", "role": "CEO"}],
    )  # fmt: skip
    with RunRecorder(repo, "job_posting") as run:
        enrich = make_enricher(apis, providers=["apollo"])
        process_candidate(post, repo, run, Assessor(FakeAI(score=8), run.add_tokens, enrich))
    assert list(repo.leads) == [existing]
    assert repo.signals["https://jobs.example.com/new"]["lead_id"] == str(existing)


# --- email catch-up for older leads (agent/main.py email_backlog) --------------


def stored_lead(
    repo: MemoryRepository,
    *,
    score: int,
    url: str,
    note: dict[str, Any] | None = None,
    draft: bool = True,
    source: str = "job_posting",
    **candidate: Any,
) -> Any:
    lead = scored(make_candidate(url=url, source=source, **candidate), score=score)
    if note is not None:
        metadata = {**lead.signal.metadata, "enrichment": note}
        lead = lead.model_copy(
            update={"signal": lead.signal.model_copy(update={"metadata": metadata})}
        )
    if draft:
        outreach = OutreachDraft(channel=Channel.EMAIL, subject="s", body="b")
        lead = lead.model_copy(update={"outreach": outreach})
    return repo.create_lead(lead)


def catch_up_repo() -> tuple[MemoryRepository, dict[str, Any]]:
    repo = MemoryRepository()
    ids = {
        # Rejected before every lead was searched: no search, no draft.
        "reject": stored_lead(repo, score=2, url="https://j.example/1", draft=False),
        # Scored 5 and skipped by the old rule; no website, a named founder.
        "low": stored_lead(
            repo,
            score=5,
            url="https://j.example/2",
            website=None,
            note={"skipped": "no domain"},
            contacts=[{"full_name": "Priya Shah", "role": "Founder"}],
        ),
        # Already searched under the current rules: left alone.
        "searched": stored_lead(
            repo,
            score=7,
            url="https://j.example/3",
            company="Gamma",
            website="https://gamma.io",
            note={"provider": "hunter", "method": "domain_search", "found": False},
        ),
        "has_email": stored_lead(
            repo,
            score=7,
            url="https://j.example/4",
            company="Delta",
            website="https://delta.io",
            contacts=[{"email": "x@delta.io"}],
        ),
        "funding": stored_lead(
            repo,
            score=8,
            url="https://j.example/5",
            company="Eps",
            website="https://eps.io",
            source="funding",
            note={"skipped": "score below 6"},
        ),
    }
    return repo, ids


def catch_up_apis() -> FakeAPIs:
    def domain_search(request: httpx.Request) -> Answer:
        return {"data": {}} if "company" in request.url.params else "hunter_domain_search"

    return FakeAPIs(domain_search=domain_search)


def test_email_catch_up() -> None:
    repo, ids = catch_up_repo()
    ai = FakeAI()
    with RunRecorder(repo, "job_posting") as run:
        assess = Assessor(ai, run.add_tokens, make_enricher(catch_up_apis()))
        saved = cli.email_backlog("job_posting", repo, run, assess)
    assert saved == 2 and run.stats.leads_updated == 2

    def emails(lead: Any) -> list[str]:
        return [c["email"] for c in repo.contacts if c["lead_id"] == str(lead) and c["email"]]

    # The once-rejected lead: a contact and a draft, and still rejected.
    assert emails(ids["reject"]) == ["dana@acme.com"]
    assert repo.leads[ids["reject"]]["status"] == "rejected"
    assert [o["lead_id"] for o in repo.outreach].count(str(ids["reject"])) == 1
    assert ai.tasks == ["draft"]  # only the lead without a draft
    # The no-website lead: found by name; acme.com is the other lead's domain,
    # so its own domain stays empty (no duplicate), but the email is kept.
    assert emails(ids["low"]) == ["priya@acme.com"]
    assert repo.leads[ids["low"]]["domain"] is None
    assert emails(ids["searched"]) == [] and emails(ids["has_email"]) == ["x@delta.io"]
    assert emails(ids["funding"]) == []
    notes = [a["note"] for a in repo.activities if a["type"] == "contact_search"]
    assert notes == [
        "contact found: dana@acme.com (hunter:domain_search); draft written",
        "contact found: priya@acme.com (hunter:name_finder)",
    ]
    # Nothing is picked again.
    assert repo.leads_without_email("job_posting", 30) == []


def test_email_catch_up_cut_by_the_run_cap_is_retried() -> None:
    """No lookups left: the catch-up leaves every lead as it was."""
    repo, ids = catch_up_repo()
    with RunRecorder(repo, "job_posting") as run:
        enrich = make_enricher(catch_up_apis(), max_lookups=0)
        assess = Assessor(FakeAI(), run.add_tokens, enrich)
        assert cli.email_backlog("job_posting", repo, run, assess) == 0
    assert not [a for a in repo.activities if a["type"] == "contact_search"]
    waiting = {s.lead_id for s in repo.leads_without_email("job_posting", 30)}
    assert waiting == {ids["reject"], ids["low"]}


def test_email_catch_up_stops_when_every_provider_stopped() -> None:
    """Hunter refuses the key (out of credits alike) on the first lead: the
    catch-up stops there instead of marking the rest, and the first lead,
    whose lookup failed, is searched again later too."""
    repo, ids = catch_up_repo()
    with RunRecorder(repo, "job_posting") as run:
        enrich = make_enricher(FakeAPIs(hunter_status=401))
        assess = Assessor(FakeAI(), run.add_tokens, enrich)
        assert cli.email_backlog("job_posting", repo, run, assess) == 1
    assert len([a for a in repo.activities if a["type"] == "contact_search"]) == 1
    waiting = {s.lead_id for s in repo.leads_without_email("job_posting", 30)}
    assert waiting == {ids["reject"], ids["low"]}


@pytest.mark.parametrize(
    ("note", "contacts", "searched_again"),
    [
        (None, [], True),
        ({"skipped": "provider stopped"}, [], True),
        ({"skipped": "run limit reached"}, [], True),
        ({"skipped": "score below 6"}, [], True),
        ({"error": "Hunter returned HTTP 500"}, [], True),
        ({"provider": "hunter", "method": "domain_search", "found": False}, [], False),
        ({"skipped": "no website or named person"}, [], False),
        ({"skipped": "no company"}, [], False),
        (None, [{"email": "a@b.co"}], False),
    ],
)
def test_needs_email_search(
    note: dict[str, Any] | None, contacts: list[dict[str, Any]], searched_again: bool
) -> None:
    metadata = {} if note is None else {"enrichment": note}
    assert needs_email_search({"metadata": metadata}, contacts) is searched_again


def test_email_catch_up_dry_run_writes_nothing() -> None:
    repo, _ = catch_up_repo()
    out = io.StringIO()
    dry = DryRunRepository(reader=repo, out=out)
    contacts_before = len(repo.contacts)
    with RunRecorder(dry, "job_posting") as run:
        assess = Assessor(FakeAI(), run.add_tokens, make_enricher(catch_up_apis()))
        cli.email_backlog("job_posting", dry, run, assess)
    assert len(repo.contacts) == contacts_before
    lines = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [line["action"] for line in lines] == ["save_enrichment", "save_enrichment"]


def test_no_contact_search_no_catch_up() -> None:
    repo, _ = catch_up_repo()
    ai = FakeAI()
    with RunRecorder(repo, "job_posting") as run:
        assert cli.email_backlog("job_posting", repo, run, Assessor(ai, run.add_tokens)) == 0
    assert ai.tasks == []
