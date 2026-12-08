import "server-only";

import { SendError } from "@/lib/sending";

/**
 * Apollo as a sender (dashboard/README.md, "Sending with Apollo sequences").
 * Send writes the approved subject and body into two contact custom fields
 * and enrolls the contact in the sequence chosen on the Settings page; that
 * sequence's step 1 template is made of those two fields, and Apollo sends it
 * and the follow-ups on the sequence's schedule.
 *
 * Every call here costs 0 Apollo credits. The key is a server-only env var,
 * and error messages never include it.
 */

const BASE_URL = "https://api.apollo.io/api/v1";
const TIMEOUT_MS = 10_000;

export const SUBJECT_FIELD = "Codify subject";
export const BODY_FIELD = "Codify body";
const SUBJECT_MAX = 255;
const BODY_MAX = 5000;

export type ApolloSequence = { id: string; name: string; active: boolean; steps: number };
export type ApolloAccount = { id: string; email: string };
export type ApolloFields = { subjectId: string; bodyId: string };

/** The dashboard's Apollo key, or null (Apollo then can't be the sender). */
export function apolloKey(env: Record<string, string | undefined> = process.env): string | null {
  return env.APOLLO_API_KEY?.trim() || null;
}

export class ApolloError extends SendError {}

type Answer = Record<string, unknown>;

function describe(status: number, body: Answer, what: string): string {
  const details = body.error_details && typeof body.error_details === "object" ? (body.error_details as Answer) : {};
  const raw = details.message ?? body.error ?? body.message;
  const detail = typeof raw === "string" && raw ? `: ${raw}` : "";
  if (status === 401) return "Apollo rejected the API key (APOLLO_API_KEY).";
  if (status === 403) return `The Apollo API key can't ${what}: give it that scope in Apollo (dashboard/README.md).`;
  if (status === 429) return "Apollo's rate limit was reached: try again in a minute.";
  return `Apollo couldn't ${what} (HTTP ${status}${detail}).`;
}

/**
 * One Apollo call. `acts`: the call enrolls someone, so a lost answer or a
 * server error may still have taken effect (ApolloError.maybeSent).
 */
async function call(
  key: string,
  method: "GET" | "POST",
  path: string,
  what: string,
  options: { params?: [string, string][]; json?: unknown; acts?: boolean } = {},
): Promise<Answer> {
  const url = new URL(`${BASE_URL}${path}`);
  for (const [name, value] of options.params ?? []) url.searchParams.append(name, value);
  let response: Response;
  try {
    response = await fetch(url, {
      method,
      headers: {
        "x-api-key": key,
        "cache-control": "no-cache",
        ...(options.json !== undefined && { "content-type": "application/json" }),
      },
      body: options.json !== undefined ? JSON.stringify(options.json) : undefined,
      signal: AbortSignal.timeout(TIMEOUT_MS),
      cache: "no-store",
    });
  } catch (error) {
    const timedOut = error instanceof Error && error.name === "TimeoutError";
    throw new ApolloError(timedOut ? "Apollo didn't answer in time." : "Couldn't reach Apollo.", Boolean(options.acts));
  }
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    // Not JSON: handled by the status below.
  }
  const answer = body && typeof body === "object" ? (body as Answer) : {};
  if (!response.ok) {
    throw new ApolloError(describe(response.status, answer, what), Boolean(options.acts) && response.status >= 500);
  }
  return answer;
}

const str = (value: unknown): string | null => (typeof value === "string" && value ? value : null);
const rows = (value: unknown): Answer[] =>
  Array.isArray(value) ? value.filter((v): v is Answer => Boolean(v) && typeof v === "object") : [];

/** Sequences that aren't archived, active ones first. */
export async function listSequences(key: string): Promise<ApolloSequence[]> {
  const data = await call(key, "POST", "/emailer_campaigns/search", "list sequences", {
    params: [
      ["per_page", "100"],
      ["page", "1"],
    ],
  });
  return rows(data.emailer_campaigns)
    .filter((c) => str(c.id) && str(c.name) && c.archived !== true)
    .map((c) => ({ id: str(c.id)!, name: str(c.name)!, active: c.active === true, steps: Number(c.num_steps) || 0 }))
    .sort((a, b) => Number(b.active) - Number(a.active) || a.name.localeCompare(b.name));
}

/** Mailboxes linked in Apollo that can send. */
export async function listEmailAccounts(key: string): Promise<ApolloAccount[]> {
  const data = await call(key, "GET", "/email_accounts", "list mailboxes");
  return rows(data.email_accounts)
    .filter((a) => str(a.id) && str(a.email) && a.active !== false)
    .map((a) => ({ id: str(a.id)!, email: str(a.email)!.toLowerCase() }));
}

/** The ids of the two custom fields the sequence template uses, created the
 * first time. With `create: false`, missing fields come back as null. */
