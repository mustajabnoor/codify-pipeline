"""SEC Form D: young US companies that just sold shares in a private round
(seed, SAFEs, Series A). A company files Form D within 15 days of the first
sale; filings are public government data on EDGAR.

Platform sec_form_d, read by the funding source (agent/sources/funding.py).

Per run:
1. EDGAR's daily form index for the last `lookback_days` (no index on
   weekends / holidays: a 404 is skipped). New filings only (form "D"; "D/A"
   amendments are skipped).
2. Before any download: companies already stored (one Form D signal per
   company: the signal URL is its EDGAR filings page) and names with an
   `exclude_name_keywords` word (funds, SPVs, real estate...) are skipped.
3. Each remaining filing's primary_doc.xml, `request_delay_seconds` apart (SEC
   allows 10 requests a second and wants a User-Agent naming the company and a
   contact email: `user_agent`).
4. Kept only if: `industries`, not an `exclude_entity_types` entity,
   incorporated within 5 years, amount sold between `min_amount_sold` and
   `max_amount_sold`, first sale within `max_age_days`; at most
   `max_new_per_run` companies.
5. Website: Apollo company search by name (1 credit), accepted only when the
   names match exactly once normalized (a wrong domain would merge two
   companies), then Apollo Organization Enrichment (1 credit) for the
   description, industry and size. At most `apollo_lookups_per_run` companies;
   without an Apollo key, or once Apollo stops, leads are saved without one.

Facts come from the filing (and Apollo), so the AI extract step is skipped
(metadata.ai_prompts.extract = "provider_data"); scoring and drafting run as
usual.
"""

import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from pydantic import ValidationError

from agent.core.b2b import ApolloAPI, ProviderError, ProviderStopped
from agent.core.http import get_with_retry, http_client
from agent.core.models import LeadCandidate
from agent.core.normalize import normalize_domain
from agent.core.text import has_phrase, truncate
from agent.enrich.providers import Hunter
from agent.sources.database import Company, parse_apollo

PLATFORM = "sec_form_d"
EDGAR = "https://www.sec.gov"
EXTRACT_MARK = "provider_data"
RAW_TEXT_LIMIT = 4000

DEFAULT_CONFIG: dict[str, Any] = {
    "user_agent": "Codify Labs hello@codifylabs.org",
    "lookback_days": 3,
    "industries": ["Other Technology", "Computers", "Telecommunications"],
    "exclude_entity_types": ["Limited Partnership"],
    "exclude_name_keywords": [
        "fund", "l.p.", "lp", "spv", "capital", "partners", "investments", "investors",
        "holdings llc", "reit", "properties", "realty", "trust", "series",
    ],
    "min_amount_sold": 50_000,
    "max_amount_sold": 20_000_000,
    "max_age_days": 120,
    "max_new_per_run": 25,
    "apollo_lookups_per_run": 25,
    # Hunter's free plan has 50 credits a month, shared with contact finding.
    "hunter_lookups_per_run": 2,
    "request_delay_seconds": 0.25,
}  # fmt: skip

# US states and territories as EDGAR writes them; other codes are countries.
US_STATES = frozenset(
    {
        "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID", "IL",
        "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE",
        "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD",
        "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "PR", "GU", "VI", "AS", "MP",
    }
)  # fmt: skip
_SUFFIXES = re.compile(
    r"\b(incorporated|inc|corporation|corp|company|co|llc|l\.l\.c|ltd|limited|plc|pbc|"
    r"p\.b\.c|gmbh|s\.a|sa|bv|ag)\b\.?",
    re.I,
)


@dataclass(frozen=True)
class IndexEntry:
    """One line of EDGAR's daily form index."""

    form: str
    company: str
    cik: str
    filed: date
    path: str  # edgar/data/<cik>/<accession>.txt

    @property
    def accession(self) -> str:
        return self.path.rsplit("/", 1)[-1].removesuffix(".txt")

    @property
    def doc_url(self) -> str:
        folder = self.accession.replace("-", "")
        return f"{EDGAR}/Archives/edgar/data/{self.cik}/{folder}/primary_doc.xml"

    @property
    def filing_url(self) -> str:
        folder = self.accession.replace("-", "")
        return f"{EDGAR}/Archives/edgar/data/{self.cik}/{folder}/{self.accession}-index.htm"


