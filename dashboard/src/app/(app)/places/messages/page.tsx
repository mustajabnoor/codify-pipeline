import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { requireMember } from "@/lib/auth";
import { createClient } from "@/lib/supabase/server";
import type { Template } from "@/lib/whatsapp";

import { TemplatesForm } from "./templates-form";

export const metadata: Metadata = { title: "WhatsApp message templates" };

export default function MessagesPage() {
  return (
    <div className="space-y-4">
      <div className="space-y-1">
        <p className="text-sm">
          <Link href="/places" className="underline">
            Local businesses
          </Link>{" "}
          / WhatsApp message templates
        </p>
        <h1 className="text-xl font-semibold">WhatsApp message templates</h1>
        <p className="text-sm text-muted-foreground">
          &ldquo;Message on WhatsApp&rdquo; opens WhatsApp with one of these typed in, and you press Send. Nothing is
          sent from the dashboard. Use {"{name}"} for the business&apos;s name on Google Maps, {"{city}"} and{" "}
          {"{type}"}. A business type without its own message uses the one for any type. Keep the opt-out line.
        </p>
      </div>
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading templates…</p>}>
        <Templates />
      </Suspense>
    </div>
  );
}

async function Templates() {
  await requireMember();
  const supabase = await createClient();
  const [templates, config] = await Promise.all([
    supabase.from("whatsapp_templates").select("kind, category, language, body"),
    supabase.from("source_configs").select("config").eq("source", "google_maps").maybeSingle(),
  ]);
  if (templates.error) throw new Error(`Could not load templates: ${templates.error.message}`);
  const categories = ((config.data?.config ?? {}) as { categories?: string[] }).categories ?? [];
  return <TemplatesForm templates={templates.data as Template[]} categories={categories} />;
}
