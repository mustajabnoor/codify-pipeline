"use client";

import { useState, useTransition } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDate } from "@/lib/labels";

import { type DncResult, removeDoNotContact } from "./actions";

export type DncEntry = {
  id: string;
  email: string | null;
  domain: string | null;
  reason: string | null;
  added_by: string | null;
  created_at: string;
};

function label(entry: DncEntry): string {
  return [entry.email, entry.domain].filter(Boolean).join(" / ");
}

function kind(entry: DncEntry): string {
  return entry.email && entry.domain ? "Email + domain" : entry.email ? "Email" : "Domain";
}

/** Remove, after an inline confirm. */
function RemoveButton({ entry, onDone }: { entry: DncEntry; onDone: (result: DncResult) => void }) {
  const [confirming, setConfirming] = useState(false);
  const [pending, startTransition] = useTransition();
  if (!confirming) {
    return (
      <Button variant="ghost" size="sm" onClick={() => setConfirming(true)}>
        Remove
      </Button>
    );
  }
  return (
    <span className="inline-flex flex-wrap items-center justify-end gap-2 text-sm">
      <span className="text-muted-foreground break-all">Remove {label(entry)}? It can be contacted again.</span>
      <Button
        variant="destructive"
        size="sm"
        disabled={pending}
        onClick={() => startTransition(async () => onDone(await removeDoNotContact(entry.id)))}
      >
        Remove
      </Button>
      <Button variant="ghost" size="sm" disabled={pending} onClick={() => setConfirming(false)}>
        Cancel
      </Button>
    </span>
  );
}

export function DncList({ entries }: { entries: DncEntry[] }) {
  const [result, setResult] = useState<DncResult | null>(null);
  if (!entries.length) return <p className="text-sm text-muted-foreground">Nothing on the list.</p>;
  const added = (e: DncEntry) => [formatDate(e.created_at), e.added_by].filter(Boolean).join(" · ");

  return (
    <div className="space-y-2">
      {result && (
        <p role="status" className={result.ok ? "text-sm text-muted-foreground" : "text-sm text-destructive"}>
          {result.ok ? result.message : result.error}
        </p>
      )}

      {/* Phones: rows */}
      <ul className="divide-y rounded-lg border md:hidden">
        {entries.map((entry) => (
          <li key={entry.id} className="space-y-1 p-3 text-sm">
            <div className="flex items-start justify-between gap-2">
              <span className="min-w-0 font-medium break-all">{label(entry)}</span>
              <Badge variant="secondary">{kind(entry)}</Badge>
            </div>
            {entry.reason && <p className="text-muted-foreground">{entry.reason}</p>}
            <p className="text-xs text-muted-foreground">Added {added(entry)}</p>
            <div className="flex justify-end">
              <RemoveButton entry={entry} onDone={setResult} />
            </div>
          </li>
        ))}
      </ul>

      {/* Desktop: table */}
      <div className="hidden rounded-lg border md:block">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Email or domain</TableHead>
              <TableHead>Type</TableHead>
              <TableHead>Reason</TableHead>
              <TableHead>Added</TableHead>
              <TableHead className="text-right" />
            </TableRow>
          </TableHeader>
          <TableBody>
            {entries.map((entry) => (
              <TableRow key={entry.id}>
                <TableCell className="font-medium">{label(entry)}</TableCell>
                <TableCell>{kind(entry)}</TableCell>
                <TableCell className="max-w-64 whitespace-normal text-muted-foreground">
                  {entry.reason ?? "—"}
                </TableCell>
                <TableCell className="text-muted-foreground">{added(entry)}</TableCell>
                <TableCell className="text-right">
                  <RemoveButton entry={entry} onDone={setResult} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}
