import type { SupabaseClient } from "@supabase/supabase-js";
import { describe, expect, it, vi } from "vitest";

vi.mock("server-only", () => ({}));

import type { Database } from "./database.types";
import { getSender, senderForPage } from "./sender";

function client(result: { data: unknown; error: { message: string } | null }) {
  const query = { select: () => query, maybeSingle: async () => result };
  return { from: () => query } as unknown as SupabaseClient<Database>;
}

const missingColumn = { data: null, error: { message: "column app_settings.email_sender does not exist" } };

describe("senderForPage", () => {
  it("turns an unreadable settings row into a not-ready sender", async () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    const sender = await senderForPage(client(missingColumn));
    expect(sender.ready).toBe(false);
    expect(!sender.ready && sender.reason).toContain("email_sender does not exist");
    expect(!sender.ready && sender.reason).toContain("Apply the latest database migrations");
    expect(errors).toHaveBeenCalledOnce();
    errors.mockRestore();
  });

  it("returns the sender when the settings can be read", async () => {
    const sender = await senderForPage(client({ data: null, error: null }));
    expect(sender).toEqual({
      kind: "gmail",
      ready: false,
      reason: "Settings row missing: apply the latest migration.",
    });
  });

  it("leaves getSender throwing, for sendEmail", async () => {
    await expect(getSender(client(missingColumn))).rejects.toThrow("Could not read the sending settings");
  });
});
