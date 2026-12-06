import logging
import re
from pathlib import Path
from typing import Any

import pytest

from agent.core.config import Settings
from agent.core.keys import load_stored_keys, with_stored_keys

MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
SEED = re.compile(r"insert into public\.integration_keys \(key\) values([^;]+);")


def migration_keys() -> list[str]:
    keys = []
    for path in sorted(MIGRATIONS.glob("*.sql")):
        sql = path.read_text()
        for block in SEED.findall(sql):
            keys += re.findall(r"\('([a-z0-9_]+)'\)", block)
    return keys


def test_every_dashboard_key_is_a_setting() -> None:
    keys = migration_keys()
    assert keys, "no integration_keys seeded"
    assert sorted(set(keys) - set(Settings.model_fields)) == []


def test_saved_keys_win_over_env_vars() -> None:
    settings = Settings(_env_file=None, hunter_api_key="env-hunter", reddit_user_agent="env-ua")
    updated, used = with_stored_keys(
        settings,
        [
            {"key": "hunter_api_key", "value": " db-hunter "},
            {"key": "anthropic_api_key", "value": "sk-db"},
            {"key": "reddit_user_agent", "value": "db-ua"},
        ],
    )
    assert used == ["anthropic_api_key", "hunter_api_key", "reddit_user_agent"]
    assert updated.hunter_api_key is not None
    assert updated.hunter_api_key.get_secret_value() == "db-hunter"
    assert updated.anthropic_api_key is not None
    assert updated.anthropic_api_key.get_secret_value() == "sk-db"
    assert updated.reddit_user_agent == "db-ua"  # plain str field stays a str
    assert settings.hunter_api_key is not None
    assert settings.hunter_api_key.get_secret_value() == "env-hunter"  # original untouched


def test_bootstrap_unknown_and_blank_entries_are_ignored() -> None:
    settings = Settings(_env_file=None, supabase_url="https://env.supabase.co")
    updated, used = with_stored_keys(
        settings,
        [
            {"key": "supabase_url", "value": "https://evil.example"},
            {"key": "not_a_setting", "value": "x"},
            {"key": "apollo_api_key", "value": "   "},
            {"key": "prospeo_api_key", "value": None},
        ],
    )
    assert used == []
    assert updated.supabase_url == "https://env.supabase.co"
    assert updated.apollo_api_key is None


def _with_db() -> Settings:
    return Settings(
        _env_file=None, supabase_url="https://x.supabase.co", supabase_service_role_key="k"
    )


def test_load_applies_fetched_keys() -> None:
    def fetch(_settings: Settings) -> list[dict[str, Any]]:
        return [{"key": "apollo_api_key", "value": "apollo-db"}]

    key = load_stored_keys(_with_db(), fetch).apollo_api_key
    assert key is not None and key.get_secret_value() == "apollo-db"


def test_load_falls_back_to_env_when_unreadable(caplog: pytest.LogCaptureFixture) -> None:
    def fetch(_settings: Settings) -> list[dict[str, Any]]:
        raise RuntimeError("function integration_keys_for_agent does not exist")

    settings = _with_db()
    with caplog.at_level(logging.WARNING):
        assert load_stored_keys(settings, fetch) is settings
    assert "using env vars" in caplog.text
    assert "does not exist" not in caplog.text  # only the error type is logged


def test_load_skips_without_supabase() -> None:
    def fetch(_settings: Settings) -> list[dict[str, Any]]:
        raise AssertionError("must not be called")

    settings = Settings(_env_file=None)
    assert load_stored_keys(settings, fetch) is settings
