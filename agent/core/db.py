"""Database access behind one small interface.

* SupabaseRepository - the real thing (service-role key, bypasses RLS).
* MemoryRepository   - in-process store with the same rules (tests).
* DryRunRepository   - reads from Supabase when credentials exist, never writes;
                       prints what it would insert as JSON lines on stdout.
"""

import copy
import json
import logging
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Protocol, TextIO
from uuid import UUID, uuid4

from pydantic import ValidationError

from agent.core.config import Settings
from agent.core.dedupe import DedupeLookup
from agent.core.errors import DuplicateLeadError, DuplicateSignalError
from agent.core.models import (
    LeadAssessment,
    LeadCandidate,
    LeadSource,
    RunStats,
    RunStatus,
    SourceConfig,
)
from agent.core.platforms import PlatformRun

if TYPE_CHECKING:
    from agent.sources.google_maps import FoundPlace

log = logging.getLogger(__name__)
# Google calls a dry run may make (they aren't counted against the month's budget).
DRY_RUN_GOOGLE_CALLS = 10


@dataclass(frozen=True)
class StoredLead:
    """A saved lead rebuilt for scoring later (it was saved while AI was off).
    contact_ids[i] is the stored id of candidate.contacts[i]."""

    lead_id: UUID
    candidate: LeadCandidate
    contact_ids: list[str]
    # Whether it already has an outreach draft (the email catch-up drafts it if not).
    has_outreach: bool = False


@dataclass(frozen=True)
class PlatformRow:
    """The parts of a source_platforms row the agent reads."""

    key: str
    source: str
    enabled: bool
    needs_ai: bool = False


def expected_sources(
    enabled_configs: set[str], platforms: Sequence[PlatformRow], ai_enabled: bool
) -> list[str]:
    """Sources that should run on schedule: enabled in source_configs, with at
    least one platform switched on (when it has platforms), and not paused
    because every platform it has on needs AI while AI is off."""
    expected = []
    for source in sorted(enabled_configs):
        own = [p for p in platforms if p.source == source]
        on = [p for p in own if p.enabled]
        if own and not on:
            continue
        if not ai_enabled and on and all(p.needs_ai for p in on):
            continue
        expected.append(source)
    return expected


class Repository(DedupeLookup, Protocol):
    def get_source_configs(self, source: str) -> list[SourceConfig]: ...

    def get_platform_switches(self, source: str) -> dict[str, bool] | None:
        """source_platforms.enabled by key for this source; None if unknown."""
        ...

    def ai_enabled(self) -> bool:
        """The Claude API switch (app_settings.ai_enabled)."""
        ...

    def apollo_contact_lookups(self) -> int | None:
        """Leads per run Apollo may look up a contact for, set on the Settings
        page (app_settings.apollo_contact_lookups_per_run); None if unknown."""
        ...

    def use_google_quota(self, sku: str, wanted: int) -> int:
        """Reserve up to `wanted` Google calls of `sku` from this month's free
        budget (public.use_google_quota); returns how many were granted."""
        ...

    def google_quota_left(self, sku: str) -> int | None:
        """What is left of this month's Google budget for `sku`; None if unknown."""
        ...

    def record_platform_runs(self, runs: list[PlatformRun]) -> None:
        """Write each platform's last run (time, status, counts, first error)."""
        ...

    def unscored_leads(self, source: str, limit: int) -> list[StoredLead]:
        """New leads of this first_source saved without a score, oldest first."""
        ...

    def save_assessment(self, stored: StoredLead, assessed: LeadCandidate) -> bool:
        """Store a later AI assessment: score fields, filled-in facts, contacts,
        draft. False if the lead was scored or moved on in the meantime."""
        ...

    def leads_without_email(self, source: str, limit: int) -> list[StoredLead]:
        """Scored leads of this first_source (new, reviewing or rejected) with
        no email yet whose contact search predates searching every lead, or was
        cut by a run's lookup cap; oldest first (needs_email_search)."""
        ...

    def save_enrichment(self, stored: StoredLead, enriched: LeadCandidate) -> bool:
        """Store a later contact search: the contact found, the website it
        gave (unless another lead has that domain), the search note, and a
        draft if the lead had none."""
        ...

    def create_lead(self, candidate: LeadCandidate) -> UUID:
        """Insert lead + signal + contacts + activity. Raises DuplicateLeadError
        if the domain was taken concurrently, DuplicateSignalError likewise."""
        ...

    def add_signal(self, lead_id: UUID, candidate: LeadCandidate) -> None:
        """Attach a new signal (and any new emailed contacts) to an existing lead."""
        ...

    def save_places(self, places: "list[FoundPlace]") -> tuple[int, int]:
        """Add new Google Maps place IDs to the places worklist; known ones get
        last_seen_at. Returns (new, known)."""
        ...

    def save_source_state(self, source: str, name: str, state: dict[str, Any]) -> None:
        """Replace source_configs.state of the row (source, name)."""
        ...

    def start_run(self, source: str) -> UUID | None: ...

    def finish_run(
        self, run_id: UUID | None, source: str, status: RunStatus, stats: RunStats
    ) -> None: ...


@dataclass(frozen=True)
class LeadDigest:
    """A new lead as the daily summary shows it."""

    company_name: str
    domain: str | None
    fit_score: int | None
    status: str
    first_source: str
    pain_point: str | None
    funding_round: str | None
    created_at: datetime
    signal_title: str | None = None
    signal_url: str | None = None


