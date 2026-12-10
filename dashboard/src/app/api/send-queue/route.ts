import { createClient } from "@supabase/supabase-js";

import type { Database, Json } from "@/lib/database.types";
import { deliver, type OutgoingEmail, prepareApollo, type ProviderIds, sentActivity, sentFrom } from "@/lib/deliver";
import { draftBody, SENDER_LABELS } from "@/lib/outreach";
import { SECRET_HEADER, secretMatches } from "@/lib/send-queue-auth";
import { type SenderSettings, senderFromSettings } from "@/lib/sender";
import { SendError } from "@/lib/sending";
import { supabaseEnv } from "@/lib/supabase/env";

/**
 * The send queue (CLAUDE.md §11): pg_cron's private.send_queue_tick() calls
 * this once a minute while a queued draft is due. Each call sends at most ONE
 * email, through the same code as the Send button (src/lib/deliver.ts).
 *
 * No user is signed in here: the route holds only the anon key and the shared
 * secret, and the database functions it calls check that secret and do one
 * step each (claim, finish, fail). The claim checks the draft again (still
 * approved, lead not moved on, sendable address, not on do-not-contact) and
 * marks it sent before anything is called, so it can't go twice. Nothing is
 * retried: a failure is recorded on the lead's timeline.
 */
type Job = {
  outreach_id: string;
  lead_id: string;
  to: string;
  subject: string | null;
  body: string | null;
  contact_name: string | null;
  contact_role: string | null;
  company: string;
  website: string | null;
  sender: SenderSettings;
};

export async function POST(request: Request): Promise<Response> {
  const secret = request.headers.get(SECRET_HEADER);
  if (!secretMatches(process.env.SEND_QUEUE_SECRET, secret)) {
    return new Response("Not found", { status: 404 });
  }
  const { url, anonKey } = supabaseEnv();
  const supabase = createClient<Database>(url, anonKey, {
    auth: { persistSession: false, autoRefreshToken: false },
  });

  const { data, error } = await supabase.rpc("send_queue_claim", { secret: secret! });
  if (error) {
    console.error(`send queue: claim failed: ${error.message}`);
    return Response.json({ sent: false, error: "claim failed" }, { status: 500 });
  }
  if (!data) return Response.json({ sent: false, reason: "nothing due" });
  const job = data as unknown as Job;
  const to = job.to;

  async function fail(note: string, maybeSent: boolean, cancelRest = false): Promise<Response> {
    const { error: failError } = await supabase.rpc("send_queue_fail", {
      secret: secret!,
      outreach_id: job.outreach_id,
      note,
      maybe_sent: maybeSent,
      cancel_rest: cancelRest,
    });
    if (failError) console.error(`send queue: recording a failure failed: ${failError.message}`);
    return Response.json({ sent: false, maybeSent, error: note });
  }

  const sender = senderFromSettings(job.sender);
  if (!sender.ready) {
    // The rest would fail the same way: take them out of the queue too.
    return fail(`Email to ${to} not sent: ${sender.reason} The rest of the send queue was cancelled.`, false, true);
  }
  const body = draftBody(job.body);
  const subject = (job.subject ?? "").trim();
  if (!body || !subject) return fail(`Email to ${to} not sent: the draft has no ${body ? "subject" : "text"}.`, false);

  const email: OutgoingEmail = {
    to,
    subject,
    body,
    contactName: job.contact_name,
    contactRole: job.contact_role,
    company: job.company,
    website: job.website,
  };
  const label = SENDER_LABELS[sender.kind];
  let ids: ProviderIds;
  try {
    // Apollo's contact update sends nothing, so its failure is never "maybe sent".
    const apolloContactId = await prepareApollo(sender, email).catch((e: unknown) => {
      throw new SendError(e instanceof Error ? e.message : String(e), false);
    });
    ids = await deliver(sender, email, apolloContactId);
  } catch (e) {
    const message = e instanceof Error ? e.message : "Sending failed.";
    if (e instanceof SendError && e.maybeSent) {
      return fail(`${label} didn't confirm the email to ${to}: ${message}. Check it before sending again.`, true);
    }
    return fail(`Email to ${to} not sent (${label}): ${message}`, false);
  }

  const activity = sentActivity(sender, to);
  const { error: finishError } = await supabase.rpc("send_queue_finish", {
    secret: secret!,
    outreach_id: job.outreach_id,
    ids: ids as Json,
    sent_from: sentFrom(sender),
    activity_type: activity.type,
    note: activity.note,
  });
  if (finishError) {
    // Sent, but not recorded: the tick flags it as unconfirmed after 10
    // minutes; it is never sent again.
    console.error(`send queue: sent to ${to}, but recording it failed: ${finishError.message}`);
    return Response.json({ sent: true, recorded: false }, { status: 500 });
  }
  return Response.json({ sent: true });
}