def _today() -> date:
    return datetime.now(UTC).date()


def company_url(cik: str) -> str:
    """The company's EDGAR filings page: the signal URL, one per company."""
    return f"{EDGAR}/cgi-bin/browse-edgar?action=getcompany&CIK={int(cik)}&type=D"


def index_url(day: date) -> str:
    quarter = (day.month - 1) // 3 + 1
    return f"{EDGAR}/Archives/edgar/daily-index/{day.year}/QTR{quarter}/form.{day:%Y%m%d}.idx"


_INDEX_LINE = re.compile(r"^(D|D/A)\s+(.+?)\s+(\d+)\s+(\d{8})\s+(edgar/\S+)\s*$")


def parse_daily_index(text: str) -> list[IndexEntry]:
    """Form D filings (new and amendments) in a daily form index: lines of
    form type, company name, CIK, date filed and path, after a dashed line."""
    entries: list[IndexEntry] = []
    started = False
    for line in text.splitlines():
        if not started:
            started = line.startswith("-----")
            continue
        if match := _INDEX_LINE.match(line):
            form, company, cik, filed, path = match.groups()
            day = datetime.strptime(filed, "%Y%m%d").date()
            entries.append(IndexEntry(form, company.strip(), cik, day, path))
    return entries


@dataclass(frozen=True)
class Person:
    name: str
    role: str
    is_executive: bool


@dataclass(frozen=True)
class FormDFiling:
    cik: str
    name: str
    entity_type: str
    city: str | None
    state: str | None  # EDGAR's code: a US state, or a country code
    place: str | None  # its description: "DELAWARE", "SPAIN"
    year_of_inc: int | None
    within_five_years: bool | None
    industry: str
    revenue_range: str | None
    amount_sold: Decimal | None
    offering_amount: str | None  # a number or "Indefinite"
    first_sale: date | None
    is_amendment: bool
    securities: list[str]
    people: list[Person] = field(default_factory=list)

    @property
    def is_us(self) -> bool:
        return (self.state or "") in US_STATES

    @property
    def is_safe(self) -> bool:
        return any("safe" in s.lower() or "simple agreement" in s.lower() for s in self.securities)


def _text(root: ET.Element, path: str) -> str | None:
    value = (root.findtext(path) or "").strip()
    return value or None


def _amount(value: str | None) -> Decimal | None:
    try:
        return Decimal(value) if value else None
    except InvalidOperation:
        return None  # "Indefinite"