@dataclass(frozen=True)
class RunDigest:
    source: str
    status: str
    started_at: datetime
    leads_new: int
    errors: int
    tokens_used: int
    cost_estimate: Decimal


class ReportReader(Protocol):
    """Read-only queries for the daily summary."""

    def recent_leads(self, since: datetime) -> list[LeadDigest]: ...

    def recent_runs(self, since: datetime) -> list[RunDigest]: ...

    def enabled_sources(self) -> list[str]:
        """Sources expected to run on schedule (see expected_sources)."""
        ...

    def followups_due_count(self) -> int: ...

    def ai_enabled(self) -> bool: ...


def _ts(value: str | datetime) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(value)


def _activity(lead_id: UUID, type_: str, candidate: LeadCandidate) -> dict[str, Any]:
    title = candidate.signal.title or candidate.signal.signal_type
    note = f"{candidate.source.value}: {title} ({candidate.signal.source_url})"
    if candidate.assessment:
        note += f"; scored {candidate.assessment.fit_score}/10"
    return {"lead_id": str(lead_id), "type": type_, "note": note, "actor": "agent"}


def _outreach_contact(rows: list[dict[str, Any]]) -> str | None:
    """Which stored contact a draft is addressed to: primary, else one with an
    email, else the first named one."""
    for wanted in (lambda r: r["is_primary"], lambda r: r["email"], lambda r: r["full_name"]):
        if match := next((r for r in rows if wanted(r)), None):
            return match["id"]
    return None


def _run_row(status: RunStatus, stats: RunStats) -> dict[str, Any]:
    row = stats.model_dump(mode="json")
    row.update(status=status.value, finished_at=datetime.now(UTC).isoformat())
    return row


def _place_row(place: "FoundPlace") -> dict[str, Any]:
    """Only the place ID and our own search labels: Google's terms allow
    keeping place IDs, not the business's details."""
    return {
        "place_id": place.place_id,
        "country": place.country,
        "city": place.city,
        "category": place.category,
    }


def _platform_row(run: PlatformRun) -> dict[str, Any]:
    return {
        "last_run_at": datetime.now(UTC).isoformat(),
        "last_run_status": run.status.value,
        "last_run_items": run.items_seen,
        "last_run_leads_new": run.leads_new,
        "last_run_error": run.error,
    }


# Lead facts the extract step may fill in (it never overwrites collected ones).
_EXTRACTED_FIELDS = ("industry", "country", "city", "company_size", "description", "tech_stack")


def _assessed_lead_update(assessed: LeadCandidate) -> dict[str, Any]:
    row = assessed.model_dump(mode="json", include=set(_EXTRACTED_FIELDS))
    row.update(assessed.assessment_fields())
    return row


def _contact_changes(
    stored: StoredLead, assessed: LeadCandidate
) -> tuple[list[tuple[str, dict[str, Any]]], list[dict[str, Any]]]:
    """(updates to stored contacts by id, new contact rows). The AI step keeps
    the stored contacts first and in order; it may fill one in (an email
    found for a named person) and add new ones after them."""
    updates, inserts = [], []
    rows = assessed.contact_rows(stored.lead_id)
    for index, (contact, row) in enumerate(zip(assessed.contacts, rows, strict=True)):
        if index < len(stored.contact_ids):
            if contact != stored.candidate.contacts[index]:
                row.pop("lead_id")
                updates.append((stored.contact_ids[index], row))
        else:
            inserts.append(row)
    return updates, inserts


def _scored_activity(lead_id: UUID, assessed: LeadCandidate) -> dict[str, Any]:
    score = assessed.assessment.fit_score if assessed.assessment else None
    note = f"scored {score}/10 (saved while Claude AI was off)"
    return {"lead_id": str(lead_id), "type": "lead_scored", "note": note, "actor": "agent"}


# Contact-search notes from before every lead was searched (2026-12-21), and
# the ones a run's lookup cap or a stopped provider (no credits, rate limit)
# leaves: such leads are searched again by the daily email catch-up
# (agent/main.py email_backlog), as are leads whose lookups all failed.
RETRY_SEARCH_SKIPS = frozenset(
    {"score below 6", "no domain", "run limit reached", "provider stopped"}
)
CATCH_UP_STATUSES = ("new", "reviewing", "rejected")
# Leads read per page, and at most, when looking for ones to catch up.
CATCH_UP_PAGE = 200
CATCH_UP_SCAN_MAX = 5000


def needs_email_search(signal: dict[str, Any], contacts: list[dict[str, Any]]) -> bool:
    """No email yet, and the lead's first signal shows no finished search
    under the current rules: none at all, an old or cut-short skip, or a
    search whose every lookup failed (no provider answered)."""
    if any(c.get("email") for c in contacts):
        return False
    note = (signal.get("metadata") or {}).get("enrichment")
    if note is None:
        return True
    if not isinstance(note, dict):
        return False
    return note.get("skipped") in RETRY_SEARCH_SKIPS or ("error" in note and "found" not in note)


def _stored_assessment(lead: dict[str, Any]) -> LeadAssessment | None:
    """The saved score, so a draft can be written for a stored lead."""
    if lead.get("fit_score") is None:
        return None
    try:
        return LeadAssessment.model_validate(
            {
                "fit_score": lead["fit_score"],
                "score_reason": lead.get("score_reason") or "",
                "service_fit": lead.get("service_fit") or [],
                "pain_point": lead.get("pain_point") or "",
            }
        )
    except ValidationError:
        return None


