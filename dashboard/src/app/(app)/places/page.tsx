import type { Metadata } from "next";
import Form from "next/form";
import Link from "next/link";
import { Suspense } from "react";

import { NativeSelect } from "@/components/native-select";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { requireMember } from "@/lib/auth";
import { formatDate } from "@/lib/labels";
import { cleanSearch } from "@/lib/leads/filters";
import {
  PLACE_STATUS_LABELS,
  PLACE_STATUSES,
  type PlaceStatus,
  phoneLinks,
  placeDetails,
  placesKey,
} from "@/lib/places";
import { createClient } from "@/lib/supabase/server";

import { type LiveDetails, PlaceCard, type PlaceRow } from "./place-card";

export const metadata: Metadata = { title: "Local businesses" };

const PAGE_SIZE = 20;

export default function PlacesPage({ searchParams }: PageProps<"/places">) {
  return (
    <div className="space-y-4">
      <div className="space-y-1">
        <p className="text-sm">
          <Link href="/leads" className="underline">
            Leads
          </Link>{" "}
          / Local businesses
        </p>
        <h1 className="text-xl font-semibold">Local businesses without a website</h1>
        <p className="text-sm text-muted-foreground">
          Found each week on Google Maps. Only Google&apos;s place IDs are stored: name, address and phone are loaded
          from Google each time you open this page, as Google&apos;s terms require. Status and notes are yours.
        </p>
      </div>
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading businesses…</p>}>
        <Places searchParams={searchParams} />
      </Suspense>
    </div>
  );
}

function first(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

async function Places({ searchParams }: Pick<PageProps<"/places">, "searchParams">) {
  await requireMember();
  const params = await searchParams;
  const statusParam = first(params.status) ?? "new";
  const status = statusParam === "all" || PLACE_STATUSES.includes(statusParam as PlaceStatus) ? statusParam : "new";
  const country = cleanSearch(first(params.country));
  const city = cleanSearch(first(params.city));
  const category = cleanSearch(first(params.category));
  const page = Math.max(1, Number.parseInt(first(params.page) ?? "1", 10) || 1);

  const supabase = await createClient();
  let query = supabase
    .from("places")
    .select("place_id, country, city, category, status, notes, first_seen_at", { count: "exact" })
    .order("first_seen_at", { ascending: false })
    .order("place_id")
    .range((page - 1) * PAGE_SIZE, page * PAGE_SIZE - 1);
  if (status !== "all") query = query.eq("status", status);
  if (country) query = query.eq("country", country);
  if (city) query = query.ilike("city", `%${city}%`);
  if (category) query = query.eq("category", category);
  const [{ data, count, error }, config] = await Promise.all([
    query,
    supabase.from("source_configs").select("config").eq("source", "google_maps").limit(1).maybeSingle(),
  ]);
  if (error) throw new Error(`Could not load businesses: ${error.message}`);
  const settings = (config.data?.config ?? {}) as { countries?: Record<string, string[]>; categories?: string[] };
  const countries = Object.keys(settings.countries ?? {}).sort();
  const categories = settings.categories ?? [];

  // Google's details: fetched now, for this page view only.
  const key = placesKey();
  const rows: PlaceRow[] = await Promise.all(
    data.map(async (p): Promise<PlaceRow> => {
      let details: LiveDetails = { ok: false, error: "GOOGLE_PLACES_API_KEY isn't set in Vercel." };
      if (key) {
        const live = await placeDetails(key, p.place_id);
        details = live.ok
          ? {
              ok: true,
              name: live.details.name,
              address: live.details.address,
              type: live.details.type,
              phone: live.details.phone ?? live.details.internationalPhone,
              mapsUrl: live.details.mapsUrl,
              website: live.details.website,
              closed: Boolean(live.details.businessStatus && live.details.businessStatus !== "OPERATIONAL"),
              links: phoneLinks(live.details.internationalPhone),
            }
          : { ok: false, error: live.error };
      }
      return {
        placeId: p.place_id,
        country: p.country,
        city: p.city,
        category: p.category,
        status: p.status as PlaceStatus,
        notes: p.notes,
        firstSeen: formatDate(p.first_seen_at),
        details,
      };
    }),
  );

  const total = count ?? rows.length;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const href = (n: number) => {
    const qs = new URLSearchParams();
    if (status !== "new") qs.set("status", status);
    if (country) qs.set("country", country);
    if (city) qs.set("city", city);
    if (category) qs.set("category", category);
    if (n > 1) qs.set("page", String(n));
    const s = qs.toString();
    return s ? `/places?${s}` : "/places";
  };

  return (
    <div className="space-y-3">
      <Form action="/places" className="flex flex-wrap items-end gap-2 text-sm">
        <NativeSelect name="status" defaultValue={status} aria-label="Status">
          {PLACE_STATUSES.map((s) => (
            <option key={s} value={s}>
              {PLACE_STATUS_LABELS[s]}
            </option>
          ))}
          <option value="all">All statuses</option>
        </NativeSelect>
        <NativeSelect name="country" defaultValue={country ?? ""} aria-label="Country">
          <option value="">All countries</option>
          {countries.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </NativeSelect>
        <NativeSelect name="category" defaultValue={category ?? ""} aria-label="Business type">
          <option value="">All types</option>
          {categories.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </NativeSelect>
        <Input name="city" placeholder="City" defaultValue={city ?? ""} className="h-9 w-36" />
        <Button type="submit" variant="secondary" size="sm">
          Filter
        </Button>
      </Form>

      <p className="text-sm text-muted-foreground">
        {total} {total === 1 ? "business" : "businesses"}
        {!key && " · Google details are off until GOOGLE_PLACES_API_KEY is set in Vercel (Production)."}
      </p>

      {rows.length ? (
        <ul className="space-y-3">
          {rows.map((place) => (
            <PlaceCard key={place.placeId} place={place} />
          ))}
        </ul>
      ) : (
        <p className="py-12 text-center text-sm text-muted-foreground">
          No businesses here yet. The Google Maps search runs weekly once it&apos;s switched on in Sources.
        </p>
      )}

      {pages > 1 && (
        <nav aria-label="Pages" className="flex items-center justify-between text-sm">
          {page > 1 ? (
            <Link className="underline" href={href(page - 1)}>
              ← Previous
            </Link>
          ) : (
            <span />
          )}
          <span className="text-muted-foreground">
            Page {page} of {pages}
          </span>
          {page < pages ? (
            <Link className="underline" href={href(page + 1)}>
              Next →
            </Link>
          ) : (
            <span />
          )}
        </nav>
      )}
    </div>
  );
}
