import { emailDomain, isSendableAddress } from "@/lib/outreach";

/**
 * Do-not-contact entries: one email address or one whole domain. The agent
 * skips listed companies and addresses before saving or enriching a lead, and
 * the Send button refuses a listed recipient, recipient domain or lead domain.
 * Entries are stored lowercase (the table checks it).
 */

export type DncTarget = { email: string } | { domain: string };

export type ParsedEntry = { ok: true; target: DncTarget } | { ok: false; error: string };

/** Suggested reasons for the form; any text is allowed. */
export const REASONS = [
  "Unsubscribed",
  "Asked not to be contacted",
  "Bounced",
  "Existing client",
  "Competitor",
] as const;

// A domain entry blocks every address at that domain, so these would block
// every Gmail (Outlook, ...) recipient: add the person's address instead.
const FREE_MAIL = new Set([
  "gmail.com",
  "googlemail.com",
  "outlook.com",
  "hotmail.com",
  "live.com",
  "msn.com",
  "yahoo.com",
  "ymail.com",
  "icloud.com",
  "me.com",
  "mac.com",
  "aol.com",
  "proton.me",
  "protonmail.com",
  "gmx.com",
  "gmx.de",
  "mail.com",
  "yandex.com",
  "zoho.com",
]);

const HOSTNAME = /^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;

/** A bare, lowercase hostname without "www.", or null if it isn't one. */
export function normalizeDomain(input: string): string | null {
  let text = input.trim().toLowerCase();
  if (!text) return null;
  if (!/^[a-z][a-z0-9+.-]*:\/\//.test(text)) text = `https://${text}`;
  let host: string;
  try {
    host = new URL(text).hostname;
  } catch {
    return null;
  }
  host = host.replace(/\.$/, "").replace(/^www\./, "");
  return HOSTNAME.test(host) ? host : null;
}

/** One "email or domain" field: an address, a domain or a website URL. */
export function parseEntry(input: string): ParsedEntry {
  const text = input.trim();
  if (!text) return { ok: false, error: "Enter an email address or a domain." };
  if (text.includes("@") && !/^[a-z][a-z0-9+.-]*:\/\//i.test(text)) {
    const email = text.toLowerCase().replace(/^mailto:/, "");
    return isSendableAddress(email)
      ? { ok: true, target: { email } }
      : { ok: false, error: `${text} isn't a valid email address.` };
  }
  const domain = normalizeDomain(text);
  if (!domain) return { ok: false, error: `${text} isn't a valid domain or website.` };
  if (FREE_MAIL.has(domain)) {
    return {
      ok: false,
      error: `${domain} is an email provider: blocking it would block everyone who uses it. Add the person's address instead.`,
    };
  }
  return { ok: true, target: { domain } };
}

export function targetLabel(target: DncTarget): string {
  return "email" in target ? target.email : target.domain;
}

/**
 * A PostgREST `.or()` filter for the entries that block any of these
 * addresses or domains: each address, each address's domain and each domain.
 * Values that aren't plain addresses or hostnames are left out, so nothing in
 * the filter has a meaning to PostgREST. Null when nothing is left to check.
 */
export function matchFilter(emails: readonly string[], domains: readonly string[]): string | null {
  const cleanEmails = [...new Set(emails.map((e) => e.trim().toLowerCase()).filter(isSendableAddress))];
  const cleanDomains = [
    ...new Set(
      [...domains, ...cleanEmails.map(emailDomain)].map((d) => d.trim().toLowerCase()).filter((d) => HOSTNAME.test(d)),
    ),
  ];
  const parts = [...cleanEmails.map((e) => `email.eq.${e}`), ...cleanDomains.map((d) => `domain.eq.${d}`)];
  return parts.length ? parts.join(",") : null;
}
