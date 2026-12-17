"use client";

import { Check, Copy, Send, X } from "lucide-react";
import { useState, useTransition } from "react";

import { EmailDot } from "@/components/lead-badges";
import { NativeSelect } from "@/components/native-select";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { EMAIL_STATUS_LABELS, type EmailStatus, LEAD_STATUSES, type LeadStatus, STATUS_LABELS } from "@/lib/labels";
import { DRAFT_MAX_WORDS, type EmailSender, SENDER_LABELS, SIGN_OFF, sendCheck, wordCount } from "@/lib/outreach";

import { cancelQueued } from "../actions";
import { type ActionResult, saveDraft, sendEmail, setStatus } from "./actions";

export type ReviewDraft = {
  id: string;
  channel: string;
  status: string;
  subject: string;
  body: string; // editable text, sign-off removed
  aiBody: string; // the agent's original, sign-off removed
  edited: boolean;
  editable: boolean;
  sent: { at: string; via: EmailSender | null; to: string | null; unconfirmed: boolean } | null;
  /** When the send queue will send it (Karachi time), if queued. */
  queued: string | null;
};

/** For email drafts: the sender chosen on the Settings page, and who it would
 * go from and to. `notReady` says why the sender can't send yet. */
export type SendSetup = {
  provider: EmailSender;
  from: string | null;
  sequenceName: string | null;
  notReady: string | null;
  to: { name: string | null; email: string; status: EmailStatus } | null;
};

/** Approve / reject / status, plus the draft editor. They share state so
 * approving with unsaved edits saves them first. */
