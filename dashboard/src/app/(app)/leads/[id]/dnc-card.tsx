"use client";

import Link from "next/link";
import { useState, useTransition } from "react";

import { addDoNotContact, type DncResult } from "@/app/(app)/do-not-contact/actions";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { REASONS } from "@/lib/dnc";

export type ListedEntry = { id: string; label: string; reason: string | null; addedBy: string | null };

/**
 * The lead on the do-not-contact list: the entries that block it, and
 * one-click adds for its domain and its contacts' addresses. Adding changes
 * nothing else on the lead (reject it separately if wanted).
 */
export function DncCard({
  leadId,
  listed,
  options,
  error = null,
}: {
  leadId: string;
  listed: ListedEntry[];
  options: { value: string; label: string }[];
  /** The do-not-contact check failed: shown instead of the list. */
  error?: string | null;
}) {
  const [reason, setReason] = useState("");
  const [result, setResult] = useState<DncResult | null>(null);
  const [pending, startTransition] = useTransition();
  if (!listed.length && !options.length && !error) return null;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Do not contact</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {error && <p className="text-destructive">{error}</p>}
        {listed.length > 0 && (
          <ul className="space-y-1">
            {listed.map((entry) => (
              <li key={entry.id}>
                <span className="font-medium text-destructive break-all">{entry.label}</span> is on the list
                {entry.reason && ` (${entry.reason})`}
                {entry.addedBy && <span className="text-muted-foreground">, added by {entry.addedBy}</span>}.
              </li>
            ))}
          </ul>
        )}
        {options.length > 0 && (
          <div className="space-y-2">
            <Input
              aria-label="Reason"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              list="lead-dnc-reasons"
              maxLength={200}
              placeholder="Reason, e.g. Unsubscribed"
            />
            <datalist id="lead-dnc-reasons">
              {REASONS.map((r) => (
                <option key={r} value={r} />
              ))}
            </datalist>
            <div className="flex flex-wrap gap-2">
              {options.map((option) => (
                <Button
                  key={option.value}
                  variant="outline"
                  size="sm"
                  className="max-w-full truncate"
                  disabled={pending}
                  onClick={() =>
                    startTransition(async () =>
                      setResult(await addDoNotContact({ value: option.value, reason, leadId })),
                    )
                  }
                >
                  {option.label}
                </Button>
              ))}
            </div>
          </div>
        )}
        {result && (
          <p role="status" className={result.ok ? "text-muted-foreground" : "text-destructive"}>
            {result.ok ? result.message : result.error}
          </p>
        )}
        <Link href="/do-not-contact" className="text-xs text-muted-foreground underline">
          Manage the list
        </Link>
      </CardContent>
    </Card>
  );
}
