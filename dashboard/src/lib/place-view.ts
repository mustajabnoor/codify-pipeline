/**
 * What the Local businesses page shows for one business once it's opened:
 * Google's details and the WhatsApp links built from them. Built per request
 * and never stored (Google Maps Platform Terms). Each opening costs one Place
 * Details lookup from the month's free Google budget (public.use_google_quota,
 * migration 20261225090000_google_quota.sql). Server-side (it uses places.ts);
 * the card imports only its types.
 */
import { type PlaceDetails, telLink } from "./places";
import {
  defaultLanguage,
  fillTemplate,
  type Language,
  LANGUAGES,
  pickTemplate,
  type Template,
  type TemplateKind,
  whatsappLink,
} from "./whatsapp";

/** wa.me links with the message typed in, per language. */
export type WhatsAppLinks = {
  language: Language;
  links: Record<Language, { first: string | null; followUp: string | null }>;
};

/** Google's details for one place, as the card shows them. */
export type LiveDetails = {
  name: string | null;
  address: string | null;
  type: string | null;
  phone: string | null;
  mapsUrl: string | null;
  website: string | null;
  closed: boolean;
  tel: string | null;
};

export type PlaceView = { details: LiveDetails; whatsapp: WhatsAppLinks | null };

/** Our own labels for the place (the search it came from). */
export type PlaceLabels = { country: string; city: string; category: string };

/** Google's details + our labels and templates → what the card shows. */
export function buildPlaceView(details: PlaceDetails, place: PlaceLabels, templates: Template[]): PlaceView {
  let whatsapp: WhatsAppLinks | null = null;
  if (details.internationalPhone) {
    const values = { name: details.name, city: place.city, type: place.category };
    const link = (kind: TemplateKind, language: Language) => {
      const template = pickTemplate(templates, kind, place.category, language);
      return template ? whatsappLink(details.internationalPhone, fillTemplate(template.body, values, language)) : null;
    };
    const links = Object.fromEntries(
      LANGUAGES.map((l) => [l, { first: link("first", l), followUp: link("follow_up", l) }]),
    ) as WhatsAppLinks["links"];
    if (LANGUAGES.some((l) => links[l].first)) whatsapp = { language: defaultLanguage(place.country), links };
  }
  return {
    details: {
      name: details.name,
      address: details.address,
      type: details.type,
      phone: details.phone ?? details.internationalPhone,
      mapsUrl: details.mapsUrl,
      website: details.website,
      closed: Boolean(details.businessStatus && details.businessStatus !== "OPERATIONAL"),
      tel: telLink(details.internationalPhone),
    },
    whatsapp,
  };
}

/** The month Google bills in (calendar month, Pacific time), as "YYYY-MM". */
export function googleMonth(now: Date): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/Los_Angeles",
    year: "numeric",
    month: "2-digit",
  }).formatToParts(now);
  const part = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}`;
}

/** "1 January": when a used-up month's budget comes back. */
export function nextMonthStart(month: string): string {
  const [year, mm] = month.split("-").map(Number);
  const next = new Date(Date.UTC(year, mm % 12, 1));
  return `1 ${new Intl.DateTimeFormat("en-GB", { month: "long", timeZone: "UTC" }).format(next)}`;
}

export function lookupsUsedUpMessage(month: string): string {
  return `This month's free Google lookups are used up; details come back on ${nextMonthStart(month)}.`;
}