def _date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def parse_form_d(xml: bytes | str) -> FormDFiling:
    """A filing's primary_doc.xml. Raises ValueError when it isn't one."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError(f"not XML: {exc}") from None
    issuer = root.find("primaryIssuer")
    offering = root.find("offeringData")
    if issuer is None or offering is None:
        raise ValueError("not a Form D submission")
    cik, name = _text(issuer, "cik"), _text(issuer, "entityName")
    if not cik or not name:
        raise ValueError("Form D without CIK or name")

    securities_node = offering.find("typesOfSecuritiesOffered")
    securities: list[str] = []
    if securities_node is not None:
        for child in securities_node:
            if child.tag.startswith("is") and (child.text or "").strip() == "true":
                kind = child.tag.removeprefix("is").removesuffix("Type")
                if kind != "Other":
                    securities.append(re.sub(r"(?<!^)(?=[A-Z])", " ", kind))
        if other := _text(securities_node, "descriptionOfOtherType"):
            securities.append(other)

    signer = _text(offering, "signatureBlock/signature/nameOfSigner")
    title = _text(offering, "signatureBlock/signature/signatureTitle")
    people: list[Person] = []
    for info in root.findall("relatedPersonsList/relatedPersonInfo"):
        first = _text(info, "relatedPersonName/firstName") or ""
        last = _text(info, "relatedPersonName/lastName") or ""
        if first.upper() in ("N/A", "NA", "-") or not last:
            continue  # an entity (general partner, manager), not a person
        full = " ".join(f"{first} {last}".split())
        if full.isupper():
            full = full.title()  # "SAHIR JAGGI" -> "Sahir Jaggi"
        relations = [
            r.text.strip()
            for r in info.findall("relatedPersonRelationshipList/relationship")
            if r.text
        ]
        clarification = _text(info, "relationshipClarification")
        is_signer = bool(signer) and signer.lower() == f"{first} {last}".lower()
        role = (title if is_signer and title else None) or clarification or ", ".join(relations)
        people.append(Person(full, role or "Related person", "Executive Officer" in relations))

    within = _text(issuer, "yearOfInc/withinFiveYears")
    year = _text(issuer, "yearOfInc/value")
    return FormDFiling(
        cik=str(int(cik)),
        name=name,
        entity_type=_text(issuer, "entityType") or "",
        city=_text(issuer, "issuerAddress/city"),
        state=_text(issuer, "issuerAddress/stateOrCountry"),
        place=_text(issuer, "issuerAddress/stateOrCountryDescription"),
        year_of_inc=int(year) if year and year.isdigit() else None,
        within_five_years=None if within is None else within == "true",
        industry=_text(offering, "industryGroup/industryGroupType") or "",
        revenue_range=_text(offering, "issuerSize/revenueRange"),
        amount_sold=_amount(_text(offering, "offeringSalesAmounts/totalAmountSold")),
        offering_amount=_text(offering, "offeringSalesAmounts/totalOfferingAmount"),
        first_sale=_date(_text(offering, "typeOfFiling/dateOfFirstSale/value")),
        is_amendment=_text(offering, "typeOfFiling/newOrAmendment/isAmendment") == "true",
        securities=securities,
        people=people,
    )


@dataclass(frozen=True)
class FormDFilters:
    industries: frozenset[str]
    exclude_entity_types: frozenset[str]
    exclude_name_keywords: tuple[str, ...]
    min_amount_sold: Decimal
    max_amount_sold: Decimal
    max_age: timedelta

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> "FormDFilters":
        c = {**DEFAULT_CONFIG, **config}
        return cls(
            industries=frozenset(i.lower() for i in c["industries"]),
            exclude_entity_types=frozenset(e.lower() for e in c["exclude_entity_types"]),
            exclude_name_keywords=tuple(c["exclude_name_keywords"]),
            min_amount_sold=Decimal(str(c["min_amount_sold"])),
            max_amount_sold=Decimal(str(c["max_amount_sold"])),
            max_age=timedelta(days=int(c["max_age_days"])),
        )

    def name_ok(self, name: str) -> bool:
        """Cheap check on the index line, before downloading the filing."""
        return not has_phrase(name, self.exclude_name_keywords)

    def why_not(self, filing: FormDFiling, today: date) -> str | None:
        """None when the filing is wanted, else why not."""
        if filing.is_amendment:
            return "amendment"
        if not self.name_ok(filing.name):
            return "name"
        if filing.industry.lower() not in self.industries:
            return f"industry {filing.industry!r}"
        if filing.entity_type.lower() in self.exclude_entity_types:
            return f"entity type {filing.entity_type!r}"
        young = filing.within_five_years or (
            filing.year_of_inc is not None and filing.year_of_inc >= today.year - 5
        )
        if not young:
            return "not incorporated within 5 years"
        if filing.amount_sold is None or not (
            self.min_amount_sold <= filing.amount_sold <= self.max_amount_sold
        ):
            return f"amount sold {filing.amount_sold}"
        if filing.first_sale and filing.first_sale < today - self.max_age:
            return f"first sale {filing.first_sale}"
        return None


_TRAILING_SUFFIX = re.compile(
    r"[\s,]+(incorporated|inc|corporation|corp|company|co|llc|l\.l\.c|ltd|limited|pbc|p\.b\.c)\.?$",
    re.I,
)


def search_name(name: str) -> str:
    """The name to search Apollo with: the filed name without its legal
    suffix ("Acclaim Software, Inc." -> "Acclaim Software"), as companies are
    listed there by their trading name."""
    text = name.strip()
    while (stripped := _TRAILING_SUFFIX.sub("", text)) != text and stripped:
        text = stripped
    return text


def normalize_company_name(name: str) -> str:
    """For matching a filing to an Apollo company: lowercase, no legal suffix
    (Inc, LLC, Corp...), no punctuation. "Untrivial, Inc." -> "untrivial"."""
    text = _SUFFIXES.sub(" ", name.lower().replace("&", " and "))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def pick_apollo_match(filing: FormDFiling, rows: list[Any]) -> dict[str, Any] | None:
    """The Apollo company that is clearly this filer: same normalized name and
    a domain; when several qualify, the one in the filing's city, else none."""
    wanted = normalize_company_name(filing.name)
    if not wanted:
        return None
    same = [
        r
        for r in rows
        if isinstance(r, dict)
        and normalize_company_name(str(r.get("name") or "")) == wanted
        and (r.get("primary_domain") or r.get("website_url"))
    ]
    if len(same) == 1:
        return same[0]
    city = (filing.city or "").lower()
    in_city = [r for r in same if city and str(r.get("city") or "").lower() == city]
    return in_city[0] if len(in_city) == 1 else None


