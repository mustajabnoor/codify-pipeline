"""Funding: startups that just raised pre-seed / seed / Series A money.

Two kinds of platforms (source_platforms; switched on/off in the dashboard):
- sec_form_d: SEC Form D filings (agent/sources/form_d.py), configured by the
  `form_d` block.
- News feeds in rss_feeds (eu_startups, tech_funding_news, crunchbase_news):
  Claude (cheap model) reads each article to find the company, its website,
  the round and the founders. All three are locked since 2026-12-17 (two block
  bots with a Cloudflare challenge; Crunchbase's terms forbid automated
  reading), so rss_feeds ships empty; the code stays for feeds we may use.

Config (source_configs.config):
  form_d          {}      Form D settings (see form_d.DEFAULT_CONFIG)
  rss_feeds       [url]   funding news feeds (RSS 2.0)
  title_keywords  [str]   only articles whose title has one are read by AI
  exclude_keywords [str]  skip titles with these (later rounds, IPOs...)
  rounds          [str]   keep these rounds (pre-seed, seed, series a, ...)
  unnamed_round_max num   also keep rounds with no stage name up to this amount
                          (default 15M; currency ignored)
  max_age_days    int     ignore older articles (default 7)
  max_articles    int     AI reads at most this many articles per run (default 40)
"""

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, ClassVar

import httpx
from pydantic import ValidationError

from agent.ai.client import AIError
from agent.ai.schemas import FundingExtraction
from agent.core.feeds import FeedItem, parse_feed
from agent.core.http import get_with_retry
from agent.core.models import LeadCandidate
from agent.core.normalize import company_domain_from_text, normalize_domain, normalize_url
from agent.core.text import has_phrase, html_to_text, truncate
from agent.sources.base import Source
from agent.sources.form_d import DEFAULT_CONFIG as FORM_D_DEFAULTS
from agent.sources.form_d import PLATFORM as FORM_D
from agent.sources.form_d import FormDCollector

# Bump with a new prompt file; recorded on each signal.
FUNDING_EXTRACT_PROMPT = "funding_extract_v1"
ARTICLE_LIMIT = 8000
DEFAULT_MAX_AGE_DAYS = 7
DEFAULT_MAX_ARTICLES = 40
DEFAULT_UNNAMED_ROUND_MAX = 15_000_000
_DOMAIN_IN_TEXT = re.compile(r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}\b", re.I)


def is_candidate_article(item: FeedItem, config: dict[str, Any], now: datetime) -> bool:
    """Cheap filter before any AI call: recent, funding wording in the title,
    no excluded wording (later rounds, IPOs...)."""
    max_age = timedelta(days=int(config.get("max_age_days") or DEFAULT_MAX_AGE_DAYS))
    if item.published_at and item.published_at < now - max_age:
        return False
    if not has_phrase(item.title, config.get("title_keywords") or ()):
        return False
    return not has_phrase(item.title, config.get("exclude_keywords") or ())


def verified_domain(extraction: FundingExtraction, text: str) -> str | None:
    """The company's domain, only if the article itself shows it: the website
    Claude read must appear in the article's links or text; otherwise fall back
    to a link whose host contains the company name. Never a guess."""
    domains_in_text = {d for m in _DOMAIN_IN_TEXT.findall(text) if (d := normalize_domain(m))}
    claimed = normalize_domain(extraction.website)
    if claimed and claimed in domains_in_text:
        return claimed
    return company_domain_from_text(extraction.company_name or "", text)


def wanted_round(
    extraction: FundingExtraction, rounds: Iterable[str], unnamed_round_max: float | None
) -> bool:
    """A listed round, or an unnamed one ("other") no bigger than the cap: many
    early-stage articles never say "seed". The cap ignores currency (USD, EUR
    and GBP are close enough for a rough size filter)."""
    if extraction.round in set(rounds):
        return True
    return bool(
        extraction.round == "other"
        and unnamed_round_max
        and extraction.amount
        and extraction.amount <= unnamed_round_max
    )


def to_candidate(
    item: FeedItem,
    feed: str,
    extraction: FundingExtraction,
    rounds: Iterable[str],
    unnamed_round_max: float | None = None,
    platform: str | None = None,
) -> LeadCandidate | None:
    """None when the article isn't one company's round in a wanted stage."""
    if not extraction.is_single_announcement or not extraction.company_name:
        return None
    if not wanted_round(extraction, rounds, unnamed_round_max):
        return None
    text = html_to_text(item.html)
    domain = verified_domain(extraction, text)
    currency = (extraction.currency or "").upper() or None
    amount = Decimal(str(extraction.amount)) if extraction.amount else None
    found_via = "funding:funding_round"
    metadata = {
        "feed": feed,
        "published_at": item.published_at.isoformat() if item.published_at else None,
        "round": extraction.round,
        "amount": float(amount) if amount else None,
        "currency": currency,
        "investors": extraction.investors,
        "ai_prompts": {"extract": FUNDING_EXTRACT_PROMPT},
    }
    return LeadCandidate.model_validate(
        {
            "company_name": extraction.company_name.strip(),
            "website": f"https://{domain}" if domain else None,
            "industry": extraction.industry,
            "country": extraction.country,
            "city": extraction.city,
            "description": extraction.description,
            "tech_stack": sorted({t.strip().lower() for t in extraction.tech_stack if t.strip()}),
            # leads.funding_amount has no currency column: only USD is stored
            # there; other currencies stay in signal metadata.
            "funding_amount": amount if currency == "USD" else None,
            "funding_round": extraction.round,
            "funding_date": item.published_at.date() if item.published_at else None,
            "signal": {
                "source": "funding",
                "source_url": item.url,
                "signal_type": "funding_round",
                "platform": platform,
                "title": item.title,
                "raw_text": truncate(text, ARTICLE_LIMIT) or None,
                "metadata": {k: v for k, v in metadata.items() if v not in (None, [], "")},
            },
            "contacts": [
                {"full_name": f.name.strip(), "role": f.role, "found_via": found_via}
                for f in extraction.founders
                if f.name.strip()
            ],
        }
    )


