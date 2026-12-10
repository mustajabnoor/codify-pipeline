/**
 * The send queue: approved email drafts chosen on the Leads list go out one at
 * a time, a gap apart (app_settings.queue_gap_minutes, default 15). Queueing
 * only sets outreach.scheduled_for; pg_cron and /api/send-queue do the sending
 * (supabase/migrations/20261216090000_send_queue.sql).
 */
import type { Database } from "@/lib/database.types";
import type { LeadStatus } from "@/lib/labels";
import {
  draftBody,
  emailDomain,
  isSendableAddress,
  pickRecipient,
  type Recipient,
  sendCheck,
} from "@/lib/outreach";

/** At most this many drafts per batch. */
export const MAX_QUEUE = 50;

/** Lead statuses a queued email may still go to (same list as
 * private.send_queue_lead_ok in the migration). */
export const QUEUE_LEAD_STATUSES: readonly LeadStatus[] = ["new", "reviewing", "approved", "contacted", "nurture"];

/**
 * When each of `count` drafts goes: the first at the start time, or one gap
 * after the last draft already queued, whichever is later (and never in the
 * past); then one gap apart.
 */
export function planQueue(
  count: number,
  start: Date,
  gapMinutes: number,
  lastScheduled: Date | null,
  now: Date = new Date(),
): Date[] {
  const gap = gapMinutes * 60_000;
  const first = Math.max(start.getTime(), now.getTime(), lastScheduled ? lastScheduled.getTime() + gap : 0);
  return Array.from({ length: count }, (_, i) => new Date(first + i * gap));
}

export type QueueOutreach = {
  id: string;
  channel: string;
  status: Database["public"]["Enums"]["outreach_status"];
  subject: string | null;
  draft_body: string | null;
  final_body: string | null;
  contact_id: string | null;
  scheduled_for: string | null;
  created_at: string;
};

export type QueueLead = {
  id: string;
  company_name: string;
  status: LeadStatus;
  domain: string | null;
  contacts: (Recipient & { email: string | null })[];
  outreach: QueueOutreach[];
};

export type DncEntry = { email: string | null; domain: string | null };

export type QueueCheck =
  | { ok: true; outreach: QueueOutreach; to: string; contactId: string; subject: string }
  | { ok: false; reason: string };

/** Whether a lead's approved email draft can be queued, and to whom. */
export function queueCheck(lead: QueueLead, dnc: readonly DncEntry[], includeRisky: boolean): QueueCheck {
  const emails = [...lead.outreach]
    .filter((o) => o.channel === "email")
    .sort((a, b) => b.created_at.localeCompare(a.created_at));
  const outreach = emails.find((o) => o.status === "approved");
  if (!outreach) {
    if (emails.some((o) => o.status === "sent" || o.status === "replied" || o.status === "bounced")) {
      return { ok: false, reason: "Already sent" };
    }
    return { ok: false, reason: emails.length ? "Draft not approved" : "No email draft" };
  }
  if (outreach.scheduled_for) return { ok: false, reason: "Already queued" };
  if (!QUEUE_LEAD_STATUSES.includes(lead.status)) return { ok: false, reason: `Lead is ${lead.status}` };
  const subject = (outreach.subject ?? "").trim();
  if (!subject) return { ok: false, reason: "No subject" };
  if (!draftBody(outreach.final_body ?? outreach.draft_body)) return { ok: false, reason: "Empty draft" };

  const recipient = pickRecipient(lead.contacts, outreach.contact_id);
  const check = sendCheck(recipient, includeRisky);
  if (check) return { ok: false, reason: check.reason.replace(/\.$/, "") };
  const to = recipient!.email!.trim().toLowerCase();
  if (!isSendableAddress(to)) return { ok: false, reason: `${to} isn't an address we can send to` };

  const domains = new Set([emailDomain(to), ...(lead.domain ? [lead.domain.toLowerCase()] : [])]);
  if (dnc.some((d) => d.email?.toLowerCase() === to || (d.domain && domains.has(d.domain.toLowerCase())))) {
    return { ok: false, reason: `${to} is on do-not-contact` };
  }
  return { ok: true, outreach, to, contactId: recipient!.id, subject };
}
