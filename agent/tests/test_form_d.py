"""SEC Form D (funding source, platform sec_form_d). Fixtures are real EDGAR
files from 2026-12-16: the daily form index (trimmed) and seven filings."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from agent import main as cli
from agent.core.config import Settings
from agent.core.db import MemoryRepository, PlatformRow
from agent.core.models import LeadSource, RunStatus, SourceConfig
from agent.enrich.website import normalize_company_name, search_name
from agent.sources import form_d
from agent.sources.form_d import (
    DEFAULT_CONFIG,
    FormDFilters,
    IndexEntry,
    company_url,
    index_url,
    parse_daily_index,
    parse_form_d,
    pick_apollo_match,
    to_candidate,
)
from agent.sources.funding import FundingNewsSource

from .conftest import FakeAI

FIXTURES = Path(__file__).parent / "fixtures" / "form_d"
INDEX = (FIXTURES / "form.20261216.idx").read_text()
TODAY = date(2026, 12, 17)
APOLLO = "https://api.apollo.io/api/v1"
HUNTER_URL = "https://api.hunter.io/v2/domain-search"
MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"

# Accession -> what the filing is.
UNTRIVIAL = "0002167049-26-000001"  # 2026 Delaware startup, $282,525 in SAFEs
ACCLAIM = "0002165715-26-000001"  # 2025 software company, $7.4M
FUND = "0001315863-26-000825"  # private equity fund (LP)
GENSLER = "0000821182-26-000001"  # architecture firm, decades old
CAULDRANT = "0002170341-26-000001"  # Madrid startup, $15k
SPV = "0002163379-26-000001"  # Gaingels SPV
PETFIVE = "0002014531-26-000004"  # pet brand ("Other" industry)


def filing(accession: str) -> form_d.FormDFiling:
    return parse_form_d((FIXTURES / f"{accession}.xml").read_bytes())


def entry(accession: str) -> IndexEntry:
    return next(e for e in parse_daily_index(INDEX) if e.accession == accession)


def test_daily_index_lists_form_d_filings_only() -> None:
    entries = parse_daily_index(INDEX)
    assert {e.form for e in entries} == {"D", "D/A"}
    assert sum(e.form == "D" for e in entries) == 7
    untrivial = entry(UNTRIVIAL)
    assert (untrivial.company, untrivial.cik, untrivial.filed) == (
        "Untrivial, Inc.",
        "2167049",
        date(2026, 12, 16),
    )
    assert untrivial.doc_url == (
        "https://www.sec.gov/Archives/edgar/data/2167049/000216704926000001/primary_doc.xml"
    )
    # Names with spaces and "&" survive the fixed-width columns.
    assert entry(GENSLER).company == "M ARTHUR GENSLER JR & ASSOCIATES INC"
    assert index_url(date(2026, 12, 16)).endswith("/daily-index/2026/QTR4/form.20261216.idx")


def test_parses_a_startup_filing() -> None:
    f = filing(UNTRIVIAL)
    assert (f.cik, f.name, f.entity_type) == ("2167049", "Untrivial, Inc.", "Corporation")
    assert (f.city, f.state, f.is_us) == ("LEWES", "DE", True)
    assert (f.year_of_inc, f.within_five_years) == (2026, True)
    assert f.industry == "Other Technology"
    assert f.amount_sold == Decimal("282525")
    assert f.offering_amount == "Indefinite"
    assert f.first_sale == date(2026, 10, 19)
    assert f.is_safe and not f.is_amendment
    # The signer's title (CEO) is used as the role.
    assert [(p.name, p.role, p.is_executive) for p in f.people] == [("Prateek Karnal", "CEO", True)]


def test_entities_are_not_people() -> None:
    names = [p.name for p in filing(FUND).people]
    assert names == ["Christopher Hentemann"]  # the GP and manager entities are dropped


@pytest.mark.parametrize(
    ("accession", "reason"),
    [
        (UNTRIVIAL, None),
        (ACCLAIM, None),
        (FUND, "name"),
        (GENSLER, "industry 'Other'"),
        (CAULDRANT, "amount sold 15000"),
        (SPV, "industry 'Other'"),
        (PETFIVE, "industry 'Other'"),
    ],
)
def test_filters(accession: str, reason: str | None) -> None:
    filters = FormDFilters.from_config(DEFAULT_CONFIG)
    assert filters.why_not(filing(accession), TODAY) == reason


def test_filters_age_and_size() -> None:
    f = filing(UNTRIVIAL)
    filters = FormDFilters.from_config({"max_age_days": 30, "min_amount_sold": 1})
    assert filters.why_not(f, TODAY) == "first sale 2026-10-19"
    assert FormDFilters.from_config({"max_amount_sold": 100_000}).why_not(f, TODAY) == (
        "amount sold 282525"
    )
    old = form_d.FormDFiling(**{**f.__dict__, "within_five_years": False, "year_of_inc": 2015})
    assert FormDFilters.from_config({}).why_not(old, TODAY) == "not incorporated within 5 years"


def test_non_us_issuer_gets_its_country() -> None:
    f = filing(CAULDRANT)
    assert (f.state, f.is_us, f.place) == ("U3", False, "SPAIN")
    candidate = to_candidate(f, entry(CAULDRANT))
    assert (candidate.country, candidate.city) == ("Spain", "Madrid")


@pytest.mark.parametrize(
    ("name", "normalized"),
    [
        ("Untrivial, Inc.", "untrivial"),
        ("SOVRA AI, Inc.", "sovra ai"),
        ("Beckley Clinical, P.B.C.", "beckley clinical"),
        ("Super Innovation Company, LLC", "super innovation"),
        ("Farm Profit Manager, Inc.", "farm profit manager"),
        ("Untrivial", "untrivial"),
    ],
)
def test_normalize_company_name(name: str, normalized: str) -> None:
    assert normalize_company_name(name) == normalized


@pytest.mark.parametrize(
    ("name", "searched"),
    [
        ("Acclaim Software, Inc.", "Acclaim Software"),
        ("Super Innovation Company, LLC", "Super Innovation"),
        ("Beckley Clinical, P.B.C.", "Beckley Clinical"),
        ("Interactive Media Inc", "Interactive Media"),
        ("SOVRA AI, Inc.", "SOVRA AI"),
        ("Inc.", "Inc."),
    ],
)
def test_search_name_drops_the_legal_suffix(name: str, searched: str) -> None:
    assert search_name(name) == searched


def apollo_org(name: str, domain: str, city: str | None = None, **extra: Any) -> dict[str, Any]:
    return {"id": f"id-{domain}", "name": name, "primary_domain": domain, "city": city, **extra}


def test_apollo_match_needs_the_same_name() -> None:
    f = filing(UNTRIVIAL)
    assert pick_apollo_match(f, [apollo_org("Untrivial", "untrivial.ai")])["primary_domain"] == (
        "untrivial.ai"
    )
    # A similar name is not the same company.
    assert pick_apollo_match(f, [apollo_org("Untrivial Labs", "untriviallabs.com")]) is None
    # No domain, no match.
    assert pick_apollo_match(f, [{"id": "1", "name": "Untrivial"}]) is None
    # Two with the same name: only the one in the filing's city, else none.
    two = [apollo_org("Untrivial", "a.com", "Austin"), apollo_org("Untrivial", "b.com", "Lewes")]
    assert pick_apollo_match(f, two)["primary_domain"] == "b.com"
    assert pick_apollo_match(f, [two[0], apollo_org("Untrivial", "c.com", "Paris")]) is None


def test_candidate_from_a_filing() -> None:
    c = to_candidate(filing(UNTRIVIAL), entry(UNTRIVIAL))
    assert c.company_name == "Untrivial, Inc."
    assert (c.domain, c.country, c.city) == (None, "United States", "Lewes")
    assert (c.funding_amount, c.funding_round, c.funding_date) == (
        Decimal("282525"),
        "SAFE",
        date(2026, 10, 19),
    )
    assert c.signal.source is LeadSource.FUNDING
    assert c.signal.platform == "sec_form_d"
    assert c.signal.source_url == company_url("0002167049")
    assert c.signal.source_url == (
        "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=2167049&type=D"
    )
    assert c.signal.title == "Filed SEC Form D: $282,525 sold (SAFE)"
    assert "Prateek Karnal (CEO)" in (c.signal.raw_text or "")
    assert c.signal.metadata["ai_prompts"] == {"extract": "provider_data"}
    assert c.signal.metadata["accession"] == UNTRIVIAL
    assert [(p.full_name, p.role) for p in c.contacts] == [("Prateek Karnal", "CEO")]


def routes(*, apollo: bool = True) -> dict[str, httpx.Response]:
    """EDGAR for 2026-12-16 (the 15th has no index: 404), plus Apollo knowing
    Untrivial (untrivial.ai) and not Acclaim."""
    found: dict[str, httpx.Response] = {
        index_url(date(2026, 12, 16)): httpx.Response(200, text=INDEX),
        index_url(date(2026, 12, 15)): httpx.Response(404),
        index_url(date(2026, 12, 14)): httpx.Response(404),
    }
    for e in parse_daily_index(INDEX):
        path = FIXTURES / f"{e.accession}.xml"
        if path.exists():
            found[e.doc_url] = httpx.Response(200, content=path.read_bytes())
    return found


def run(
    monkeypatch: pytest.MonkeyPatch,
    *,
    apollo_key: str | None = "k",
    hunter_key: str | None = None,
    edgar: dict[str, httpx.Response] | None = None,
    repo: MemoryRepository | None = None,
    **config: Any,
) -> tuple[RunStatus, MemoryRepository, list[httpx.Request]]:
    seen: list[httpx.Request] = []
    edgar = edgar if edgar is not None else routes()

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        url = str(request.url)
        if url.startswith(f"{APOLLO}/mixed_companies/search"):
            name = request.url.params["q_organization_name"]
            orgs = [apollo_org("Untrivial", "untrivial.ai", "Lewes")] if "Untrivial" in name else []
            return httpx.Response(200, json={"organizations": orgs})
        if url.startswith(f"{APOLLO}/organizations/enrich"):
            org = apollo_org(
                "Untrivial", "untrivial.ai", "Lewes",
                industry="information technology & services",
                estimated_num_employees=4,
                short_description="AI agents for back-office work.",
            )  # fmt: skip
            return httpx.Response(200, json={"organization": org})
        if url.startswith(HUNTER_URL) and callable(edgar.get(HUNTER_URL)):
            return edgar[HUNTER_URL](request)  # type: ignore[operator]
        return edgar.get(url, httpx.Response(404))

    monkeypatch.setattr(FundingNewsSource, "transport", httpx.MockTransport(handle))
    monkeypatch.setattr(form_d, "_today", lambda: TODAY)
    monkeypatch.setattr(form_d.time, "sleep", lambda _s: None)
    repo = repo or MemoryRepository()
    form_config = {**DEFAULT_CONFIG, "request_delay_seconds": 0, **config}
    full = {**FundingNewsSource.default_config, "form_d": form_config}
    repo.source_configs = [SourceConfig(source=LeadSource.FUNDING, name="default", config=full)]
    settings = Settings(_env_file=None, apollo_api_key=apollo_key, hunter_api_key=hunter_key)
    # Contact search (agent/enrich, tested in test_enrich.py) runs for every
    # lead with its own clients: keep it out of these runs.
    monkeypatch.setattr(cli, "build_enricher", lambda *_args, **_kwargs: None)
    ai = FakeAI(score=5)
    status = cli.run_source("funding", settings=settings, repo=repo, dry_run=False, ai=ai)
    return status, repo, seen


def test_end_to_end(monkeypatch: pytest.MonkeyPatch) -> None:
    status, repo, seen = run(monkeypatch)
    assert status is RunStatus.SUCCESS
    leads = {lead["company_name"]: lead for lead in repo.leads.values()}
    assert sorted(leads) == ["Acclaim Software, Inc.", "Untrivial, Inc."]
    untrivial = leads["Untrivial, Inc."]
    assert (untrivial["domain"], untrivial["source_platform"], untrivial["first_source"]) == (
        "untrivial.ai",
        "sec_form_d",
        "funding",
    )
    assert untrivial["description"] == "AI agents for back-office work."
    assert untrivial["company_size"] == "1-10"
    assert leads["Acclaim Software, Inc."]["domain"] is None  # no Apollo match
    # The fund was skipped by name before any download; the SPV only after
    # (its name gives nothing away; its industry, "Other", does).
    fetched = {str(r.url) for r in seen}
    assert entry(FUND).doc_url not in fetched
    assert entry(SPV).doc_url in fetched
    assert entry(UNTRIVIAL).doc_url in fetched
    # SEC gets the configured User-Agent; Apollo is asked twice for Untrivial
    # and once (search only) for Acclaim.
    sec = next(r for r in seen if r.url.host == "www.sec.gov")
    assert sec.headers["user-agent"] == "Codify Labs hello@codifylabs.org"
    apollo_paths = [r.url.path.rsplit("/", 1)[-1] for r in seen if r.url.host == "api.apollo.io"]
    assert sorted(apollo_paths) == ["enrich", "search", "search"]
    # The AI extract step is skipped; each lead is scored.
    signal = repo.signals[company_url("2167049")]
    assert signal["metadata"]["ai_prompts"]["extract"] == "provider_data"
    (platform_run,) = [p for p in repo.platform_runs if p.key == "sec_form_d"]
    assert (platform_run.fetched, platform_run.leads_new) == (True, 2)


def hunter_answer(organization: str | None, domain: str | None) -> dict[str, Any]:
    return {"data": {"domain": domain, "organization": organization, "emails": []}, "meta": {}}


def test_hunter_finds_the_website_apollo_doesnt_know(monkeypatch: pytest.MonkeyPatch) -> None:
    edgar = routes()
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params["company"])
        if request.url.params["company"] == "Acclaim Software":
            return httpx.Response(
                200, json=hunter_answer("Acclaim Software", "acclaim-software.com")
            )
        return httpx.Response(200, json=hunter_answer("Someone Else", "else.com"))

    edgar[HUNTER_URL] = answer  # type: ignore[assignment]
    status, repo, _seen = run(monkeypatch, edgar=edgar, hunter_key="h")
    assert status is RunStatus.SUCCESS
    domains = {lead["company_name"]: lead["domain"] for lead in repo.leads.values()}
    # Untrivial: Apollo's exact match; Acclaim: unknown to Apollo, found by Hunter.
    assert domains == {
        "Untrivial, Inc.": "untrivial.ai",
        "Acclaim Software, Inc.": "acclaim-software.com",
    }
    # Hunter is asked only for the company Apollo didn't know, by its name
    # without the legal suffix.
    assert asked == ["Acclaim Software"]
    signal = next(s for s in repo.signals.values() if s["metadata"].get("cik") == "2165715")
    assert signal["metadata"]["website_from"] == "hunter"


def test_hunter_match_needs_the_same_name(monkeypatch: pytest.MonkeyPatch) -> None:
    edgar = routes()
    edgar[HUNTER_URL] = lambda r: httpx.Response(  # type: ignore[assignment]
        200, json=hunter_answer("Acclaim Software Group", "acclaimgroup.com")
    )
    _, repo, _ = run(monkeypatch, edgar=edgar, hunter_key="h")
    acclaim = next(x for x in repo.leads.values() if x["company_name"].startswith("Acclaim"))
    assert acclaim["domain"] is None


def test_hunter_lookups_are_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    edgar = routes()
    calls: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.params["company"])
        return httpx.Response(200, json=hunter_answer(None, None))

    edgar[HUNTER_URL] = answer  # type: ignore[assignment]
    # No Apollo key: every company goes to Hunter, at most 1 this run.
    run(monkeypatch, edgar=edgar, apollo_key=None, hunter_key="h", hunter_lookups_per_run=1)
    assert len(calls) == 1


def test_known_companies_are_not_downloaded_again(monkeypatch: pytest.MonkeyPatch) -> None:
    _, repo, _ = run(monkeypatch)
    _, _, seen = run(monkeypatch, repo=repo)
    fetched = {str(r.url) for r in seen}
    assert entry(UNTRIVIAL).doc_url not in fetched
    assert not any(r.url.host == "api.apollo.io" for r in seen)


def test_without_apollo_key_leads_have_no_website(monkeypatch: pytest.MonkeyPatch) -> None:
    status, repo, seen = run(monkeypatch, apollo_key=None)
    assert status is RunStatus.SUCCESS
    assert {lead["domain"] for lead in repo.leads.values()} == {None}
    assert not any(r.url.host == "api.apollo.io" for r in seen)


def test_apollo_lookups_are_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    _, repo, seen = run(monkeypatch, apollo_lookups_per_run=1)
    assert len(repo.leads) == 2
    searches = [r for r in seen if r.url.path.endswith("/mixed_companies/search")]
    assert len(searches) == 1


# What EDGAR's archive answers for a day without an index (24 and 25 Dec 2026,
# or a date that doesn't exist), and SEC's fair-access block page.
NO_INDEX = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n<Error><Code>AccessDenied</Code>'
    b"<Message>Access Denied</Message><RequestId>X</RequestId></Error>"
)
BLOCKED = "<html><head><title>SEC.gov | Request Rate Threshold Exceeded</title></head></html>"


def test_holidays_without_an_index_are_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """Christmas Eve and Day had no index: the archive answers 403 with its
    storage's AccessDenied error, which isn't SEC refusing us."""
    edgar = routes()
    edgar[index_url(date(2026, 12, 15))] = httpx.Response(403, content=NO_INDEX)
    edgar[index_url(date(2026, 12, 14))] = httpx.Response(403, content=NO_INDEX)
    status, repo, _ = run(monkeypatch, edgar=edgar)
    assert status is RunStatus.SUCCESS
    assert sorted(lead["company_name"] for lead in repo.leads.values()) == [
        "Acclaim Software, Inc.",
        "Untrivial, Inc.",
    ]


def test_no_index_at_all_reads_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    edgar = {
        index_url(date(2026, 12, d)): httpx.Response(403, content=NO_INDEX) for d in (14, 15, 16)
    }
    status, repo, _ = run(monkeypatch, edgar=edgar)
    assert status is RunStatus.SUCCESS
    assert not repo.leads


def test_sec_refusing_stops_form_d(monkeypatch: pytest.MonkeyPatch) -> None:
    refused = {index_url(date(2026, 12, 16)): httpx.Response(403, text=BLOCKED)}
    status, repo, _ = run(monkeypatch, edgar=refused)
    assert status is RunStatus.FAILED
    assert not repo.leads
    (run_row,) = repo.runs.values()
    assert "user_agent" in run_row["errors"][0]["message"]


def test_a_failed_filing_is_recorded_and_the_rest_run(monkeypatch: pytest.MonkeyPatch) -> None:
    edgar = routes()
    edgar[entry(ACCLAIM).doc_url] = httpx.Response(500)
    monkeypatch.setattr("agent.core.http.time.sleep", lambda _s: None, raising=False)
    status, repo, _ = run(monkeypatch, edgar=edgar)
    assert status is RunStatus.PARTIAL
    assert [lead["company_name"] for lead in repo.leads.values()] == ["Untrivial, Inc."]


def test_platform_switched_off_reads_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = MemoryRepository()
    repo.platforms = [PlatformRow("sec_form_d", "funding", enabled=False)]
    _, _, seen = run(monkeypatch, repo=repo)
    assert not seen


def test_migration_seeds_the_default_config() -> None:
    (path,) = MIGRATIONS.glob("*_sec_form_d.sql")
    text = path.read_text()
    first = json.loads(text.split("$form_d$")[1])
    # A later migration raised the Apollo lookups and added Hunter's.
    (later,) = MIGRATIONS.glob("*_form_d_website_lookups.sql")
    raised = later.read_text()
    assert "'{form_d,apollo_lookups_per_run}', '25'" in raised
    assert "'{form_d,hunter_lookups_per_run}', '2'" in raised
    assert {**first, "apollo_lookups_per_run": 25, "hunter_lookups_per_run": 2} == DEFAULT_CONFIG
    seed = (MIGRATIONS.parent / "seed.sql").read_text()
    assert '"user_agent": "Codify Labs hello@codifylabs.org"' in seed