def article_brief(item: FeedItem) -> str:
    published = item.published_at.date().isoformat() if item.published_at else "unknown"
    text = truncate(html_to_text(item.html), ARTICLE_LIMIT)
    head = f"Title: {item.title}\nURL: {item.url}\nPublished: {published}"
    return f"{head}\n\n<article>\n{text}\n</article>"


class FundingNewsSource(Source):
    name = "funding"
    needs_ai = True
    platforms = ("sec_form_d", "eu_startups", "tech_funding_news", "crunchbase_news")
    default_config: ClassVar[dict[str, Any]] = {
        "form_d": FORM_D_DEFAULTS,
        # Full-text news feeds; none usable now (see the module docstring).
        # TechCrunch's feed only has one-line summaries (no company links).
        "rss_feeds": [],
        # Phrases match word starts: "raise" also matches "raises" / "raised".
        "title_keywords": [
            "raise", "secure", "closes", "lands", "bags", "nabs", "snags", "grabs",
            "picks up", "funding", "pre-seed", "seed", "series a", "backed",
        ],
        "exclude_keywords": [
            "series b", "series c", "series d", "series e", "series f", "ipo",
            "acquire", "acquisition", "layoffs", "fund ii", "fund iii", "fund iv",
            "second fund", "debut fund", "new fund", "interim close", "tracker",
        ],
        "rounds": ["pre-seed", "seed", "series a"],
        "unnamed_round_max": DEFAULT_UNNAMED_ROUND_MAX,
        "max_age_days": DEFAULT_MAX_AGE_DAYS,
        "max_articles": DEFAULT_MAX_ARTICLES,
    }  # fmt: skip

    def collect(self, config: dict[str, Any]) -> Iterable[LeadCandidate]:
        assert self.ai is not None, "run_source refuses needs_ai sources without AI"
        feeds = config.get("rss_feeds") or []
        form_d = self.platform_enabled(FORM_D) and config.get("form_d") is not False
        if not feeds and not form_d:
            self.report_error(
                "funding config has no rss_feeds and SEC Form D is off; nothing to read"
            )
            return
        if feeds:
            yield from self._news(config, feeds)
        if form_d:
            yield from self._form_d(config.get("form_d") or {})

    def _form_d(self, config: dict[str, Any]) -> Iterable[LeadCandidate]:
        secret = self.settings.apollo_api_key
        hunter = self.settings.hunter_api_key
        yield from FormDCollector(
            config,
            report_error=self.report_error,
            is_known_url=self.is_known_url,
            fetched=self.fetched,
            apollo_key=secret.get_secret_value() if secret else None,
            hunter_key=hunter.get_secret_value() if hunter else None,
            transport=self.transport,
            log=self.log,
        ).collect()

    def _news(self, config: dict[str, Any], feeds: list[str]) -> Iterable[LeadCandidate]:
        assert self.ai is not None
        rounds = config.get("rounds") or self.default_config["rounds"]
        budget = int(config.get("max_articles") or DEFAULT_MAX_ARTICLES)
        now = datetime.now(UTC)
        with self.http_client() as client:
            for feed in feeds:
                platform, enabled = self.feed_platform(feed)
                if not enabled:
                    continue
                try:
                    items = parse_feed(get_with_retry(client, feed).content, self.report_error)
                except (httpx.HTTPError, ET.ParseError, ValueError) as exc:
                    self.report_error(
                        f"feed failed: {type(exc).__name__}: {exc}", feed=feed, platform=platform
                    )
                    continue
                self.fetched(platform)
                fresh = [
                    i
                    for i in items
                    if is_candidate_article(i, config, now)
                    and not self.is_known_url(normalize_url(i.url))
                ]
                self.log.info("%s: %d articles, %d new to read", feed, len(items), len(fresh))
                for item in fresh:
                    if budget <= 0:
                        self.log.info("max_articles reached; the rest wait for the next run")
                        return
                    budget -= 1
                    try:
                        extraction = self.ai.run(
                            "funding_extract",
                            FUNDING_EXTRACT_PROMPT,
                            article_brief(item),
                            FundingExtraction,
                        )
                    except AIError as exc:
                        self.report_error(
                            f"article extraction failed: {exc}", url=item.url, platform=platform
                        )
                        continue
                    try:
                        candidate = to_candidate(
                            item,
                            feed,
                            extraction,
                            rounds,
                            config.get("unnamed_round_max"),
                            platform,
                        )
                    except ValidationError as exc:
                        self.report_error(
                            f"invalid funding item: {exc.error_count()} error(s)",
                            url=item.url,
                            platform=platform,
                        )
                        continue
                    if candidate is None:
                        self.log.debug(
                            "skipped %s: %s / %s",
                            item.url,
                            extraction.is_single_announcement,
                            extraction.round,
                        )
                        continue
                    yield candidate
