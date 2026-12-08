"use client";

import { useState, useTransition } from "react";

import { NativeSelect } from "@/components/native-select";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { EmailSender } from "@/lib/outreach";

import { saveSending, type SaveResult } from "./actions";
import type { ApolloState } from "./page";

type Current = {
  sender: EmailSender;
  sequenceId: string | null;
  sequenceName: string | null;
  emailAccountId: string | null;
  emailAccount: string | null;
};

export function SendingForm({
  current,
  gmailFrom,
  apollo,
  fieldNames,
  changed,
}: {
  current: Current;
  gmailFrom: string | null;
  apollo: ApolloState;
  fieldNames: { subject: string; body: string };
  changed: string | null;
}) {
  const [sender, setSender] = useState<EmailSender>(current.sender);
  const [sequenceId, setSequenceId] = useState(current.sequenceId ?? "");
  const [accountId, setAccountId] = useState(current.emailAccountId ?? "");
  const [result, setResult] = useState<SaveResult | null>(null);
  const [pending, startTransition] = useTransition();

  const sequences = apollo.status === "ok" ? apollo.sequences : [];
  const accounts = apollo.status === "ok" ? apollo.accounts : [];
  const dirty =
    sender !== current.sender ||
    (sender === "apollo" &&
      (sequenceId !== (current.sequenceId ?? "") || accountId !== (current.emailAccountId ?? "")));
  const chosen = sequences.find((s) => s.id === sequenceId);

  function save() {
    startTransition(async () => {
      setResult(null);
      setResult(await saveSending({ sender, sequenceId, emailAccountId: accountId }));
    });
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Sending</CardTitle>
        <CardDescription>
          Applies to the next Send. Nothing is ever sent without a click on an approved draft.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5 text-sm">
        <fieldset className="space-y-3">
          <legend className="sr-only">Sender</legend>
          <label className="flex items-start gap-3">
            <input
              type="radio"
              name="sender"
              className="mt-1"
              checked={sender === "gmail"}
              onChange={() => setSender("gmail")}
            />
            <span className="space-y-0.5">
              <span className="block font-medium">Gmail</span>
              <span className="block text-muted-foreground">
                Sends the email at once{gmailFrom ? ` from ${gmailFrom}` : ""}. Follow-ups are up to you.
              </span>
              {!gmailFrom && (
                <span className="block text-destructive">Not set up: add the GMAIL_* settings in Vercel.</span>
              )}
            </span>
          </label>
          <label className="flex items-start gap-3">
            <input
              type="radio"
              name="sender"
              className="mt-1"
              checked={sender === "apollo"}
              onChange={() => setSender("apollo")}
            />
            <span className="space-y-0.5">
              <span className="block font-medium">Apollo sequence</span>
              <span className="block text-muted-foreground">
                Adds the contact, with the approved subject and body, to a sequence. Apollo sends step 1 on the
                sequence&apos;s schedule, then its follow-ups until the contact replies or you remove them in Apollo.
              </span>
              {apollo.status === "no_key" && (
                <span className="block text-destructive">Not set up: add APOLLO_API_KEY in Vercel.</span>
              )}
              {apollo.status === "error" && <span className="block text-destructive">{apollo.error}</span>}
            </span>
          </label>
        </fieldset>

        {sender === "apollo" && apollo.status === "ok" && (
          <div className="space-y-4 rounded-md border p-3">
            <label className="flex flex-col gap-1">
              <span className="font-medium">Sequence</span>
              <NativeSelect value={sequenceId} onChange={(e) => setSequenceId(e.target.value)}>
                <option value="">Choose a sequence…</option>
                {sequences.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} · {s.steps} step{s.steps === 1 ? "" : "s"}
                    {s.active ? "" : " · paused"}
                  </option>
                ))}
              </NativeSelect>
              {chosen && !chosen.active && (
                <span className="text-xs text-destructive">
                  This sequence is paused in Apollo: contacts wait until it&apos;s active.
                </span>
              )}
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-medium">Send from</span>
              <NativeSelect value={accountId} onChange={(e) => setAccountId(e.target.value)}>
                <option value="">Choose a mailbox…</option>
                {accounts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.email}
                  </option>
                ))}
              </NativeSelect>
            </label>
            <div className="space-y-1 text-muted-foreground">
              <p>
                Step 1 of the sequence must be an automatic email whose subject is the{" "}
                <strong>{fieldNames.subject}</strong> variable and whose body is the <strong>{fieldNames.body}</strong>{" "}
                variable (in the template, click {"{ }"} → Custom fields). Leave Apollo&apos;s signature off: the body
                already ends with the sign-off and the opt-out line.
              </p>
              <p>
                {apollo.fieldsReady
                  ? "Both custom fields exist in Apollo."
                  : "The two custom fields don't exist in Apollo yet: saving creates them."}
              </p>
            </div>
          </div>
        )}

        <div className="flex items-center gap-3">
          <Button
            disabled={
              pending || !dirty || (sender === "apollo" && (apollo.status !== "ok" || !sequenceId || !accountId))
            }
            onClick={save}
          >
            {pending ? "Saving…" : "Save"}
          </Button>
          {changed && <span className="text-xs text-muted-foreground">{changed}</span>}
        </div>
        {result && (
          <p role="status" className={result.ok ? "text-muted-foreground" : "text-destructive"}>
            {result.ok ? (result.message ?? "Saved.") : result.error}
          </p>
        )}
      </CardContent>
    </Card>
  );
}