def _money(amount: Decimal) -> str:
    return f"${amount:,.0f}"


def filing_summary(filing: FormDFiling, entry: IndexEntry) -> str:
    """The signal's text, for scoring and drafting."""
    where = ", ".join(
        x for x in (filing.city and filing.city.title(), filing.place and filing.place.title()) if x
    )
    lines = [
        f"{filing.name} filed SEC Form D on {entry.filed.isoformat()}: a private sale of "
        f"{', '.join(filing.securities) or 'securities'}.",
        f"Amount sold: {_money(filing.amount_sold) if filing.amount_sold else 'not given'}"
        f" (offering size: {filing.offering_amount or 'not given'}).",
        f"Industry (as filed): {filing.industry}. "
        f"Revenue range: {filing.revenue_range or 'not given'}.",
        f"Incorporated: {filing.year_of_inc or 'within the last five years'}; {filing.entity_type}"
        + (f"; based in {where}." if where else "."),
    ]
    if filing.first_sale:
        lines.append(f"First sale: {filing.first_sale.isoformat()}.")
    if filing.people:
        lines.append(
            "People named: " + "; ".join(f"{p.name} ({p.role})" for p in filing.people) + "."
        )
    return "\n".join(lines)


def to_candidate(
    filing: FormDFiling, entry: IndexEntry, company: Company | None = None
) -> LeadCandidate:
    """`company`: the matching Apollo company, if one was found."""
    country = "United States" if filing.is_us else (filing.place.title() if filing.place else None)
    sold = _money(filing.amount_sold) if filing.amount_sold else "amount not given"
    title = f"Filed SEC Form D: {sold} sold" + (" (SAFE)" if filing.is_safe else "")
    metadata: dict[str, Any] = {
        "cik": filing.cik,
        "accession": entry.accession,
        "filing_url": entry.filing_url,
        "filed": entry.filed.isoformat(),
        "industry_group": filing.industry,
        "amount_sold": float(filing.amount_sold) if filing.amount_sold is not None else None,
        "offering_amount": filing.offering_amount,
        "revenue_range": filing.revenue_range,
        "year_of_inc": filing.year_of_inc,
        "securities": filing.securities,
        "ai_prompts": {"extract": EXTRACT_MARK},
    }
    if company is not None:
        if company.ref:
            metadata["provider_id"] = company.ref
        metadata["website_from"] = company.platform
    executives = [p for p in filing.people if p.is_executive] or filing.people
    return LeadCandidate.model_validate(
        {
            "company_name": filing.name.strip(),
            "website": f"https://{company.domain}" if company is not None else None,
            "industry": company.industry if company is not None else None,
            "country": country,
            "city": filing.city.title() if filing.city else None,
            "company_size": company.size if company is not None else None,
            "description": company.description if company is not None else None,
            "tech_stack": list(company.tech) if company is not None else [],
            "funding_amount": filing.amount_sold,
            "funding_round": "SAFE" if filing.is_safe else None,
            "funding_date": filing.first_sale or entry.filed,
            "signal": {
                "source": "funding",
                "source_url": company_url(filing.cik),
                "signal_type": "funding_round",
                "platform": PLATFORM,
                "title": title,
                "raw_text": truncate(filing_summary(filing, entry), RAW_TEXT_LIMIT),
                "metadata": {k: v for k, v in metadata.items() if v not in (None, [], "")},
            },
            "contacts": [
                {"full_name": p.name, "role": p.role, "found_via": "sec_form_d:filing"}
                for p in executives[:3]
            ],
        }
    )


