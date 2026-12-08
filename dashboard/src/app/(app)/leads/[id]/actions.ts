"use server";

import { refresh } from "next/cache";

import { requireMember } from "@/lib/auth";
import { buildMessage, gmailConfig, GmailError, sendGmail } from "@/lib/gmail";
import { dateInputToIso, LEAD_STATUSES, type LeadStatus, STATUS_LABELS } from "@/lib/labels";
import { UUID } from "@/lib/leads/detail";
import { draftBody, emailDomain, pickRecipient, sendCheck, withSignOff } from "@/lib/outreach";
import { createClient } from "@/lib/supabase/server";

export type ActionResult = { ok: boolean; error?: string };

type Supabase = Awaited<ReturnType<typeof createClient>>;

async function log(supabase: Supabase, leadId: string, actor: string, type: string, note: string) {
  const { error } = await supabase.from("activities").insert({ lead_id: leadId, type, note, actor });
  if (error) throw new Error(`Saved, but the timeline entry failed: ${error.message}`);
}

/** Outreach that has gone out (or come back) is history, not a draft. */
const EDITABLE_OUTREACH = ["draft", "approved"] as const;

async function saveDraftRow(
  supabase: Supabase,
  leadId: string,
  actor: string,
  draft: { outreachId: string; subject: string; body: string },
) {
  if (!UUID.test(draft.outreachId)) throw new Error("Unknown draft.");
  if (!draft.body.trim()) throw new Error("The draft is empty.");
  const { data, error } = await supabase
    .from("outreach")
    .update({ subject: draft.subject.trim() || null, final_body: withSignOff(draft.body) })
    .eq("id", draft.outreachId)
    .eq("lead_id", leadId)
    .in("status", EDITABLE_OUTREACH)
    .select("id");
  if (error) throw new Error(`Could not save the draft: ${error.message}`);
  if (!data.length) throw new Error("This draft can no longer be edited.");
  await log(supabase, leadId, actor, "draft_edited", "Draft edited");
}

async function run(work: (supabase: Supabase, actor: string) => Promise<void>): Promise<ActionResult> {
  const { email } = await requireMember();
  try {
    await work(await createClient(), email);
  } catch (error) {
    return { ok: false, error: error instanceof Error ? error.message : "Something went wrong." };
  }
  refresh();
  return { ok: true };
}

/** Save an edited draft. The sign-off is added back by code. */
export async function saveDraft(
  leadId: string,
  draft: { outreachId: string; subject: string; body: string },
): Promise<ActionResult> {
  return run(async (supabase, actor) => {
    if (!UUID.test(leadId)) throw new Error("Unknown lead.");
    await saveDraftRow(supabase, leadId, actor, draft);
  });
}

/** Change a lead's status. Approving saves any unsaved draft edits first and
 * approves the lead's draft; it never sends anything (see sendEmail). */
export async function setStatus(
  leadId: string,
  status: LeadStatus,
  draft?: { outreachId: string; subject: string; body: string },
): Promise<ActionResult> {
  return run(async (supabase, actor) => {
    if (!UUID.test(leadId)) throw new Error("Unknown lead.");
    if (!LEAD_STATUSES.includes(status)) throw new Error("Unknown status.");
    if (draft) await saveDraftRow(supabase, leadId, actor, draft);

    const { data: before, error: readError } = await supabase.from("leads").select("status").eq("id", leadId).single();
    if (readError) throw new Error(`Could not load the lead: ${readError.message}`);
    if (before.status === status) return;

    const { error } = await supabase.from("leads").update({ status }).eq("id", leadId);
    if (error) throw new Error(`Could not change the status: ${error.message}`);
    if (status === "approved") {
      const { error: draftError } = await supabase
        .from("outreach")
        .update({ status: "approved" })
        .eq("lead_id", leadId)
        .eq("status", "draft");
      if (draftError) throw new Error(`Status changed, but the draft wasn't approved: ${draftError.message}`);
    }
    await log(supabase, leadId, actor, "status_changed", `${STATUS_LABELS[before.status]} → ${STATUS_LABELS[status]}`);
  });
}

/** Owner, next follow-up date and notes. */
export async function saveDetails(
  leadId: string,
  details: { owner: string; followUp: string; notes: string },
): Promise<ActionResult> {
  return run(async (supabase, actor) => {
    if (!UUID.test(leadId)) throw new Error("Unknown lead.");
    const followUp = details.followUp ? dateInputToIso(details.followUp) : null;
    if (details.followUp && !followUp) throw new Error("Pick a valid follow-up date.");
    const next = {
      owner: details.owner.trim().slice(0, 100) || null,
      next_follow_up_at: followUp,
      notes: details.notes.trim().slice(0, 10000) || null,
    };

    const { data: before, error: readError } = await supabase
      .from("leads")
      .select("owner, next_follow_up_at, notes")
      .eq("id", leadId)
      .single();
    if (readError) throw new Error(`Could not load the lead: ${readError.message}`);
    const sameTime = (a: string | null, b: string | null) =>
      a === b || (a !== null && b !== null && new Date(a).getTime() === new Date(b).getTime());
    const changed = [
      before.owner !== next.owner && "owner",
      !sameTime(before.next_follow_up_at, next.next_follow_up_at) && "follow-up date",
      before.notes !== next.notes && "notes",
    ].filter((c): c is string => Boolean(c));
    if (!changed.length) return;

    const { error } = await supabase.from("leads").update(next).eq("id", leadId);
    if (error) throw new Error(`Could not save: ${error.message}`);
    await log(supabase, leadId, actor, "details_updated", `Updated ${changed.join(", ")}`);
  });
}

