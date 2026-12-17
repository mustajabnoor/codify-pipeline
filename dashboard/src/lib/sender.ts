import "server-only";

import type { SupabaseClient } from "@supabase/supabase-js";

import { apolloKey } from "@/lib/apollo";
import type { Database } from "@/lib/database.types";
import { gmailConfig, type GmailConfig } from "@/lib/gmail";
import type { EmailSender } from "@/lib/outreach";

/** The sender chosen on the Settings page, and whether it can send. */
export type Sender =
  | { kind: "gmail"; ready: true; from: string; gmail: GmailConfig }
  | {
      kind: "apollo";
      ready: true;
      from: string;
      key: string;
      sequenceId: string;
      sequenceName: string;
      emailAccountId: string;
    }
  | { kind: EmailSender; ready: false; reason: string };

export type ReadySender = Extract<Sender, { ready: true }>;

export type SenderSettings = Pick<
  Database["public"]["Tables"]["app_settings"]["Row"],
  "email_sender" | "apollo_sequence_id" | "apollo_sequence_name" | "apollo_email_account_id" | "apollo_email_account"
>;

export async function getSender(supabase: SupabaseClient<Database>): Promise<Sender> {
  const { data, error } = await supabase
    .from("app_settings")
    .select("email_sender, apollo_sequence_id, apollo_sequence_name, apollo_email_account_id, apollo_email_account")
    .maybeSingle();
  if (error) throw new Error(`Could not read the sending settings: ${error.message}`);
  if (!data) return { kind: "gmail", ready: false, reason: "Settings row missing: apply the latest migration." };
  return senderFromSettings(data);
}

/** The sender for these settings, with its keys from the environment. Also
 * used by the send queue, which gets the settings from the database. */
export function senderFromSettings(data: SenderSettings): Sender {
  if (data.email_sender === "apollo") {
    const key = apolloKey();
    if (!key) return { kind: "apollo", ready: false, reason: "Apollo isn't set up: add APOLLO_API_KEY in Vercel." };
    if (!data.apollo_sequence_id || !data.apollo_email_account_id) {
      return { kind: "apollo", ready: false, reason: "Choose the Apollo sequence and mailbox on the Settings page." };
    }
    return {
      kind: "apollo",
      ready: true,
      key,
      sequenceId: data.apollo_sequence_id,
      sequenceName: data.apollo_sequence_name ?? "the chosen sequence",
      emailAccountId: data.apollo_email_account_id,
      from: data.apollo_email_account ?? "the chosen Apollo mailbox",
    };
  }
  const gmail = gmailConfig();
  if (!gmail) return { kind: "gmail", ready: false, reason: "Gmail isn't set up: add the GMAIL_* settings in Vercel." };
  return { kind: "gmail", ready: true, gmail, from: `${gmail.senderName} <${gmail.sender}>` };
}

/**
 * For pages: the sender, or a not-ready sender with the reason when the
 * settings can't be read (e.g. a migration that isn't applied yet), so the
 * page still opens and only the Send button is off. sendEmail keeps using
 * getSender, which throws.
 */
export async function senderForPage(supabase: SupabaseClient<Database>): Promise<Sender> {
  try {
    return await getSender(supabase);
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    console.error(message);
    return { kind: "gmail", ready: false, reason: `Sending is off: ${message}. Apply the latest database migrations.` };
  }
}