Reporter = Callable[..., None]


class FormDCollector:
    """One run's reading of EDGAR, for the funding source."""

    def __init__(
        self,
        config: dict[str, Any],
        *,
        report_error: Reporter,
        is_known_url: Callable[[str], bool],
        fetched: Callable[[str], None],
        apollo_key: str | None,
        hunter_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
        log: Any,
        today: date | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = {**DEFAULT_CONFIG, **(config or {})}
        self.filters = FormDFilters.from_config(self.config)
        self.report_error = report_error
        self.is_known_url = is_known_url
        self.fetched = fetched
        self.apollo_key = apollo_key
        self.hunter_key = hunter_key
        self.transport = transport
        self.log = log
        self.today = today or _today()
        self.sleep = sleep

    def _client(self) -> httpx.Client:
        client = http_client(self.transport)
        # SEC's fair-access policy: name the company and a contact address.
        client.headers["User-Agent"] = str(self.config["user_agent"])
        return client

    def collect(self) -> Iterator[LeadCandidate]:
        delay = float(self.config["request_delay_seconds"])
        max_new = int(self.config["max_new_per_run"])
        with self._client() as client:
            entries = self._index_entries(client, delay)
            if entries is None:
                return
            wanted: list[tuple[FormDFiling, IndexEntry]] = []
            seen: set[str] = set()
            for entry in entries:
                if len(wanted) >= max_new:
                    self.log.info("max_new_per_run reached; the rest wait for the next run")
                    break
                if entry.form != "D" or entry.cik in seen:
                    continue
                seen.add(entry.cik)
                if self.is_known_url(company_url(entry.cik)) or not self.filters.name_ok(
                    entry.company
                ):
                    continue
                self.sleep(delay)
                try:
                    filing = parse_form_d(get_with_retry(client, entry.doc_url).content)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 403:
                        self.report_error(
                            "SEC refused the request (HTTP 403): check form_d.user_agent "
                            "(company name and contact email) and the request rate; "
                            "Form D stopped for this run",
                            platform=PLATFORM,
                        )
                        break
                    self._filing_failed(entry, exc)
                    continue
                except (httpx.HTTPError, ValueError) as exc:
                    self._filing_failed(entry, exc)
                    continue
                if reason := self.filters.why_not(filing, self.today):
                    self.log.debug("%s skipped: %s", filing.name, reason)
                    continue
                wanted.append((filing, entry))
        self.log.info("Form D: %d filings read, %d wanted", len(seen), len(wanted))
        yield from self._with_websites(wanted)

    def _index_entries(self, client: httpx.Client, delay: float) -> list[IndexEntry] | None:
        """Form D lines of the last `lookback_days` indexes, newest first.
        None when SEC refused (the run's error is recorded)."""
        entries: list[IndexEntry] = []
        answered = False
        for back in range(1, int(self.config["lookback_days"]) + 1):
            day = self.today - timedelta(days=back)
            if day.weekday() >= 5:
                continue  # no filings on weekends
            url = index_url(day)
            try:
                response = get_with_retry(client, url)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status == 404:
                    answered = True  # a holiday, or not published yet
                    continue
                if status == 403:
                    self.report_error(
                        "SEC refused the request (HTTP 403): check form_d.user_agent "
                        "(company name and contact email); Form D stopped for this run",
                        platform=PLATFORM,
                    )
                    return None
                self.report_error(f"Form D index failed: HTTP {status}", url=url, platform=PLATFORM)
                continue
            except httpx.HTTPError as exc:
                self.report_error(
                    f"Form D index failed: {type(exc).__name__}", url=url, platform=PLATFORM
                )
                continue
            answered = True
            entries.extend(parse_daily_index(response.text))
            self.sleep(delay)
        if answered:
            self.fetched(PLATFORM)
        return entries

    def _filing_failed(self, entry: IndexEntry, exc: Exception) -> None:
        self.report_error(
            f"Form D filing failed: {type(exc).__name__}: {exc}",
            url=entry.doc_url,
            platform=PLATFORM,
        )

    def _with_websites(
        self, wanted: list[tuple[FormDFiling, IndexEntry]]
    ) -> Iterator[LeadCandidate]:
        budget = int(self.config["apollo_lookups_per_run"])
        api = ApolloAPI(self.apollo_key, self.transport) if self.apollo_key else None
        hunter_budget = int(self.config.get("hunter_lookups_per_run", 0))
        hunter = Hunter(self.hunter_key, self.transport) if self.hunter_key else None
        if api is None and hunter is None and wanted:
            self.log.warning(
                "no APOLLO_API_KEY or HUNTER_API_KEY: Form D leads are saved without a website"
            )
        for filing, entry in wanted:
            company = None
            if api is not None and budget > 0:
                budget -= 1
                try:
                    company = self._apollo_company(api, filing)
                except ProviderStopped as exc:
                    self.report_error(f"Apollo stopped for this run: {exc}", platform=PLATFORM)
                    api = None
                except ProviderError as exc:
                    self.report_error(
                        f"Apollo company lookup failed: {exc}", cik=filing.cik, platform=PLATFORM
                    )
            elif api is not None and budget == 0:
                self.log.info("apollo_lookups_per_run reached")
                budget = -1
            # Apollo didn't know it: ask Hunter (same exact-name rule).
            if company is None and hunter is not None and hunter_budget > 0:
                hunter_budget -= 1
                try:
                    company = self._hunter_company(hunter, filing)
                except ProviderStopped as exc:
                    self.report_error(f"Hunter stopped for this run: {exc}", platform=PLATFORM)
                    hunter = None
                except ProviderError as exc:
                    self.report_error(
                        f"Hunter company lookup failed: {exc}", cik=filing.cik, platform=PLATFORM
                    )
            try:
                yield to_candidate(filing, entry, company)
            except ValidationError as exc:
                self.report_error(
                    f"invalid Form D company: {exc.error_count()} error(s)",
                    cik=filing.cik,
                    platform=PLATFORM,
                )

    def _hunter_company(self, hunter: Hunter, filing: FormDFiling) -> Company | None:
        """Hunter's domain for the company name, accepted only when the
        organization it lists has the same normalized name."""
        domain, organization = hunter.company_domain(search_name(filing.name))
        domain = normalize_domain(domain)
        if not domain or not organization:
            self.log.info("%s: Hunter knows no website", filing.name)
            return None
        if normalize_company_name(organization) != normalize_company_name(filing.name):
            self.log.info("%s: Hunter's match %r isn't the same name", filing.name, organization)
            return None
        return Company(platform="hunter", ref="", name=organization, domain=domain, enriched=False)

    def _apollo_company(self, api: ApolloAPI, filing: FormDFiling) -> Company | None:
        """Search by name (1 credit), then enrich the match (1 credit)."""
        params = [
            ("q_organization_name", search_name(filing.name)),
            ("page", "1"),
            ("per_page", "10"),
        ]
        data = api.post("/mixed_companies/search", params) or {}
        rows = [*(data.get("organizations") or []), *(data.get("accounts") or [])]
        match = pick_apollo_match(filing, rows)
        if match is None:
            self.log.info("%s: no clear Apollo match; saved without a website", filing.name)
            return None
        found = parse_apollo(match, enriched=False)
        if found is None:
            return None
        details = api.get("/organizations/enrich", [("domain", found.domain)]) or {}
        return parse_apollo(details.get("organization"), enriched=True) or found
