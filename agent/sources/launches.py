"""Product launches: products just posted on Product Hunt, whose founders may
need help scaling or fixing what they launched.

Product Hunt's API terms forbid commercial use without its permission
("contact us at hello@producthunt.com"), and finding sales leads is
commercial. So the product_hunt platform ships locked (source_platforms
available = false, so its switch can't be turned on) until Product Hunt
agrees in writing; supabase/migrations/*_product_launches.sql gives the
one-line unlock. The collector also reads Product Hunt only when its switch
is known to be on: a dry run without a database doesn't call it.

BetaList was considered and dropped: its terms allow its pages for
"personal, non-commercial transitory viewing" only.

Product Hunt API v2 (GraphQL, https://api.producthunt.com/v2/docs), with a
developer token in PRODUCTHUNT_TOKEN. One query per run, well inside the
6,250 complexity points per 15 minutes. A post's `website` is a Product Hunt
redirect; for new posts only, the redirect is requested without following it
and its Location gives the product's site (and so the lead's domain). Makers'
names, when the API doesn't redact them, go into the signal text, so the AI
extract step can name a founder for the contact search.

Platform (source_platforms): product_hunt.

Config (source_configs.config):
  topics                 [str]  keep a post in one of these topics (name or
                                slug, e.g. "SaaS", "no-code"); empty keeps all
  exclude_keywords       [str]  drop a post whose name, tagline or
                                description has one
  min_votes              int    drop posts with fewer upvotes (default 0)
  lookback_hours         num    posts created this recently (default 36)
  max_posts              int    new posts sent to AI per run (default 20)
  request_delay_seconds  num    pause between website lookups (default 1)
"""

import re
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar
from urllib.parse import urljoin

import httpx
from pydantic import ValidationError

from agent.core.http import request_with_retry
from agent.core.models import LeadCandidate, LeadSource, SignalIn
from agent.core.normalize import normalize_domain, normalize_url
from agent.core.text import has_phrase, truncate
from agent.sources.base import Source

PLATFORM = "product_hunt"
API_URL = "https://api.producthunt.com/v2/api/graphql"
SIGNAL_TYPE = "product_launch"
PAGE_SIZE = 20
MAX_PAGES = 5
MAX_REDIRECTS = 3
DESCRIPTION_LIMIT = 2000
DEFAULT_LOOKBACK_HOURS = 36
DEFAULT_MAX_POSTS = 20
DEFAULT_REQUEST_DELAY = 1.0
REDACTED = "[REDACTED]"

QUERY = """
query Launches($postedAfter: DateTime!, $first: Int!, $after: String) {
  posts(order: NEWEST, postedAfter: $postedAfter, first: $first, after: $after) {
    pageInfo { hasNextPage endCursor }
    edges {
      node {
        id name tagline description url website createdAt votesCount commentsCount
        topics(first: 10) { edges { node { name slug } } }
        makers { name username }
      }
    }
  }
}
""".strip()


class ProductHuntStopped(Exception):
    """Product Hunt can't be asked again this run (bad token, rate limit, ...)."""


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _named(value: str) -> bool:
    return bool(value) and value != REDACTED


@dataclass(frozen=True)
class Launch:
    id: str
    name: str
    tagline: str
    description: str
    url: str  # the post on Product Hunt
    website: str  # Product Hunt's redirect to the product's site
    created_at: datetime | None
    votes: int
    comments: int
    topics: tuple[str, ...]
    makers: tuple[str, ...]  # "Name (@username)", redacted ones left out


def parse_post(node: Any) -> Launch | None:
    """A post node, or None without an id, name or post URL."""
    if not isinstance(node, dict):
        return None
    ref, name, url = _str(node.get("id")), _str(node.get("name")), _str(node.get("url"))
    if not (ref and name and url.startswith("https://")):
        return None
    try:
        created = datetime.fromisoformat(_str(node.get("createdAt")).replace("Z", "+00:00"))
    except ValueError:
        created = None
    topics = []
    for edge in (node.get("topics") or {}).get("edges") or []:
        topic = (edge or {}).get("node") or {}
        if label := _str(topic.get("name")) or _str(topic.get("slug")):
            topics.append(label)
    makers = []
    for maker in node.get("makers") or []:
        if not isinstance(maker, dict):
            continue
        maker_name, username = _str(maker.get("name")), _str(maker.get("username"))
        if _named(maker_name):
            makers.append(f"{maker_name} (@{username})" if _named(username) else maker_name)
    return Launch(
        id=ref,
        name=name,
        tagline=_str(node.get("tagline")),
        description=_str(node.get("description")),
        url=url,
        website=_str(node.get("website")),
        created_at=created,
        votes=_int(node.get("votesCount")),
        comments=_int(node.get("commentsCount")),
        topics=tuple(topics),
        makers=tuple(makers),
    )


