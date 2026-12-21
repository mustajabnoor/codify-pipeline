"""Google Maps (places worklist): only place IDs of operating businesses with
no website are kept, with our own search labels. The fixture follows the
Places API (New) Text Search response with the field mask
places.id,places.websiteUri,places.businessStatus."""

import io
import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from agent import main as cli
from agent.core.config import Settings
from agent.core.db import DryRunRepository, MemoryRepository, PlatformRow
from agent.core.errors import MissingConfigError
from agent.core.models import LeadSource, RunStatus, SourceConfig
from agent.sources import google_maps
from agent.sources.google_maps import (
    DEFAULT_CONFIG,
    FIELD_MASK,
    SEARCH_URL,
    GoogleMapsSource,
    all_pairs,
    pairs_hash,
    parse_search,
)

FIXTURES = Path(__file__).parent / "fixtures" / "google_maps"
SEARCH = json.loads((FIXTURES / "search_text.json").read_text())
MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
SMALL = {
    "countries": {"United States": ["Austin", "Dallas"]},
    "categories": ["plumber", "dentist"],
    "request_delay_seconds": 0,
}


def test_keeps_operating_businesses_without_a_website() -> None:
    # No website + operational (or no status given); not closed, not with a
    # website, not without an id.
    assert parse_search(SEARCH) == ["ChIJnoWebsite0001", "ChIJnoWebsite0004"]
    assert parse_search({}) == []
    assert parse_search(None) == []


def test_default_runs_fit_the_free_quota() -> None:
    """2,460 pairs; 200 a weekly run, so 4-5 runs a month stay inside the
    900-search monthly budget (Google's free 1,000)."""
    assert len(all_pairs(DEFAULT_CONFIG)) == 246 * 10
    assert DEFAULT_CONFIG["max_searches_per_run"] * 4 <= 900
    assert "rotation_weeks" not in DEFAULT_CONFIG


def test_query_text() -> None:
    (first, *_rest) = all_pairs(SMALL)
    assert first.query == "plumber in Austin, United States"


