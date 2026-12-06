"""API keys saved on the dashboard's Settings page (Supabase Vault).

A key saved there wins over the env var / GitHub Actions secret of the same
name, so keys can be rotated without touching GitHub. The Supabase credentials
themselves can only come from env vars: they are needed to read the rest."""

import logging
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from pydantic import SecretStr

from agent.core.config import Settings

log = logging.getLogger(__name__)

# Needed to reach the database, so never taken from it.
BOOTSTRAP_FIELDS = frozenset({"supabase_url", "supabase_service_role_key"})

Fetch = Callable[[Settings], Iterable[Mapping[str, Any]]]


def with_stored_keys(
    settings: Settings, rows: Iterable[Mapping[str, Any]]
) -> tuple[Settings, list[str]]:
    """Settings with the saved keys applied, and the names of the keys used.
    Unknown, bootstrap and blank entries are ignored."""
    updates: dict[str, Any] = {}
    for row in rows:
        key, value = row.get("key"), row.get("value")
        if not isinstance(key, str) or key in BOOTSTRAP_FIELDS:
            continue
        field = Settings.model_fields.get(key)
        if field is None or not isinstance(value, str) or not value.strip():
            continue
        value = value.strip()
        updates[key] = SecretStr(value) if field.annotation == SecretStr | None else value
    if not updates:
        return settings, []
    return settings.model_copy(update=updates), sorted(updates)


def _fetch(settings: Settings) -> list[dict[str, Any]]:
    from supabase import create_client

    assert settings.supabase_url and settings.supabase_service_role_key
    client = create_client(
        settings.supabase_url, settings.supabase_service_role_key.get_secret_value()
    )
    return client.rpc("integration_keys_for_agent").execute().data or []


def load_stored_keys(settings: Settings, fetch: Fetch = _fetch) -> Settings:
    """Apply the keys saved in the dashboard. Without Supabase credentials, or
    if they can't be read (e.g. the migration isn't applied yet), the env vars
    are used as they are."""
    if not settings.has_supabase:
        return settings
    try:
        rows = list(fetch(settings))
    except Exception as exc:  # never fail a run over this; env vars still work
        log.warning(
            "could not read API keys saved in the dashboard (%s); using env vars",
            type(exc).__name__,
        )
        return settings
    settings, used = with_stored_keys(settings, rows)
    if used:
        log.info("using API keys saved in the dashboard: %s", ", ".join(used))
    return settings
