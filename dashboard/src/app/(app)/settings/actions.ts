"use server";

import { refresh } from "next/cache";

import { apolloKey, ensureFields, listEmailAccounts, listSequences } from "@/lib/apollo";
import { requireMember } from "@/lib/auth";
import type { EmailSender } from "@/lib/outreach";
import { createClient } from "@/lib/supabase/server";

export type SaveResult = { ok: boolean; error?: string; message?: string };

/**
 * Choose the Send button's sender. Apollo needs a sequence and a mailbox that
 * still exist in Apollo; saving also creates the two custom fields the
 * sequence template uses, the first time. Applies to the next Send.
 */
export async function saveSending(choice: {
  sender: EmailSender;
  sequenceId?: string;
  emailAccountId?: string;
}): Promise<SaveResult> {
  const { email } = await requireMember();
  const supabase = await createClient();
  let update: {
    email_sender: EmailSender;
    apollo_sequence_id?: string;
    apollo_sequence_name?: string;
    apollo_email_account_id?: string;
    apollo_email_account?: string;
  };
  let message: string | undefined;

  if (choice.sender === "gmail") {
    update = { email_sender: "gmail" };
  } else if (choice.sender === "apollo") {
    const key = apolloKey();
    if (!key) return { ok: false, error: "Apollo isn't set up: add APOLLO_API_KEY in Vercel." };
    if (!choice.sequenceId || !choice.emailAccountId) {
      return { ok: false, error: "Choose a sequence and a mailbox." };
    }
    try {
      const [sequences, accounts, before] = await Promise.all([
        listSequences(key),
        listEmailAccounts(key),
        ensureFields(key, false),
      ]);
      const sequence = sequences.find((s) => s.id === choice.sequenceId);
      const account = accounts.find((a) => a.id === choice.emailAccountId);
      if (!sequence) return { ok: false, error: "That sequence is no longer in Apollo: reload the page." };
      if (!account) return { ok: false, error: "That mailbox is no longer active in Apollo: reload the page." };
      if (!before) {
        await ensureFields(key);
        message =
          'Created the "Codify subject" and "Codify body" contact fields in Apollo: add them to step 1 of the sequence.';
      }
      update = {
        email_sender: "apollo",
        apollo_sequence_id: sequence.id,
        apollo_sequence_name: sequence.name,
        apollo_email_account_id: account.id,
        apollo_email_account: account.email,
      };
    } catch (error) {
      return { ok: false, error: error instanceof Error ? error.message : "Apollo failed." };
    }
  } else {
    return { ok: false, error: "Unknown sender." };
  }

  const { data, error } = await supabase
    .from("app_settings")
    .update({ ...update, updated_by: email })
    .eq("id", true)
    .select("email_sender");
  if (error) return { ok: false, error: `Could not save: ${error.message}` };
  if (!data.length) return { ok: false, error: "Settings row missing; apply the latest migration." };
  refresh();
  return { ok: true, message };
}
