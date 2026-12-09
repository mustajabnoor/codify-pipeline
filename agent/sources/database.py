"""Database search: companies in Apollo's and Prospeo's B2B databases that
match saved searches (recently funded, hiring developers, using Bubble or
Shopify, growing fast).

Each search runs on one platform with that provider's own filters, so a search
built in Prospeo's dashboard can be pasted in as is ("Search API" button).
A company matched by several searches of a platform becomes one candidate,
whose signal lists every match. Company facts come from the provider, so the
AI extract step is skipped; scoring, contact search and drafting run as usual.

- Prospeo (POST /search-company, 1 credit per page of 25 with results) returns
  full company records: industry, size, location, description, funding,
  technologies and open job titles.
- Apollo (POST /mixed_companies/search, 1 credit per page) returns names and
  domains only. Companies that aren't leads yet (and aren't on do-not-contact)
  are then looked up with Organization Enrichment (1 credit each), up to
  `apollo_enrich_per_run`; known companies get their new signal without it.

Platforms (source_platforms; switched on/off in the dashboard): apollo,
prospeo. A platform switched on without its key (APOLLO_API_KEY,
PROSPEO_API_KEY) fails alone; the other still runs.

Config (source_configs.config):
  searches                [obj]  each: name, platform (apollo / prospeo),
                                 signal (what a match says, e.g. "raised a
                                 round in the last 30 days"), filters (the
                                 provider's own), max_pages (default 1),
                                 enabled (default true; false skips it),
                                 note (free text, e.g. why it's off)
  max_new_per_run         int    new companies per platform and run (default 25)
  apollo_enrich_per_run   int    Apollo Organization Enrichment calls per run
                                 (default 20)
  exclude_industries      [str]  companies whose industry contains one of these
                                 (case-insensitive) are dropped before any AI
                                 call (default: staffing, recruiting)

Apollo filters are query parameters (`"organization_num_employees_ranges[]":
["1,50"]`); a value "today-30" becomes the date 30 days ago. Prospeo filters
are its `filters` object.
"""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar

from pydantic import ValidationError

from agent.core.b2b import ApolloAPI, ProspeoAPI, ProviderError, ProviderStopped
from agent.core.models import LeadCandidate, LeadSource, SignalIn
from agent.core.normalize import normalize_domain
from agent.core.text import truncate
from agent.sources.base import Source

APOLLO = "apollo"
PROSPEO = "prospeo"
# Platform -> the Settings field holding its key, and the variable's name.
KEYS = {
    APOLLO: ("apollo_api_key", "APOLLO_API_KEY"),
    PROSPEO: ("prospeo_api_key", "PROSPEO_API_KEY"),
}
APOLLO_PAGE_SIZE = 25
PROSPEO_PAGE_SIZE = 25  # fixed by Prospeo
DEFAULT_MAX_PAGES = 1
MAX_PAGES = 10
DEFAULT_MAX_NEW = 25
DEFAULT_APOLLO_ENRICH = 20
SIGNAL_TYPE = "database_match"
# No AI extract: the provider's data fills the company fields.
EXTRACT_MARK = "provider_data"
DESCRIPTION_LIMIT = 1500
TECH_LIMIT = 30
ROLES_LIMIT = 10

_RELATIVE_DATE = re.compile(r"^today\s*-\s*(\d{1,4})$", re.I)
_AMOUNT = re.compile(r"^\$?\s*([\d.]+)\s*([KMB]?)$", re.I)
_MULTIPLIER = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}

_EU = ["Germany", "Netherlands", "France", "Ireland", "Sweden", "Denmark", "Norway",
       "Finland", "Spain", "Belgium"]  # fmt: skip
COUNTRIES = ["United States", "United Kingdom", "Canada", "Australia", "United Arab Emirates", *_EU]
_PROSPEO_INDUSTRIES = [
    "Software Development",
    "IT Services and IT Consulting",
    "Technology, Information and Internet",
]
# Apollo filters industries by tag id, not name; company keywords work on every
# plan (checked live 2026-12-09). Broad words like "software" and "saas" matched
# recruiting firms and companies with their own engineering teams, so the
# keywords name the kinds of product we build.
_APOLLO_KEYWORDS = ["marketplace", "no-code", "bubble", "shopify", "mvp"]
# NAICS 5613: employment services (staffing and recruiting firms).
_APOLLO_NOT_NAICS = ["5613"]
# Industries dropped before any AI call (case-insensitive substrings of the
# provider's industry): they don't buy development work.
DEFAULT_EXCLUDE_INDUSTRIES = ["staffing", "recruiting"]
# Apollo's free plan rejects "advanced filters" (funding, job postings,
# technologies) with HTTP 422, so those searches ship switched off.
_APOLLO_PAID = "needs a paid Apollo plan: the free plan rejects these filters"
_DEV_ROLES = ["bubble developer", "shopify developer", "react developer", "full stack developer",
              "fullstack developer", "mobile developer", "react native developer",
              "flutter developer"]  # fmt: skip


