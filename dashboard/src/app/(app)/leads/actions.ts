"use server";

import { refresh } from "next/cache";

import { requireMember } from "@/lib/auth";
import { matchFilter } from "@/lib/dnc";
import { formatDateTime, STATUS_LABELS } from "@/lib/labels";
import { OPEN_STATUSES } from "@/lib/leads/filters";
import { SENDER_LABELS } from "@/lib/outreach";
import { type DncEntry, MAX_QUEUE, planQueue, type QueueCheck, queueCheck } from "@/lib/send-queue";
import { getSender } from "@/lib/sender";
import { createClient } from "@/lib/supabase/server";

export type BulkResult = { changed: number; skipped: number; error?: string };

const MAX_IDS = 200;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Approve or reject leads from the list. Only leads still waiting for a
 * decision (new / reviewing) change; the rest are counted as skipped so a
 * bulk click never moves a lead backwards. Approving also approves the lead's
 * draft. Nothing is ever sent. */
export async function setLeadsStatus(ids: string[], status: "approved" | "rejected"): Promise<BulkResult> {
  const { email } = await requireMember();
  if (status !== "approved" && status !== "rejected") return { changed: 0, skipped: 0, error: "Unknown action." };
  const wanted = [...new Set(ids)].filter((id) => UUID.test(id)).slice(0, MAX_IDS);
  if (!wanted.length) return { changed: 0, skipped: 0 };

  const supabase = await createClient();
  const { data: changed, error } = await supabase
    .from("leads")
    .update({ status })
    .in("id", wanted)
    .in("status", OPEN_STATUSES)
    .select("id");
  if (error) return { changed: 0, skipped: 0, error: `Could not update leads: ${error.message}` };

  const changedIds = changed.map((r) => r.id);
  if (changedIds.length) {
    if (status === "approved") {
      const { error: draftError } = await supabase
        .from("outreach")
        .update({ status: "approved" })
        .in("lead_id", changedIds)
        .eq("status", "draft");
      if (draftError) return { changed: changedIds.length, skipped: 0, error: `Leads updated, drafts not: ${draftError.message}` };
    }
    const { error: logError } = await supabase.from("activities").insert(
      changedIds.map((lead_id) => ({
        lead_id,
        type: "status_changed",
        note: `${STATUS_LABELS[status]} from the leads list`,
        actor: email,
      })),
    );
    if (logError) return { changed: changedIds.length, skipped: 0, error: `Leads updated, timeline not: ${logError.message}` };
  }
  refresh();
  return { changed: changedIds.length, skipped: wanted.length - changedIds.length };
}

// --- Send queue (CLAUDE.md §11): approved email drafts chosen here go out one
// at a time, a gap apart. Queueing only sets outreach.scheduled_for; pg_cron
// and /api/send-queue send them, checking each again right before it goes.

export type QueuePreview = {
  sender: { ready: boolean; label: string; from: string | null; reason: string | null };
  gapMinutes: number;
  items: { leadId: string; company: string; to: string; subject: string; at: string }[];
  skipped: { leadId: string; company: string; reason: string }[];
  error?: string;
};

type Supabase = Awaited<ReturnType<typeof createClient>>;

/** "2026-12-10T14:30" (a datetime-local input, Karachi time) or "" for now. */
function parseStart(value: string): Date | null {
  if (!value) return new Date();
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) return null;
  const date = new Date(`${value}:00+05:00`);
  return Number.isNaN(date.getTime()) ? null : date;
}

async function planFor(supabase: Supabase, ids: string[], startAt: string, includeRisky: boolean) {
  const wanted = [...new Set(ids)].filter((id) => UUID.test(id)).slice(0, MAX_IDS);
  const start = parseStart(startAt);
  if (!start) throw new Error("Pick a valid start time.");

  const [sender, leadsRes, settingsRes, lastRes] = await Promise.all([
    getSender(supabase),
    supabase
      .from("leads")
      .select(
        "id, company_name, status, domain, contacts(id, full_name, email, email_status, is_primary), outreach(id, channel, status, subject, draft_body, final_body, contact_id, scheduled_for, created_at)",
      )
      .in("id", wanted.length ? wanted : ["00000000-0000-0000-0000-000000000000"]),
    supabase.from("app_settings").select("queue_gap_minutes").maybeSingle(),
    supabase
      .from("outreach")
      .select("scheduled_for")
      .not("scheduled_for", "is", null)
      .order("scheduled_for", { ascending: false })
      .limit(1),
  ]);
  if (leadsRes.error) throw new Error(`Could not load the leads: ${leadsRes.error.message}`);
  if (settingsRes.error) throw new Error(`Could not read the queue settings: ${settingsRes.error.message}`);
  if (lastRes.error) throw new Error(`Could not read the send queue: ${lastRes.error.message}`);
  const gapMinutes = settingsRes.data?.queue_gap_minutes ?? 15;

  // Keep the order the leads were selected in.
  const order = new Map(wanted.map((id, i) => [id, i]));
  const leads = [...leadsRes.data].sort((a, b) => order.get(a.id)! - order.get(b.id)!);

  const addresses = leads.flatMap((l) => l.contacts.map((c) => c.email ?? "")).filter(Boolean);
  const domains = leads.map((l) => l.domain ?? "").filter(Boolean);
  const filter = matchFilter(addresses, domains);
  let dnc: DncEntry[] = [];
  if (filter) {
    const { data, error } = await supabase.from("do_not_contact").select("email, domain").or(filter);
    if (error) throw new Error(`Could not check do-not-contact: ${error.message}`);
    dnc = data;
  }

  const ok: { lead: (typeof leads)[number]; check: Extract<QueueCheck, { ok: true }> }[] = [];
  const skipped: QueuePreview["skipped"] = [];
  for (const lead of leads) {
    const check = queueCheck(lead, dnc, includeRisky);
    if (check.ok) ok.push({ lead, check });
    else skipped.push({ leadId: lead.id, company: lead.company_name, reason: check.reason });
  }
  for (const extra of ok.splice(MAX_QUEUE)) {
    skipped.push({ leadId: extra.lead.id, company: extra.lead.company_name, reason: `Over ${MAX_QUEUE} per batch` });
  }

  const last = lastRes.data[0]?.scheduled_for;
  const times = planQueue(ok.length, start, gapMinutes, last ? new Date(last) : null);
  return { sender, gapMinutes, ok, skipped, times };
}

