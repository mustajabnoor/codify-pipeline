"use server";

import { refresh } from "next/cache";

import { apolloKey, ensureFields, listEmailAccounts, listSequences } from "@/lib/apollo";
import { requireMember } from "@/lib/auth";
import type { Json } from "@/lib/database.types";
import type { EmailSender } from "@/lib/outreach";
import { APOLLO_COMPANIES, APOLLO_CONTACTS, parseLimit, QUEUE_GAP } from "@/lib/settings";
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

function isObject(value: Json): value is { [key: string]: Json | undefined } {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Apollo's daily limits: new companies per day for the database search
 * (source_configs database_search config.apollo_enrich_per_run) and contact
 * lookups per source run (app_settings.apollo_contact_lookups_per_run). Both
 * apply from the next agent run.
 */
export async function saveApolloLimits(input: { companiesPerDay: string; contactLookups: string }): Promise<SaveResult> {
  const { email } = await requireMember();
  const companies = parseLimit(input.companiesPerDay, APOLLO_COMPANIES, "New companies per day");
  if (!companies.ok) return { ok: false, error: companies.error };
  const contacts = parseLimit(input.contactLookups, APOLLO_CONTACTS, "Contact lookups per run");
  if (!contacts.ok) return { ok: false, error: contacts.error };

  const supabase = await createClient();
  const { data: row, error: readError } = await supabase
    .from("source_configs")
    .select("id, config")
    .eq("source", "database_search")
    .eq("name", "default")
    .maybeSingle();
  if (readError) return { ok: false, error: `Could not read the database search settings: ${readError.message}` };
  if (!row) return { ok: false, error: "The database search has no settings row: apply the latest migrations." };
  const config = isObject(row.config) ? row.config : {};
  const { error: configError } = await supabase
    .from("source_configs")
    .update({ config: { ...config, apollo_enrich_per_run: companies.value } })
    .eq("id", row.id);
  if (configError) return { ok: false, error: `Could not save new companies per day: ${configError.message}` };

  const { data, error } = await supabase
    .from("app_settings")
    .update({ apollo_contact_lookups_per_run: contacts.value, updated_by: email })
    .eq("id", true)
    .select("id");
  if (error) {
    return {
      ok: false,
      error: `Saved new companies per day, but not contact lookups per run: ${error.message}`,
    };
  }
  if (!data.length) return { ok: false, error: "Settings row missing; apply the latest migration." };
  refresh();
  return { ok: true, message: "Saved. Applies from the next run." };
}

/** Minutes between queued emails (app_settings.queue_gap_minutes). Applies to
 * batches queued from now on; emails already queued keep their times. */
export async function saveQueueGap(minutes: string): Promise<SaveResult> {
  const { email } = await requireMember();
  const gap = parseLimit(minutes, QUEUE_GAP, "Minutes between emails");
  if (!gap.ok) return { ok: false, error: gap.error };
  const supabase = await createClient();
  const { data, error } = await supabase
    .from("app_settings")
    .update({ queue_gap_minutes: gap.value, updated_by: email })
    .eq("id", true)
    .select("id");
  if (error) return { ok: false, error: `Could not save: ${error.message}` };
  if (!data.length) return { ok: false, error: "Settings row missing; apply the latest migration." };
  refresh();
  return { ok: true, message: "Saved. Applies to emails queued from now on." };
}
