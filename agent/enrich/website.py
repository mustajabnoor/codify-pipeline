"""A company's website from its name, for leads whose source gives none.

Used by the SEC Form D source (at collect time) and by contact finding (for
any lead without a website, before searching for an email). Apollo is asked
first: company search by name without its legal suffix (1 credit when it finds
something), then Organization Enrichment for the match (1 credit). Hunter's
Domain Search by company name (1 credit when it returns an email) is the
fallback. A website is accepted only when the provider's company has the same
normalized name as ours ("Untrivial, Inc." = "Untrivial"); when several do,
only the one in our city. Otherwise none: a wrong website would merge two
companies or email the wrong people.
"""

import logging
import re
from typing import Any

from agent.core.b2b import ApolloAPI
from agent.core.normalize import normalize_domain
from agent.enrich.providers import Hunter
from agent.sources.database import Company, parse_apollo

log = logging.getLogger(__name__)

_SUFFIXES = re.compile(
    r"\b(incorporated|inc|corporation|corp|company|co|llc|l\.l\.c|ltd|limited|plc|pbc|"
    r"p\.b\.c|gmbh|s\.a|sa|bv|ag)\b\.?",
    re.I,
)
_TRAILING_SUFFIX = re.compile(
    r"[\s,]+(incorporated|inc|corporation|corp|company|co|llc|l\.l\.c|ltd|limited|pbc|p\.b\.c)\.?$",
    re.I,
)


def search_name(name: str) -> str:
    """The name to search with: without its legal suffix ("Acclaim Software,
    Inc." -> "Acclaim Software"), as companies are listed by their trading name."""
    text = name.strip()
    while (stripped := _TRAILING_SUFFIX.sub("", text)) != text and stripped:
        text = stripped
    return text


def normalize_company_name(name: str) -> str:
    """For matching two names of one company: lowercase, no legal suffix (Inc,
    LLC, Corp...), no punctuation. "Untrivial, Inc." -> "untrivial"."""
    text = _SUFFIXES.sub(" ", name.lower().replace("&", " and "))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def same_company(a: str | None, b: str | None) -> bool:
    wanted = normalize_company_name(a or "")
    return bool(wanted) and wanted == normalize_company_name(b or "")


def pick_apollo_match(name: str, city: str | None, rows: list[Any]) -> dict[str, Any] | None:
    """The Apollo company that is clearly ours: same normalized name and a
    domain; when several qualify, the one in our city, else none."""
    same = [
        r
        for r in rows
        if isinstance(r, dict)
        and same_company(name, str(r.get("name") or ""))
        and (r.get("primary_domain") or r.get("website_url"))
    ]
    if len(same) == 1:
        return same[0]
    wanted_city = (city or "").lower()
    in_city = [r for r in same if wanted_city and str(r.get("city") or "").lower() == wanted_city]
    return in_city[0] if len(in_city) == 1 else None


def apollo_company(api: ApolloAPI, name: str, city: str | None) -> Company | None:
    """Search Apollo by name (1 credit), then enrich the match (1 credit).
    Raises the provider's errors."""
    params = [("q_organization_name", search_name(name)), ("page", "1"), ("per_page", "10")]
    data = api.post("/mixed_companies/search", params) or {}
    rows = [*(data.get("organizations") or []), *(data.get("accounts") or [])]
    match = pick_apollo_match(name, city, rows)
    if match is None:
        log.info("%s: no clear Apollo match", name)
        return None
    found = parse_apollo(match, enriched=False)
    if found is None:
        return None
    details = api.get("/organizations/enrich", [("domain", found.domain)]) or {}
    return parse_apollo(details.get("organization"), enriched=True) or found


def hunter_company(hunter: Hunter, name: str) -> Company | None:
    """Hunter's domain for the company name, accepted only when the
    organization it lists has the same normalized name. Raises the provider's
    errors."""
    domain, organization = hunter.company_domain(search_name(name))
    domain = normalize_domain(domain)
    if not domain or not organization:
        log.info("%s: Hunter knows no website", name)
        return None
    if not same_company(organization, name):
        log.info("%s: Hunter's match %r isn't the same name", name, organization)
        return None
    return Company(platform="hunter", ref="", name=organization, domain=domain, enriched=False)