def run(
    monkeypatch: pytest.MonkeyPatch,
    *,
    respond: Any = None,
    repo: MemoryRepository | None = None,
    key: str | None = "test-key",
    **config: Any,
) -> tuple[RunStatus, MemoryRepository, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if respond is not None:
            return respond(request)
        return httpx.Response(200, json=SEARCH)

    monkeypatch.setattr(GoogleMapsSource, "transport", httpx.MockTransport(handle))
    monkeypatch.setattr("agent.core.http.time.sleep", lambda _s: None)
    repo = repo if repo is not None else MemoryRepository()
    # A run after another keeps what the last one saved (the pair cursor).
    state = next((c.state for c in repo.source_configs if c.name == "default"), {})
    repo.source_configs = [
        SourceConfig(
            source=LeadSource.GOOGLE_MAPS, name="default", config={**SMALL, **config}, state=state
        )
    ]
    settings = Settings(_env_file=None, google_places_api_key=key)
    status = cli.run_source("google_maps", settings=settings, repo=repo, dry_run=False)
    return status, repo, seen


def test_end_to_end(monkeypatch: pytest.MonkeyPatch) -> None:
    status, repo, seen = run(monkeypatch)
    assert status is RunStatus.SUCCESS
    # 4 searches (2 cities x 2 categories); the same two businesses come back
    # each time: stored once, with the labels of the first search.
    assert len(seen) == 4
    assert sorted(repo.places) == ["ChIJnoWebsite0001", "ChIJnoWebsite0004"]
    stored = repo.places["ChIJnoWebsite0001"]
    assert {k: stored[k] for k in ("country", "city", "category")} == {
        "country": "United States",
        "city": "Austin",
        "category": "plumber",
    }
    # Only the place ID and our own labels are stored, nothing from Google.
    assert set(stored) == {
        "place_id",
        "country",
        "city",
        "category",
        "first_seen_at",
        "last_seen_at",
    }
    request = seen[0]
    assert str(request.url) == SEARCH_URL
    assert request.headers["x-goog-api-key"] == "test-key"
    assert request.headers["x-goog-fieldmask"] == FIELD_MASK
    assert json.loads(request.content) == {
        "textQuery": "plumber in Austin, United States",
        "pageSize": 20,
    }
    (run_row,) = repo.runs.values()
    assert (run_row["leads_new"], run_row["leads_skipped"]) == (2, 6)
    (platform,) = repo.platform_runs
    assert (platform.key, platform.fetched, platform.leads_new) == ("google_maps", True, 2)


def test_known_places_are_not_added_again(monkeypatch: pytest.MonkeyPatch) -> None:
    _, repo, _ = run(monkeypatch)
    first_seen = repo.places["ChIJnoWebsite0001"]["first_seen_at"]
    _, repo, _ = run(monkeypatch, repo=repo)
    assert len(repo.places) == 2
    assert repo.places["ChIJnoWebsite0001"]["first_seen_at"] == first_seen


def queries(seen: list[httpx.Request]) -> list[str]:
    return [json.loads(r.content)["textQuery"] for r in seen]


def test_searches_are_capped_and_the_next_run_continues(monkeypatch: pytest.MonkeyPatch) -> None:
    status, repo, seen = run(monkeypatch, max_searches_per_run=3)
    assert status is RunStatus.SUCCESS
    assert queries(seen) == [
        "plumber in Austin, United States",
        "dentist in Austin, United States",
        "plumber in Dallas, United States",
    ]
    (cfg,) = repo.source_configs
    assert cfg.state["pairs"] == {"next": 3, "list": pairs_hash(all_pairs(SMALL))}

    # The next run takes the last pair, then wraps to the first ones.
    _, repo, seen = run(monkeypatch, repo=repo, max_searches_per_run=3)
    assert queries(seen)[-3:] == [
        "dentist in Dallas, United States",
        "plumber in Austin, United States",
        "dentist in Austin, United States",
    ]
    assert repo.source_configs[0].state["pairs"]["next"] == 2


def test_an_edited_list_starts_over(monkeypatch: pytest.MonkeyPatch) -> None:
    _, repo, _ = run(monkeypatch, max_searches_per_run=3)
    _, repo, seen = run(
        monkeypatch, repo=repo, max_searches_per_run=1, categories=["plumber", "gym"]
    )
    assert queries(seen)[-1] == "plumber in Austin, United States"


def test_monthly_free_quota_stops_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every search reserves one from this month's budget; when it's gone the
    run stops quietly (no error, no Slack alert) and resumes next month."""
    repo = MemoryRepository()
    repo.google_limits["text_search"] = 2
    status, repo, seen = run(monkeypatch, repo=repo)
    assert status is RunStatus.SUCCESS
    assert len(seen) == 2
    assert repo.google_used == {"text_search": 2}
    (run_row,) = repo.runs.values()
    assert run_row["errors"] == []
    assert repo.source_configs[0].state["pairs"]["next"] == 2

    status, repo, seen = run(monkeypatch, repo=repo)
    assert status is RunStatus.SUCCESS
    assert seen == []  # the budget is used up: no call to Google
    assert repo.source_configs[0].state["pairs"]["next"] == 2


def test_rejected_key_stops_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    body = {
        "error": {
            "code": 400,
            "message": "API key not valid. Please pass a valid API key.",
            "status": "INVALID_ARGUMENT",
            "details": [{"reason": "API_KEY_INVALID"}],
        }
    }
    status, repo, seen = run(monkeypatch, respond=lambda r: httpx.Response(400, json=body))
    assert len(seen) == 1
    assert status is RunStatus.FAILED
    (run_row,) = repo.runs.values()
    message = run_row["errors"][0]["message"]
    assert "stopped for this run" in message and "API key not valid" in message
    assert "test-key" not in message


def test_one_failed_search_is_recorded_and_the_rest_run(monkeypatch: pytest.MonkeyPatch) -> None:
    def flaky(request: httpx.Request) -> httpx.Response:
        if "Austin" in json.loads(request.content)["textQuery"]:
            return httpx.Response(500, json={"error": {"status": "INTERNAL", "message": "boom"}})
        return httpx.Response(200, json=SEARCH)

    status, repo, _ = run(monkeypatch, respond=flaky)
    assert status is RunStatus.PARTIAL
    assert len(repo.places) == 2
    # Failed searches still count against the month's budget.
    assert repo.google_used == {"text_search": 4}
    (run_row,) = repo.runs.values()
    assert run_row["errors"][0]["context"]["query"].endswith("in Austin, United States")


def test_missing_key_fails_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = MemoryRepository()
    with pytest.raises(MissingConfigError, match="GOOGLE_PLACES_API_KEY"):
        run(monkeypatch, key=None, repo=repo)
    (run_row,) = repo.runs.values()
    assert run_row["status"] == "failed"


def test_platform_switched_off_searches_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = MemoryRepository()
    repo.platforms = [PlatformRow("google_maps", "google_maps", enabled=False)]
    _, _, seen = run(monkeypatch, repo=repo)
    assert not seen


def test_dry_run_prints_place_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    out = io.StringIO()
    # A dry run reads its config from the database (here a memory one).
    reader = MemoryRepository()
    reader.source_configs = [
        SourceConfig(source=LeadSource.GOOGLE_MAPS, name="default", config=SMALL)
    ]
    status, _repo, seen = run(monkeypatch, repo=DryRunRepository(reader=reader, out=out))
    assert len(seen) == 4
    assert status is RunStatus.SUCCESS
    lines = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [line["place"]["place_id"] for line in lines if line["action"] == "add_place"] == [
        "ChIJnoWebsite0001",
        "ChIJnoWebsite0004",
    ]
    # The cursor a real run would save is printed, not saved.
    (state,) = [line for line in lines if line["action"] == "save_state"]
    assert state["state"]["pairs"]["next"] == 0  # all 4 pairs searched: back to the start
    assert reader.source_configs[0].state == {}


def test_dry_run_searches_at_most_ten_and_records_none(monkeypatch: pytest.MonkeyPatch) -> None:
    reader = MemoryRepository()
    many = {"countries": {"United States": ["Austin", "Dallas", "Houston"]},
            "categories": ["plumber", "dentist", "gym", "lawyer"]}  # fmt: skip
    reader.source_configs = [
        SourceConfig(source=LeadSource.GOOGLE_MAPS, name="default", config={**SMALL, **many})
    ]
    _, _, seen = run(monkeypatch, repo=DryRunRepository(reader=reader, out=io.StringIO()))
    assert len(seen) == 10
    assert reader.google_used == {}
    assert reader.source_configs[0].state == {}

    reader.google_limits["text_search"] = 3  # the month's budget has only 3 left
    _, _, seen = run(monkeypatch, repo=DryRunRepository(reader=reader, out=io.StringIO()))
    assert len(seen) == 3


def test_migrations_give_the_default_config() -> None:
    """The seeded config, as the quota migration changes it, equals DEFAULT_CONFIG."""
    (path,) = MIGRATIONS.glob("*_google_maps_places.sql")
    seeded = json.loads(path.read_text().split("$config$")[1])
    (quota,) = MIGRATIONS.glob("*_google_quota.sql")
    sql = quota.read_text()
    assert "config - 'rotation_weeks'" in sql
    match = re.search(r"\|\| '(\{.*?\})'::jsonb", sql)
    assert match is not None
    seeded.pop("rotation_weeks")
    assert {**seeded, **json.loads(match.group(1))} == google_maps.DEFAULT_CONFIG