def _apollo_locations() -> list[str]:
    return [c.lower() for c in COUNTRIES]


DEFAULT_SEARCHES: list[dict[str, Any]] = [
    {
        "name": "Recently funded (Prospeo)",
        "platform": PROSPEO,
        "signal": "raised a pre-seed, seed or Series A round in the last 30 days",
        "filters": {
            "company_funding": {"stage": ["Pre seed", "Seed", "Series A"], "funding_date": 30},
            "company_headcount_range": ["1-10", "11-20", "21-50"],
            "company_industry": {"include": _PROSPEO_INDUSTRIES},
            "company_location_search": {"include": COUNTRIES},
        },
    },
    {
        "name": "Hiring developers (Prospeo)",
        "platform": PROSPEO,
        "signal": "hiring for a developer role we can fill",
        "filters": {
            "company_job_posting_hiring_for": {"include": _DEV_ROLES, "match_type": "contains"},
            "company_headcount_range": ["1-10", "11-20", "21-50", "51-100", "101-200"],
            "company_location_search": {"include": COUNTRIES},
        },
    },
    {
        "name": "Bubble / Shopify users (Prospeo)",
        "platform": PROSPEO,
        "signal": "runs on Bubble or Shopify",
        "filters": {
            "company_technology": {"include": ["Bubble", "Shopify"]},
            "company_headcount_range": ["1-10", "11-20", "21-50"],
            "company_location_search": {"include": COUNTRIES},
        },
    },
    {
        "name": "Fast-growing (Prospeo)",
        "platform": PROSPEO,
        "signal": "headcount grew 20%+ in the last 6 months",
        "filters": {
            "company_headcount_growth": {"timeframe_month": 6, "min": 20},
            "company_headcount_range": ["11-20", "21-50", "51-100", "101-200"],
            "company_industry": {"include": _PROSPEO_INDUSTRIES},
            "company_location_search": {"include": COUNTRIES},
        },
    },
    {
        "name": "Recently funded (Apollo)",
        "platform": APOLLO,
        "enabled": False,
        "note": _APOLLO_PAID,
        "signal": "raised a round in the last 30 days",
        "filters": {
            "latest_funding_date_range[min]": "today-30",
            "organization_num_employees_ranges[]": ["1,50"],
            "q_organization_keyword_tags[]": _APOLLO_KEYWORDS,
            "organization_locations[]": _apollo_locations(),
        },
    },
    {
        "name": "Hiring developers (Apollo)",
        "platform": APOLLO,
        "enabled": False,
        "note": _APOLLO_PAID,
        "signal": "posted a developer job we can fill in the last 14 days",
        "filters": {
            "q_organization_job_titles[]": _DEV_ROLES,
            "organization_job_posted_at_range[min]": "today-14",
            "organization_num_employees_ranges[]": ["1,200"],
            "organization_locations[]": _apollo_locations(),
        },
    },
    {
        "name": "Bubble / Shopify users (Apollo)",
        "platform": APOLLO,
        "enabled": False,
        "note": _APOLLO_PAID,
        "signal": "runs on Bubble or Shopify",
        "filters": {
            "currently_using_any_of_technology_uids[]": ["bubble", "shopify"],
            "organization_num_employees_ranges[]": ["1,50"],
            "organization_locations[]": _apollo_locations(),
        },
    },
    {
        "name": "Fast-growing (Apollo)",
        "platform": APOLLO,
        "signal": "headcount grew 20%+ in the last 6 months",
        "filters": {
            "organization_headcount_growth_past_n_months": "6",
            "organization_headcount_growth_range[min]": "20",
            "organization_num_employees_ranges[]": ["11,50"],
            "q_organization_keyword_tags[]": _APOLLO_KEYWORDS,
            "not_organization_naics_codes[]": _APOLLO_NOT_NAICS,
            "organization_locations[]": _apollo_locations(),
        },
    },
]


