"use server";

import { refresh } from "next/cache";

import { requireMember } from "@/lib/auth";
import { type DncTarget, parseEntry, targetLabel } from "@/lib/dnc";
import { UUID } from "@/lib/leads/detail";
import { createClient } from "@/lib/supabase/server";

export type DncResult = { ok: boolean; error?: string; message?: string };

type Supabase = Awaited<ReturnType<typeof createClient>>;

const MAX_LOGGED_LEADS = 50;
const REASON_LIMIT = 200;

/**
 * Leads an entry applies to, for their timelines: a domain entry matches the
 * lead's domain and contacts at that domain; an email entry matches contacts
 * with that address. `leadId` (the lead the entry was added from) is always
 * included.
 */
async function matchingLeads(supabase: Supabase, target: DncTarget, leadId?: string): Promise<string[]> {
  const ids = new Set<string>(leadId ? [leadId] : []);
  const contacts = supabase.from("contacts").select("lead_id").limit(MAX_LOGGED_LEADS);
  if ("email" in target) {
    const { data, error } = await contacts.eq("email", target.email);
    if (error) throw new Error(`Saved, but finding its leads failed: ${error.message}`);
    data.forEach((c) => ids.add(c.lead_id));
  } else {
    const [leads, atDomain] = await Promise.all([
      supabase.from("leads").select("id").eq("domain", target.domain).limit(MAX_LOGGED_LEADS),
      // The domain is a plain hostname (parseEntry), so it holds no wildcard.
      contacts.ilike("email", `%@${target.domain}`),
    ]);
    if (leads.error || atDomain.error) {
      throw new Error(`Saved, but finding its leads failed: ${(leads.error ?? atDomain.error)!.message}`);
    }
    leads.data.forEach((l) => ids.add(l.id));
    atDomain.data.forEach((c) => ids.add(c.lead_id));
  }
  return [...ids].slice(0, MAX_LOGGED_LEADS);
}

async function logOnLeads(supabase: Supabase, leadIds: string[], actor: string, type: string, note: string) {
  if (!leadIds.length) return;
  const { error } = await supabase
    .from("activities")
    .insert(leadIds.map((lead_id) => ({ lead_id, type, note, actor })));
  if (error) throw new Error(`Saved, but the timeline entry failed: ${error.message}`);
}

/**
 * Put an address or a whole domain on do-not-contact. Already listed counts
 * as done. From lead detail, `leadId` makes sure that lead's timeline shows it.
 */
export async function addDoNotContact(input: { value: string; reason?: string; leadId?: string }): Promise<DncResult> {
  const { email: actor } = await requireMember();
  const parsed = parseEntry(input.value);
  if (!parsed.ok) return { ok: false, error: parsed.error };
  if (input.leadId !== undefined && !UUID.test(input.leadId)) return { ok: false, error: "Unknown lead." };
  const target = parsed.target;
  const label = targetLabel(target);
  const reason = input.reason?.trim().slice(0, REASON_LIMIT) || null;
  const supabase = await createClient();

  const { error } = await supabase.from("do_not_contact").insert({ ...target, reason, added_by: actor });
  if (error?.code === "23505") {
    return { ok: true, message: `${label} is already on the list.` };
  }
  if (error) return { ok: false, error: `Could not add ${label}: ${error.message}` };

  try {
    const leads = await matchingLeads(supabase, target, input.leadId);
    const note = `Added ${label} to do-not-contact${reason ? ` (${reason})` : ""}`;
    await logOnLeads(supabase, leads, actor, "dnc_added", note);
  } catch (logError) {
    refresh();
    return { ok: true, message: logError instanceof Error ? logError.message : "Added; the timeline wasn't updated." };
  }
  refresh();
  return { ok: true, message: `Added ${label}.` };
}

/** Take an entry off the list: the agent and the Send button may contact it again. */
export async function removeDoNotContact(id: string): Promise<DncResult> {
  const { email: actor } = await requireMember();
  if (!UUID.test(id)) return { ok: false, error: "Unknown entry." };
  const supabase = await createClient();
  const { data, error } = await supabase.from("do_not_contact").delete().eq("id", id).select("email, domain, reason");
  if (error) return { ok: false, error: `Could not remove it: ${error.message}` };
  const [entry] = data;
  if (!entry) return { ok: true, message: "Already removed." };

  // An entry may name both an address and a domain (rows added in the SQL editor).
  const targets: DncTarget[] = [
    ...(entry.email ? [{ email: entry.email }] : []),
    ...(entry.domain ? [{ domain: entry.domain }] : []),
  ];
  const label = targets.map(targetLabel).join(" / ");
  try {
    const leads = new Set<string>();
    for (const target of targets) (await matchingLeads(supabase, target)).forEach((l) => leads.add(l));
    await logOnLeads(supabase, [...leads], actor, "dnc_removed", `Removed ${label} from do-not-contact`);
  } catch (logError) {
    refresh();
    return {
      ok: true,
      message: logError instanceof Error ? logError.message : "Removed; the timeline wasn't updated.",
    };
  }
  refresh();
  return { ok: true, message: `Removed ${label}.` };
}
