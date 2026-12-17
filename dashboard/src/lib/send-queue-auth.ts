import { createHash, timingSafeEqual } from "node:crypto";

/** The header pg_cron's private.send_queue_tick() sends the shared secret in. */
export const SECRET_HEADER = "x-send-queue-secret";

/**
 * Whether the request carries the send-queue secret (SEND_QUEUE_SECRET in
 * Vercel, the same value as 'send_queue_secret' in Supabase Vault). Off when
 * the secret isn't set or is shorter than 32 characters. Compared in constant
 * time (hashes first, so the lengths don't leak either).
 */
export function secretMatches(expected: string | undefined, given: string | null): boolean {
  if (!expected || expected.length < 32 || !given) return false;
  const a = createHash("sha256").update(expected).digest();
  const b = createHash("sha256").update(given).digest();
  return timingSafeEqual(a, b);
}
