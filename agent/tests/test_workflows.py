"""The scheduled GitHub Actions workflows: each source has one, started on
time by Supabase pg_cron (private.workflow_schedules) or by hand, with the
secrets it needs (CLAUDE.md §9)."""

import re
from pathlib import Path

import pytest

from agent.sources.registry import SOURCES

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
MIGRATIONS = ROOT / "supabase" / "migrations"
# Not on a schedule: CI runs on pushes and PRs; run-source is the shared job.
UNSCHEDULED = {"ci.yml", "run-source.yml"}
SCHEDULED = {
    "job_posting": "job-posting.yml",
    "funding": "funding.yml",
    "social": "social.yml",
    "database_search": "database-search.yml",
    "product_launch": "product-launch.yml",
    "google_maps": "google-maps.yml",
}


def read(name: str) -> str:
    return (WORKFLOWS / name).read_text()


def schedules() -> dict[str, str]:
    """workflow -> cron (UTC), as the migrations seed them (the scheduler
    migration, then later ones adding a source)."""
    rows: dict[str, str] = {}
    for path in sorted(MIGRATIONS.glob("*.sql")):
        sql = path.read_text()
        if "insert into private.workflow_schedules" not in sql:
            continue
        block = sql[sql.index("insert into private.workflow_schedules") :]
        rows.update(re.findall(r"\(\s*'([^']+)',\s*'([^']+)'", block[: block.index("on conflict")]))
    assert rows
    return rows


@pytest.mark.parametrize(("source", "file"), sorted(SCHEDULED.items()))
def test_source_workflow(source: str, file: str) -> None:
    text = read(file)
    assert source in SOURCES
    assert len(schedules()[file].split()) == 5
    assert "workflow_dispatch:" in text
    assert f"group: source-{source}" in text
    assert "uses: ./.github/workflows/run-source.yml" in text
    assert f"source: {source}" in text
    assert "secrets: inherit" in text


def test_shared_run_step() -> None:
    text = read("run-source.yml")
    assert "workflow_call:" in text
    assert "uv sync --locked" in text
    assert 'python -m agent run "${{ inputs.source }}"' in text
    for secret in (
        "SUPABASE_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
        "ANTHROPIC_API_KEY",
        "SLACK_WEBHOOK_URL",
        "APOLLO_API_KEY",
        "PROSPEO_API_KEY",
        "HUNTER_API_KEY",
        "MILLIONVERIFIER_API_KEY",
        "PRODUCTHUNT_TOKEN",
        "GOOGLE_PLACES_API_KEY",
    ):
        assert f"{secret}: ${{{{ secrets.{secret} }}}}" in text


def test_daily_summary_runs_after_the_sources() -> None:
    text = read("daily-summary.yml")
    assert schedules()["daily-summary.yml"] == "15 4 * * *"
    assert "workflow_dispatch:" in text
    assert "python -m agent summary" in text
    for secret in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "SLACK_WEBHOOK_URL"):
        assert f"secrets.{secret}" in text
    # The summary is posted after the last morning run of the daily sources
    # starts (sources running every few hours, like social, have no single
    # one; weekly ones, like Google Maps, may run later).
    crons = [schedules()[file].split() for file in SCHEDULED.values()]
    source_minutes = [
        int(hour) * 60 + int(minute)
        for minute, hour, _day, _month, weekday in crons
        if hour.isdigit() and weekday == "*"
    ]
    assert source_minutes and max(source_minutes) < 4 * 60 + 15


def test_every_scheduled_workflow_has_a_schedule() -> None:
    """Every workflow but CI and the shared job has a row, and every row names
    a workflow that can be dispatched."""
    assert set(schedules()) == {p.name for p in WORKFLOWS.glob("*.yml")} - UNSCHEDULED
    for workflow in schedules():
        assert "workflow_dispatch:" in read(workflow), workflow


def test_no_workflow_keeps_github_cron() -> None:
    """GitHub's cron ran hours late; with pg_cron as well it would run twice."""
    for path in WORKFLOWS.glob("*.yml"):
        if path.name != "ci.yml":
            assert not re.search(r"^\s*schedule:", path.read_text(), re.M), path.name
