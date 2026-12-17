import type { NextRequest } from "next/server";

import { updateSession } from "@/lib/supabase/proxy";

export async function proxy(request: NextRequest) {
  return updateSession(request);
}

export const config = {
  // Everything except Next's assets, the public PWA files and the send queue
  // route (called by pg_cron with a shared secret, no session).
  matcher: [
    "/((?!_next/static|_next/image|favicon.ico|manifest.webmanifest|icons/|api/send-queue|.*\\.(?:svg|png|jpg|jpeg|gif|webp|ico)$).*)",
  ],
};
