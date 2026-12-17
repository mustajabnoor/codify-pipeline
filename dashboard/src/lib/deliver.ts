import "server-only";

import { addToSequence, ensureFields, upsertContact } from "@/lib/apollo";
import { buildMessage, sendGmail } from "@/lib/gmail";
import { withSignOff } from "@/lib/outreach";
import type { ReadySender } from "@/lib/sender";

/**
 * Sending one approved email through the chosen sender, shared by the Send
 * button (sendEmail) and the send queue (/api/send-queue), so both send the
 * same way. Claiming the draft (approved -> sent) and recording the result
 * stay with the callers.
 */
export type OutgoingEmail = {
  to: string;
  subject: string;
  /** The draft without the sign-off; it is added here. */
  body: string;
  contactName: string | null;
  contactRole: string | null;
  company: string;
  website: string | null;
};

export type ProviderIds = {
  provider_message_id?: string;
  provider_thread_id?: string;
  provider_contact_id?: string;
};

/** The From the email is recorded with. */
export function sentFrom(sender: ReadySender): string {
  return sender.kind === "gmail" ? sender.gmail.sender : sender.from;
}

/** Where to look when a send may have gone without the provider confirming. */
export function whereToCheck(sender: ReadySender): string {
  return sender.kind === "gmail" ? `the Sent folder of ${sender.gmail.sender}` : "the sequence in Apollo";
}

/**
 * Apollo only: create or update the contact with the draft in its two custom
 * fields. This sends nothing (enrolling it in the sequence does), so callers
 * may run it before claiming the draft. Returns the Apollo contact id.
 */
export async function prepareApollo(sender: ReadySender, email: OutgoingEmail): Promise<string | null> {
  if (sender.kind !== "apollo") return null;
  const fields = await ensureFields(sender.key);
  return upsertContact(sender.key, fields!, {
    email: email.to,
    fullName: email.contactName,
    title: email.contactRole,
    company: email.company,
    website: email.website,
    subject: email.subject,
    body: withSignOff(email.body),
  });
}

/** Send it (Gmail) or enroll the contact (Apollo). Throws SendError. */
export async function deliver(
  sender: ReadySender,
  email: OutgoingEmail,
  apolloContactId: string | null,
): Promise<ProviderIds> {
  if (sender.kind === "gmail") {
    const raw = buildMessage({
      fromName: sender.gmail.senderName,
      from: sender.gmail.sender,
      to: email.to,
      subject: email.subject,
      body: withSignOff(email.body),
    });
    const sent = await sendGmail(sender.gmail, raw);
    return { provider_message_id: sent.id, provider_thread_id: sent.threadId };
  }
  await addToSequence(sender.key, sender.sequenceId, apolloContactId!, sender.emailAccountId);
  return { provider_contact_id: apolloContactId! };
}

/** The timeline entry for a send that went through. */
export function sentActivity(sender: ReadySender, to: string): { type: "email_sent" | "email_sequenced"; note: string } {
  if (sender.kind === "gmail") {
    return { type: "email_sent", note: `Sent via Gmail from ${sender.gmail.sender} to ${to}` };
  }
  return {
    type: "email_sequenced",
    note: `Added ${to} to Apollo sequence "${sender.sequenceName}" (from ${sender.from}); Apollo sends step 1 on the sequence's schedule`,
  };
}