export function LeadReview({
  leadId,
  status,
  draft,
  send,
}: {
  leadId: string;
  status: LeadStatus;
  draft: ReviewDraft | null;
  send: SendSetup | null;
}) {
  const [subject, setSubject] = useState(draft?.subject ?? "");
  const [body, setBody] = useState(draft?.body ?? "");
  const [result, setResult] = useState<ActionResult | null>(null);
  const [copied, setCopied] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [sentNow, setSentNow] = useState(false);
  const [pending, startTransition] = useTransition();

  // Compared trimmed: that is how a draft is saved.
  const dirty = Boolean(draft) && (subject.trim() !== draft?.subject || body.trim() !== draft?.body);
  const edits = draft && dirty ? { outreachId: draft.id, subject, body } : undefined;
  const words = wordCount(body);

  const act = (work: () => Promise<ActionResult>) =>
    startTransition(async () => {
      setResult(null);
      setSentNow(false);
      setResult(await work());
    });

  // Send: approved email drafts only, always after a confirm step.
  const sendable = Boolean(draft && send && draft.status === "approved" && draft.channel === "email");
  const check = sendCheck(send?.to ? { email: send.to.email, email_status: send.to.status } : null);
  const apollo = send?.provider === "apollo";
  const sendVerb = apollo ? "Add to sequence" : "Send";
  const sendDisabledReason = send?.notReady
    ? send.notReady
    : check?.kind === "blocked"
      ? check.reason
      : !subject.trim()
        ? "Add a subject first."
        : null;

  function doSend(sendAnyway: boolean) {
    if (!draft) return;
    startTransition(async () => {
      setResult(null);
      const outcome = await sendEmail(leadId, draft.id, { edits, sendAnyway });
      setResult(outcome);
      setSentNow(outcome.ok);
      if (outcome.ok) setConfirming(false);
    });
  }

  async function copy() {
    const text = `${subject ? `Subject: ${subject}\n\n` : ""}${body.trim()}\n\n${SIGN_OFF}`;
    await navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Review</CardTitle>
        <CardDescription>
          Approving marks the lead and its draft as ready. Emails are sent only when you press Send and confirm.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        <div className="flex flex-wrap items-end gap-2">
          {status !== "approved" && (
            <Button disabled={pending} onClick={() => act(() => setStatus(leadId, "approved", edits))}>
              <Check /> {edits ? "Save & approve" : "Approve"}
            </Button>
          )}
          {status !== "rejected" && (
            <Button variant="outline" disabled={pending} onClick={() => act(() => setStatus(leadId, "rejected"))}>
              <X /> Reject
            </Button>
          )}
          <label className="ml-auto flex flex-col gap-1 text-xs text-muted-foreground">
            Status
            <NativeSelect
              value={status}
              disabled={pending}
              onChange={(e) => act(() => setStatus(leadId, e.target.value as LeadStatus))}
            >
              {LEAD_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {STATUS_LABELS[s]}
                </option>
              ))}
            </NativeSelect>
          </label>
        </div>

        {draft ? (
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-2 text-sm">
              <span className="font-medium">
                Draft · {draft.channel.replace("_", " ")} · {draft.status}
                {draft.edited && <span className="font-normal text-muted-foreground"> · edited</span>}
              </span>
              <div className="flex gap-1">
                <Button variant="ghost" size="sm" onClick={copy}>
                  <Copy /> {copied ? "Copied" : "Copy"}
                </Button>
                {sendable && !confirming && (
                  <Button
                    size="sm"
                    disabled={pending || Boolean(sendDisabledReason)}
                    title={sendDisabledReason ?? undefined}
                    onClick={() => {
                      setResult(null);
                      setConfirming(true);
                    }}
                  >
                    <Send /> {dirty ? `Save & ${sendVerb.toLowerCase()}` : sendVerb}
                  </Button>
                )}
              </div>
            </div>
            {sendable && sendDisabledReason && (
              <p className="text-xs text-muted-foreground">Can&apos;t send: {sendDisabledReason}</p>
            )}
            {draft.queued && draft.status === "approved" && (
              <p className="flex flex-wrap items-center gap-2 text-sm">
                <span>
                  In the send queue for {draft.queued}. Edits saved before then go out; Send sends it now instead.
                </span>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={pending}
                  onClick={() =>
                    act(async () => {
                      const res = await cancelQueued([draft.id]);
                      return { ok: !res.error, error: res.error };
                    })
                  }
                >
                  Remove from queue
                </Button>
              </p>
            )}
            {draft.sent && (
              <p className={draft.sent.unconfirmed ? "text-sm text-destructive" : "text-sm text-muted-foreground"}>
                {draft.sent.via === "apollo" ? "Added to the Apollo sequence" : "Sent"} {draft.sent.at}
                {draft.sent.via === "gmail" && " via Gmail"}
                {draft.sent.to && ` · ${draft.sent.to}`}
                {draft.sent.unconfirmed &&
                  (draft.sent.via === "apollo"
                    ? " · not confirmed by Apollo: check the sequence in Apollo before trying again"
                    : " · not confirmed by Gmail: check the Sent folder before sending again")}
              </p>
            )}
            {confirming && send?.to && send.from && (
              <div role="alertdialog" aria-label={`${sendVerb}?`} className="space-y-3 rounded-md border p-3 text-sm">
                <p className="font-medium">
                  {apollo ? "Add this contact to the Apollo sequence?" : "Send this email now?"}
                </p>
                <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
                  <dt className="text-muted-foreground">Via</dt>
                  <dd className="min-w-0 break-words">
                    {apollo
                      ? `Apollo sequence "${send.sequenceName}": step 1 goes on the sequence's schedule, then its follow-ups until a reply`
                      : `${SENDER_LABELS.gmail}, sends now`}
                  </dd>
                  <dt className="text-muted-foreground">From</dt>
                  <dd className="min-w-0 break-words">{send.from}</dd>
                  <dt className="text-muted-foreground">To</dt>
                  <dd className="flex min-w-0 items-center gap-1.5 break-all">
                    <EmailDot status={send.to.status} />
                    {send.to.name ? `${send.to.name} <${send.to.email}>` : send.to.email}
                    <span className="text-xs text-muted-foreground">{EMAIL_STATUS_LABELS[send.to.status]}</span>
                  </dd>
                  <dt className="text-muted-foreground">Subject</dt>
                  <dd className="min-w-0 break-words">{subject.trim()}</dd>
                </dl>
                <p className="text-xs text-muted-foreground">
                  {dirty && "Your edits are saved first. "}The sign-off with the opt-out line is added.
                </p>
                {check?.kind === "confirm" && <p className="text-destructive">{check.reason}</p>}
                <div className="flex gap-2">
                  {check?.kind === "confirm" ? (
                    <Button variant="destructive" disabled={pending} onClick={() => doSend(true)}>
                      <Send /> {apollo ? "Add anyway" : "Send anyway"}
                    </Button>
                  ) : (
                    <Button disabled={pending} onClick={() => doSend(false)}>
                      <Send /> {pending ? (apollo ? "Adding…" : "Sending…") : apollo ? "Add to sequence" : "Send now"}
                    </Button>
                  )}
                  <Button variant="ghost" disabled={pending} onClick={() => setConfirming(false)}>
                    Cancel
                  </Button>
                </div>
              </div>
            )}
            <div className="space-y-2">
              <Label htmlFor="subject">Subject</Label>
              <Input
                id="subject"
                value={subject}
                disabled={!draft.editable}
                onChange={(e) => setSubject(e.target.value)}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="body">Message</Label>
              <Textarea
                id="body"
                value={body}
                rows={10}
                disabled={!draft.editable}
                onChange={(e) => setBody(e.target.value)}
              />
              <p className="whitespace-pre-line rounded-md bg-muted px-3 py-2 text-sm text-muted-foreground">{SIGN_OFF}</p>
              <p className={words > DRAFT_MAX_WORDS ? "text-xs text-destructive" : "text-xs text-muted-foreground"}>
                {words} words{words > DRAFT_MAX_WORDS ? ` (over ${DRAFT_MAX_WORDS}; keep first emails short)` : ""} · the
                sign-off with the opt-out line is always added
              </p>
            </div>
            {draft.editable && (
              <div className="flex gap-2">
                <Button
                  variant="secondary"
                  disabled={!dirty || pending}
                  onClick={() => act(() => saveDraft(leadId, { outreachId: draft.id, subject, body }))}
                >
                  Save draft
                </Button>
                {dirty && (
                  <Button
                    variant="ghost"
                    disabled={pending}
                    onClick={() => {
                      setSubject(draft.subject);
                      setBody(draft.body);
                    }}
                  >
                    Discard changes
                  </Button>
                )}
              </div>
            )}
            {draft.edited && (
              <details className="text-sm">
                <summary className="cursor-pointer text-muted-foreground">Original AI draft</summary>
                <p className="mt-2 whitespace-pre-line text-muted-foreground">{draft.aiBody}</p>
              </details>
            )}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">No draft: the AI scored this lead as a reject.</p>
        )}

        {result && (
          <p role="status" className={result.ok ? "text-sm text-muted-foreground" : "text-sm text-destructive"}>
            {result.ok ? (sentNow ? (apollo ? "Added to the sequence." : "Sent.") : "Saved.") : result.error}
          </p>
        )}
      </CardContent>
    </Card>
  );
}
