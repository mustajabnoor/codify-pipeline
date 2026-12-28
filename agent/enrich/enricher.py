"""Find a decision-maker's email for a lead (Apollo, Prospeo, Hunter, in the
order given) and verify it (MillionVerifier). Runs after scoring, for every
lead whatever its score (owner's decision, 2026-12-21), within each provider's
per-run cap.

A lead without a website first gets one looked up by its company name
(agent/enrich/website.py; not for SEC Form D leads, whose source already
tried). With none found, a named decision-maker is looked up by name and
company (`name_finder`): the email is kept only when the provider lists the
same company as their employer and the address isn't at a free email
provider; its domain then becomes the lead's website."""

import logging
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from pydantic import ValidationError

from agent.core.models import ContactIn, EmailStatus, LeadCandidate, LeadSource
from agent.core.normalize import (
    FREE_MAIL_DOMAINS,
    email_domain,
    normalize_domain,
    normalize_email,
)
from agent.enrich import website
from agent.enrich.providers import (
    Apollo,
    ContactFinder,
    EnrichError,
    Hunter,
    MillionVerifier,
    Person,
    ProviderStopped,
)
from agent.sources.database import Company

log = logging.getLogger(__name__)

# Providers tried for each lead, first to last, until one gives a usable email.
PROVIDER_ORDER = ("apollo", "prospeo", "hunter")
# Leads each provider may look up per run; the rest go to the next provider, or
# are saved without a contact search. Hunter's free plan has 50 credits a month.
MAX_LOOKUPS_PER_RUN = {"apollo": 20, "prospeo": 20, "hunter": 10}
DEFAULT_MAX_LOOKUPS = 10
# People tried per lead and provider: the best pick, then the next if it has
# no email, is at another domain or bounces. With Apollo and Prospeo each try
# reveals one email (one credit).
MAX_VERIFY_PER_LEAD = 2
# Website lookups by company name per run (Apollo: up to 2 credits each, the
# search and the enrichment; Hunter: 1 credit when found, on a 50-a-month plan).
WEBSITE_LOOKUPS_PER_RUN = {"apollo": 20, "hunter": 2}
# Sources whose collector already looked their companies' websites up by name.
WEBSITE_TRIED_PLATFORMS = frozenset({"sec_form_d"})

# Titles that can buy development work, best first.
_TITLE_TIERS = [
    re.compile(r"\b(co-?founder|founder|ceo|chief executive|owner|managing director)\b", re.I),
    # "Executive officer": how SEC Form D lists a company's C-level people.
    re.compile(
        r"\b(cto|chief technology|chief product|cpo|coo|president|executive officer)\b", re.I
    ),
    re.compile(
        r"\b(vp|vice president|head|director)\b.*\b(engineering|product|tech|digital)", re.I
    ),
]

ErrorReporter = Callable[..., None]
IsBlocked = Callable[[str], bool]


def _rank(person: Person) -> tuple[int, int, int]:
    """Lower is better: title tier, then seniority, then the provider's confidence."""
    title = person.position or ""
    tier = next((i for i, rx in enumerate(_TITLE_TIERS) if rx.search(title)), len(_TITLE_TIERS))
    seniority = {"executive": 0, "senior": 1}.get(person.seniority or "", 2)
    return (tier, seniority, -(person.confidence or 0))


def pick_people(people: list[Person]) -> list[Person]:
    """Best contacts first: named people before generic inboxes (info@)."""
    personal = [p for p in people if p.type != "generic" and (p.full_name or p.ref)]
    generic = [p for p in people if p not in personal]
    return sorted(personal, key=_rank) + sorted(generic, key=lambda p: -(p.confidence or 0))


def _x_url(handle: str | None) -> str | None:
    if not handle:
        return None
    handle = handle.strip().lstrip("@")
    return handle if handle.startswith("http") else f"https://x.com/{handle}"