def _stored_for_search(
    lead: dict[str, Any], signal: dict[str, Any], contacts: list[dict[str, Any]], drafts: int
) -> StoredLead | None:
    assessment = _stored_assessment(lead)
    if assessment is None:
        return None
    candidate = LeadCandidate.from_stored(lead, signal, contacts)
    candidate = candidate.model_copy(update={"assessment": assessment})
    return StoredLead(UUID(str(lead["id"])), candidate, [c["id"] for c in contacts], drafts > 0)


def _search_activity(lead_id: UUID, enriched: LeadCandidate, drafted: bool) -> dict[str, Any]:
    note = enriched.signal.metadata.get("enrichment") or {}
    found = next((c for c in enriched.contacts if c.email and c.found_via), None)
    if note.get("found") and found:
        text = f"contact found: {found.email} ({found.found_via})"
    else:
        text = f"contact search: {note.get('skipped') or note.get('error') or 'no email found'}"
    if drafted:
        text += "; draft written"
    return {"lead_id": str(lead_id), "type": "contact_search", "note": text, "actor": "agent"}


class MemoryRepository:
    def __init__(self) -> None:
        self.leads: dict[UUID, dict[str, Any]] = {}
        self.signals: dict[str, dict[str, Any]] = {}  # by source_url
        self.contacts: list[dict[str, Any]] = []
        self.outreach: list[dict[str, Any]] = []
        self.activities: list[dict[str, Any]] = []
        self.runs: dict[UUID, dict[str, Any]] = {}
        self.source_configs: list[SourceConfig] = []
        self.dnc_emails: set[str] = set()
        self.dnc_domains: set[str] = set()
        self.platforms: list[PlatformRow] = []
        self.platform_runs: list[PlatformRun] = []
        self.places: dict[str, dict[str, Any]] = {}  # by place_id
        self.ai_on = True
        self.apollo_contacts: int | None = None
        # This month's Google budget per SKU (public.use_google_quota).
        self.google_limits: dict[str, int] = {"text_search": 900, "place_details": 900}
        self.google_used: dict[str, int] = {}

    def save_places(self, places: "list[FoundPlace]") -> tuple[int, int]:
        now = datetime.now(UTC).isoformat()
        new = known = 0
        for place in places:
            if place.place_id in self.places:
                self.places[place.place_id]["last_seen_at"] = now
                known += 1
            else:
                self.places[place.place_id] = {
                    **_place_row(place), "first_seen_at": now, "last_seen_at": now,
                }  # fmt: skip
                new += 1
        return new, known

    def is_do_not_contact(self, *, domains: Sequence[str], emails: Sequence[str]) -> bool:
        return bool(self.dnc_domains.intersection(domains) or self.dnc_emails.intersection(emails))

    def lead_id_for_source_url(self, source_url: str) -> UUID | None:
        signal = self.signals.get(source_url)
        return UUID(signal["lead_id"]) if signal else None

    def lead_id_for_domain(self, domain: str) -> UUID | None:
        return next((i for i, lead in self.leads.items() if lead["domain"] == domain), None)

    def get_source_configs(self, source: str) -> list[SourceConfig]:
        return [c for c in self.source_configs if c.source.value == source]

    def save_source_state(self, source: str, name: str, state: dict[str, Any]) -> None:
        for config in self.source_configs:
            if config.source.value == source and config.name == name:
                config.state = copy.deepcopy(state)

    def get_platform_switches(self, source: str) -> dict[str, bool] | None:
        own = {p.key: p.enabled for p in self.platforms if p.source == source}
        return own or None

    def ai_enabled(self) -> bool:
        return self.ai_on

    def apollo_contact_lookups(self) -> int | None:
        return self.apollo_contacts

    def use_google_quota(self, sku: str, wanted: int) -> int:
        left = self.google_quota_left(sku) or 0
        granted = max(0, min(wanted, left))
        self.google_used[sku] = self.google_used.get(sku, 0) + granted
        return granted

    def google_quota_left(self, sku: str) -> int | None:
        return max(0, self.google_limits.get(sku, 0) - self.google_used.get(sku, 0))

    def record_platform_runs(self, runs: list[PlatformRun]) -> None:
        self.platform_runs.extend(runs)

    def unscored_leads(self, source: str, limit: int) -> list[StoredLead]:
        found = []
        leads = sorted(self.leads.items(), key=lambda item: _ts(item[1]["created_at"]))
        for lead_id, lead in leads:
            if (
                lead["first_source"] != source
                or lead["status"] != "new"
                or lead.get("fit_score") is not None
            ):
                continue
            signals = sorted(
                (
                    s
                    for s in self.signals.values()
                    if s["lead_id"] == str(lead_id) and s["source"] == source
                ),
                key=lambda s: _ts(s["detected_at"]),
            )
            if not signals:
                continue
            contacts = [c for c in self.contacts if c["lead_id"] == str(lead_id)]
            candidate = LeadCandidate.from_stored(lead, signals[0], contacts)
            found.append(StoredLead(lead_id, candidate, [c["id"] for c in contacts]))
            if len(found) >= limit:
                break
        return found

    def save_assessment(self, stored: StoredLead, assessed: LeadCandidate) -> bool:
        lead = self.leads.get(stored.lead_id)
        if not lead or lead["status"] != "new" or lead.get("fit_score") is not None:
            return False
        lead.update(_assessed_lead_update(assessed))
        updates, inserts = _contact_changes(stored, assessed)
        by_id = {c["id"]: c for c in self.contacts}
        for contact_id, row in updates:
            by_id[contact_id].update(row)
        self.contacts.extend({**row, "id": str(uuid4())} for row in inserts)
        signal = self.signals[stored.candidate.signal.source_url]
        signal["metadata"] = assessed.signal.metadata
        if assessed.outreach:
            own = [c for c in self.contacts if c["lead_id"] == str(stored.lead_id)]
            self.outreach.append(
                assessed.outreach.outreach_row(stored.lead_id, _outreach_contact(own))
            )
        self.activities.append(_scored_activity(stored.lead_id, assessed))
        return True

    def leads_without_email(self, source: str, limit: int) -> list[StoredLead]:
        found = []
        leads = sorted(self.leads.items(), key=lambda item: _ts(item[1]["created_at"]))
        for lead_id, lead in leads:
            if lead["first_source"] != source or lead["status"] not in CATCH_UP_STATUSES:
                continue
            signals = sorted(
                (
                    s
                    for s in self.signals.values()
                    if s["lead_id"] == str(lead_id) and s["source"] == source
                ),
                key=lambda s: _ts(s["detected_at"]),
            )
            contacts = [c for c in self.contacts if c["lead_id"] == str(lead_id)]
            if not signals or not needs_email_search(signals[0], contacts):
                continue
            drafts = sum(1 for o in self.outreach if o["lead_id"] == str(lead_id))
            stored = _stored_for_search({**lead, "id": lead_id}, signals[0], contacts, drafts)
            if stored is not None:
                found.append(stored)
            if len(found) >= limit:
                break
        return found

    def save_enrichment(self, stored: StoredLead, enriched: LeadCandidate) -> bool:
        lead = self.leads.get(stored.lead_id)
        if not lead:
            return False
        domain = enriched.domain
        if domain and not lead.get("domain") and self.lead_id_for_domain(domain) is None:
            lead["domain"], lead["website"] = domain, enriched.website
        updates, inserts = _contact_changes(stored, enriched)
        by_id = {c["id"]: c for c in self.contacts}
        for contact_id, row in updates:
            by_id[contact_id].update(row)
        self.contacts.extend({**row, "id": str(uuid4())} for row in inserts)
        self.signals[stored.candidate.signal.source_url]["metadata"] = enriched.signal.metadata
        drafted = bool(enriched.outreach and not stored.has_outreach)
        if drafted:
            assert enriched.outreach is not None
            own = [c for c in self.contacts if c["lead_id"] == str(stored.lead_id)]
            self.outreach.append(
                enriched.outreach.outreach_row(stored.lead_id, _outreach_contact(own))
            )
        self.activities.append(_search_activity(stored.lead_id, enriched, drafted))
        return True

    def create_lead(self, candidate: LeadCandidate) -> UUID:
        if candidate.domain and self.lead_id_for_domain(candidate.domain):
            raise DuplicateLeadError(candidate.domain)
        if candidate.signal.source_url in self.signals:
            raise DuplicateSignalError(candidate.signal.source_url)
        lead_id = uuid4()
        self.leads[lead_id] = {**candidate.lead_row(), "created_at": datetime.now(UTC)}
        self.signals[candidate.signal.source_url] = candidate.signal_row(lead_id)
        contacts = [{**row, "id": str(uuid4())} for row in candidate.contact_rows(lead_id)]
        self.contacts.extend(contacts)
        if candidate.outreach:
            self.outreach.append(
                candidate.outreach.outreach_row(lead_id, _outreach_contact(contacts))
            )
        self.activities.append(_activity(lead_id, "lead_created", candidate))
        return lead_id

    def add_signal(self, lead_id: UUID, candidate: LeadCandidate) -> None:
        if candidate.signal.source_url in self.signals:
            raise DuplicateSignalError(candidate.signal.source_url)
        self.signals[candidate.signal.source_url] = candidate.signal_row(lead_id)
        known = {c["email"] for c in self.contacts if c["lead_id"] == str(lead_id)}
        for row in candidate.contact_rows(lead_id, allow_primary=False):
            if row["email"] and row["email"] not in known:
                self.contacts.append(row)
        self.activities.append(_activity(lead_id, "signal_added", candidate))

    def start_run(self, source: str) -> UUID | None:
        run_id = uuid4()
        self.runs[run_id] = {
            "source": source,
            "status": RunStatus.RUNNING.value,
            "started_at": datetime.now(UTC),
        }
        return run_id

    def finish_run(
        self, run_id: UUID | None, source: str, status: RunStatus, stats: RunStats
    ) -> None:
        if run_id is not None:
            self.runs[run_id].update(_run_row(status, stats))

    def recent_leads(self, since: datetime) -> list[LeadDigest]:
        digests = []
        for lead_id, lead in self.leads.items():
            if _ts(lead["created_at"]) < since:
                continue
            signals = sorted(
                (s for s in self.signals.values() if s["lead_id"] == str(lead_id)),
                key=lambda s: s["detected_at"],
            )
            first = signals[0] if signals else {}
            digests.append(
                LeadDigest(
                    company_name=lead["company_name"],
                    domain=lead.get("domain"),
                    fit_score=lead.get("fit_score"),
                    status=lead["status"],
                    first_source=lead["first_source"],
                    pain_point=lead.get("pain_point"),
                    funding_round=lead.get("funding_round"),
                    created_at=_ts(lead["created_at"]),
                    signal_title=first.get("title"),
                    signal_url=first.get("source_url"),
                )
            )
        return digests

    def recent_runs(self, since: datetime) -> list[RunDigest]:
        return [
            RunDigest(
                source=run["source"],
                status=run["status"],
                started_at=_ts(run["started_at"]),
                leads_new=run.get("leads_new", 0),
                errors=len(run.get("errors", [])),
                tokens_used=run.get("tokens_used", 0),
                cost_estimate=Decimal(str(run.get("cost_estimate", 0))),
            )
            for run in self.runs.values()
            if _ts(run["started_at"]) >= since
        ]

    def enabled_sources(self) -> list[str]:
        configs = {c.source.value for c in self.source_configs if c.enabled}
        return expected_sources(configs, self.platforms, self.ai_on)

    def followups_due_count(self) -> int:
        now = datetime.now(UTC)
        return sum(
            1
            for lead in self.leads.values()
            if lead.get("next_follow_up_at")
            and _ts(lead["next_follow_up_at"]) <= now
            and lead["status"] not in ("won", "lost", "rejected")
        )


