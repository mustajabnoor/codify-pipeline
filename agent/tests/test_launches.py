"""Product launches (Product Hunt API): parsing, filters, website redirects and
full runs against saved answers. The fixtures are invented posts in Product
Hunt's GraphQL shape; nothing here calls Product Hunt."""

import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from agent import main as cli
from agent.core.config import Settings
from agent.core.db import MemoryRepository, PlatformRow
from agent.core.models import LeadSource, RunStatus, SourceConfig
from agent.sources.launches import (
    API_URL,
    Launch,
    LaunchFilter,
    ProductLaunchSource,
    parse_post,
    to_candidate,
)

from .conftest import FakeAI

FIXTURES = Path(__file__).parent / "fixtures" / "launches"
PAGE1 = json.loads((FIXTURES / "product_hunt_page1.json").read_text())
PAGE2 = json.loads((FIXTURES / "product_hunt_page2.json").read_text())
MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
TOKEN = "ph-test-token"
# Product Hunt's redirects (path of the post's `website`) and onward hops.
REDIRECTS = {
    "/r/LEDGERLY": "https://ledgerly.app/?ref=producthunt",
    "/r/SHOPWISE": "https://www.shopwise.io/",
    "/r/PINNOTE": "https://bit.ly/pinnote",  # a shortener, then the site
    "/pinnote": "https://pinnote.co/welcome",
    "/r/FORMFOX": "/out?to=formfox",  # relative: still on producthunt.com
    "/out": "https://formfox.so",
}
FILTER = LaunchFilter.from_config(ProductLaunchSource.default_config)


def nodes(page: dict[str, Any]) -> list[Any]:
    return [edge["node"] for edge in page["data"]["posts"]["edges"]]


def launches() -> list[Launch]:
    return [launch for node in nodes(PAGE1) + nodes(PAGE2) if (launch := parse_post(node))]


def test_parse_post() -> None:
    ledgerly = parse_post(nodes(PAGE1)[0])
    assert ledgerly is not None
    assert (ledgerly.id, ledgerly.name, ledgerly.votes, ledgerly.comments) == (
        "400001",
        "Ledgerly",
        148,
        31,
    )
    assert ledgerly.tagline == "Bookkeeping for two-person startups"
    assert ledgerly.topics == ("SaaS", "Fintech")
    # Redacted makers are left out.
    assert ledgerly.makers == ("Priya Raman (@priyaraman)",)
    assert ledgerly.created_at is not None and ledgerly.created_at.isoformat().startswith(
        "2026-12-07T08:01"
    )
    assert ledgerly.website.startswith("https://www.producthunt.com/r/LEDGERLY")


@pytest.mark.parametrize(
    "node",
    [None, "x", {"id": "", "name": "A", "url": "https://x"}, {"id": "1", "name": "A", "url": "x"}],
)
def test_parse_post_without_id_name_or_url(node: Any) -> None:
    assert parse_post(node) is None


def test_filter_keeps_our_topics_and_drops_excluded() -> None:
    kept = [launch.name for launch in launches() if FILTER.matches(launch)]
    # Dropped: DevKit CLI (Developer Tools only), OpenBoard ("open source").
    assert kept == ["Ledgerly", "Shopwise", "Pinnote", "Quietly", "Formfox"]


def test_filter_topics_match_name_or_slug_and_min_votes() -> None:
    by_slug = LaunchFilter.from_config({"topics": ["no-code"]})
    assert [x.name for x in launches() if by_slug.matches(x)] == ["Formfox"]
    everything = LaunchFilter.from_config({"topics": []})
    assert len([x for x in launches() if everything.matches(x)]) == 7
    popular = LaunchFilter.from_config({"min_votes": 50})
    assert [x.name for x in launches() if popular.matches(x)] == ["Ledgerly", "Shopwise"]