/** What "Queue" would do for these leads: who gets what, when, and which
 * leads are left out and why. Sends nothing. */
export async function previewQueue(ids: string[], startAt: string, includeRisky: boolean): Promise<QueuePreview> {
  await requireMember();
  const supabase = await createClient();
  try {
    const { sender, gapMinutes, ok, skipped, times } = await planFor(supabase, ids, startAt, includeRisky);
    return {
      sender: {
        ready: sender.ready,
        label: SENDER_LABELS[sender.kind],
        from: sender.ready ? sender.from : null,
        reason: sender.ready ? null : sender.reason,
      },
      gapMinutes,
      items: ok.map(({ lead, check }, i) => ({
        leadId: lead.id,
        company: lead.company_name,
        to: check.to,
        subject: check.subject,
        at: times[i].toISOString(),
      })),
      skipped,
    };
  } catch (error) {
    return {
      sender: { ready: false, label: "", from: null, reason: null },
      gapMinutes: 15,
      items: [],
      skipped: [],
      error: error instanceof Error ? error.message : "Something went wrong.",
    };
  }
}

export type QueueResult = { queued: number; skipped: number; error?: string };

/** Queue the approved email drafts of these leads, one gap apart. Called only
 * after the person confirms the preview. Nothing is sent here. */
export async function queueSends(ids: string[], startAt: string, includeRisky: boolean): Promise<QueueResult> {
  const { email } = await requireMember();
  const supabase = await createClient();
  try {
    const { sender, ok, skipped, times } = await planFor(supabase, ids, startAt, includeRisky);
    if (!sender.ready) throw new Error(sender.reason);
    const now = new Date().toISOString();
    let queued = 0;
    for (const [i, { lead, check }] of ok.entries()) {
      const { data, error } = await supabase
        .from("outreach")
        .update({
          scheduled_for: times[i].toISOString(),
          queued_at: now,
          queued_by: email,
          contact_id: check.contactId,
          queue_send_anyway: includeRisky,
        })
        .eq("id", check.outreach.id)
        .eq("status", "approved")
        .is("scheduled_for", null)
        .select("id");
      if (error) throw new Error(`Queued ${queued}, then failed: ${error.message}`);
      if (!data.length) continue;
      queued++;
      const { error: logError } = await supabase.from("activities").insert({
        lead_id: lead.id,
        type: "email_queued",
        note: `Queued to ${check.to} for ${formatDateTime(times[i].toISOString())} (${SENDER_LABELS[sender.kind]})`,
        actor: email,
      });
      if (logError) throw new Error(`Queued ${queued}, but the timeline failed: ${logError.message}`);
    }
    refresh();
    return { queued, skipped: skipped.length + ok.length - queued };
  } catch (error) {
    refresh();
    return { queued: 0, skipped: 0, error: error instanceof Error ? error.message : "Something went wrong." };
  }
}

/** Take drafts out of the send queue: these outreach ids, or all of them. */
export async function cancelQueued(outreachIds: string[] | "all"): Promise<QueueResult> {
  const { email } = await requireMember();
  const supabase = await createClient();
  let query = supabase.from("outreach").update({ scheduled_for: null }).not("scheduled_for", "is", null);
  if (outreachIds !== "all") {
    const wanted = outreachIds.filter((id) => UUID.test(id)).slice(0, MAX_IDS);
    if (!wanted.length) return { queued: 0, skipped: 0 };
    query = query.in("id", wanted);
  }
  const { data, error } = await query.select("lead_id");
  if (error) return { queued: 0, skipped: 0, error: `Could not cancel: ${error.message}` };
  if (data.length) {
    const { error: logError } = await supabase
      .from("activities")
      .insert(data.map((r) => ({ lead_id: r.lead_id, type: "email_unqueued", note: "Removed from the send queue", actor: email })));
    if (logError) return { queued: 0, skipped: 0, error: `Cancelled, but the timeline failed: ${logError.message}` };
  }
  refresh();
  return { queued: data.length, skipped: 0 };
}
