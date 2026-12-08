import "server-only";

import { createServerClient } from "@supabase/ssr";
import { cookies } from "next/headers";
import { connection } from "next/server";

import type { Database } from "@/lib/database.types";

import { supabaseEnv } from "./env";

/** Supabase client for Server Components, Server Actions and Route Handlers,
 * acting as the signed-in user (session from cookies). */
export async function createClient() {
  const { url, anonKey } = supabaseEnv();
  const cookieStore = await cookies();
  // Link prefetches prerender a per-session App Shell in which cookies()
  // resolves but the current time is off limits. The client reads Date.now()
  // as soon as it's built (token expiry), so wait for the real request: in
  // a prefetch this stops here and the Suspense fallback is used; in actions
  // and route handlers it resolves at once.
  await connection();
  return createServerClient<Database>(url, anonKey, {
    cookies: {
      getAll() {
        return cookieStore.getAll();
      },
      setAll(cookiesToSet) {
        try {
          for (const { name, value, options } of cookiesToSet) {
            cookieStore.set(name, value, options);
          }
        } catch {
          // Server Components can't set cookies; the proxy refreshes the
          // session on every request, so this is safe to ignore.
        }
      },
    },
  });
}