def test_to_candidate() -> None:
    ledgerly = launches()[0]
    candidate = to_candidate(ledgerly, "https://ledgerly.app/?ref=producthunt")
    assert candidate.company_name == "Ledgerly"
    assert candidate.domain == "ledgerly.app"
    signal = candidate.signal
    assert signal.source is LeadSource.PRODUCT_LAUNCH
    assert signal.platform == "product_hunt" and signal.signal_type == "product_launch"
    # Tracking parameters are dropped from the post URL.
    assert signal.source_url == "https://www.producthunt.com/posts/ledgerly"
    assert signal.title == "Ledgerly launched on Product Hunt: Bookkeeping for two-person startups"
    assert signal.raw_text is not None
    assert "Makers: Priya Raman (@priyaraman)" in signal.raw_text
    assert "148 upvotes" in signal.raw_text and "Topics: SaaS, Fintech" in signal.raw_text
    assert signal.metadata["product_hunt_id"] == "400001"
    assert signal.metadata["topics"] == ["SaaS", "Fintech"]

    # No website found: no domain, so the lead dedupes on the post URL.
    assert to_candidate(ledgerly, None).domain is None


# Full runs ------------------------------------------------------------------


@pytest.fixture
def requested(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """Serve the saved API pages and redirects; record every request."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if str(request.url) == API_URL:
            body = json.loads(request.content)
            return httpx.Response(200, json=PAGE2 if body["variables"]["after"] else PAGE1)
        if location := REDIRECTS.get(request.url.path):
            return httpx.Response(302, headers={"Location": location})
        return httpx.Response(200, text="<html>no redirect</html>")

    monkeypatch.setattr(ProductLaunchSource, "transport", httpx.MockTransport(handler))
    monkeypatch.setattr(ProductLaunchSource, "sleep", lambda _seconds: None)
    return seen


def settings(token: str | None = TOKEN) -> Settings:
    return Settings(_env_file=None, producthunt_token=token)


def run(
    config: dict[str, Any] | None = None,
    *,
    ph_on: bool | None = True,
    token: str | None = TOKEN,
    repo: MemoryRepository | None = None,
    ai: FakeAI | None = None,
) -> tuple[RunStatus, MemoryRepository]:
    if repo is None:
        repo = MemoryRepository()
        repo.source_configs = [
            SourceConfig(
                source=LeadSource.PRODUCT_LAUNCH,
                name="default",
                config=config or ProductLaunchSource.default_config,
            )
        ]
        if ph_on is not None:
            repo.platforms = [PlatformRow("product_hunt", "product_launch", ph_on)]
    status = cli.run_source(
        "product_launch", settings=settings(token), repo=repo, dry_run=False, ai=ai or FakeAI()
    )
    return status, repo


def api_calls(requests: list[httpx.Request]) -> list[httpx.Request]:
    return [r for r in requests if str(r.url) == API_URL]


def test_run_end_to_end(requested: list[httpx.Request]) -> None:
    status, repo = run()
    assert status is RunStatus.SUCCESS
    domains = {lead["company_name"]: lead["domain"] for lead in repo.leads.values()}
    assert domains == {
        "Ledgerly": "ledgerly.app",
        "Shopwise": "shopwise.io",
        "Pinnote": "pinnote.co",  # through a shortener
        "Quietly": None,  # no redirect: no domain
        "Formfox": "formfox.so",  # relative redirect, then the site
    }
    assert {lead["first_source"] for lead in repo.leads.values()} == {"product_launch"}
    assert {lead["source_platform"] for lead in repo.leads.values()} == {"product_hunt"}
    assert all(lead["fit_score"] == 7 for lead in repo.leads.values())  # scored by AI

    # Two pages, the token sent as a bearer token, the query asking for new posts.
    first, second = api_calls(requested)
    assert first.headers["Authorization"] == f"Bearer {TOKEN}"
    body = json.loads(first.content)
    assert "posts(order: NEWEST" in body["query"]
    assert body["variables"]["first"] == 20 and body["variables"]["after"] is None
    assert re.match(r"\d{4}-\d\d-\d\dT", body["variables"]["postedAfter"])
    assert json.loads(second.content)["variables"]["after"] == "MjA"
    # The token goes to the API only, never to the websites behind the redirects.
    others = [r for r in requested if str(r.url) != API_URL]
    assert others and all("Authorization" not in r.headers for r in others)
    # Each hop is its own request, and the product's own site isn't fetched.
    assert "https://bit.ly/pinnote" in {str(r.url) for r in others}
    assert not [r for r in others if r.url.host in ("ledgerly.app", "pinnote.co")]
    # Filtered-out posts cost no website lookup.
    assert not [r for r in others if r.url.path in ("/r/DEVKIT-CLI", "/r/OPENBOARD")]

    (platform_run,) = repo.platform_runs
    assert (platform_run.key, platform_run.status, platform_run.leads_new) == (
        "product_hunt",
        RunStatus.SUCCESS,
        5,
    )


def test_second_run_skips_known_posts(requested: list[httpx.Request]) -> None:
    _, repo = run()
    requested.clear()
    ai = FakeAI()
    status, _ = run(repo=repo, ai=ai)
    assert status is RunStatus.SUCCESS and ai.calls == []
    # Only the API was asked: known posts get no website lookup.
    assert requested and requested == api_calls(requested)


def test_max_posts_caps_lookups_and_ai(requested: list[httpx.Request]) -> None:
    _, repo = run({**ProductLaunchSource.default_config, "max_posts": 2})
    assert sorted(lead["company_name"] for lead in repo.leads.values()) == ["Ledgerly", "Shopwise"]
    lookups = [r for r in requested if r.url.path.startswith("/r/")]
    assert len(lookups) == 2


def test_pauses_between_lookups(
    requested: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    pauses: list[float] = []
    monkeypatch.setattr(ProductLaunchSource, "sleep", pauses.append)
    run({**ProductLaunchSource.default_config, "request_delay_seconds": 2})
    assert pauses == [2.0] * 4  # five lookups


def test_switched_off_reads_nothing(requested: list[httpx.Request]) -> None:
    status, repo = run(ph_on=False)
    assert status is RunStatus.SUCCESS
    assert requested == [] and repo.runs == {}


def test_unknown_switches_read_nothing(requested: list[httpx.Request]) -> None:
    # No source_platforms rows known (a dry run without a database): Product
    # Hunt is locked, so it is only read when its switch is known to be on.
    status, repo = run(ph_on=None)
    assert status is RunStatus.SUCCESS
    assert requested == [] and repo.leads == {}


def test_missing_token_fails_the_platform(requested: list[httpx.Request]) -> None:
    status, repo = run(token=None)
    assert status is RunStatus.FAILED
    assert requested == []
    (row,) = repo.runs.values()
    assert "PRODUCTHUNT_TOKEN is not set" in row["errors"][0]["message"]
    (platform_run,) = repo.platform_runs
    assert platform_run.status is RunStatus.FAILED


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(401, json={"error": "invalid_oauth_token"}), "rejected PRODUCTHUNT_TOKEN"),
        (
            httpx.Response(200, json={"errors": [{"error": "invalid_oauth_token"}]}),
            "rejected PRODUCTHUNT_TOKEN",
        ),
        (httpx.Response(429), "rate limit"),
        (
            httpx.Response(200, json={"errors": [{"message": "Field 'x' doesn't exist"}]}),
            "API error",
        ),
        (httpx.Response(200, text="not json"), "invalid JSON"),
    ],
)
def test_api_failure_stops_the_platform(
    monkeypatch: pytest.MonkeyPatch, response: httpx.Response, message: str
) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return response

    monkeypatch.setattr(ProductLaunchSource, "transport", httpx.MockTransport(handler))
    monkeypatch.setattr("agent.core.http.time.sleep", lambda _seconds: None)
    status, repo = run()
    assert status is RunStatus.FAILED
    assert set(calls) == {API_URL}  # no lookups after the API failed
    (row,) = repo.runs.values()
    assert len(row["errors"]) == 1 and message in row["errors"][0]["message"]
    assert TOKEN not in json.dumps(row["errors"])


def test_failed_lookup_saves_the_lead_without_domain(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == API_URL:
            body = json.loads(request.content)
            return httpx.Response(200, json=PAGE2 if body["variables"]["after"] else PAGE1)
        raise httpx.ConnectError("boom", request=request)

    monkeypatch.setattr(ProductLaunchSource, "transport", httpx.MockTransport(handler))
    monkeypatch.setattr(ProductLaunchSource, "sleep", lambda _seconds: None)
    status, repo = run()
    assert status is RunStatus.PARTIAL
    assert len(repo.leads) == 5 and all(lead["domain"] is None for lead in repo.leads.values())


def test_migration_seeds_the_default_config() -> None:
    (path,) = MIGRATIONS.glob("*_product_launches.sql")
    match = re.search(r"\$config\$(.*?)\$config\$", path.read_text(), re.S)
    assert match is not None
    assert json.loads(match.group(1)) == ProductLaunchSource.default_config
