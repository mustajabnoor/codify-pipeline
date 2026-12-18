import "server-only";

/**
 * Local businesses (Google Maps). The agent stores only place IDs: Google Maps
 * Platform Terms forbid copying business names, addresses or other places
 * information out of Google, while place IDs may be kept. Details are fetched
 * from Google (Place Details, Places API New) each time the page is shown, are
 * never stored or cached, and are shown with Google Maps attribution.
 */
export const PLACE_STATUSES = ["new", "called", "interested", "not_interested", "dismissed"] as const;
export type PlaceStatus = (typeof PLACE_STATUSES)[number];
export const PLACE_STATUS_LABELS: Record<PlaceStatus, string> = {
  new: "New",
  called: "Called",
  interested: "Interested",
  not_interested: "Not interested",
  dismissed: "Dismissed",
};

const DETAILS_URL = "https://places.googleapis.com/v1/places/";
export const DETAILS_FIELDS = [
  "id",
  "displayName",
  "formattedAddress",
  "primaryTypeDisplayName",
  "nationalPhoneNumber",
  "internationalPhoneNumber",
  "googleMapsUri",
  "businessStatus",
  "websiteUri",
].join(",");

/** What the page shows; built per request, never stored. */
export type PlaceDetails = {
  name: string | null;
  address: string | null;
  type: string | null;
  phone: string | null;
  internationalPhone: string | null;
  mapsUrl: string | null;
  website: string | null;
  businessStatus: string | null;
};

export type DetailsResult = { ok: true; details: PlaceDetails } | { ok: false; error: string };

export function placesKey(env: Record<string, string | undefined> = process.env): string | null {
  return env.GOOGLE_PLACES_API_KEY?.trim() || null;
}

function text(value: unknown): string | null {
  if (typeof value === "string") return value.trim() || null;
  if (value && typeof value === "object" && "text" in value) return text((value as { text: unknown }).text);
  return null;
}

/** Google's JSON → PlaceDetails (localized names come as { text }). */
export function parseDetails(json: unknown): PlaceDetails {
  const place = (json && typeof json === "object" ? json : {}) as Record<string, unknown>;
  return {
    name: text(place.displayName),
    address: text(place.formattedAddress),
    type: text(place.primaryTypeDisplayName),
    phone: text(place.nationalPhoneNumber),
    internationalPhone: text(place.internationalPhoneNumber),
    mapsUrl: text(place.googleMapsUri),
    website: text(place.websiteUri),
    businessStatus: text(place.businessStatus),
  };
}

/** A tel: / WhatsApp link from the international number ("+1 512-555-0100"). */
export function phoneLinks(international: string | null): { tel: string; whatsapp: string } | null {
  const digits = international?.replace(/[^\d+]/g, "") ?? "";
  if (!/^\+\d{7,15}$/.test(digits)) return null;
  return { tel: `tel:${digits}`, whatsapp: `https://wa.me/${digits.slice(1)}` };
}

const PLACE_ID = /^[A-Za-z0-9_-]{10,300}$/;

/** Fetch one place's details from Google, uncached. */
export async function placeDetails(key: string, placeId: string): Promise<DetailsResult> {
  if (!PLACE_ID.test(placeId)) return { ok: false, error: "Not a valid place ID." };
  try {
    const response = await fetch(`${DETAILS_URL}${encodeURIComponent(placeId)}`, {
      headers: { "X-Goog-Api-Key": key, "X-Goog-FieldMask": DETAILS_FIELDS },
      cache: "no-store",
      signal: AbortSignal.timeout(10_000),
    });
    const json: unknown = await response.json().catch(() => null);
    if (!response.ok) {
      const error = (json as { error?: { message?: string; status?: string } } | null)?.error;
      if (response.status === 404) return { ok: false, error: "Google no longer lists this place." };
      return {
        ok: false,
        error: `Google returned HTTP ${response.status}${error?.status ? ` ${error.status}` : ""}${
          error?.message ? `: ${error.message}` : ""
        }`,
      };
    }
    return { ok: true, details: parseDetails(json) };
  } catch (error) {
    return { ok: false, error: `Google didn't answer: ${error instanceof Error ? error.name : "error"}` };
  }
}