class DryRunRepository(MemoryRepository):
    """Never writes to the database. Lookups check this run's would-be inserts
    first, then the real database (if a reader is given), so a dry run reports
    the same create/add/skip decisions a real run would."""

    def __init__(self, reader: Repository | None = None, out: TextIO | None = None) -> None:
        super().__init__()
        self._reader = reader
        self._out = out
        self._dry_google_used: dict[str, int] = {}

    def _emit(self, payload: dict[str, Any]) -> None:
        print(json.dumps(payload, default=str), file=self._out or sys.stdout, flush=True)

    def is_do_not_contact(self, *, domains: Sequence[str], emails: Sequence[str]) -> bool:
        return super().is_do_not_contact(domains=domains, emails=emails) or bool(
            self._reader and self._reader.is_do_not_contact(domains=domains, emails=emails)
        )

    def lead_id_for_source_url(self, source_url: str) -> UUID | None:
        return super().lead_id_for_source_url(source_url) or (
            self._reader.lead_id_for_source_url(source_url) if self._reader else None
        )

    def lead_id_for_domain(self, domain: str) -> UUID | None:
        return super().lead_id_for_domain(domain) or (
            self._reader.lead_id_for_domain(domain) if self._reader else None
        )

    def get_source_configs(self, source: str) -> list[SourceConfig]:
        return self._reader.get_source_configs(source) if self._reader else []

    def save_source_state(self, source: str, name: str, state: dict[str, Any]) -> None:
        self._emit({"action": "save_state", "source": source, "name": name, "state": state})

    def get_platform_switches(self, source: str) -> dict[str, bool] | None:
        return self._reader.get_platform_switches(source) if self._reader else None

    def ai_enabled(self) -> bool:
        return self._reader.ai_enabled() if self._reader else True

    def apollo_contact_lookups(self) -> int | None:
        return self._reader.apollo_contact_lookups() if self._reader else None

    def use_google_quota(self, sku: str, wanted: int) -> int:
        """Dry runs still call Google: at most DRY_RUN_GOOGLE_CALLS, and only
        while the month's real budget has them. Nothing is recorded (the
        budget's margin below the free 1,000 covers them)."""
        used = self._dry_google_used.get(sku, 0)
        left = self._reader.google_quota_left(sku) if self._reader else None
        # The real budget doesn't go down during a dry run (nothing is
        # recorded), so the dry run's own count is held to the smaller cap.
        cap = DRY_RUN_GOOGLE_CALLS if left is None else min(DRY_RUN_GOOGLE_CALLS, left)
        granted = max(0, min(wanted, cap - used))
        self._dry_google_used[sku] = used + granted
        if not granted:
            log.info(
                "dry run: no %s calls left (dry runs do at most %d)", sku, DRY_RUN_GOOGLE_CALLS
            )
        return granted

    def google_quota_left(self, sku: str) -> int | None:
        return self._reader.google_quota_left(sku) if self._reader else None

    def record_platform_runs(self, runs: list[PlatformRun]) -> None:
        for run in runs:
            log.info(
                "dry run: platform %s %s (seen %d, new %d)",
                run.key, run.status, run.items_seen, run.leads_new,
            )  # fmt: skip

    def unscored_leads(self, source: str, limit: int) -> list[StoredLead]:
        return self._reader.unscored_leads(source, limit) if self._reader else []

    def leads_without_email(self, source: str, limit: int) -> list[StoredLead]:
        return self._reader.leads_without_email(source, limit) if self._reader else []

    def save_enrichment(self, stored: StoredLead, enriched: LeadCandidate) -> bool:
        self._emit(
            {
                "action": "save_enrichment",
                "lead_id": str(stored.lead_id),
                "domain": enriched.domain,
                "contacts": [c.model_dump(mode="json") for c in enriched.contacts],
                "enrichment": enriched.signal.metadata.get("enrichment"),
                "draft": bool(enriched.outreach and not stored.has_outreach),
            }
        )
        return True

    def save_assessment(self, stored: StoredLead, assessed: LeadCandidate) -> bool:
        self._emit(
            {
                "action": "score_lead",
                "lead_id": str(stored.lead_id),
                "lead": _assessed_lead_update(assessed),
                "contacts": [c.model_dump(mode="json") for c in assessed.contacts],
                "outreach": assessed.outreach
                and {
                    **assessed.outreach.model_dump(mode="json", exclude={"body"}),
                    "draft_body": assessed.outreach.draft_body,
                },
            }
        )
        return True

    def create_lead(self, candidate: LeadCandidate) -> UUID:
        lead_id = super().create_lead(candidate)
        self._emit(
            {
                "action": "create_lead",
                "lead": candidate.lead_row(),
                "signal": candidate.signal.model_dump(mode="json"),
                "contacts": [c.model_dump(mode="json") for c in candidate.contacts],
                "outreach": candidate.outreach
                and {
                    **candidate.outreach.model_dump(mode="json", exclude={"body"}),
                    "draft_body": candidate.outreach.draft_body,
                },
            }
        )
        return lead_id

    def add_signal(self, lead_id: UUID, candidate: LeadCandidate) -> None:
        super().add_signal(lead_id, candidate)
        self._emit(
            {
                "action": "add_signal",
                "lead_id": str(lead_id),
                "domain": candidate.domain,
                "signal": candidate.signal.model_dump(mode="json"),
            }
        )

    def save_places(self, places: "list[FoundPlace]") -> tuple[int, int]:
        lookup = getattr(self._reader, "known_place_ids", None)
        known_ids = lookup([p.place_id for p in places]) if lookup else set()
        fresh = [p for p in places if p.place_id not in known_ids and p.place_id not in self.places]
        for place in fresh:
            self._emit({"action": "add_place", "place": _place_row(place)})
        new, known = super().save_places(fresh)
        return new, known + len(places) - len(fresh)

    def start_run(self, source: str) -> UUID | None:
        return None

    def finish_run(
        self, run_id: UUID | None, source: str, status: RunStatus, stats: RunStats
    ) -> None:
        log.info("dry run: agent_runs row not written")


