"""Database search (Apollo + Prospeo company searches): parsing, search
config, caps, platform failures and full runs against saved answers. The
fixtures are invented companies in each provider's documented format."""

import io
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest

from agent import main as cli
from agent.core.config import Settings
from agent.core.db import DryRunRepository, MemoryRepository, PlatformRow
from agent.core.models import LeadSource, RunStatus, SourceConfig
from agent.sources.database import (
    DEFAULT_SEARCHES,
    DatabaseSearchSource,
    Search,
    apollo_params,
    auto_pages,
    parse_apollo,
    parse_prospeo,
)

from .conftest import FakeAI, make_candidate

FIXTURES = Path(__file__).parent / "fixtures" / "database"
MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text())


FUNDED = {
    "name": "Recently funded",
    "platform": "prospeo",
    "signal": "raised a round in the last 30 days",
    "filters": {"company_funding": {"stage": ["Seed", "Series A"], "funding_date": 30}},
}
HIRING = {
    "name": "Hiring developers",
    "platform": "prospeo",
    "signal": "hiring a developer",
    "filters": {"company_job_posting_hiring_for": {"include": ["react developer"]}},
}
APOLLO_FUNDED = {
    "name": "Recently funded (Apollo)",
    "platform": "apollo",
    "signal": "raised a round in the last 30 days",
    "filters": {
        "latest_funding_date_range[min]": "today-30",
        "organization_num_employees_ranges[]": ["1,50"],
    },
}


