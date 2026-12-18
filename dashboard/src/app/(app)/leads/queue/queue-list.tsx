"use client";

import Link from "next/link";
import { useState, useTransition } from "react";

import { EmailDot } from "@/components/lead-badges";
import { Button } from "@/components/ui/button";
import type { EmailStatus } from "@/lib/labels";

import { cancelQueued, type QueueResult } from "../actions";

export type QueuedEmail = {
  id: string;
  leadId: string;
  company: string;
  to: string | null;
  contactName: string | null;
  emailStatus: EmailStatus | null;
  sendAnyway: boolean;
  subject: string | null;
  at: string;
  queuedBy: string | null;
  queuedAt: string | null;
};

/** The queued emails, in sending order, each with Remove; plus Cancel all. */
export function QueueList({ rows }: { rows: QueuedEmail[] }) {
  const [confirmAll, setConfirmAll] = useState(false);
  const [result, setResult] = useState<QueueResult | null>(null);
  const [pending, startTransition] = useTransition();

  const cancel = (ids: string[] | "all") =>
    startTransition(async () => {
      setResult(null);
      setResult(await cancelQueued(ids));
      setConfirmAll(false);
    });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        {confirmAll ? (
          <>
            <span>Take all {rows.length} out of the queue?</span>
            <Button size="sm" variant="destructive" disabled={pending} onClick={() => cancel("all")}>
              Yes, cancel all
            </Button>
            <Button size="sm" variant="ghost" disabled={pending} onClick={() => setConfirmAll(false)}>
              Keep
            </Button>
          </>
        ) : (
          <Button size="sm" variant="outline" disabled={pending} onClick={() => setConfirmAll(true)}>
            Cancel all
          </Button>
        )}
        {result && (
          <span role="status" className={result.error ? "text-destructive" : "text-muted-foreground"}>
            {result.error ?? `Removed ${result.queued} from the queue.`}
          </span>
        )}
      </div>

      <ol className="divide-y rounded-lg border">
        {rows.map((row, i) => (
          <li key={row.id} className="grid gap-1 p-3 text-sm sm:grid-cols-[2rem_9rem_1fr_auto] sm:items-center sm:gap-3">
            <span className="text-muted-foreground">{i + 1}.</span>
            <span className="font-medium whitespace-nowrap">{row.at}</span>
            <span className="min-w-0">
              <Link href={`/leads/${row.leadId}`} className="font-medium hover:underline">
                {row.company}
              </Link>
              <span className="flex min-w-0 items-center gap-1.5 text-muted-foreground">
                {row.emailStatus && <EmailDot status={row.emailStatus} />}
                <span className="truncate">
                  {[row.contactName, row.to].filter(Boolean).join(" · ") || "No recipient"}
                  {row.sendAnyway && row.emailStatus !== "valid" && row.emailStatus !== "catch_all" && " (risky allowed)"}
                </span>
              </span>
              <span className="block truncate text-muted-foreground">{row.subject ?? "No subject"}</span>
              {row.queuedBy && (
                <span className="block text-xs text-muted-foreground">
                  Queued by {row.queuedBy}
                  {row.queuedAt && ` · ${row.queuedAt}`}
                </span>
              )}
            </span>
            <Button size="sm" variant="ghost" disabled={pending} onClick={() => cancel([row.id])}>
              Remove
            </Button>
          </li>
        ))}
      </ol>
    </div>
  );
}
