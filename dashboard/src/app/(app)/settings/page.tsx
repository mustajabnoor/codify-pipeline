import type { Metadata } from "next";
import { Suspense } from "react";

import {
  type ApolloAccount,
  apolloKey,
  type ApolloSequence,
  BODY_FIELD,
  ensureFields,
  listEmailAccounts,
  listSequences,
  SUBJECT_FIELD,
} from "@/lib/apollo";
import { requireMember } from "@/lib/auth";
import { gmailConfig } from "@/lib/gmail";
import { formatDateTime } from "@/lib/labels";
import { createClient } from "@/lib/supabase/server";

import { SendingForm } from "./sending-form";

export const metadata: Metadata = { title: "Settings" };

export default function SettingsPage() {
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">Settings</h1>
        <p className="text-sm text-muted-foreground">How the Send button on a lead sends its approved email.</p>
      </div>
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading settings…</p>}>
        <Sending />
      </Suspense>
    </div>
  );
}

export type ApolloState =
  | { status: "no_key" }
  | { status: "error"; error: string }
  | { status: "ok"; sequences: ApolloSequence[]; accounts: ApolloAccount[]; fieldsReady: boolean };

async function loadApollo(): Promise<ApolloState> {
  const key = apolloKey();
  if (!key) return { status: "no_key" };
  try {
    const [sequences, accounts, fields] = await Promise.all([
      listSequences(key),
      listEmailAccounts(key),
      ensureFields(key, false),
    ]);
    return { status: "ok", sequences, accounts, fieldsReady: fields !== null };
  } catch (error) {
    return { status: "error", error: error instanceof Error ? error.message : "Apollo failed." };
  }
}

async function Sending() {
  await requireMember();
  const supabase = await createClient();
  const [{ data: settings, error }, apollo] = await Promise.all([
    supabase
      .from("app_settings")
      .select(
        "email_sender, apollo_sequence_id, apollo_sequence_name, apollo_email_account_id, apollo_email_account, updated_by, updated_at",
      )
      .maybeSingle(),
    loadApollo(),
  ]);
  if (error) throw new Error(`Could not load settings: ${error.message}`);
  if (!settings) return <p className="text-sm text-destructive">Settings row missing: apply the latest migration.</p>;
  const gmail = gmailConfig();

  return (
    <SendingForm
      current={{
        sender: settings.email_sender === "apollo" ? "apollo" : "gmail",
        sequenceId: settings.apollo_sequence_id,
        sequenceName: settings.apollo_sequence_name,
        emailAccountId: settings.apollo_email_account_id,
        emailAccount: settings.apollo_email_account,
      }}
      gmailFrom={gmail ? `${gmail.senderName} <${gmail.sender}>` : null}
      apollo={apollo}
      fieldNames={{ subject: SUBJECT_FIELD, body: BODY_FIELD }}
      changed={
        settings.updated_by ? `Last changed by ${settings.updated_by}, ${formatDateTime(settings.updated_at)}` : null
      }
    />
  );
}
