"use client";

import { useState, useTransition } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { REASONS } from "@/lib/dnc";

import { addDoNotContact, type DncResult } from "./actions";

/** Add an address or a whole domain to the list. */
export function DncForm() {
  const [value, setValue] = useState("");
  const [reason, setReason] = useState("");
  const [result, setResult] = useState<DncResult | null>(null);
  const [pending, startTransition] = useTransition();

  return (
    <Card>
      <CardContent>
        <form
          className="grid gap-3 sm:grid-cols-[2fr_1fr_auto] sm:items-end"
          onSubmit={(e) => {
            e.preventDefault();
            startTransition(async () => {
              const outcome = await addDoNotContact({ value, reason });
              setResult(outcome);
              if (outcome.ok) {
                setValue("");
                setReason("");
              }
            });
          }}
        >
          <div className="space-y-2">
            <Label htmlFor="dnc-value">Email or domain</Label>
            <Input
              id="dnc-value"
              value={value}
              onChange={(e) => setValue(e.target.value)}
              placeholder="jane@acme.com or acme.com"
              autoComplete="off"
              required
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="dnc-reason">Reason</Label>
            <Input
              id="dnc-reason"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              list="dnc-reasons"
              maxLength={200}
              placeholder="Unsubscribed"
            />
            <datalist id="dnc-reasons">
              {REASONS.map((r) => (
                <option key={r} value={r} />
              ))}
            </datalist>
          </div>
          <Button type="submit" disabled={pending || !value.trim()}>
            Add
          </Button>
        </form>
        <p className="mt-2 text-xs text-muted-foreground">
          A domain blocks everyone at it; an address blocks that person only.
        </p>
        {result && (
          <p
            role="status"
            className={result.ok ? "mt-2 text-sm text-muted-foreground" : "mt-2 text-sm text-destructive"}
          >
            {result.ok ? result.message : result.error}
          </p>
        )}
      </CardContent>
    </Card>
  );
}
