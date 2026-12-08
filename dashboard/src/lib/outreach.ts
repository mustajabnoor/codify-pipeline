import type { EmailStatus } from "@/lib/labels";

// Must match SIGN_OFF in agent/core/models.py (a test checks this). The agent
// appends it to every draft; it carries the opt-out line every draft must have
// (CLAUDE.md §11), so the editor keeps it fixed below the editable text.
export const SIGN_OFF = "— Mustajab, Codify Labs\n\nNot relevant? Reply 'no' and I won't follow up.";
export const DRAFT_MAX_WORDS = 100;

/** The editable part of a stored draft (the sign-off removed). */
export function draftBody(stored: string | null | undefined): string {
  const text = (stored ?? "").replace(/\r\n/g, "\n").trimEnd();
  return text.endsWith(SIGN_OFF) ? text.slice(0, -SIGN_OFF.length).trimEnd() : text;
}

/** What gets stored: the edited text plus the sign-off, exactly as the agent writes it. */
export function withSignOff(body: string): string {
  return `${body.replace(/\r\n/g, "\n").trim()}\n\n${SIGN_OFF}`;
}

export function wordCount(text: string): number {
  return text.trim() ? text.trim().split(/\s+/).length : 0;
}

export type Recipient = {
  id: string;
  full_name: string | null;
  email: string | null;
  email_status: EmailStatus;
  is_primary: boolean;
};

/** Who an email draft goes to: the contact the draft was written for if it
 * has an email, else the primary contact, else the first contact with one. */
export function pickRecipient<C extends Recipient>(contacts: C[], contactId: string | null): C | null {
  const withEmail = contacts.filter((c) => c.email?.trim());
  return (
    withEmail.find((c) => c.id === contactId) ?? withEmail.find((c) => c.is_primary) ?? withEmail[0] ?? null
  );
}

/** Why an email can't be sent to this contact yet: `blocked` can't be
 * overridden; `confirm` needs "Send anyway". Null when it can go. */
export type SendCheck = { kind: "blocked" | "confirm"; reason: string } | null;

export function sendCheck(recipient: Pick<Recipient, "email" | "email_status"> | null, sendAnyway = false): SendCheck {
  if (!recipient?.email?.trim()) return { kind: "blocked", reason: "No contact with an email address." };
  switch (recipient.email_status) {
    case "invalid":
      return { kind: "blocked", reason: "The verifier rejected this address." };
    case "risky":
      return sendAnyway ? null : { kind: "confirm", reason: "The verifier couldn't confirm this address (risky)." };
    case "unverified":
      return sendAnyway ? null : { kind: "confirm", reason: "This address hasn't been verified." };
    case "valid":
    case "catch_all":
      return null;
  }
}

// Strict on purpose: the address also goes into a PostgREST filter (the
// do-not-contact check) and an email header.
const SENDABLE = /^[\w.!#$%&'*+/=?^`{|}~-]+@[a-z0-9-]+(\.[a-z0-9-]+)+$/i;

/** A plain address we can send to: no display name, spaces, commas or line breaks. */
export function isSendableAddress(email: string): boolean {
  return SENDABLE.test(email);
}

/** The domain of an email address, lowercase. */
export function emailDomain(email: string): string {
  return email.trim().toLowerCase().split("@").pop() ?? "";
}

export type EmailSender = "gmail" | "apollo";

export const SENDER_LABELS: Record<EmailSender, string> = { gmail: "Gmail", apollo: "Apollo sequence" };

/** Whether the provider confirmed a sent draft: Gmail returns the message id,
 * Apollo the enrolled contact. A claimed draft without it may or may not have
 * gone out (see sendEmail). */
export function sendConfirmed(row: {
  sent_via: string | null;
  provider_message_id: string | null;
  provider_contact_id: string | null;
}): boolean {
  if (row.sent_via === "apollo") return row.provider_contact_id !== null;
  if (row.sent_via === "gmail") return row.provider_message_id !== null;
  return true; // sent outside the dashboard
}
