/** API keys and tokens editable on the Settings page, grouped by what uses
 * them. `key` is the row in public.integration_keys and the agent's Settings
 * field (env var in lower case); a test checks both lists match. */

export type KeyField = {
  key: string;
  label: string;
  /** Env var / GitHub Actions secret the agent falls back to. */
  envVar: string;
  help?: string;
};

export type KeySection = {
  id: string;
  title: string;
  description: string;
  fields: KeyField[];
};

const field = (key: string, label: string, help?: string): KeyField => ({
  key,
  label,
  envVar: key.toUpperCase(),
  help,
});

export const KEY_SECTIONS: KeySection[] = [
  {
    id: "ai",
    title: "Claude AI",
    description: "Scores each new lead and drafts the first message. Used by every source.",
    fields: [field("anthropic_api_key", "Anthropic API key")],
  },
  {
    id: "contacts",
    title: "Contact finding & verification",
    description:
      "Finds a decision-maker's email for leads scored 6 or more, then verifies it. Finders are tried in order (Hunter, Apollo, Prospeo); each one is used once its key is saved.",
    fields: [
      field("hunter_api_key", "Hunter.io API key", "Tried first."),
      field(
        "apollo_api_key",
        "Apollo API key",
        "Tried second. Use a master API key: sequences need it. People search is free; each email revealed costs a credit.",
      ),
      field("prospeo_api_key", "Prospeo API key", "Tried last, for people named in the signal (e.g. a founder)."),
      field("millionverifier_api_key", "MillionVerifier API key", "Without it, found emails stay unverified."),
    ],
  },
  {
    id: "job_posting",
    title: "Job postings",
    description: "RemoteOK and We Work Remotely need no key. Apify runs the LinkedIn Jobs and Indeed scrapers.",
    fields: [field("apify_token", "Apify API token", "Not used yet: LinkedIn Jobs and Indeed are planned.")],
  },
  {
    id: "funding",
    title: "Funding news",
    description: "Reads public news feeds: no key needed. It uses the Claude AI key to read articles.",
    fields: [],
  },
  {
    id: "social",
    title: "Social listening",
    description: "Reddit is read through its public feeds for now; the API keys are used once Reddit approves them.",
    fields: [
      field("reddit_client_id", "Reddit client ID"),
      field("reddit_client_secret", "Reddit client secret"),
      field("reddit_user_agent", "Reddit user agent", "e.g. codify-pipeline/1.0 by u/yourname"),
    ],
  },
  {
    id: "tech_stack",
    title: "Tech-stack detection",
    description: "Checks the speed of sites built on Bubble, Shopify or WordPress.",
    fields: [field("google_pagespeed_api_key", "Google PageSpeed Insights API key", "Not used yet: planned source.")],
  },
  {
    id: "google_maps",
    title: "Google Maps & agency partners",
    description: "Finds local businesses and agencies by city and category.",
    fields: [field("google_places_api_key", "Google Places API key", "Not used yet: planned sources.")],
  },
  {
    id: "product_launch",
    title: "Product launches",
    description: "Reads new launches from Product Hunt.",
    fields: [field("producthunt_token", "Product Hunt API token", "Not used yet: planned source.")],
  },
  {
    id: "alerts",
    title: "Slack alerts",
    description: "Run alerts and the daily summary.",
    fields: [field("slack_webhook_url", "Slack incoming webhook URL")],
  },
];

export const KEY_NAMES: ReadonlySet<string> = new Set(KEY_SECTIONS.flatMap((s) => s.fields.map((f) => f.key)));

/** Longest value accepted (the database refuses longer ones too). */
export const MAX_KEY_LENGTH = 4096;

/** Trimmed value, or an error message. Mirrors the checks in
 * public.set_integration_key. */
export function cleanKeyValue(value: unknown): { value: string } | { error: string } {
  if (typeof value !== "string") return { error: "Enter a value." };
  const trimmed = value.trim();
  if (!trimmed) return { error: "Enter a value." };
  if (trimmed.length > MAX_KEY_LENGTH) return { error: "That value is too long." };
  if (/[\u0000-\u001f\u007f]/.test(trimmed)) return { error: "Remove line breaks or tabs from the value." };
  return { value: trimmed };
}