@dataclass(frozen=True)
class Search:
    name: str
    platform: str
    signal: str
    filters: dict[str, Any]
    max_pages: int = DEFAULT_MAX_PAGES
    enabled: bool = True

    @classmethod
    def from_config(cls, raw: Any) -> "Search":
        """Raises ValueError with a readable reason."""
        if not isinstance(raw, dict):
            raise ValueError("not an object")
        name = str(raw.get("name") or "").strip()
        platform = str(raw.get("platform") or "").strip().lower()
        filters = raw.get("filters")
        if not name:
            raise ValueError("no name")
        if platform not in KEYS:
            raise ValueError(f"{name}: platform must be apollo or prospeo")
        if not isinstance(filters, dict) or not filters:
            raise ValueError(f"{name}: no filters")
        enabled = raw.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError(f"{name}: enabled must be true or false")
        try:
            max_pages = int(raw.get("max_pages") or DEFAULT_MAX_PAGES)
        except (TypeError, ValueError):
            raise ValueError(f"{name}: max_pages must be a number") from None
        return cls(
            name=name,
            platform=platform,
            signal=str(raw.get("signal") or name).strip(),
            filters=filters,
            max_pages=min(max(max_pages, 1), MAX_PAGES),
            enabled=enabled,
        )


@dataclass
class Company:
    """One company as a provider describes it."""

    platform: str
    ref: str  # the provider's id
    name: str
    domain: str
    website: str | None = None
    industry: str | None = None
    country: str | None = None
    city: str | None = None
    size: str | None = None
    description: str | None = None
    tech: list[str] = field(default_factory=list)
    funding_amount: Decimal | None = None  # USD
    funding_round: str | None = None
    funding_date: date | None = None
    open_roles: list[str] = field(default_factory=list)
    founded: int | None = None
    # The searches it matched, in order.
    searches: list[Search] = field(default_factory=list)
    # Apollo: whether Organization Enrichment filled in the details.
    enriched: bool = True

    @property
    def source_url(self) -> str:
        """The company's site. Neither provider has a public company page
        (Apollo's app links are #-routes, which signal URLs drop), so a
        company gets one database-search signal, from whichever platform
        found it first; the provider's id is in the signal metadata."""
        return f"https://{self.domain}"


def _str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, int | float) and not isinstance(value, bool):
        return str(value)
    return None


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None and not isinstance(value, bool) else None
    except (TypeError, ValueError):
        return None


def _date(value: Any) -> date | None:
    text = _str(value)
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None