def config(*searches: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    return {
        "searches": list(searches) or [FUNDED, HIRING, APOLLO_FUNDED],
        "max_new_per_run": 25,
        "apollo_enrich_per_run": 20,
        **overrides,
    }


class Providers:
    """Answers like Apollo and Prospeo; records each request.
    `prospeo_error` / `apollo_error`: (status, body) returned instead."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, Any]] = []  # (provider, path, body or params)
        self.prospeo_error: dict[str, tuple[int, dict[str, Any]]] = {}  # by search filter key
        self.apollo_error: tuple[int, dict[str, Any]] | None = None
        self.keys: list[str] = []
        # Paged Apollo search answers (pages of synthetic companies), instead of
        # the one-page fixture; lookups of these companies answer from them.
        self.apollo_pages: list[list[dict[str, Any]]] | None = None
        self.apollo_lookup_errors: set[str] = set()  # domains whose lookup fails

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = urlsplit(str(request.url))
        if url.hostname == "api.prospeo.io":
            self.keys.append(request.headers.get("X-KEY", ""))
            body = json.loads(request.content)
            self.requests.append(("prospeo", url.path, body))
            first = next(iter(body["filters"]))
            if first in self.prospeo_error:
                status, error = self.prospeo_error[first]
                return httpx.Response(status, json=error)
            if first == "company_funding":
                return httpx.Response(200, json=fixture("prospeo_funded.json"))
            if first == "company_job_posting_hiring_for":
                return httpx.Response(200, json=fixture("prospeo_hiring.json"))
            return httpx.Response(400, json={"error": True, "error_code": "NO_RESULTS"})
        if url.hostname == "api.apollo.io":
            self.keys.append(request.headers.get("x-api-key", ""))
            params = parse_qsl(url.query)
            self.requests.append(("apollo", url.path, params))
            if self.apollo_error:
                return httpx.Response(self.apollo_error[0], json=self.apollo_error[1])
            if url.path.endswith("/mixed_companies/search"):
                if self.apollo_pages is not None:
                    return httpx.Response(200, json=page_answer(self.apollo_pages, params))
                return httpx.Response(200, json=fixture("apollo_search.json"))
            if url.path.endswith("/organizations/enrich"):
                domain = dict(params)["domain"]
                if domain in self.apollo_lookup_errors:
                    return httpx.Response(422, json={"error": "lookup failed"})
                if self.apollo_pages is not None:
                    (org,) = [o for page in self.apollo_pages for o in page
                              if o["primary_domain"] == domain]  # fmt: skip
                    return httpx.Response(200, json={"organization": org})
                name = {
                    "northwindlabs.com": "apollo_enrich_northwind.json",
                    "quayside.studio": "apollo_enrich_quayside_eur.json",
                }[domain]
                return httpx.Response(200, json=fixture(name))
        return httpx.Response(404)

    def search_pages(self) -> list[int]:
        """The Apollo search pages requested, in order."""
        return [
            int(dict(params)["page"])
            for p, path, params in self.requests
            if p == "apollo" and path.endswith("/mixed_companies/search")
        ]

    def paths(self, provider: str) -> list[str]:
        return [path for p, path, _ in self.requests if p == provider]

    def enriched(self) -> list[str]:
        return [
            dict(params)["domain"]
            for p, path, params in self.requests
            if p == "apollo" and path.endswith("/organizations/enrich")
        ]


@pytest.fixture
def providers(monkeypatch: pytest.MonkeyPatch) -> Providers:
    fake = Providers()
    monkeypatch.setattr(DatabaseSearchSource, "transport", httpx.MockTransport(fake))
    monkeypatch.setattr("agent.core.http.time.sleep", lambda _seconds: None)
    # Both keys are set, which would turn contact search (agent/enrich, tested
    # in test_enrich.py) on, with clients of its own: keep it out of these runs.
    monkeypatch.setattr(cli, "build_enricher", lambda *_args, **_kwargs: None)
    return fake


KEYS = {"apollo_api_key": "apollo-test", "prospeo_api_key": "prospeo-test"}


def run(
    cfg: dict[str, Any],
    *,
    repo: MemoryRepository | None = None,
    keys: dict[str, str] | None = None,
    switches: dict[str, bool] | None = None,
    ai: FakeAI | None = None,
    dry_run: bool = False,
) -> tuple[RunStatus, MemoryRepository]:
    repo = repo or MemoryRepository()
    # A run after another keeps what the last one saved (page cursors).
    state = next((c.state for c in repo.source_configs if c.name == "default"), {})
    repo.source_configs = [
        SourceConfig(source=LeadSource.DATABASE_SEARCH, name="default", config=cfg, state=state)
    ]
    switches = {"apollo": True, "prospeo": True} if switches is None else switches
    repo.platforms = [PlatformRow(k, "database_search", on) for k, on in switches.items()]
    settings = Settings(_env_file=None, **(KEYS if keys is None else keys))
    status = cli.run_source(
        "database_search", settings=settings, repo=repo, dry_run=dry_run, ai=ai or FakeAI()
    )
    return status, repo


def synthetic_pages(*sizes: int) -> list[list[dict[str, Any]]]:
    """Apollo result pages of the given sizes: Company 1, Company 2, ..."""
    pages, n = [], 0
    for size in sizes:
        pages.append([apollo_org(n + i) for i in range(1, size + 1)])
        n += size
    return pages


def apollo_org(n: int) -> dict[str, Any]:
    return {
        "id": f"{n:024x}",
        "name": f"Company {n}",
        "primary_domain": f"company{n}.com",
        "industry": "computer software",
    }


def page_answer(pages: list[list[dict[str, Any]]], params: list[tuple[str, str]]) -> dict[str, Any]:
    page = int(dict(params)["page"])
    rows = pages[page - 1] if 1 <= page <= len(pages) else []
    return {
        "organizations": rows,
        "pagination": {
            "page": page,
            "per_page": 25,
            "total_entries": sum(map(len, pages)),
            "total_pages": len(pages),
        },
    }


def cursor(repo: MemoryRepository, search: dict[str, Any]) -> dict[str, Any]:
    (config,) = repo.source_configs
    return config.state["pages"][f"{search['platform']}:{search['name']}"]


def leads_by_domain(repo: MemoryRepository) -> dict[str, dict[str, Any]]:
    return {lead["domain"]: lead for lead in repo.leads.values()}


# --- parsing -------------------------------------------------------------------


def test_parse_prospeo() -> None:
    rows = [r["company"] for r in fixture("prospeo_funded.json")["results"]]
    brightloop = parse_prospeo(rows[0])
    assert brightloop is not None
    assert (brightloop.name, brightloop.domain, brightloop.ref) == (
        "Brightloop",
        "brightloop.io",
        "cccc0000brightloop",
    )
    assert brightloop.description and brightloop.description.startswith("Brightloop is a patient")
    assert (brightloop.size, brightloop.country, brightloop.city) == (
        "11-20",
        "United Kingdom",
        "London",
    )
    # The latest of the funding events, in USD.
    assert brightloop.funding_amount == Decimal(2500000)
    assert (brightloop.funding_round, brightloop.funding_date) == ("Seed", date(2026, 11, 20))
    assert brightloop.tech == ["Bubble", "Stripe", "Google Analytics"]
    assert brightloop.open_roles == ["Senior React Developer"]
    assert brightloop.source_url == "https://brightloop.io"
    assert parse_prospeo(rows[2]) is None  # no domain
    assert parse_prospeo("garbage") is None


def test_parse_apollo_search_and_enrichment() -> None:
    thin = parse_apollo(fixture("apollo_search.json")["organizations"][0], enriched=False)
    assert thin is not None and not thin.enriched
    assert (thin.domain, thin.industry, thin.funding_round) == ("northwindlabs.com", None, None)
    assert thin.source_url == "https://northwindlabs.com"

    full = parse_apollo(fixture("apollo_enrich_northwind.json")["organization"], enriched=True)
    assert full is not None
    assert (full.industry, full.size, full.country, full.city) == (
        "computer software",
        "11-50",
        "United States",
        "Austin",
    )
    assert (full.funding_amount, full.funding_round, full.funding_date) == (
        Decimal(3000000),
        "Seed",
        date(2026, 11, 25),
    )

    # A round in euros keeps its stage and date but no amount (USD only).
    eur = parse_apollo(fixture("apollo_enrich_quayside_eur.json")["organization"], enriched=True)
    assert eur is not None
    assert (eur.funding_amount, eur.funding_round) == (None, "Pre Seed")


def test_apollo_params() -> None:
    params = apollo_params(
        {
            "latest_funding_date_range[min]": "today-30",
            "organization_num_employees_ranges[]": ["1,10", "11,50"],
            "organization_headcount_growth_past_n_months": 6,
            "page": 9,
            "q_organization_keyword_tags[]": [],
        },
        date(2026, 12, 8),
    )
    assert params == [
        ("latest_funding_date_range[min]", "2026-11-08"),
        ("organization_num_employees_ranges[]", "1,10"),
        ("organization_num_employees_ranges[]", "11,50"),
        ("organization_headcount_growth_past_n_months", "6"),
    ]


def test_search_config() -> None:
    search = Search.from_config({**FUNDED, "max_pages": 50})
    assert (search.platform, search.max_pages) == ("prospeo", 10)
    for bad, reason in [
        ({**FUNDED, "platform": "hunter"}, "platform must be apollo or prospeo"),
        ({**FUNDED, "filters": {}}, "no filters"),
        ({**FUNDED, "name": ""}, "no name"),
        ({**FUNDED, "enabled": "no"}, "enabled must be true or false"),
        ("nope", "not an object"),
    ]:
        with pytest.raises(ValueError, match=reason):
            Search.from_config(bad)


def test_default_searches_are_valid() -> None:
    searches = [Search.from_config(raw) for raw in DEFAULT_SEARCHES]
    assert {s.platform for s in searches} == {"apollo", "prospeo"}
    assert len({s.name for s in searches}) == len(searches)


def test_migrations_give_the_default_config() -> None:
    """The seeded config, with the Apollo searches each later migration
    replaces by name (in order) and exclude_industries added, equals
    default_config."""
    (seed,) = MIGRATIONS.glob("*_database_search.sql")
    match = re.search(r"\$config\$(.*?)\$config\$", seed.read_text(), re.S)
    assert match is not None
    seeded = json.loads(match.group(1))
    updates = sorted(
        [*MIGRATIONS.glob("*_apollo_free_plan_searches.sql"),
         *MIGRATIONS.glob("*_apollo_search_tuning.sql")]
    )  # fmt: skip
    assert len(updates) == 2
    for update in updates:
        match = re.search(r"\$searches\$(.*?)\$searches\$", update.read_text(), re.S)
        assert match is not None
        replaced = {s["name"]: s for s in json.loads(match.group(1))}
        assert all(s["platform"] == "apollo" for s in replaced.values())
        seeded["searches"] = [
            replaced.get(s["name"], s) if s["platform"] == "apollo" else s
            for s in seeded["searches"]
        ]
    match = re.search(r"'(\[.*?\])'::jsonb", updates[-1].read_text())
    assert match is not None
    seeded["exclude_industries"] = json.loads(match.group(1))
    assert seeded == DatabaseSearchSource.default_config


def test_default_apollo_searches_fit_the_free_plan() -> None:
    """Only free-plan filters stay on (advanced ones answer 422 there), and
    no Apollo search uses organization_industries[], which Apollo ignores."""
    advanced = ("funding", "job", "technology")
    for raw in DEFAULT_SEARCHES:
        if raw["platform"] != "apollo":
            continue
        assert "organization_industries[]" not in raw["filters"]
        uses_advanced = any(word in key for key in raw["filters"] for word in advanced)
        assert raw.get("enabled", True) is not uses_advanced, raw["name"]


# --- full runs -----------------------------------------------------------------


def test_excluded_industry_is_dropped_before_ai(providers: Providers) -> None:
    status, repo = run(config(exclude_industries=["Computer Software"]), ai=FakeAI())
    assert status is RunStatus.SUCCESS
    assert "northwindlabs.com" not in leads_by_domain(repo)


def test_run_end_to_end(providers: Providers) -> None:
    ai = FakeAI()
    status, repo = run(config(), ai=ai)
    assert status is RunStatus.SUCCESS
    leads = leads_by_domain(repo)
    assert sorted(leads) == [
        "brightloop.io",
        "kelpiehealth.com",
        "northwindlabs.com",
        "quayside.studio",
        "tidewatergoods.com",
    ]
    assert {lead["first_source"] for lead in leads.values()} == {"database_search"}
    assert leads["brightloop.io"]["source_platform"] == "prospeo"
    assert leads["northwindlabs.com"]["source_platform"] == "apollo"
    # Company facts come from the provider, not from AI extraction.
    assert Decimal(leads["brightloop.io"]["funding_amount"]) == 2500000
    assert leads["northwindlabs.com"]["industry"] == "computer software"
    assert leads["quayside.studio"]["funding_amount"] is None
    assert {task for task, _ in ai.calls} == {"score", "draft"}

    # Brightloop matched two Prospeo searches: one signal lists both.
    (signal,) = [s for s in repo.signals.values() if s["source_url"] == "https://brightloop.io"]
    assert signal["metadata"]["searches"] == ["Recently funded", "Hiring developers"]
    assert signal["signal_type"] == "database_match" and signal["platform"] == "prospeo"
    assert "Matched saved search: Hiring developers" in signal["raw_text"]
    assert "Open roles: Senior React Developer" in signal["raw_text"]
    assert signal["metadata"]["ai_prompts"]["extract"] == "provider_data"

    # One search page per search, one lookup per new Apollo company.
    assert providers.paths("prospeo") == ["/search-company", "/search-company"]
    assert providers.enriched() == ["northwindlabs.com", "quayside.studio"]
    assert set(providers.keys) == {"apollo-test", "prospeo-test"}
    runs = {r.key: (r.status, r.leads_new) for r in repo.platform_runs}
    assert runs == {"apollo": (RunStatus.SUCCESS, 2), "prospeo": (RunStatus.SUCCESS, 3)}


def test_second_run_skips_known_companies_without_cost(providers: Providers) -> None:
    _, repo = run(config())
    ai = FakeAI()
    providers.requests.clear()
    status, repo = run(config(), repo=repo, ai=ai)
    assert status is RunStatus.SUCCESS
    assert ai.calls == [] and providers.enriched() == []
    assert len(repo.leads) == 5


def test_known_company_gets_a_signal_without_a_lookup(providers: Providers) -> None:
    repo = MemoryRepository()
    known = make_candidate(company="Northwind Labs", website="https://northwindlabs.com")
    lead_id = repo.create_lead(known)
    repo.dnc_domains.add("quayside.studio")
    status, repo = run(config(APOLLO_FUNDED), repo=repo)
    assert status is RunStatus.SUCCESS
    assert providers.enriched() == []
    apollo_signal = repo.signals["https://northwindlabs.com"]
    assert apollo_signal["lead_id"] == str(lead_id)
    assert "Apollo lookup was skipped" in apollo_signal["raw_text"]
    assert len(repo.leads) == 1  # Quayside is on do-not-contact


def test_apollo_lookup_cap(providers: Providers) -> None:
    _, repo = run(config(APOLLO_FUNDED, apollo_enrich_per_run=1))
    assert providers.enriched() == ["northwindlabs.com"]
    assert sorted(leads_by_domain(repo)) == ["northwindlabs.com"]


def test_max_new_per_run(providers: Providers) -> None:
    _, repo = run(config(FUNDED, HIRING, max_new_per_run=2))
    assert sorted(leads_by_domain(repo)) == ["brightloop.io", "kelpiehealth.com"]


def test_missing_key_fails_that_platform_alone(providers: Providers) -> None:
    status, repo = run(config(), keys={"prospeo_api_key": "prospeo-test"})
    assert status is RunStatus.PARTIAL
    assert providers.paths("apollo") == []
    assert len(repo.leads) == 3
    (row,) = repo.runs.values()
    message = row["errors"][0]["message"]
    assert message == "APOLLO_API_KEY is not set; the apollo searches were skipped"
    runs = {r.key: r.status for r in repo.platform_runs}
    assert runs == {"apollo": RunStatus.FAILED, "prospeo": RunStatus.SUCCESS}


def test_dry_run_without_keys_explains_itself(providers: Providers) -> None:
    status, repo = run(config(), keys={}, dry_run=True)
    assert providers.requests == []
    assert status is not RunStatus.SUCCESS
    assert repo.leads == {}


def test_switched_off_platform_is_not_called(providers: Providers) -> None:
    status, repo = run(config(), switches={"apollo": False, "prospeo": True})
    assert status is RunStatus.SUCCESS
    assert providers.paths("apollo") == []
    assert len(repo.leads) == 3


def test_out_of_credits_stops_only_that_platform(providers: Providers) -> None:
    providers.prospeo_error["company_funding"] = (
        400,
        {"error": True, "error_code": "INSUFFICIENT_CREDITS"},
    )
    status, repo = run(config())
    assert status is RunStatus.PARTIAL
    # The second Prospeo search isn't tried; Apollo carries on.
    assert providers.paths("prospeo") == ["/search-company"]
    assert sorted(leads_by_domain(repo)) == ["northwindlabs.com", "quayside.studio"]
    runs = {r.key: r.status for r in repo.platform_runs}
    assert runs == {"apollo": RunStatus.SUCCESS, "prospeo": RunStatus.FAILED}


def test_plan_required_skips_only_that_search(providers: Providers) -> None:
    providers.prospeo_error["company_funding"] = (
        400,
        {
            "error": True,
            "error_code": "PLAN_REQUIRED",
            "filter_error": "company_funding (STARTER+)",
        },
    )
    status, repo = run(config(FUNDED, HIRING))
    assert status is RunStatus.PARTIAL
    assert sorted(leads_by_domain(repo)) == ["brightloop.io", "tidewatergoods.com"]
    (row,) = repo.runs.values()
    message = row["errors"][0]["message"]
    assert message.startswith("saved search failed: Recently funded: Prospeo returned HTTP 400")
    assert "PLAN_REQUIRED (company_funding (STARTER+))" in message


def test_apollo_rejected_key_stops_apollo(providers: Providers) -> None:
    providers.apollo_error = (
        401,
        {"error_details": {"code": "AUTH.AUTHENTICATION.API_KEY_INVALID", "message": "bad key"}},
    )
    status, repo = run(config())
    assert status is RunStatus.PARTIAL
    assert providers.paths("apollo") == ["/api/v1/mixed_companies/search"]  # not retried
    assert len(repo.leads) == 3  # Prospeo's


def test_switched_off_search_is_not_called(providers: Providers) -> None:
    status, repo = run(config(FUNDED, {**APOLLO_FUNDED, "enabled": False}))
    assert status is RunStatus.SUCCESS
    assert providers.paths("apollo") == []
    assert len(repo.leads) == 2


def test_apollo_free_plan_error_names_the_filter(providers: Providers) -> None:
    providers.apollo_error = (
        422,
        {
            "error": "Cannot access advanced filters latest_funding_date_range on free plan.",
            "error_details": {
                "code": "SEARCH.VALIDATION.SEARCH_PARAMS_INVALID",
                "message": "One or more search parameters in your request are invalid.",
            },
        },
    )
    status, repo = run(config())
    assert status is RunStatus.PARTIAL
    assert len(repo.leads) == 3  # Prospeo's; only that search failed
    (row,) = repo.runs.values()
    (message,) = [e["message"] for e in row["errors"] if "Apollo" in e["message"]]
    assert "Cannot access advanced filters latest_funding_date_range on free plan" in message


def test_invalid_searches_are_reported(providers: Providers) -> None:
    broken = {"name": "broken", "platform": "linkedin", "filters": {"x": 1}}
    status, repo = run(config(FUNDED, broken))
    assert status is RunStatus.PARTIAL
    assert len(repo.leads) == 2
    (row,) = repo.runs.values()
    assert row["errors"][0]["message"].startswith("invalid saved search skipped: broken")


# --- page cursors --------------------------------------------------------------

GROWING = {
    "name": "Fast-growing (Apollo)",
    "platform": "apollo",
    "signal": "headcount grew 20%+ in the last 6 months",
    "filters": {"organization_num_employees_ranges[]": ["11,50"]},
}


def test_cursor_walks_the_pages_run_by_run(providers: Providers) -> None:
    """Each run takes up to 20 new companies (the lookup cap), from where the
    last run stopped; after the last page it starts over at page 1."""
    providers.apollo_pages = synthetic_pages(25, 25, 10)
    cfg = config(GROWING, apollo_enrich_per_run=20)

    # 1: page 1 alone fills the run; its last 5 companies wait, so page 1 again.
    _, repo = run(cfg)
    assert providers.search_pages() == [1]
    assert len(repo.leads) == 20
    assert cursor(repo, GROWING)["next"] == 1

    # 2: page 1 has only those 5 new ones, so page 2 tops the run up to 20.
    providers.requests.clear()
    _, repo = run(cfg, repo=repo)
    assert providers.search_pages() == [1, 2]
    assert len(repo.leads) == 40
    assert providers.enriched()[:6] == [f"company{n}.com" for n in range(21, 27)]
    assert cursor(repo, GROWING)["next"] == 2  # companies 41-50 wait on page 2

    # 3: page 2's last 10, then the last page (10): everything is stored.
    providers.requests.clear()
    _, repo = run(cfg, repo=repo)
    assert providers.search_pages() == [2, 3]
    assert len(repo.leads) == 60
    assert cursor(repo, GROWING)["next"] == 1  # the results ended: start over

    # 4: nothing new on pages 1 and 2 (no lookups); the next run reads page 3.
    providers.requests.clear()
    _, repo = run(cfg, repo=repo)
    assert providers.search_pages() == [1, 2]
    assert providers.enriched() == []
    assert cursor(repo, GROWING)["next"] == 3


def test_one_page_a_run_with_max_pages_1(providers: Providers) -> None:
    providers.apollo_pages = synthetic_pages(25, 25)
    cfg = config({**GROWING, "max_pages": 1}, apollo_enrich_per_run=25)
    _, repo = run(cfg)
    _, repo = run(cfg, repo=repo)
    assert providers.search_pages() == [1, 2]
    assert len(repo.leads) == 50


def test_edited_filters_restart_at_page_one(providers: Providers) -> None:
    providers.apollo_pages = synthetic_pages(25, 25, 25)
    repo = MemoryRepository()
    repo.source_configs = [
        SourceConfig(
            source=LeadSource.DATABASE_SEARCH,
            name="default",
            state={"pages": {"apollo:Fast-growing (Apollo)": {"next": 3, "filters": "old"}}},
        )
    ]
    run(config(GROWING), repo=repo)
    assert providers.search_pages()[0] == 1


def test_cursor_past_the_end_reads_page_one(providers: Providers) -> None:
    providers.apollo_pages = synthetic_pages(25, 25, 25)
    _, repo = run(config(GROWING, apollo_enrich_per_run=25))
    _, repo = run(config(GROWING, apollo_enrich_per_run=25), repo=repo)
    assert cursor(repo, GROWING)["next"] == 3
    providers.apollo_pages = synthetic_pages(25, 10)  # the results shrank
    providers.requests.clear()
    _, repo = run(config(GROWING, apollo_enrich_per_run=25), repo=repo)
    assert providers.search_pages() == [3, 1, 2]
    assert cursor(repo, GROWING)["next"] == 1


def test_failed_lookup_does_not_hold_the_cursor(providers: Providers) -> None:
    """A lookup that keeps failing would stop the cursor for good, so it's
    retried when the cursor next passes its page."""
    providers.apollo_pages = synthetic_pages(25, 25, 25)
    providers.apollo_lookup_errors = {"company30.com"}
    cfg = config(GROWING, max_new_per_run=50, apollo_enrich_per_run=50)
    status, repo = run(cfg)
    assert status is RunStatus.PARTIAL
    assert len(repo.leads) == 49
    assert cursor(repo, GROWING)["next"] == 3


def test_cap_leftovers_keep_their_page(providers: Providers) -> None:
    providers.apollo_pages = synthetic_pages(25, 25, 25)
    cfg = config(GROWING, apollo_enrich_per_run=30)
    _, repo = run(cfg)
    assert providers.search_pages() == [1, 2]
    assert len(repo.leads) == 30
    assert cursor(repo, GROWING)["next"] == 2  # companies 31-50 wait on page 2


def test_stopped_provider_keeps_the_cursor(providers: Providers) -> None:
    providers.apollo_pages = synthetic_pages(25, 25, 25)
    cfg = config(GROWING, apollo_enrich_per_run=25)
    _, repo = run(cfg)
    assert cursor(repo, GROWING)["next"] == 2
    providers.apollo_error = (401, {"error": "Invalid access credentials."})
    status, repo = run(cfg, repo=repo)
    assert status is RunStatus.FAILED  # Apollo was the only platform
    assert cursor(repo, GROWING)["next"] == 2


def test_dry_run_reads_the_cursor_but_never_saves_it(providers: Providers) -> None:
    providers.apollo_pages = synthetic_pages(25, 25, 25)
    _, real = run(config(GROWING, apollo_enrich_per_run=25))
    saved = cursor(real, GROWING)
    assert saved["next"] == 2

    out = io.StringIO()
    providers.requests.clear()
    settings = Settings(_env_file=None, **KEYS)
    status = cli.run_source(
        "database_search",
        settings=settings,
        repo=DryRunRepository(reader=real, out=out),
        dry_run=True,
        ai=FakeAI(),
    )
    assert status is RunStatus.SUCCESS
    assert providers.search_pages() == [2]
    assert cursor(real, GROWING) == saved
    lines = [json.loads(line) for line in out.getvalue().splitlines()]
    (state,) = [line for line in lines if line["action"] == "save_state"]
    assert state["state"]["pages"]["apollo:Fast-growing (Apollo)"]["next"] == 3


def test_prospeo_searches_get_cursors(providers: Providers) -> None:
    _, repo = run(config(FUNDED, HIRING))
    # One short page each: the results ended, so both start over next time.
    assert cursor(repo, FUNDED)["next"] == 1
    assert cursor(repo, HIRING)["next"] == 1


def test_failing_state_save_is_recorded(providers: Providers) -> None:
    class Broken(MemoryRepository):
        def save_source_state(self, source: str, name: str, state: dict[str, Any]) -> None:
            raise RuntimeError("database unavailable")

    providers.apollo_pages = synthetic_pages(25)
    status, repo = run(config(GROWING), repo=Broken())
    assert status is RunStatus.PARTIAL
    assert len(repo.leads) == 20
    (row,) = repo.runs.values()
    assert any("saving source_configs.state failed" in e["message"] for e in row["errors"])


# --- daily Apollo count (Settings page: "New companies per day") ---------------


def test_auto_pages() -> None:
    assert [auto_pages(n, 25) for n in (1, 20, 25, 26, 50, 100, 1000)] == [2, 2, 2, 3, 3, 5, 10]
    assert Search.from_config(GROWING).max_pages is None


def test_apollo_count_is_its_own_setting(providers: Providers) -> None:
    """apollo_enrich_per_run alone sets Apollo's daily count; max_new_per_run
    (Prospeo's cap) doesn't cut it."""
    providers.apollo_pages = synthetic_pages(25, 25, 25)
    _, repo = run(config(GROWING, max_new_per_run=25, apollo_enrich_per_run=50))
    assert providers.search_pages() == [1, 2]
    assert len(repo.leads) == 50


def test_a_higher_count_reads_more_pages(providers: Providers) -> None:
    providers.apollo_pages = synthetic_pages(25, 25, 25, 25)
    _, repo = run(config(GROWING, apollo_enrich_per_run=20))
    assert len(repo.leads) == 20  # page 1; companies 21-25 wait

    providers.requests.clear()
    _, repo = run(config(GROWING, apollo_enrich_per_run=50), repo=repo)
    assert providers.search_pages() == [1, 2, 3]  # 5 + 25 + 20
    assert len(repo.leads) == 70
    assert cursor(repo, GROWING)["next"] == 3


def test_count_is_capped_at_100(providers: Providers) -> None:
    providers.apollo_pages = synthetic_pages(*[25] * 6)
    _, repo = run(config(GROWING, apollo_enrich_per_run=500))
    assert len(repo.leads) == 100
    assert providers.search_pages() == [1, 2, 3, 4]