class Enricher:
    """Adds at most one verified contact to a candidate, asking each provider
    in turn until one finds a usable email. Never raises: a failed lookup is
    recorded and the next provider tried. A rejected key or used up credits
    turns that provider off for the rest of the run."""

    def __init__(
        self,
        finders: Sequence[ContactFinder],
        verifier: MillionVerifier | None,
        *,
        is_blocked: IsBlocked,
        report_error: ErrorReporter,
        max_lookups: Mapping[str, int] | int | None = None,
    ) -> None:
        self.finders: list[ContactFinder] = list(finders)
        self.verifier = verifier
        self._is_blocked = is_blocked
        self._report_error = report_error
        limits = MAX_LOOKUPS_PER_RUN if max_lookups is None else max_lookups
        self.lookups_left = {
            f.name: limits if isinstance(limits, int) else limits.get(f.name, DEFAULT_MAX_LOOKUPS)
            for f in self.finders
        }
        self.website_lookups_left = dict(WEBSITE_LOOKUPS_PER_RUN)

    def __call__(self, candidate: LeadCandidate) -> LeadCandidate:
        note = self._skip_reason(candidate)
        extra: dict[str, Any] = {}
        if note is None and not candidate.domain:
            candidate, note, extra = self._without_website(candidate)
        if note is None:
            note = self._enrich(candidate)
        note = {**note, **extra}
        contact = note.pop("contact", None)
        metadata = {**candidate.signal.metadata, "enrichment": note}
        update: dict[str, Any] = {
            "signal": candidate.signal.model_copy(update={"metadata": metadata})
        }
        if contact is not None:
            update["contacts"] = self._merge(candidate.contacts, contact)
        return candidate.model_copy(update=update)

    def _available(self) -> list[ContactFinder]:
        return [f for f in self.finders if self.lookups_left[f.name] > 0]

    @property
    def can_search(self) -> bool:
        """Some provider can still be asked in this run (it hasn't stopped and
        has lookups left)."""
        return bool(self._available())

    def _skip_reason(self, candidate: LeadCandidate) -> dict[str, Any] | None:
        if not candidate.domain and not _has_company(candidate):
            reason = "no company"  # e.g. a Reddit user: the draft is a reply
        elif candidate.emails:
            reason = "email already known"
        elif not self.finders:
            reason = "provider stopped"
        elif not self._available():
            reason = "run limit reached"
        else:
            return None
        return {"skipped": reason}

    # --- leads without a website ---------------------------------------------

    def _without_website(
        self, candidate: LeadCandidate
    ) -> tuple[LeadCandidate, dict[str, Any] | None, dict[str, Any]]:
        """(candidate, note, extra): the website found by name (note None: the
        usual domain search follows), else the outcome of the name lookup."""
        looked_up = candidate.signal.platform in WEBSITE_TRIED_PLATFORMS
        if not looked_up:
            company, looked_up = self._website_by_name(candidate)
            if company is not None:
                found = _with_domain(candidate, company.domain)
                return found, None, {"domain_from": f"{company.platform}:company_name"}
        named = [c for c in candidate.contacts if c.full_name and _is_buyer(c.role)]
        if not named:
            # Not looked up for lack of budget: tried again on a later run.
            reason = "no website or named person" if looked_up else "run limit reached"
            return candidate, {"skipped": reason}, {}
        note = self._by_name(candidate, named[0].full_name or "")
        domain = note.pop("domain", None)
        if domain:
            candidate = _with_domain(candidate, domain)
        return candidate, note, {}

    def _website_by_name(self, candidate: LeadCandidate) -> tuple[Company | None, bool]:
        """The company's website from its name: Apollo, then Hunter, each
        within its per-run budget and on an exact-name match only. Also
        whether any provider answered (a stopped or failing one doesn't count,
        so the lead is tried again on a later run)."""
        name, city = candidate.company_name, candidate.city
        asked = False
        for finder in list(self.finders):
            budget = self.website_lookups_left.get(finder.name, 0)
            if budget <= 0 or not isinstance(finder, Apollo | Hunter):
                continue
            self.website_lookups_left[finder.name] = budget - 1
            try:
                if isinstance(finder, Apollo):
                    company = website.apollo_company(finder.api, name, city)
                else:
                    company = website.hunter_company(finder, name)
            except ProviderStopped as exc:
                self._report_error(f"website lookup stopped for this run: {exc}")
                self.website_lookups_left[finder.name] = 0
                continue
            except EnrichError as exc:
                self._report_error(
                    f"website lookup failed: {exc}", source_url=candidate.signal.source_url
                )
                continue
            asked = True
            if company is not None:
                return company, True
        return None, asked

    def _by_name(self, candidate: LeadCandidate, full_name: str) -> dict[str, Any]:
        """A named person's email by name and company. Kept only when the
        provider lists our company as their employer and the address isn't at
        a free email provider; the note's `domain` is then the company's."""
        tried: dict[str, str] = {}
        attempts: list[dict[str, Any]] = []
        for finder in self._available():
            self.lookups_left[finder.name] -= 1
            attempt: dict[str, Any] = {"provider": finder.name, "method": "name_finder"}
            try:
                person = finder.name_finder(full_name, candidate.company_name)
            except ProviderStopped as exc:
                self._report_error(f"enrichment stopped for this run: {exc}")
                self.finders.remove(finder)
                attempts.append({**attempt, "error": str(exc)})
                continue
            except (EnrichError, ValidationError) as exc:
                self._report_error(
                    f"enrichment failed: {exc}", source_url=candidate.signal.source_url
                )
                attempts.append({**attempt, "error": str(exc)})
                continue
            found = self._accept_by_name(finder, person, candidate, tried)
            attempts.append({**attempt, "found": found is not None})
            if found is not None:
                contact, domain = found
                note: dict[str, Any] = {
                    "provider": finder.name,
                    "method": "name_finder",
                    "verified": tried,
                    "found": True,
                    "contact": contact,
                    "domain": domain,
                    "domain_from": f"{finder.name}:name_finder",
                }
                if len(attempts) > 1:
                    note["attempts"] = attempts
                return note
        if not attempts:
            return {"skipped": "run limit reached"}
        answered = [a for a in attempts if "error" not in a]
        if not answered:
            return {"error": attempts[-1]["error"]}
        note = {"provider": answered[-1]["provider"], "method": "name_finder",
                "verified": tried, "found": False}  # fmt: skip
        if len(attempts) > 1:
            note["attempts"] = attempts
        return note

    def _accept_by_name(
        self,
        finder: ContactFinder,
        person: Person | None,
        candidate: LeadCandidate,
        tried: dict[str, str],
    ) -> tuple[ContactIn, str] | None:
        if person is None or not person.email:
            return None
        if not website.same_company(person.company, candidate.company_name):
            log.info(
                "%s: %s's employer %r isn't the same company",
                candidate.company_name, finder.name, person.company,
            )  # fmt: skip
            return None
        email = normalize_email(person.email)
        if email is None or self._is_blocked(email):
            tried[person.email] = "do_not_contact" if email else "malformed"
            return None
        host = email_domain(email)
        if host in FREE_MAIL_DOMAINS:
            tried[email] = "free_mail"
            return None
        company_domain = normalize_domain(person.company_domain)
        domain = company_domain if company_domain and _same_domain(email, company_domain) else None
        domain = domain or normalize_domain(host)
        if not domain or email in tried:
            return None
        status, result = self._verify(email)
        tried[email] = result
        if status is EmailStatus.INVALID:
            return None
        contact = ContactIn(
            full_name=person.full_name,
            role=person.position,
            email=email,
            email_status=status,
            phone=person.phone_number,
            linkedin_url=person.linkedin,
            x_url=_x_url(person.twitter),
            found_via=f"{finder.name}:name_finder",
        )
        return contact, domain

    def _enrich(self, candidate: LeadCandidate) -> dict[str, Any]:
        """Ask each provider in turn. The note describes the provider that
        found the contact (or the last one asked), every email verified, and,
        when more than one provider was asked, each attempt."""
        tried: dict[str, str] = {}
        attempts: list[dict[str, Any]] = []
        for finder in self._available():
            self.lookups_left[finder.name] -= 1
            try:
                attempt = self._try(finder, candidate, tried)
            except ProviderStopped as exc:
                self._report_error(f"enrichment stopped for this run: {exc}")
                self.finders.remove(finder)
                attempt = {"provider": finder.name, "error": str(exc)}
            except (EnrichError, ValidationError) as exc:
                self._report_error(
                    f"enrichment failed: {exc}",
                    source_url=candidate.signal.source_url,
                    domain=candidate.domain,
                )
                attempt = {"provider": finder.name, "error": str(exc)}
            attempts.append(attempt)
            if attempt.get("found"):
                break

        last = attempts[-1]
        contact = last.pop("contact", None)
        note: dict[str, Any]
        if "error" in last and not any("method" in a for a in attempts):
            note = {"error": last["error"]}  # every provider asked failed
        else:
            answered = next(a for a in reversed(attempts) if "method" in a)
            note = {
                "provider": answered["provider"],
                "method": answered["method"],
                "verified": tried,
                "found": contact is not None,
            }
        if len(attempts) > 1:
            note["attempts"] = attempts
        if contact is not None:
            note["contact"] = contact
        return note

    def _try(
        self, finder: ContactFinder, candidate: LeadCandidate, tried: dict[str, str]
    ) -> dict[str, Any]:
        """One provider's lookup. `tried` collects every email verified (and
        why others were skipped) across providers, so none is checked twice."""
        assert candidate.domain
        domain = candidate.domain
        named = [c for c in candidate.contacts if c.full_name and _is_buyer(c.role)]
        people: list[Person] = []
        method = "domain_search"
        if named:
            # A founder named in the signal: ask for that person's email.
            person = named[0]
            assert person.full_name
            if found := finder.email_finder(domain, person.full_name):
                update = {
                    "first_name": person.full_name,
                    "last_name": None,
                    "position": person.role,
                }
                people = [found.model_copy(update=update)]
                method = "email_finder"
        if not people:
            people = pick_people(finder.domain_search(domain))
        # Listed emails at another domain are dropped before any are tried.
        people = [p for p in people if p.email is None or _same_domain(p.email, domain)]
        attempt: dict[str, Any] = {"provider": finder.name, "method": method, "found": False}

        for person in people[:MAX_VERIFY_PER_LEAD]:
            if person.email is None:
                revealed = finder.reveal(person)
                if revealed is None or revealed.email is None:
                    continue
                person = revealed.model_copy(
                    update={"position": revealed.position or person.position}
                )
                if not _same_domain(person.email or "", domain):
                    continue  # Apollo also matches people who used to work there
            assert person.email is not None
            email = normalize_email(person.email)
            if email is None or self._is_blocked(email):
                tried[person.email] = "do_not_contact" if email else "malformed"
                continue
            if email in tried:
                continue  # another provider's pick, already rejected
            status, result = self._verify(email)
            tried[email] = result
            if status is EmailStatus.INVALID:
                continue
            attempt["found"] = True
            attempt["contact"] = ContactIn(
                full_name=person.full_name,
                role=person.position,
                email=email,
                email_status=status,
                phone=person.phone_number,
                linkedin_url=person.linkedin,
                x_url=_x_url(person.twitter),
                found_via=f"{finder.name}:{method}",
            )
            break
        return attempt

    def _verify(self, email: str) -> tuple[EmailStatus, str]:
        """Status and the verifier's raw verdict. Without a verifier (or after
        it stopped) the email stays unverified: only a verifier response may
        mark it valid."""
        if self.verifier is None:
            return EmailStatus.UNVERIFIED, "not_verified"
        try:
            verdict = self.verifier.verify(email)
        except ProviderStopped as exc:
            self._report_error(f"email verification stopped for this run: {exc}")
            self.verifier = None
            return EmailStatus.UNVERIFIED, "not_verified"
        if verdict is None:
            return EmailStatus.UNVERIFIED, "no_verdict"
        return verdict.status, verdict.result

    @staticmethod
    def _merge(contacts: list[ContactIn], found: ContactIn) -> list[ContactIn]:
        """Fill in the matching named contact (same name), else add the found
        one. It becomes primary unless the lead already has one."""
        primary = not any(c.is_primary for c in contacts)
        name = (found.full_name or "").lower()
        merged, matched = [], False
        for contact in contacts:
            if not matched and name and (contact.full_name or "").lower() == name:
                updates = {k: v for k, v in found.model_dump().items() if v is not None}
                updates["role"] = contact.role or found.role
                updates["is_primary"] = contact.is_primary or primary
                merged.append(contact.model_copy(update=updates))
                matched = True
            else:
                merged.append(contact)
        if not matched:
            merged.append(found.model_copy(update={"is_primary": primary}))
        return merged


def _has_company(candidate: LeadCandidate) -> bool:
    """A real company to look up by name (a Reddit lead is a person, u/<name>)."""
    return candidate.source is not LeadSource.SOCIAL and not candidate.company_name.startswith("u/")


def _with_domain(candidate: LeadCandidate, domain: str) -> LeadCandidate:
    return candidate.model_copy(
        update={"domain": domain, "website": candidate.website or f"https://{domain}"}
    )


def _is_buyer(role: str | None) -> bool:
    return bool(role) and any(rx.search(role or "") for rx in _TITLE_TIERS)


def _same_domain(email: str, domain: str) -> bool:
    host = email.rsplit("@", 1)[-1].lower()
    return host == domain or host.endswith(f".{domain}")