def _usd(value: Any) -> Decimal | None:
    """A non-negative amount from a number or "2.5M" / "$750K"."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return Decimal(str(value)) if value >= 0 else None
    text = (_str(value) or "").replace(",", "")
    match = _AMOUNT.match(text)
    if not match:
        return None
    try:
        return Decimal(match.group(1)) * _MULTIPLIER[match.group(2).upper()]
    except InvalidOperation:
        return None


def _names(values: Any, limit: int) -> list[str]:
    out: list[str] = []
    for value in values if isinstance(values, list) else []:
        text = _str(value)
        if text and text.lower() not in (o.lower() for o in out):
            out.append(text)
    return out[:limit]


def _size_from_count(count: int | None) -> str | None:
    if not count or count < 1:
        return None
    for top, label in ((10, "1-10"), (50, "11-50"), (200, "51-200"), (500, "201-500"),
                       (1000, "501-1000"), (5000, "1001-5000")):  # fmt: skip
        if count <= top:
            return label
    return "5000+"


def parse_prospeo(row: Any) -> Company | None:
    """A Prospeo company object, or None without an id, name or domain."""
    if not isinstance(row, dict):
        return None
    domain = normalize_domain(_str(row.get("domain")) or _str(row.get("website")))
    ref, name = _str(row.get("company_id")), _str(row.get("name"))
    if not (domain and ref and name):
        return None
    location = row.get("location") if isinstance(row.get("location"), dict) else {}
    funding = row.get("funding") if isinstance(row.get("funding"), dict) else {}
    events = [e for e in funding.get("funding_events") or [] if isinstance(e, dict)]
    latest = max(events, key=lambda e: _date(e.get("raised_at")) or date.min, default={})
    technology = row.get("technology") if isinstance(row.get("technology"), dict) else {}
    jobs = row.get("job_postings") if isinstance(row.get("job_postings"), dict) else {}
    description = (
        _str(row.get("description_ai"))
        or _str(row.get("description"))
        or _str(row.get("description_seo"))
    )
    return Company(
        platform=PROSPEO,
        ref=ref,
        name=name,
        domain=domain,
        website=_str(row.get("website")),
        industry=_str(row.get("industry")),
        country=_str(location.get("country")),
        city=_str(location.get("city")),
        size=_str(row.get("employee_range")) or _size_from_count(_int(row.get("employee_count"))),
        description=description,
        tech=_names(technology.get("technology_names"), TECH_LIMIT),
        # Prospeo reports funding in USD.
        funding_amount=_usd(latest.get("amount")),
        funding_round=_str(latest.get("stage")) or _str(funding.get("latest_funding_stage")),
        funding_date=_date(latest.get("raised_at")) or _date(funding.get("latest_funding_date")),
        open_roles=_names(jobs.get("active_titles"), ROLES_LIMIT),
        founded=_int(row.get("founded")),
    )


def parse_apollo(row: Any, *, enriched: bool) -> Company | None:
    """An Apollo organization (search result or enrichment), or None without
    an id, name or domain."""
    if not isinstance(row, dict):
        return None
    domain = normalize_domain(_str(row.get("primary_domain")) or _str(row.get("website_url")))
    ref, name = _str(row.get("id")), _str(row.get("name"))
    if not (domain and ref and name):
        return None
    events = [e for e in row.get("funding_events") or [] if isinstance(e, dict)]
    latest = max(events, key=lambda e: _date(e.get("date")) or date.min, default={})
    # Amounts are strings like "2.5M" with a separate currency; keep USD only.
    usd = (_str(latest.get("currency")) or "") in ("$", "USD")
    return Company(
        platform=APOLLO,
        ref=ref,
        name=name,
        domain=domain,
        website=_str(row.get("website_url")),
        industry=_str(row.get("industry")),
        country=_str(row.get("country")),
        city=_str(row.get("city")),
        size=_size_from_count(_int(row.get("estimated_num_employees"))),
        description=_str(row.get("short_description")) or _str(row.get("seo_description")),
        tech=_names(row.get("technology_names"), TECH_LIMIT),
        funding_amount=_usd(latest.get("amount")) if usd else None,
        funding_round=_str(latest.get("type")) or _str(row.get("latest_funding_stage")),
        funding_date=_date(latest.get("date")) or _date(row.get("latest_funding_round_date")),
        founded=_int(row.get("founded_year")),
        enriched=enriched,
    )


def apollo_params(filters: dict[str, Any], today: date) -> list[tuple[str, str]]:
    """Query parameters from an Apollo filter object: lists repeat the key,
    and "today-N" becomes the ISO date N days before `today`."""

    def value(raw: Any) -> str:
        text = str(raw).strip()
        if match := _RELATIVE_DATE.match(text):
            return (today - timedelta(days=int(match.group(1)))).isoformat()
        return text

    params: list[tuple[str, str]] = []
    for key, raw in filters.items():
        if key in ("page", "per_page"):
            continue  # set by the collector
        for item in raw if isinstance(raw, list) else [raw]:
            if item is not None and str(item).strip():
                params.append((key, value(item)))
    return params


def _signal_text(company: Company) -> str:
    """What the AI reads: why the company matched, then its facts."""
    lines = [f"Matched saved search: {s.name} ({s.signal})" for s in company.searches]
    if company.funding_round or company.funding_amount:
        amount = f"${company.funding_amount:,.0f}" if company.funding_amount else None
        parts = [p for p in (amount, company.funding_round) if p]
        when = f" on {company.funding_date.isoformat()}" if company.funding_date else ""
        lines.append(f"Latest funding: {' '.join(parts)}{when}")
    if company.open_roles:
        lines.append(f"Open roles: {', '.join(company.open_roles)}")
    if company.tech:
        lines.append(f"Uses: {', '.join(company.tech)}")
    facts = [
        ("Employees", company.size),
        ("Industry", company.industry),
        ("Location", ", ".join(p for p in (company.city, company.country) if p)),
        ("Founded", company.founded),
    ]
    lines += [f"{label}: {v}" for label, v in facts if v]
    if company.description:
        lines.append(f"About: {truncate(company.description, DESCRIPTION_LIMIT)}")
    if not company.enriched:
        lines.append("(Only the name and domain are known: the Apollo lookup was skipped.)")
    return "\n".join(lines)


def to_candidate(company: Company) -> LeadCandidate:
    provider = "Apollo" if company.platform == APOLLO else "Prospeo"
    matched = "; ".join(s.signal for s in company.searches)
    return LeadCandidate(
        company_name=company.name,
        website=company.website or f"https://{company.domain}",
        domain=company.domain,
        industry=company.industry,
        country=company.country,
        city=company.city,
        company_size=company.size,
        description=truncate(company.description, DESCRIPTION_LIMIT)
        if company.description
        else None,
        tech_stack=[t.lower() for t in company.tech],
        funding_amount=company.funding_amount,
        funding_round=company.funding_round,
        funding_date=company.funding_date,
        signal=SignalIn(
            source=LeadSource.DATABASE_SEARCH,
            source_url=company.source_url,
            signal_type=SIGNAL_TYPE,
            title=f"{company.name} {matched} ({provider})",
            raw_text=_signal_text(company),
            platform=company.platform,
            metadata={
                "provider_id": company.ref,
                "searches": [s.name for s in company.searches],
                "ai_prompts": {"extract": EXTRACT_MARK},
            },
        ),
    )


class DatabaseSearchSource(Source):
    name = "database_search"
    platforms = (APOLLO, PROSPEO)
    default_config: ClassVar[dict[str, Any]] = {
        "searches": DEFAULT_SEARCHES,
        "max_new_per_run": DEFAULT_MAX_NEW,
        "apollo_enrich_per_run": DEFAULT_APOLLO_ENRICH,
        "exclude_industries": DEFAULT_EXCLUDE_INDUSTRIES,
    }
    # Lowercased exclude_industries of the current run.
    _excluded: tuple[str, ...] = tuple(DEFAULT_EXCLUDE_INDUSTRIES)

    def collect(self, config: dict[str, Any]) -> Iterable[LeadCandidate]:
        searches: list[Search] = []
        for raw in config.get("searches") or []:
            try:
                searches.append(Search.from_config(raw))
            except ValueError as exc:
                self.report_error(f"invalid saved search skipped: {exc}")
        if not searches:
            self.report_error("database_search config has no searches; nothing to do")
            return
        if off := [s.name for s in searches if not s.enabled]:
            self.log.info("saved searches switched off: %s", ", ".join(off))
            searches = [s for s in searches if s.enabled]
        max_new = _int(config.get("max_new_per_run")) or DEFAULT_MAX_NEW
        enrich_budget = _int(config.get("apollo_enrich_per_run"))
        if enrich_budget is None:
            enrich_budget = DEFAULT_APOLLO_ENRICH
        today = datetime.now(UTC).date()
        excluded = config.get("exclude_industries")
        if excluded is None:
            excluded = DEFAULT_EXCLUDE_INDUSTRIES
        self._excluded = tuple(str(e).strip().lower() for e in excluded if str(e).strip())

        for platform in self.platforms:
            mine = [s for s in searches if s.platform == platform]
            if not mine:
                continue
            if not self.platform_enabled(platform):
                self.log.info("platform %s is switched off; its searches were skipped", platform)
                continue
            field_name, env_name = KEYS[platform]
            secret = getattr(self.settings, field_name)
            if secret is None:
                self.report_error(
                    f"{env_name} is not set; the {platform} searches were skipped",
                    platform=platform,
                )
                continue
            key = secret.get_secret_value()
            if platform == PROSPEO:
                yield from self._prospeo(ProspeoAPI(key, self.transport), mine, max_new)
            else:
                api = ApolloAPI(key, self.transport)
                yield from self._apollo(api, mine, max_new, enrich_budget, today)

    # --- Prospeo -----------------------------------------------------------------

    def _prospeo(
        self, api: ProspeoAPI, searches: list[Search], max_new: int
    ) -> Iterator[LeadCandidate]:
        companies: dict[str, Company] = {}
        for search in searches:
            try:
                for page in range(1, search.max_pages + 1):
                    data = api.post("/search-company", {"page": page, "filters": search.filters})
                    self.fetched(PROSPEO)
                    rows = [r.get("company") for r in (data or {}).get("results") or []
                            if isinstance(r, dict)]  # fmt: skip
                    self._merge(companies, [parse_prospeo(r) for r in rows], search)
                    if not _more_pages(data, page, len(rows), PROSPEO_PAGE_SIZE):
                        break
            except ProviderStopped as exc:
                if exc.code == "PLAN_REQUIRED":
                    # A filter this plan lacks: only this search is affected.
                    self._search_failed(search, exc)
                    continue
                self._stopped(PROSPEO, exc)
                break
            except ProviderError as exc:
                self._search_failed(search, exc)
        yield from self._candidates(PROSPEO, companies.values(), max_new)

    # --- Apollo ------------------------------------------------------------------

    def _apollo(
        self,
        api: ApolloAPI,
        searches: list[Search],
        max_new: int,
        enrich_budget: int,
        today: date,
    ) -> Iterator[LeadCandidate]:
        companies: dict[str, Company] = {}
        stopped = False
        for search in searches:
            try:
                for page in range(1, search.max_pages + 1):
                    params = [
                        *apollo_params(search.filters, today),
                        ("page", str(page)),
                        ("per_page", str(APOLLO_PAGE_SIZE)),
                    ]
                    data = api.post("/mixed_companies/search", params) or {}
                    self.fetched(APOLLO)
                    rows = [r for r in data.get("organizations") or [] if isinstance(r, dict)]
                    self._merge(companies, [parse_apollo(r, enriched=False) for r in rows], search)
                    if not _more_pages(data, page, len(rows), APOLLO_PAGE_SIZE):
                        break
            except ProviderStopped as exc:
                self._stopped(APOLLO, exc)
                stopped = True
                break
            except ProviderError as exc:
                self._search_failed(search, exc)

        new = 0
        for company in companies.values():
            if self._known_signal(company):
                continue
            if self.is_known_company(company.domain):
                yield from self._to_candidates(company)  # a new signal; no lookup credit
                continue
            if new >= max_new or stopped:
                continue
            if enrich_budget <= 0:
                self.log.info("apollo_enrich_per_run reached; the rest wait for the next run")
                stopped = True
                continue
            enrich_budget -= 1
            try:
                data = api.get("/organizations/enrich", [("domain", company.domain)]) or {}
            except ProviderStopped as exc:
                self._stopped(APOLLO, exc)
                stopped = True
                continue
            except ProviderError as exc:
                self.report_error(
                    f"Apollo company lookup failed: {exc}", domain=company.domain, platform=APOLLO
                )
                continue  # tried again next run
            full = parse_apollo(data.get("organization"), enriched=True)
            if full is not None:
                full.searches = company.searches
            new += 1
            yield from self._to_candidates(full or company)

    # --- shared ------------------------------------------------------------------

    def _merge(
        self, companies: dict[str, Company], found: list[Company | None], search: Search
    ) -> None:
        for company in found:
            if company is None:
                continue
            known = companies.setdefault(company.domain, company)
            if search not in known.searches:
                known.searches.append(search)

    def _known_signal(self, company: Company) -> bool:
        return self.is_known_url(company.source_url)

    def _candidates(
        self, platform: str, companies: Iterable[Company], max_new: int
    ) -> Iterator[LeadCandidate]:
        new = 0
        for company in companies:
            if self._known_signal(company):
                continue
            if not self.is_known_company(company.domain):
                if new >= max_new:
                    self.log.info("%s: max_new_per_run reached; the rest wait", platform)
                    return
                new += 1
            yield from self._to_candidates(company)

    def _to_candidates(self, company: Company) -> Iterator[LeadCandidate]:
        industry = (company.industry or "").lower()
        if hit := next((e for e in self._excluded if e in industry), None):
            self.log.info(
                "%s skipped: industry %r matches exclude_industries (%s)",
                company.domain, company.industry, hit,
            )  # fmt: skip
            return
        try:
            yield to_candidate(company)
        except ValidationError as exc:
            self.report_error(
                f"invalid company record: {exc.error_count()} error(s)",
                domain=company.domain,
                platform=company.platform,
            )

    def _search_failed(self, search: Search, exc: Exception) -> None:
        self.report_error(
            f"saved search failed: {search.name}: {exc}",
            search=search.name,
            platform=search.platform,
        )

    def _stopped(self, platform: str, exc: Exception) -> None:
        self.report_error(f"{platform} stopped for this run: {exc}", platform=platform)


def _more_pages(data: dict[str, Any] | None, page: int, rows: int, page_size: int) -> bool:
    if not data or rows < page_size:
        return False
    pagination = data.get("pagination") if isinstance(data.get("pagination"), dict) else {}
    total = _int(pagination.get("total_pages")) or _int(pagination.get("total_page"))
    return total is None or page < total
