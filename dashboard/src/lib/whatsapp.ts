/**
 * WhatsApp messages to local businesses (Google Maps). Nothing is sent from
 * code: WhatsApp's Business Messaging Policy only allows businesses to message
 * people who opted in, so the dashboard opens WhatsApp with a message already
 * typed (https://wa.me/<number>?text=...) and a team member presses Send.
 * The business's name and number come from Google at page view and are only
 * used to build that link, never stored. Shared by server and client code.
 */

export const PLACE_STATUSES = [
  "new",
  "messaged",
  "called",
  "interested",
  "not_interested",
  "no_whatsapp",
  "dismissed",
] as const;
export type PlaceStatus = (typeof PLACE_STATUSES)[number];
export const PLACE_STATUS_LABELS: Record<PlaceStatus, string> = {
  new: "New",
  messaged: "Messaged",
  called: "Called",
  interested: "Interested",
  not_interested: "Not interested",
  no_whatsapp: "No WhatsApp",
  dismissed: "Dismissed",
};
/** No WhatsApp button for these: they asked not to be contacted, or can't be. */
export const NO_MESSAGE_STATUSES: readonly PlaceStatus[] = ["not_interested", "no_whatsapp", "dismissed"];

export const TEMPLATE_KINDS = ["first", "follow_up"] as const;
export type TemplateKind = (typeof TEMPLATE_KINDS)[number];
export const LANGUAGES = ["en", "ar"] as const;
export type Language = (typeof LANGUAGES)[number];
export const LANGUAGE_LABELS: Record<Language, string> = { en: "English", ar: "عربي" };
/** The template for any business type the search has no template for. */
export const ANY_CATEGORY = "*";
export const TEMPLATE_LIMIT = 1000;

/** Countries where the message opens in Arabic (switchable to English). */
export const ARABIC_COUNTRIES = ["Saudi Arabia", "United Arab Emirates", "Qatar"];
export function defaultLanguage(country: string): Language {
  return ARABIC_COUNTRIES.includes(country) ? "ar" : "en";
}

/** A follow-up is due this many days after the first message. */
export const FOLLOW_UP_AFTER_DAYS = 3;
/** Above this many messages a day, the page warns about WhatsApp restricting the number. */
export const DAILY_MESSAGE_GUIDE = 25;

export type Template = { kind: TemplateKind; category: string; language: Language; body: string };

/** The business type's template, else the one for any type. */
export function pickTemplate(
  templates: readonly Template[],
  kind: TemplateKind,
  category: string,
  language: Language,
): Template | null {
  const of = (c: string) => templates.find((t) => t.kind === kind && t.category === c && t.language === language);
  return of(category) ?? of(ANY_CATEGORY) ?? null;
}

export type TemplateValues = { name: string | null; city: string; type: string };

/** Fill {name}, {city}, {type}; an unknown name reads "there" / "" so the greeting still works. */
export function fillTemplate(body: string, values: TemplateValues, language: Language = "en"): string {
  const name = values.name?.trim() || (language === "ar" ? "" : "there");
  return body
    .replaceAll("{name}", name)
    .replaceAll("{city}", values.city)
    .replaceAll("{type}", values.type)
    .replace(/ +([،,])/g, "$1");
}

/** Whether a template keeps an opt-out line (§11: every outreach allows an opt-out). */
export function hasOptOut(body: string): boolean {
  return /\bSTOP\b/i.test(body) || body.includes("توقف");
}

/** International number ("+966 11 123 4567") → its digits, or null without a country code. */
export function internationalDigits(international: string | null): string | null {
  const digits = international?.replace(/[^\d+]/g, "") ?? "";
  return /^\+\d{7,15}$/.test(digits) ? digits.slice(1) : null;
}

/** https://wa.me/<digits>?text=<message>, which opens WhatsApp with the message typed. */
export function whatsappLink(international: string | null, text: string): string | null {
  const digits = internationalDigits(international);
  return digits ? `https://wa.me/${digits}?text=${encodeURIComponent(text)}` : null;
}
