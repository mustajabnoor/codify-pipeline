"use server";

import { refresh } from "next/cache";

import { requireMember } from "@/lib/auth";
import { createClient } from "@/lib/supabase/server";
import { ANY_CATEGORY, LANGUAGES, TEMPLATE_KINDS, TEMPLATE_LIMIT, type Language, type TemplateKind } from "@/lib/whatsapp";

export type TemplateResult = { ok: boolean; error?: string };
export type TemplateBodies = Partial<Record<`${TemplateKind}:${Language}`, string>>;

/** Save one business type's WhatsApp templates; an empty one falls back to the template for any type. */
export async function saveTemplates(category: string, bodies: TemplateBodies): Promise<TemplateResult> {
  const { email } = await requireMember();
  const supabase = await createClient();
  if (category !== ANY_CATEGORY) {
    const { data } = await supabase.from("source_configs").select("config").eq("source", "google_maps").maybeSingle();
    const categories = ((data?.config ?? {}) as { categories?: string[] }).categories ?? [];
    if (!categories.includes(category)) return { ok: false, error: "Unknown business type." };
  }

  const upserts: { kind: TemplateKind; category: string; language: Language; body: string; updated_by: string }[] = [];
  const removals: { kind: TemplateKind; language: Language }[] = [];
  for (const kind of TEMPLATE_KINDS) {
    for (const language of LANGUAGES) {
      const body = (bodies[`${kind}:${language}`] ?? "").trim();
      if (body.length > TEMPLATE_LIMIT) return { ok: false, error: `Keep each message under ${TEMPLATE_LIMIT} characters.` };
      if (body) upserts.push({ kind, category, language, body, updated_by: email });
      else if (category === ANY_CATEGORY) return { ok: false, error: "The messages for any type can't be empty." };
      else removals.push({ kind, language });
    }
  }

  if (upserts.length) {
    const { error } = await supabase.from("whatsapp_templates").upsert(upserts);
    if (error) return { ok: false, error: `Could not save: ${error.message}` };
  }
  for (const { kind, language } of removals) {
    const { error } = await supabase
      .from("whatsapp_templates")
      .delete()
      .eq("kind", kind)
      .eq("category", category)
      .eq("language", language);
    if (error) return { ok: false, error: `Could not save: ${error.message}` };
  }
  refresh();
  return { ok: true };
}