@dataclass(frozen=True)
class LaunchFilter:
    """Which launches are worth a look. Cheap: runs before any lookup or AI call."""

    topics: frozenset[str] = frozenset()
    exclude_keywords: tuple[str, ...] = ()
    min_votes: int = 0

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> "LaunchFilter":
        return cls(
            topics=frozenset(s for t in config.get("topics") or () if (s := _slug(str(t)))),
            exclude_keywords=tuple(config.get("exclude_keywords") or ()),
            min_votes=int(config.get("min_votes") or 0),
        )

    def matches(self, launch: Launch) -> bool:
        if launch.votes < self.min_votes:
            return False
        if self.topics and not self.topics & {_slug(t) for t in launch.topics}:
            return False
        text = f"{launch.name}\n{launch.tagline}\n{launch.description}"
        return not has_phrase(text, self.exclude_keywords)


def _signal_text(launch: Launch, website: str | None) -> str:
    when = launch.created_at.date().isoformat() if launch.created_at else "recently"
    lines = [
        f"{launch.name}: {launch.tagline}" if launch.tagline else launch.name,
        f"Launched on Product Hunt {when}; {launch.votes} upvotes, {launch.comments} comments",
    ]
    if launch.topics:
        lines.append(f"Topics: {', '.join(launch.topics)}")
    if website:
        lines.append(f"Website: {website}")
    if launch.makers:
        lines.append(f"Makers: {', '.join(launch.makers)}")
    if launch.description:
        lines += ["", truncate(launch.description, DESCRIPTION_LIMIT)]
    return "\n".join(lines)


def to_candidate(launch: Launch, website: str | None) -> LeadCandidate:
    """A lead named after the product; its domain comes from the resolved
    website (none if the redirect didn't give one: it then dedupes on the
    post URL)."""
    metadata = {
        "product_hunt_id": launch.id,
        "launched_at": launch.created_at.isoformat() if launch.created_at else None,
        "votes": launch.votes,
        "comments": launch.comments,
        "topics": list(launch.topics),
    }
    title = f"{launch.name} launched on Product Hunt"
    return LeadCandidate(
        company_name=launch.name,
        website=website,
        signal=SignalIn(
            source=LeadSource.PRODUCT_LAUNCH,
            source_url=launch.url,
            signal_type=SIGNAL_TYPE,
            title=f"{title}: {launch.tagline}" if launch.tagline else title,
            raw_text=_signal_text(launch, website),
            platform=PLATFORM,
            metadata={k: v for k, v in metadata.items() if v is not None},
        ),
    )


