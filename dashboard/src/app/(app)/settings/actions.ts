"use server";

import { refresh } from "next/cache";

import { requireMember } from "@/lib/auth";
import { cleanKeyValue, KEY_NAMES } from "@/lib/integrations";
import { createClient } from "@/lib/supabase/server";

export type KeyResult = { ok: boolean; error?: string };
export type RevealResult = KeyResult & { value?: string };

const UNKNOWN = { ok: false, error: "Unknown key." } as const;

/** Save or replace an API key. The value goes into Supabase Vault through
 * public.set_integration_key; only its last 4 characters are kept readable. */
export async function saveKey(key: string, value: string): Promise<KeyResult> {
  await requireMember();
  if (!KEY_NAMES.has(key)) return UNKNOWN;
  const cleaned = cleanKeyValue(value);
  if ("error" in cleaned) return { ok: false, error: cleaned.error };
  const supabase = await createClient();
  const { error } = await supabase.rpc("set_integration_key", {
    p_key: key,
    p_value: cleaned.value,
  });
  if (error) return { ok: false, error: `Could not save: ${error.message}` };
  refresh();
  return { ok: true };
}

/** Remove a saved key: runs fall back to the GitHub Actions secret, if any. */
export async function removeKey(key: string): Promise<KeyResult> {
  await requireMember();
  if (!KEY_NAMES.has(key)) return UNKNOWN;
  const supabase = await createClient();
  const { error } = await supabase.rpc("clear_integration_key", { p_key: key });
  if (error) return { ok: false, error: `Could not remove: ${error.message}` };
  refresh();
  return { ok: true };
}

/** A saved key's value, fetched only when "Show" is pressed. */
export async function revealKey(key: string): Promise<RevealResult> {
  await requireMember();
  if (!KEY_NAMES.has(key)) return UNKNOWN;
  const supabase = await createClient();
  const { data, error } = await supabase.rpc("reveal_integration_key", {
    p_key: key,
  });
  if (error) return { ok: false, error: `Could not load the key: ${error.message}` };
  if (data === null) return { ok: false, error: "No key is saved." };
  return { ok: true, value: data };
}
