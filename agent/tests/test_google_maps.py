"""Google Maps (places worklist): only place IDs of operating businesses with
no website are kept, with our own search labels. The fixture follows the
Places API (New) Text Search response with the field mask
places.id,places.websiteUri,places.businessStatus."""

import io
import json
from datetime import date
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
    parse_search,
    search_pairs,
)

FIXTURES = Path(__file__).parent / "fixtures" / "google_maps"
SEARCH = json.loads((FIXTURES / "search_text.json").read_text())
MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
SMALL = {
    "countries": {"United States": ["Austin", "Dallas"]},
    "categories": ["plumber", "dentist"],
    "rotation_weeks": 1,
    "request_delay_seconds": 0,
}


def test_keeps_operating_businesses_without_a_website() -> None:
    # No website + operational (or no status given); not closed, not with a
    # website, not without an id.
    assert parse_search(SEARCH) == ["ChIJnoWebsite0001", "ChIJnoWebsite0004"]
    assert parse_search({}) == []
    assert parse_search(None) == []


def test_rotation_covers_every_pair_once_per_cycle() -> None:
    pairs = all_pairs(DEFAULT_CONFIG)
    assert len(pairs) == 246 * 10
    weeks = [
        search_pairs(
            DEFAULT_CONFIG, date(2026, 12, 7) + i * (date(2026, 12, 14) - date(2026, 12, 7))
        )
        for i in range(4)
    ]
    seen = [p for week in weeks for p in week]
    assert sorted(seen, key=repr) == sorted(pairs, key=repr)
    assert all(abs(len(w) - len(pairs) / 4) <= 1 for w in weeks)
    assert max(len(w) for w in weeks) <= DEFAULT_CONFIG["max_searches_per_run"]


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
    repo.source_configs = [
        SourceConfig(source=LeadSource.GOOGLE_MAPS, name="default", config={**SMALL, **config})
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


def test_searches_are_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    status, repo, seen = run(monkeypatch, max_searches_per_run=1)
    assert len(seen) == 1
    assert status is RunStatus.PARTIAL
    (run_row,) = repo.runs.values()
    assert "max_searches_per_run" in run_row["errors"][0]["message"]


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
    assert [line["place"]["place_id"] for line in lines] == [
        "ChIJnoWebsite0001",
        "ChIJnoWebsite0004",
    ]
    assert all(line["action"] == "add_place" for line in lines)


def test_migration_seeds_the_default_config() -> None:
    (path,) = MIGRATIONS.glob("*_google_maps_places.sql")
    block = path.read_text().split("$config$")[1]
    assert json.loads(block) == google_maps.DEFAULT_CONFIG
