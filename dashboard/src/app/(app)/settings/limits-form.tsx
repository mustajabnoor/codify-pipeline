"use client";

import { useState, useTransition } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  APOLLO_COMPANIES,
  APOLLO_CONTACTS,
  apolloCompaniesNote,
  apolloContactsNote,
  type Limit,
  parseLimit,
  QUEUE_GAP,
} from "@/lib/settings";

import { saveApolloLimits, saveQueueGap, type SaveResult } from "./actions";

function NumberField({
  id,
  label,
  limit,
  value,
  onChange,
  note,
  unit,
}: {
  id: string;
  label: string;
  limit: Limit;
  value: string;
  onChange: (value: string) => void;
  note: string | null;
  unit?: string;
}) {
  const parsed = parseLimit(value, limit, label);
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="font-medium">
        {label}
      </label>
      <div className="flex items-center gap-2">
        <Input
          id={id}
          type="number"
          inputMode="numeric"
          min={limit.min}
          max={limit.max}
          step={1}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          aria-invalid={!parsed.ok}
          aria-describedby={`${id}-note`}
          className="w-28"
        />
        {unit && <span className="text-muted-foreground">{unit}</span>}
      </div>
      <p id={`${id}-note`} className={parsed.ok ? "text-muted-foreground" : "text-destructive"}>
        {parsed.ok ? note : parsed.error}
      </p>
    </div>
  );
}

function Status({ result }: { result: SaveResult | null }) {
  if (!result) return null;
  return (
    <p role="status" className={result.ok ? "text-muted-foreground" : "text-destructive"}>
      {result.ok ? (result.message ?? "Saved.") : result.error}
    </p>
  );
}

export function ApolloLimitsForm({ current }: { current: { companiesPerDay: number; contactLookups: number } }) {
  const [companies, setCompanies] = useState(String(current.companiesPerDay));
  const [contacts, setContacts] = useState(String(current.contactLookups));
  const [result, setResult] = useState<SaveResult | null>(null);
  const [pending, startTransition] = useTransition();

  const companiesParsed = parseLimit(companies, APOLLO_COMPANIES, "New companies per day");
  const contactsParsed = parseLimit(contacts, APOLLO_CONTACTS, "Contact lookups per run");
  const dirty = companies !== String(current.companiesPerDay) || contacts !== String(current.contactLookups);

  function save() {
    startTransition(async () => {
      setResult(null);
      setResult(await saveApolloLimits({ companiesPerDay: companies, contactLookups: contacts }));
    });
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Apollo</CardTitle>
        <CardDescription>Apply from the next agent run. The database search runs daily at 07:45 PKT.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-5 text-sm">
        <NumberField
          id="apollo-companies"
          label="New companies per day"
          limit={APOLLO_COMPANIES}
          value={companies}
          onChange={setCompanies}
          note={companiesParsed.ok ? apolloCompaniesNote(companiesParsed.value) : null}
        />
        <NumberField
          id="apollo-contacts"
          label="Contact lookups per run"
          limit={APOLLO_CONTACTS}
          value={contacts}
          onChange={setContacts}
          note={contactsParsed.ok ? apolloContactsNote(contactsParsed.value) : null}
        />
        <Button disabled={pending || !dirty || !companiesParsed.ok || !contactsParsed.ok} onClick={save}>
          {pending ? "Saving…" : "Save"}
        </Button>
        <Status result={result} />
      </CardContent>
    </Card>
  );
}

export function QueueGapForm({ current, changed }: { current: number; changed: string | null }) {
  const [minutes, setMinutes] = useState(String(current));
  const [result, setResult] = useState<SaveResult | null>(null);
  const [pending, startTransition] = useTransition();
  const parsed = parseLimit(minutes, QUEUE_GAP, "Minutes between emails");

  function save() {
    startTransition(async () => {
      setResult(null);
      setResult(await saveQueueGap(minutes));
    });
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Send queue</CardTitle>
        <CardDescription>
          How far apart queued emails go out. Applies to emails queued from now on; emails already queued keep their
          times, and a longer gap can make them go later than the Send queue page shows.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5 text-sm">
        <NumberField
          id="queue-gap"
          label="Minutes between emails"
          limit={QUEUE_GAP}
          value={minutes}
          onChange={setMinutes}
          unit="minutes"
          note={parsed.ok ? `Up to ${Math.floor((24 * 60) / parsed.value)} emails a day.` : null}
        />
        <div className="flex items-center gap-3">
          <Button disabled={pending || minutes === String(current) || !parsed.ok} onClick={save}>
            {pending ? "Saving…" : "Save"}
          </Button>
          {changed && <span className="text-xs text-muted-foreground">{changed}</span>}
        </div>
        <Status result={result} />
      </CardContent>
    </Card>
  );
}
