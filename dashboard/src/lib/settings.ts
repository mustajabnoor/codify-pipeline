/**
 * Limits set on the Settings page. Each one is stored where the code that uses
 * it already reads it:
 * - Apollo new companies per day: source_configs (database_search, default)
 *   config.apollo_enrich_per_run (agent/sources/database.py).
 * - Apollo contact lookups per run: app_settings.apollo_contact_lookups_per_run
 *   (agent/main.py build_enricher).
 * - Minutes between queued emails: app_settings.queue_gap_minutes (send queue).
 * The ranges match the database checks (migrations 20261216090000_send_queue.sql
 * and 20261224090000_settings_limits.sql) and the agent's clamp.
 */

export type Limit = { min: number; max: number; default: number };

export const APOLLO_COMPANIES: Limit = { min: 1, max: 100, default: 20 };
export const APOLLO_CONTACTS: Limit = { min: 0, max: 100, default: 20 };
export const QUEUE_GAP: Limit = { min: 5, max: 240, default: 15 };

/** Apollo returns its company search 25 to a page. */
export const APOLLO_PAGE_SIZE = 25;

export type Parsed = { ok: true; value: number } | { ok: false; error: string };

/** A whole number within `limit`, from a form value. */
export function parseLimit(raw: unknown, limit: Limit, label: string): Parsed {
  const text = typeof raw === "number" ? String(raw) : typeof raw === "string" ? raw.trim() : "";
  if (!/^\d+$/.test(text)) return { ok: false, error: `${label}: enter a whole number.` };
  const value = Number(text);
  if (value < limit.min || value > limit.max) {
    return { ok: false, error: `${label}: choose between ${limit.min} and ${limit.max}.` };
  }
  return { ok: true, value };
}

/** A stored value, or the default when it's missing or out of range. */
export function storedLimit(raw: unknown, limit: Limit): number {
  return typeof raw === "number" && Number.isInteger(raw) && raw >= limit.min && raw <= limit.max
    ? raw
    : limit.default;
}

/** Pages the daily search may read for `companies` new ones (the agent's
 * auto_pages): enough for them plus one to top up a page of known companies. */
export function apolloPages(companies: number): number {
  return Math.min(10, Math.ceil(companies / APOLLO_PAGE_SIZE) + 1);
}

/** What a daily count costs in Apollo credits, in words. */
export function apolloCompaniesNote(companies: number): string {
  const pages = apolloPages(companies);
  return `Up to ${companies} company ${companies === 1 ? "lookup" : "lookups"} (1 credit each) and ${pages} search ${
    pages === 1 ? "page" : "pages"
  } (1 credit each) a day, plus Claude scoring and a draft for each new lead.`;
}

/** What a contact-lookup cap costs, in words. */
export function apolloContactsNote(lookups: number): string {
  if (lookups === 0) return "Apollo isn't asked for contacts; Prospeo and Hunter still are.";
  return `Up to ${lookups} ${lookups === 1 ? "lead" : "leads"} per source run, up to 2 email reveals (1 credit each) per lead.`;
}