class SupabaseRepository:
    def __init__(self, client: Any) -> None:
        self._db = client

    @classmethod
    def from_settings(cls, settings: Settings) -> "SupabaseRepository":
        from supabase import create_client

        settings.require("supabase_url", "supabase_service_role_key", scope="database")
        assert settings.supabase_url and settings.supabase_service_role_key
        client = create_client(
            settings.supabase_url, settings.supabase_service_role_key.get_secret_value()
        )
        return cls(client)

    @staticmethod
    def _is_unique_violation(exc: Exception, constraint: str) -> bool:
        from postgrest.exceptions import APIError

        return (
            isinstance(exc, APIError)
            and getattr(exc, "code", None) == "23505"
            and constraint in str(exc)
        )

    def _first(self, table: str, column: str, **filters: Any) -> Any | None:
        query = self._db.table(table).select(column)
        for key, value in filters.items():
            query = query.eq(key, value)
        rows = query.limit(1).execute().data
        return rows[0][column] if rows else None

    def is_do_not_contact(self, *, domains: Sequence[str], emails: Sequence[str]) -> bool:
        for column, values in (("domain", domains), ("email", emails)):
            if values:
                rows = (
                    self._db.table("do_not_contact")
                    .select("id")
                    .in_(column, list(values))
                    .limit(1)
                    .execute()
                    .data
                )
                if rows:
                    return True
        return False

    def lead_id_for_source_url(self, source_url: str) -> UUID | None:
        value = self._first("signals", "lead_id", source_url=source_url)
        return UUID(value) if value else None

    def lead_id_for_domain(self, domain: str) -> UUID | None:
        value = self._first("leads", "id", domain=domain)
        return UUID(value) if value else None

    def get_source_configs(self, source: str) -> list[SourceConfig]:
        if source not in LeadSource._value2member_map_:
            return []
        rows = (
            self._db.table("source_configs")
            .select("source, name, config, enabled, state")
            .eq("source", source)
            .execute()
            .data
        )
        return [SourceConfig.model_validate(row) for row in rows]

    def save_source_state(self, source: str, name: str, state: dict[str, Any]) -> None:
        self._db.table("source_configs").update({"state": state}).eq("source", source).eq(
            "name", name
        ).execute()

    def _platforms(self, source: str | None = None) -> list[PlatformRow]:
        query = self._db.table("source_platforms").select("key, source, enabled, needs_ai")
        if source is not None:
            query = query.eq("source", source)
        return [PlatformRow(**row) for row in query.execute().data]

    def get_platform_switches(self, source: str) -> dict[str, bool] | None:
        if source not in LeadSource._value2member_map_:
            return None
        return {p.key: p.enabled for p in self._platforms(source)} or None

    def ai_enabled(self) -> bool:
        rows = self._db.table("app_settings").select("ai_enabled").limit(1).execute().data
        return bool(rows[0]["ai_enabled"]) if rows else True

    def use_google_quota(self, sku: str, wanted: int) -> int:
        granted = self._db.rpc("use_google_quota", {"sku": sku, "wanted": wanted}).execute().data
        return granted if isinstance(granted, int) else 0

    def google_quota_left(self, sku: str) -> int | None:
        left = self._db.rpc("google_quota_left", {"sku": sku}).execute().data
        return left if isinstance(left, int) else None

    def apollo_contact_lookups(self) -> int | None:
        try:
            rows = (
                self._db.table("app_settings")
                .select("apollo_contact_lookups_per_run")
                .limit(1)
                .execute()
                .data
            )
        except Exception as exc:  # e.g. the migration isn't applied yet
            log.warning("apollo_contact_lookups_per_run unreadable (%s); default used", exc)
            return None
        value = rows[0].get("apollo_contact_lookups_per_run") if rows else None
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def known_place_ids(self, place_ids: Sequence[str]) -> set[str]:
        known: set[str] = set()
        for start in range(0, len(place_ids), 100):
            chunk = list(place_ids[start : start + 100])
            rows = self._db.table("places").select("place_id").in_("place_id", chunk).execute().data
            known.update(row["place_id"] for row in rows)
        return known

    def save_places(self, places: "list[FoundPlace]") -> tuple[int, int]:
        if not places:
            return 0, 0
        known = self.known_place_ids([p.place_id for p in places])
        fresh = [_place_row(p) for p in places if p.place_id not in known]
        if fresh:
            self._db.table("places").upsert(
                fresh, on_conflict="place_id", ignore_duplicates=True
            ).execute()
        if known:
            self._db.table("places").update({"last_seen_at": datetime.now(UTC).isoformat()}).in_(
                "place_id", sorted(known)
            ).execute()
        return len(fresh), len(known)

    def record_platform_runs(self, runs: list[PlatformRun]) -> None:
        for run in runs:
            self._db.table("source_platforms").update(_platform_row(run)).eq(
                "key", run.key
            ).execute()

    def unscored_leads(self, source: str, limit: int) -> list[StoredLead]:
        rows = (
            self._db.table("leads")
            .select(
                "*, signals(source, source_url, signal_type, title, raw_text, detected_at, "
                "metadata, platform), contacts(*)"
            )
            .eq("first_source", source)
            .eq("status", "new")
            .is_("fit_score", "null")
            .order("created_at")
            .limit(limit)
            .execute()
            .data
        )
        found = []
        for row in rows:
            signals = sorted(
                (s for s in row.get("signals") or [] if s["source"] == source),
                key=lambda s: s["detected_at"],
            )
            if not signals:
                log.warning("unscored lead %s has no %s signal; skipped", row["id"], source)
                continue
            contacts = sorted(row.get("contacts") or [], key=lambda c: c["created_at"])
            candidate = LeadCandidate.from_stored(row, signals[0], contacts)
            found.append(StoredLead(UUID(row["id"]), candidate, [c["id"] for c in contacts]))
        return found

    def save_assessment(self, stored: StoredLead, assessed: LeadCandidate) -> bool:
        lead_id = str(stored.lead_id)
        # Only while still new and unscored: the dashboard may have moved it on.
        updated = (
            self._db.table("leads")
            .update(_assessed_lead_update(assessed))
            .eq("id", lead_id)
            .eq("status", "new")
            .is_("fit_score", "null")
            .execute()
            .data
        )
        if not updated:
            return False
        updates, inserts = _contact_changes(stored, assessed)
        for contact_id, row in updates:
            self._db.table("contacts").update(row).eq("id", contact_id).execute()
        if inserts:
            self._db.table("contacts").insert(inserts).execute()
        self._db.table("signals").update({"metadata": assessed.signal.metadata}).eq(
            "source_url", stored.candidate.signal.source_url
        ).execute()
        if assessed.outreach:
            contacts = (
                self._db.table("contacts")
                .select("id, is_primary, email, full_name")
                .eq("lead_id", lead_id)
                .order("created_at")
                .execute()
                .data
            )
            self._db.table("outreach").insert(
                assessed.outreach.outreach_row(stored.lead_id, _outreach_contact(contacts))
            ).execute()
        self._db.table("activities").insert(_scored_activity(stored.lead_id, assessed)).execute()
        return True

    def leads_without_email(self, source: str, limit: int) -> list[StoredLead]:
        # The search notes live in signal metadata, so leads are read a page at
        # a time (oldest first) and filtered here.
        found: list[StoredLead] = []
        for start in range(0, CATCH_UP_SCAN_MAX, CATCH_UP_PAGE):
            rows = (
                self._db.table("leads")
                .select(
                    "*, signals(source, source_url, signal_type, title, raw_text, detected_at, "
                    "metadata, platform), contacts(*), outreach(id)"
                )
                .eq("first_source", source)
                .in_("status", list(CATCH_UP_STATUSES))
                .not_.is_("fit_score", "null")
                .order("created_at")
                .order("id")
                .range(start, start + CATCH_UP_PAGE - 1)
                .execute()
                .data
            )
            for row in rows:
                signals = sorted(
                    (s for s in row.get("signals") or [] if s["source"] == source),
                    key=lambda s: s["detected_at"],
                )
                contacts = sorted(row.get("contacts") or [], key=lambda c: c["created_at"])
                if not signals or not needs_email_search(signals[0], contacts):
                    continue
                stored = _stored_for_search(
                    row, signals[0], contacts, len(row.get("outreach") or [])
                )
                if stored is not None:
                    found.append(stored)
                if len(found) >= limit:
                    return found
            if len(rows) < CATCH_UP_PAGE:
                break
        return found

    def save_enrichment(self, stored: StoredLead, enriched: LeadCandidate) -> bool:
        lead_id = str(stored.lead_id)
        if enriched.domain and not stored.candidate.domain:
            try:
                self._db.table("leads").update(
                    {"domain": enriched.domain, "website": enriched.website}
                ).eq("id", lead_id).is_("domain", "null").execute()
            except Exception as exc:
                if not self._is_unique_violation(exc, "leads_domain_key"):
                    raise
                log.info("lead %s: %s is another lead's domain; not set", lead_id, enriched.domain)
        updates, inserts = _contact_changes(stored, enriched)
        for contact_id, row in updates:
            self._db.table("contacts").update(row).eq("id", contact_id).execute()
        if inserts:
            self._db.table("contacts").insert(inserts).execute()
        self._db.table("signals").update({"metadata": enriched.signal.metadata}).eq(
            "source_url", stored.candidate.signal.source_url
        ).execute()
        drafted = bool(enriched.outreach and not stored.has_outreach)
        if drafted:
            assert enriched.outreach is not None
            contacts = (
                self._db.table("contacts")
                .select("id, is_primary, email, full_name")
                .eq("lead_id", lead_id)
                .order("created_at")
                .execute()
                .data
            )
            self._db.table("outreach").insert(
                enriched.outreach.outreach_row(stored.lead_id, _outreach_contact(contacts))
            ).execute()
        self._db.table("activities").insert(
            _search_activity(stored.lead_id, enriched, drafted)
        ).execute()
        return True

    def create_lead(self, candidate: LeadCandidate) -> UUID:
        # PostgREST has no multi-table transaction, so a failed insert after the
        # lead deletes it again (cascade removes anything attached).
        try:
            lead = self._db.table("leads").insert(candidate.lead_row()).execute().data[0]
        except Exception as exc:
            if self._is_unique_violation(exc, "leads_domain_key"):
                raise DuplicateLeadError(candidate.domain) from exc
            raise
        lead_id = UUID(lead["id"])
        try:
            self._insert_signal(lead_id, candidate)
            contacts: list[dict[str, Any]] = []
            if rows := candidate.contact_rows(lead_id):
                contacts = self._db.table("contacts").insert(rows).execute().data
            if candidate.outreach:
                self._db.table("outreach").insert(
                    candidate.outreach.outreach_row(lead_id, _outreach_contact(contacts))
                ).execute()
            self._db.table("activities").insert(
                _activity(lead_id, "lead_created", candidate)
            ).execute()
        except Exception:
            self._db.table("leads").delete().eq("id", str(lead_id)).execute()
            raise
        return lead_id

    def add_signal(self, lead_id: UUID, candidate: LeadCandidate) -> None:
        self._insert_signal(lead_id, candidate)
        rows = [r for r in candidate.contact_rows(lead_id, allow_primary=False) if r["email"]]
        if rows:
            self._db.table("contacts").upsert(
                rows, on_conflict="lead_id,email", ignore_duplicates=True
            ).execute()
        self._db.table("activities").insert(_activity(lead_id, "signal_added", candidate)).execute()

    def _insert_signal(self, lead_id: UUID, candidate: LeadCandidate) -> None:
        try:
            self._db.table("signals").insert(candidate.signal_row(lead_id)).execute()
        except Exception as exc:
            if self._is_unique_violation(exc, "signals_source_url_key"):
                raise DuplicateSignalError(candidate.signal.source_url) from exc
            raise

    def start_run(self, source: str) -> UUID | None:
        row = self._db.table("agent_runs").insert({"source": source}).execute().data[0]
        return UUID(row["id"])

    def finish_run(
        self, run_id: UUID | None, source: str, status: RunStatus, stats: RunStats
    ) -> None:
        if run_id is None:
            return
        self._db.table("agent_runs").update(_run_row(status, stats)).eq("id", str(run_id)).execute()
        if source in LeadSource._value2member_map_:
            self._db.table("source_configs").update(
                {"last_run_at": datetime.now(UTC).isoformat()}
            ).eq("source", source).eq("enabled", True).execute()

    def recent_leads(self, since: datetime) -> list[LeadDigest]:
        rows = (
            self._db.table("leads")
            .select(
                "company_name, domain, fit_score, status, first_source, pain_point, "
                "funding_round, created_at, signals(title, source_url, detected_at)"
            )
            .gte("created_at", since.isoformat())
            .execute()
            .data
        )
        digests = []
        for row in rows:
            signals = sorted(row.get("signals") or [], key=lambda s: s["detected_at"])
            first = signals[0] if signals else {}
            digests.append(
                LeadDigest(
                    company_name=row["company_name"],
                    domain=row.get("domain"),
                    fit_score=row.get("fit_score"),
                    status=row["status"],
                    first_source=row["first_source"],
                    pain_point=row.get("pain_point"),
                    funding_round=row.get("funding_round"),
                    created_at=_ts(row["created_at"]),
                    signal_title=first.get("title"),
                    signal_url=first.get("source_url"),
                )
            )
        return digests

    def recent_runs(self, since: datetime) -> list[RunDigest]:
        rows = (
            self._db.table("agent_runs")
            .select("source, status, started_at, leads_new, errors, tokens_used, cost_estimate")
            .gte("started_at", since.isoformat())
            .execute()
            .data
        )
        return [
            RunDigest(
                source=row["source"],
                status=row["status"],
                started_at=_ts(row["started_at"]),
                leads_new=row["leads_new"],
                errors=len(row.get("errors") or []),
                tokens_used=row["tokens_used"],
                cost_estimate=Decimal(str(row["cost_estimate"])),
            )
            for row in rows
        ]

    def enabled_sources(self) -> list[str]:
        rows = self._db.table("source_configs").select("source").eq("enabled", True).execute()
        configs = {row["source"] for row in rows.data}
        return expected_sources(configs, self._platforms(), self.ai_enabled())

    def followups_due_count(self) -> int:
        result = self._db.table("v_followups_due").select("id", count="exact").limit(1).execute()
        return result.count or 0
