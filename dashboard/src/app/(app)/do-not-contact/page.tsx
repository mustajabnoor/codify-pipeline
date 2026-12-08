import type { Metadata } from "next";
import Form from "next/form";
import Link from "next/link";
import { Suspense } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { requireMember } from "@/lib/auth";
import { cleanSearch } from "@/lib/leads/filters";
import { createClient } from "@/lib/supabase/server";

import { DncForm } from "./dnc-form";
import { type DncEntry, DncList } from "./dnc-list";

export const metadata: Metadata = { title: "Do not contact" };

const LIMIT = 500;

export default function DoNotContactPage({ searchParams }: PageProps<"/do-not-contact">) {
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">Do not contact</h1>
        <p className="text-sm text-muted-foreground">
          Addresses and whole domains that are never contacted: the agent skips them, and the Send button refuses them.
        </p>
      </div>
      <DncForm />
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading the list…</p>}>
        <Entries searchParams={searchParams} />
      </Suspense>
    </div>
  );
}

async function Entries({ searchParams }: Pick<PageProps<"/do-not-contact">, "searchParams">) {
  await requireMember();
  const params = await searchParams;
  const q = cleanSearch(Array.isArray(params.q) ? params.q[0] : params.q);
  const supabase = await createClient();
  let query = supabase
    .from("do_not_contact")
    .select("id, email, domain, reason, added_by, created_at", { count: "exact" })
    .order("created_at", { ascending: false })
    .limit(LIMIT);
  // q is cleaned of PostgREST syntax by cleanSearch.
  if (q) query = query.or(`email.ilike."%${q}%",domain.ilike."%${q}%",reason.ilike."%${q}%"`);
  const { data, count, error } = await query;
  if (error) throw new Error(`Could not load the list: ${error.message}`);
  const entries: DncEntry[] = data;
  const total = count ?? entries.length;

  return (
    <div className="space-y-3">
      <Form action="/do-not-contact" className="flex gap-2">
        <Input name="q" type="search" placeholder="Search email, domain or reason" defaultValue={q ?? ""} />
        <Button type="submit" variant="secondary">
          Search
        </Button>
      </Form>
      <p className="text-sm text-muted-foreground">
        {q ? `${total} matching “${q}”` : `${total} ${total === 1 ? "entry" : "entries"}`}
        {total > entries.length && ` (newest ${entries.length} shown)`}
        {q && (
          <>
            {" · "}
            <Link href="/do-not-contact" className="underline">
              Show all
            </Link>
          </>
        )}
      </p>
      <DncList entries={entries} />
    </div>
  );
}