export async function ensureFields(key: string, create = true): Promise<ApolloFields | null> {
  const data = await call(key, "GET", "/fields", "read custom fields", { params: [["source", "custom"]] });
  const find = (label: string) =>
    rows(data.fields).find(
      (f) => f.modality === "contact" && str(f.label)?.trim().toLowerCase() === label.toLowerCase(),
    );
  const ids: Partial<ApolloFields> = {
    subjectId: str(find(SUBJECT_FIELD)?.id) ?? undefined,
    bodyId: str(find(BODY_FIELD)?.id) ?? undefined,
  };
  if (ids.subjectId && ids.bodyId) return ids as ApolloFields;
  if (!create) return null;

  const make = async (label: string, type: "string" | "textarea", max: number) => {
    const created = await call(key, "POST", "/fields", "create custom fields", {
      json: { label, modality: "contact", type, meta: { max_length: max } },
    });
    const field = rows(created.typed_custom_fields)[0] ?? (created.field as Answer | undefined) ?? created;
    const id = str(field?.id);
    if (!id) throw new ApolloError(`Apollo created the "${label}" field but didn't return its id.`);
    return id;
  };
  ids.subjectId ??= await make(SUBJECT_FIELD, "string", SUBJECT_MAX);
  ids.bodyId ??= await make(BODY_FIELD, "textarea", BODY_MAX);
  return ids as ApolloFields;
}

/** "Dana van Rijn" → ["Dana", "van Rijn"]. */
export function splitName(full: string | null | undefined): { first_name?: string; last_name?: string } {
  const parts = (full ?? "").trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return {};
  return parts.length === 1 ? { first_name: parts[0] } : { first_name: parts[0], last_name: parts.slice(1).join(" ") };
}

/**
 * Create the Apollo contact, or update the one with this email (run_dedupe),
 * with the approved subject and body in the template's custom fields. Sends
 * nothing by itself.
 */
export async function upsertContact(
  key: string,
  fields: ApolloFields,
  contact: {
    email: string;
    fullName: string | null;
    title: string | null;
    company: string;
    website: string | null;
    subject: string;
    body: string;
  },
): Promise<string> {
  if (contact.subject.length > SUBJECT_MAX) throw new ApolloError(`The subject is over ${SUBJECT_MAX} characters.`);
  if (contact.body.length > BODY_MAX) throw new ApolloError(`The email is over ${BODY_MAX} characters.`);
  const data = await call(key, "POST", "/contacts", "create contacts", {
    json: {
      email: contact.email,
      ...splitName(contact.fullName),
      ...(contact.title && { title: contact.title }),
      organization_name: contact.company,
      ...(contact.website && { website_url: contact.website }),
      typed_custom_fields: { [fields.subjectId]: contact.subject, [fields.bodyId]: contact.body },
      run_dedupe: true,
    },
  });
  const row = data.contact && typeof data.contact === "object" ? (data.contact as Answer) : {};
  const id = str(row.id);
  if (!id) throw new ApolloError("Apollo didn't return the contact.");
  const errors = row.custom_field_errors;
  if (errors && typeof errors === "object" && Object.keys(errors).length) {
    throw new ApolloError(
      `Apollo didn't save the draft into its custom fields: ${JSON.stringify(errors).slice(0, 200)}`,
    );
  }
  return id;
}

// Apollo's reasons for not enrolling a contact.
const SKIP_REASONS: Record<string, string> = {
  contacts_already_exists_in_current_campaign: "is already in this sequence",
  contacts_active_in_other_campaigns: "is active in another Apollo sequence",
  contacts_finished_in_other_campaigns: "already finished another Apollo sequence",
  contacts_without_email: "has no email in Apollo",
  contacts_unverified_email: "has an email Apollo hasn't verified",
  contacts_with_job_change: "changed jobs, according to Apollo",
  contacts_without_ownership_permission: "is owned by another Apollo user",
  contact_not_found: "wasn't found in Apollo",
};

function skipReason(code: string): string {
  if (SKIP_REASONS[code]) return SKIP_REASONS[code];
  if (code.startsWith("enrollment_criteria")) return `doesn't meet the sequence's enrollment rules (${code})`;
  return `was skipped by Apollo (${code})`;
}

/**
 * Enroll one contact in a sequence, sending from the given mailbox. Apollo
 * then sends step 1 and the follow-ups on the sequence's schedule. A skipped
 * contact is a definite failure; a lost answer may still have enrolled it.
 */
export async function addToSequence(
  key: string,
  sequenceId: string,
  contactId: string,
  emailAccountId: string,
): Promise<void> {
  const data = await call(
    key,
    "POST",
    `/emailer_campaigns/${encodeURIComponent(sequenceId)}/add_contact_ids`,
    "add contacts to sequences",
    {
      params: [
        ["emailer_campaign_id", sequenceId],
        ["contact_ids[]", contactId],
        ["send_email_from_email_account_id", emailAccountId],
        // Our verifier and the person's confirm step decide about the address.
        ["sequence_unverified_email", "true"],
      ],
      acts: true,
    },
  );
  const skipped = data.skipped_contact_ids;
  if (skipped && typeof skipped === "object" && contactId in skipped) {
    const code = String((skipped as Answer)[contactId] ?? "unknown");
    throw new ApolloError(`Not added: the contact ${skipReason(code)}.`);
  }
  const added = rows(data.contacts).some((c) => c.id === contactId);
  if (!added) throw new ApolloError("Apollo didn't confirm the contact was added: check the sequence in Apollo.", true);
}
