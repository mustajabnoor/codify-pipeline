import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { requireMember } from "@/lib/auth";
import { formatDateTime } from "@/lib/labels";
import { createClient } from "@/lib/supabase/server";

import { type QueuedEmail, QueueList } from "./queue-list";

export const metadata: Metadata = { title: "Send queue" };

/** At most this many are listed; a batch is at most 50. */
const LIMIT = 500;

export default function SendQueuePage() {
  return (
    <div className="space-y-4">
      <div className="space-y-1">
        <p className="text-sm">
          <Link href="/leads" className="underline">
            Leads
          </Link>{" "}
          / Send queue
        </p>
        <h1 className="text-xl font-semibold">Send queue</h1>
        <p className="text-sm text-muted-foreground">
          Approved emails waiting to go out, one at a time, in this order. Each is checked again (still approved,
          address, do-not-contact) right before it is sent.
        </p>
      </div>
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading the queue…</p>}>
        <Queue />
      </Suspense>
    </div>
  );
}

async function Queue() {
  await requireMember();
  const supabase = await createClient();
  const columns =
    "id, lead_id, subject, scheduled_for, queued_at, queued_by, queue_send_anyway, sending_since, sent_to, leads(company_name), contacts(full_name, email, email_status)";
  const [queued, sending, settings] = await Promise.all([
    supabase
      .from("outreach")
      .select(columns, { count: "exact" })
      .not("scheduled_for", "is", null)
      .order("scheduled_for")
      .limit(LIMIT),
    supabase.from("outreach").select(columns).not("sending_since", "is", null),
    supabase.from("app_settings").select("queue_gap_minutes").maybeSingle(),
  ]);
  if (queued.error) throw new Error(`Could not load the queue: ${queued.error.message}`);
  if (sending.error) throw new Error(`Could not load the queue: ${sending.error.message}`);

  const toRow = (row: (typeof queued.data)[number]): QueuedEmail => ({
    id: row.id,
    leadId: row.lead_id,
    company: row.leads?.company_name ?? "Unknown lead",
    to: row.contacts?.email ?? row.sent_to ?? null,
    contactName: row.contacts?.full_name ?? null,
    emailStatus: row.contacts?.email_status ?? null,
    sendAnyway: row.queue_send_anyway,
    subject: row.subject,
    at: formatDateTime(row.scheduled_for ?? row.sending_since),
    queuedBy: row.queued_by,
    queuedAt: row.queued_at ? formatDateTime(row.queued_at) : null,
  });
  const rows = queued.data.map(toRow);
  const total = queued.count ?? rows.length;
  const gap = settings.data?.queue_gap_minutes ?? 15;

  return (
    <div className="space-y-4">
      {sending.data.length > 0 && (
        <div className="rounded-lg border p-3 text-sm">
          <p className="font-medium">Sending now</p>
          <ul className="mt-1 space-y-0.5 text-muted-foreground">
            {sending.data.map((row) => (
              <li key={row.id}>
                <Link href={`/leads/${row.lead_id}`} className="underline">
                  {row.leads?.company_name ?? "Unknown lead"}
                </Link>{" "}
                · {row.sent_to ?? row.contacts?.email}
              </li>
            ))}
          </ul>
        </div>
      )}
      <p className="text-sm text-muted-foreground">
        {total === 0
          ? "Nothing is queued."
          : `${total} ${total === 1 ? "email" : "emails"} queued, one every ${gap} minutes · last at ${rows[rows.length - 1].at}`}
        {total > rows.length && ` (first ${rows.length} shown)`}
      </p>
      {rows.length > 0 ? (
        <QueueList rows={rows} />
      ) : (
        <p className="py-8 text-center text-sm text-muted-foreground">
          To queue emails, select approved leads on the{" "}
          <Link href="/leads?status=approved" className="underline">
            Leads list
          </Link>{" "}
          and press Send….
        </p>
      )}
    </div>
  );
}
