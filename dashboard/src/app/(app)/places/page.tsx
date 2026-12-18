import type { Metadata } from "next";
import Form from "next/form";
import Link from "next/link";
import { Suspense } from "react";

import { NativeSelect } from "@/components/native-select";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { requireMember } from "@/lib/auth";
import { formatDate, formatDateTime } from "@/lib/labels";
import { cleanSearch } from "@/lib/leads/filters";
import {
  PLACE_STATUS_LABELS,
  PLACE_STATUSES,
  type PlaceStatus,
  placeDetails,
  placesKey,
  telLink,
} from "@/lib/places";
import { createClient } from "@/lib/supabase/server";
import {
  DAILY_MESSAGE_GUIDE,
  defaultLanguage,
  FOLLOW_UP_AFTER_DAYS,
  fillTemplate,
  type Language,
  LANGUAGES,
  pickTemplate,
  type Template,
  type TemplateKind,
  whatsappLink,
} from "@/lib/whatsapp";

import { type LiveDetails, PlaceCard, type PlaceRow, type WhatsAppLinks } from "./place-card";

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
          <span className="float-right">
            <Link href="/places/messages" className="underline">
              WhatsApp message templates
            </Link>
          </span>
        </p>
        <h1 className="text-xl font-semibold">Local businesses without a website</h1>
        <p className="text-sm text-muted-foreground">
          Found each week on Google Maps. Only Google&apos;s place IDs are stored: name, address and phone are loaded
          from Google each time you open this page, as Google&apos;s terms require. Status and notes are yours.
          WhatsApp opens with your message typed in; you press Send.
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
  const status =
    statusParam === "all" || statusParam === "follow_up" || PLACE_STATUSES.includes(statusParam as PlaceStatus)
      ? statusParam
      : "new";
  const country = cleanSearch(first(params.country));
  const city = cleanSearch(first(params.city));
  const category = cleanSearch(first(params.category));
  const page = Math.max(1, Number.parseInt(first(params.page) ?? "1", 10) || 1);

  const supabase = await createClient();
  let query = supabase
    .from("places")
    .select("place_id, country, city, category, status, notes, first_seen_at, messaged_at, messaged_by, followed_up_at", {
      count: "exact",
    })
    .order("first_seen_at", { ascending: false })
    .order("place_id")
    .range((page - 1) * PAGE_SIZE, page * PAGE_SIZE - 1);
  const now = new Date().getTime();
  const followUpBefore = new Date(now - FOLLOW_UP_AFTER_DAYS * 86_400_000).toISOString();
  if (status === "follow_up") {
    query = query.eq("status", "messaged").is("followed_up_at", null).lte("messaged_at", followUpBefore);
  } else if (status !== "all") {
    query = query.eq("status", status);
  }
  if (country) query = query.eq("country", country);
  if (city) query = query.ilike("city", `%${city}%`);
  if (category) query = query.eq("category", category);
  // Messages opened today (Karachi), first messages and follow-ups.
  const pkt = 5 * 3_600_000;
  const todayStart = new Date(Math.floor((now + pkt) / 86_400_000) * 86_400_000 - pkt).toISOString();
  const [{ data, count, error }, config, templateRows, sentFirst, sentFollowUp] = await Promise.all([
    query,
    supabase.from("source_configs").select("config").eq("source", "google_maps").limit(1).maybeSingle(),
    supabase.from("whatsapp_templates").select("kind, category, language, body"),
    supabase.from("places").select("place_id", { count: "exact", head: true }).gte("messaged_at", todayStart),
    supabase.from("places").select("place_id", { count: "exact", head: true }).gte("followed_up_at", todayStart),
  ]);
  if (error) throw new Error(`Could not load businesses: ${error.message}`);
  const templates = (templateRows.data ?? []) as Template[];
  const messagedToday = (sentFirst.count ?? 0) + (sentFollowUp.count ?? 0);
  const settings = (config.data?.config ?? {}) as { countries?: Record<string, string[]>; categories?: string[] };
  const countries = Object.keys(settings.countries ?? {}).sort();
  const categories = settings.categories ?? [];

  // Google's details: fetched now, for this page view only.
  const key = placesKey();
  const rows: PlaceRow[] = await Promise.all(
    data.map(async (p): Promise<PlaceRow> => {
      let details: LiveDetails = { ok: false, error: "GOOGLE_PLACES_API_KEY isn't set in Vercel." };
      let whatsapp: WhatsAppLinks | null = null;
      if (key) {
        const live = await placeDetails(key, p.place_id);
        if (live.ok && live.details.internationalPhone) {
          // Built for this page view only: Google's name and number are never stored.
          const values = { name: live.details.name, city: p.city, type: p.category };
          const link = (kind: TemplateKind, language: Language) => {
            const template = pickTemplate(templates, kind, p.category, language);
            return template
              ? whatsappLink(live.details.internationalPhone, fillTemplate(template.body, values, language))
              : null;
          };
          const links = Object.fromEntries(
            LANGUAGES.map((l) => [l, { first: link("first", l), followUp: link("follow_up", l) }]),
          ) as WhatsAppLinks["links"];
          if (LANGUAGES.some((l) => links[l].first)) whatsapp = { language: defaultLanguage(p.country), links };
        }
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
              tel: telLink(live.details.internationalPhone),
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
        messagedAt: p.messaged_at ? formatDateTime(p.messaged_at) : null,
        messagedBy: p.messaged_by,
        followedUpAt: p.followed_up_at ? formatDateTime(p.followed_up_at) : null,
        followUpDue: p.status === "messaged" && !p.followed_up_at && !!p.messaged_at && p.messaged_at <= followUpBefore,
        details,
        whatsapp,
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
          <option value="follow_up">Follow-up due</option>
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
        {" · "}WhatsApp messages opened today: {messagedToday}
      </p>
      {messagedToday >= DAILY_MESSAGE_GUIDE && (
        <p className="rounded-md border border-amber-500/50 px-3 py-2 text-sm text-amber-700 dark:text-amber-400">
          That&apos;s {messagedToday} today. WhatsApp may restrict a number that many people block or report: keep to
          about {DAILY_MESSAGE_GUIDE} a day, from a WhatsApp Business number.
        </p>
      )}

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
