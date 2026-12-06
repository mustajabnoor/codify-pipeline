import type { Metadata } from "next";
import { Suspense } from "react";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { requireMember } from "@/lib/auth";
import { KEY_SECTIONS } from "@/lib/integrations";
import { createClient } from "@/lib/supabase/server";

import { KeyRow, type SavedKey } from "./key-row";

export const metadata: Metadata = { title: "Settings" };

export default function SettingsPage() {
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">Settings</h1>
        <p className="text-sm text-muted-foreground">
          API keys and tokens for each source. Keys are stored encrypted in Supabase Vault and stay hidden until you
          press Show. A key saved here is used from the next run, in place of the GitHub Actions secret of the same
          name.
        </p>
      </div>
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading settings…</p>}>
        <Keys />
      </Suspense>
    </div>
  );
}

async function Keys() {
  await requireMember();
  const supabase = await createClient();
  const { data, error } = await supabase.from("integration_keys").select("key, is_set, hint, updated_by, updated_at");
  if (error) throw new Error(`Could not load API keys: ${error.message}`);
  const saved = new Map<string, SavedKey>(data.map((row) => [row.key, row]));

  return (
    <div className="grid gap-4 md:grid-cols-2">
      {KEY_SECTIONS.map((section) => (
        <Card key={section.id}>
          <CardHeader>
            <CardTitle>{section.title}</CardTitle>
            <CardDescription>{section.description}</CardDescription>
          </CardHeader>
          {section.fields.length > 0 && (
            <CardContent className="space-y-5">
              {section.fields.map((field) => (
                <KeyRow key={field.key} field={field} saved={saved.get(field.key) ?? null} />
              ))}
            </CardContent>
          )}
        </Card>
      ))}
    </div>
  );
}