/** Lead statuses a sent first email moves to `contacted`; later stages stay. */
const BEFORE_CONTACTED = ["new", "reviewing", "approved"] as const;

/**
 * Send an approved email draft through Gmail. Called only by the Send button
 * after the person confirms: nothing sends on its own.
 *
 * The draft is claimed (approved -> sent) before Gmail is called, so a double
 * click or a second tab can't send it twice. If Gmail refuses it, the draft
 * goes back to approved; if Gmail may have sent it but didn't say so, it stays
 * sent and the person checks the Sent folder.
 */
export async function sendEmail(
  leadId: string,
  outreachId: string,
  options: { edits?: { outreachId: string; subject: string; body: string }; sendAnyway?: boolean } = {},
): Promise<ActionResult> {
  return run(async (supabase, actor) => {
    if (!UUID.test(leadId) || !UUID.test(outreachId)) throw new Error("Unknown draft.");
    const gmail = gmailConfig();
    if (!gmail) throw new Error("Gmail isn't set up: add the GMAIL_* settings in Vercel (dashboard/README.md).");
    if (options.edits) {
      if (options.edits.outreachId !== outreachId) throw new Error("Unknown draft.");
      await saveDraftRow(supabase, leadId, actor, options.edits);
    }

    const { data: lead, error: readError } = await supabase
      .from("leads")
      .select("status, domain, contacts(id, full_name, email, email_status, is_primary), outreach(*)")
      .eq("id", leadId)
      .eq("outreach.id", outreachId)
      .order("is_primary", { referencedTable: "contacts", ascending: false })
      .single();
    if (readError) throw new Error(`Could not load the lead: ${readError.message}`);
    const outreach = lead.outreach[0];
    if (!outreach) throw new Error("Unknown draft.");
    if (outreach.channel !== "email") throw new Error("Only email drafts can be sent from here.");
    if (outreach.status !== "approved") throw new Error("Approve the draft before sending it.");
    // Stored drafts end with the sign-off; take it off and put it back so the
    // email always carries exactly one, with the opt-out line.
    const body = draftBody(outreach.final_body ?? outreach.draft_body);
    if (!body) throw new Error("The draft is empty.");

    const recipient = pickRecipient(lead.contacts, outreach.contact_id);
    const check = sendCheck(recipient, options.sendAnyway);
    if (check) throw new Error(check.reason);
    const to = recipient!.email!.trim().toLowerCase();

    const raw = buildMessage({
      fromName: gmail.senderName,
      from: gmail.sender,
      to,
      subject: outreach.subject ?? "",
      body: withSignOff(body),
    });

    // Do-not-contact, checked again at the last moment.
    const domains = [...new Set([emailDomain(to), lead.domain].filter((d): d is string => Boolean(d)))];
    const { data: blocked, error: dncError } = await supabase
      .from("do_not_contact")
      .select("email, domain")
      // ilike: entries may be stored in any case. buildMessage has already
      // checked the address holds no characters with a meaning in this filter.
      .or([`email.ilike.${to}`, ...domains.map((d) => `domain.ilike.${d}`)].join(","));
    if (dncError) throw new Error(`Could not check do-not-contact: ${dncError.message}`);
    if (blocked.length) {
      await log(supabase, leadId, actor, "email_blocked", `Not sent: ${to} is on do-not-contact`);
      throw new Error(`Not sent: ${to} is on do-not-contact.`);
    }

    const { data: claimed, error: claimError } = await supabase
      .from("outreach")
      .update({
        status: "sent",
        sent_at: new Date().toISOString(),
        sent_via: "gmail",
        sent_from: gmail.sender,
        sent_to: to,
        contact_id: recipient!.id,
      })
      .eq("id", outreachId)
      .eq("status", "approved")
      .select("id");
    if (claimError) throw new Error(`Could not start sending: ${claimError.message}`);
    if (!claimed.length) throw new Error("This draft was already sent or is no longer approved.");

    let sent;
    try {
      sent = await sendGmail(gmail, raw);
    } catch (error) {
      const message = error instanceof Error ? error.message : "Gmail failed.";
      if (error instanceof GmailError && error.maybeSent) {
        await log(supabase, leadId, actor, "email_unconfirmed", `Gmail didn't confirm the email to ${to}: ${message}`);
        throw new Error(`${message} It may still have been sent: check the Sent folder of ${gmail.sender}.`);
      }
      const { error: revertError } = await supabase
        .from("outreach")
        .update({ status: "approved", sent_at: null, sent_via: null, sent_from: null, sent_to: null })
        .eq("id", outreachId)
        .eq("status", "sent");
      await log(supabase, leadId, actor, "email_failed", `Email to ${to} not sent: ${message}`);
      if (revertError) throw new Error(`${message} (and the draft couldn't be reset: ${revertError.message})`);
      throw new Error(message);
    }

    const { error: idError } = await supabase
      .from("outreach")
      .update({ provider_message_id: sent.id, provider_thread_id: sent.threadId })
      .eq("id", outreachId);
    const now = new Date().toISOString();
    const leadUpdate = (BEFORE_CONTACTED as readonly string[]).includes(lead.status)
      ? { status: "contacted" as const, last_contacted_at: now }
      : { last_contacted_at: now };
    const { error: leadError } = await supabase.from("leads").update(leadUpdate).eq("id", leadId);
    const moved = "status" in leadUpdate ? ` · ${STATUS_LABELS[lead.status]} → ${STATUS_LABELS.contacted}` : "";
    await log(supabase, leadId, actor, "email_sent", `Sent via Gmail from ${gmail.sender} to ${to}${moved}`);
    if (idError || leadError) {
      throw new Error(`Sent, but saving it failed: ${(idError ?? leadError)!.message}. Don't send it again.`);
    }
  });
}