class ProductLaunchSource(Source):
    name = "product_launch"
    platforms = (PLATFORM,)
    default_config: ClassVar[dict[str, Any]] = {
        "topics": [
            "SaaS", "Productivity", "Artificial Intelligence", "No-Code", "E-Commerce",
            "Marketing", "Fintech",
        ],
        "exclude_keywords": ["open source", "open-source", "nft", "web3"],
        "min_votes": 0,
        "lookback_hours": DEFAULT_LOOKBACK_HOURS,
        "max_posts": DEFAULT_MAX_POSTS,
        "request_delay_seconds": DEFAULT_REQUEST_DELAY,
    }  # fmt: skip
    # Tests replace it so they don't wait between lookups.
    sleep: ClassVar[Callable[[float], None]] = staticmethod(time.sleep)

    def collect(self, config: dict[str, Any]) -> Iterable[LeadCandidate]:
        # Only when the switch is known to be on (see the module docstring).
        if self.enabled_platforms is None or PLATFORM not in self.enabled_platforms:
            self.log.info(
                "%s runs only when switched on in source_platforms (locked until Product "
                "Hunt allows commercial use); skipped",
                PLATFORM,
            )
            return
        token = self.settings.producthunt_token
        if token is None:
            self.report_error(
                "PRODUCTHUNT_TOKEN is not set; Product Hunt skipped", platform=PLATFORM
            )
            return
        launch_filter = LaunchFilter.from_config(config)
        budget = int(config.get("max_posts") or DEFAULT_MAX_POSTS)
        delay = float(config.get("request_delay_seconds") or 0)
        hours = float(config.get("lookback_hours") or DEFAULT_LOOKBACK_HOURS)
        since = datetime.now(UTC) - timedelta(hours=hours)
        # The token goes only to the API, never to the websites the redirects lead to.
        with self.http_client() as api, self.http_client() as web:
            api.headers["Authorization"] = f"Bearer {token.get_secret_value()}"
            try:
                launches = list(self._fetch(api, since))
            except ProductHuntStopped as exc:
                self.report_error(str(exc), platform=PLATFORM)
                return
            fresh = [
                launch
                for launch in launches
                if launch_filter.matches(launch)
                and not self.is_known_url(normalize_url(launch.url))
            ]
            self.log.info("Product Hunt: %d posts, %d new matches", len(launches), len(fresh))
            for index, launch in enumerate(fresh):
                if budget <= 0:
                    self.log.info("max_posts reached; the rest wait for the next run")
                    return
                budget -= 1
                if index and delay:
                    type(self).sleep(delay)
                website = self.resolve_website(web, launch)
                try:
                    yield to_candidate(launch, website)
                except ValidationError as exc:
                    self.report_error(
                        f"invalid Product Hunt post: {exc.error_count()} error(s)",
                        url=launch.url,
                        platform=PLATFORM,
                    )

    def _fetch(self, client: httpx.Client, since: datetime) -> Iterator[Launch]:
        """Posts created since `since`, newest first, up to MAX_PAGES pages."""
        after: str | None = None
        for _ in range(MAX_PAGES):
            variables = {"postedAfter": since.isoformat(), "first": PAGE_SIZE, "after": after}
            data = self._query(client, variables)
            self.fetched(PLATFORM)
            posts = (data.get("data") or {}).get("posts") or {}
            for edge in posts.get("edges") or []:
                launch = parse_post((edge or {}).get("node"))
                if launch is None:
                    self.report_error(
                        "Product Hunt post without id, name or URL", platform=PLATFORM
                    )
                    continue
                yield launch
            page = posts.get("pageInfo") or {}
            after = _str(page.get("endCursor")) or None
            if not page.get("hasNextPage") or not after:
                return

    def _query(self, client: httpx.Client, variables: dict[str, Any]) -> dict[str, Any]:
        """One GraphQL request. The one place that talks to Product Hunt's API."""
        try:
            response = request_with_retry(
                client, "POST", API_URL, json={"query": QUERY, "variables": variables}
            )
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status in (401, 403):
                raise ProductHuntStopped(
                    f"Product Hunt rejected PRODUCTHUNT_TOKEN (HTTP {status})"
                ) from None
            if status == 429:
                raise ProductHuntStopped(
                    "Product Hunt rate limit (429): the rest waits for the next run"
                ) from None
            raise ProductHuntStopped(f"Product Hunt API failed (HTTP {status})") from None
        except httpx.HTTPError as exc:
            raise ProductHuntStopped(
                f"Product Hunt API failed: {type(exc).__name__}: {exc}"
            ) from None
        try:
            data = response.json()
        except ValueError:
            raise ProductHuntStopped("Product Hunt API answered with invalid JSON") from None
        if not isinstance(data, dict):
            raise ProductHuntStopped("Product Hunt API answered with unexpected JSON")
        errors = [e for e in data.get("errors") or [] if isinstance(e, dict)]
        if errors:
            first = errors[0]
            code = _str(first.get("error")) or _str(first.get("message")) or "unknown error"
            if "token" in code.lower() or "oauth" in code.lower():
                raise ProductHuntStopped(f"Product Hunt rejected PRODUCTHUNT_TOKEN ({code})")
            raise ProductHuntStopped(f"Product Hunt API error: {code}")
        return data

    def resolve_website(self, client: httpx.Client, launch: Launch) -> str | None:
        """The product's site, from Product Hunt's redirect: the first
        Location that is a company domain (not producthunt.com, a link
        shortener, ...). None if there is no such redirect."""
        url = launch.website
        if not url.startswith(("https://", "http://")):
            return None
        for _ in range(MAX_REDIRECTS):
            try:
                response = client.get(url, follow_redirects=False)
            except httpx.HTTPError as exc:
                self.report_error(
                    f"website lookup failed: {type(exc).__name__}: {exc}",
                    url=launch.url,
                    platform=PLATFORM,
                )
                return None
            location = response.headers.get("location")
            if not response.is_redirect or not location:
                return None
            url = urljoin(url, location)
            if normalize_domain(url):
                return url
        return None
