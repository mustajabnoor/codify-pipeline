"use client";

import { Send } from "lucide-react";
import Link from "next/link";
import { useEffect, useState, useTransition } from "react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { formatDateTime } from "@/lib/labels";

import { cancelQueued, previewQueue, type QueuePreview, type QueueResult, queueSends } from "./actions";

/**
 * Confirm panel for queueing the selected leads' approved email drafts. It
 * lists every email that would go (to, subject, time) and the leads left out
 * with the reason; nothing is queued until "Queue N emails" is pressed.
 */
export function QueuePanel({ ids, onClose }: { ids: string[]; onClose: (queued: boolean) => void }) {
  const [later, setLater] = useState(false);
  const [startAt, setStartAt] = useState("");
  const [includeRisky, setIncludeRisky] = useState(false);
  const [preview, setPreview] = useState<QueuePreview | null>(null);
  const [result, setResult] = useState<QueueResult | null>(null);
  const [pending, startTransition] = useTransition();

  const start = later ? startAt : "";
  const idsKey = ids.join(",");
  useEffect(() => {
    if (later && !startAt) return;
    startTransition(async () => setPreview(await previewQueue(idsKey.split(","), start, includeRisky)));
  }, [idsKey, later, startAt, start, includeRisky]);

  const items = preview?.items ?? [];
  const blocked = preview?.error ?? (preview && !preview.sender.ready ? preview.sender.reason : null);

  function confirm() {
    startTransition(async () => {
      const res = await queueSends(ids, start, includeRisky);
      setResult(res);
      if (!res.error) onClose(true);
    });
  }

  return (
    <div role="dialog" aria-label="Queue emails" className="space-y-3 rounded-lg border p-3 text-sm">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="font-medium">Send approved emails one at a time</p>
          <p className="text-muted-foreground">
            {preview
              ? `One every ${preview.gapMinutes} minutes${preview.sender.label ? ` via ${preview.sender.label}` : ""}${
                  preview.sender.from ? ` from ${preview.sender.from}` : ""
                }. Each is checked again (approved, address, do-not-contact) right before it goes.`
              : "Checking the selected leads…"}
          </p>
        </div>
        <Button variant="ghost" size="sm" onClick={() => onClose(false)}>
          Close
        </Button>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <label className="flex items-center gap-2">
          <input type="radio" name="queue-start" checked={!later} onChange={() => setLater(false)} />
          Start now
        </label>
        <label className="flex items-center gap-2">
          <input type="radio" name="queue-start" checked={later} onChange={() => setLater(true)} />
          Start at
        </label>
        {later && (
          <span className="flex items-center gap-2">
            <Label htmlFor="queue-start-at" className="sr-only">
              Start time (Pakistan time)
            </Label>
            <Input
              id="queue-start-at"
              type="datetime-local"
              className="h-8 w-auto"
              value={startAt}
              onChange={(e) => setStartAt(e.target.value)}
            />
            <span className="text-muted-foreground">PKT</span>
          </span>
        )}
        <label className="flex items-center gap-2">
          <Checkbox checked={includeRisky} onCheckedChange={(v) => setIncludeRisky(v === true)} />
          Include risky / unverified addresses
        </label>
      </div>

      {blocked && <p className="text-destructive">{blocked}</p>}

      {items.length > 0 && (
        <ol className="divide-y rounded-md border">
          {items.map((item) => (
            <li key={item.leadId} className="grid gap-0.5 p-2 sm:grid-cols-[9rem_1fr]">
              <span className="whitespace-nowrap text-muted-foreground">{formatDateTime(item.at)}</span>
              <span className="min-w-0">
                <span className="font-medium">{item.company}</span> · {item.to}
                <span className="block truncate text-muted-foreground">{item.subject}</span>
              </span>
            </li>
          ))}
        </ol>
      )}

      {preview && preview.skipped.length > 0 && (
        <details>
          <summary className="cursor-pointer text-muted-foreground">
            {preview.skipped.length} left out
          </summary>
          <ul className="mt-1 space-y-0.5 text-muted-foreground">
            {preview.skipped.map((s) => (
              <li key={s.leadId}>
                {s.company}: {s.reason}
              </li>
            ))}
          </ul>
        </details>
      )}

      {result?.error && (
        <p role="status" className="text-destructive">
          {result.error}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={pending || !items.length || Boolean(blocked)} onClick={confirm}>
          <Send /> Queue {items.length} {items.length === 1 ? "email" : "emails"}
        </Button>
        {preview && !items.length && !blocked && (
          <span className="text-muted-foreground">None of the selected leads has an email ready to queue.</span>
        )}
      </div>
    </div>
  );
}

/** "3 queued · next 14:30 · last 15:00" with Cancel all. */
export function QueueStrip({ count, next, last }: { count: number; next: string; last: string }) {
  const [confirming, setConfirming] = useState(false);
  const [result, setResult] = useState<QueueResult | null>(null);
  const [pending, startTransition] = useTransition();

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg border px-3 py-2 text-sm">
      <Link href="/leads/queue" className="font-medium underline">
        Send queue
      </Link>
      <span className="text-muted-foreground">
        {count} {count === 1 ? "email" : "emails"} · next {formatDateTime(next)}
        {count > 1 && ` · last ${formatDateTime(last)}`}
      </span>
      {confirming ? (
        <span className="flex items-center gap-2">
          <span>Cancel all {count}?</span>
          <Button
            size="sm"
            variant="destructive"
            disabled={pending}
            onClick={() => startTransition(async () => setResult(await cancelQueued("all")))}
          >
            Yes, cancel
          </Button>
          <Button size="sm" variant="ghost" disabled={pending} onClick={() => setConfirming(false)}>
            Keep
          </Button>
        </span>
      ) : (
        <Button size="sm" variant="outline" onClick={() => setConfirming(true)}>
          Cancel all
        </Button>
      )}
      {result?.error && <span className="text-destructive">{result.error}</span>}
    </div>
  );
}
