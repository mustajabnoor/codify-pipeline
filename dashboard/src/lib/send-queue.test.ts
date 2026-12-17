import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { SIGN_OFF } from "./outreach";
import { planQueue, QUEUE_LEAD_STATUSES, type QueueLead, queueCheck } from "./send-queue";

const at = (iso: string) => new Date(iso);

describe("planQueue", () => {
  const now = at("2026-12-10T09:00:00Z");

  it("spaces drafts one gap apart from the start", () => {
    const times = planQueue(3, at("2026-12-10T10:00:00Z"), 15, null, now).map((d) => d.toISOString());
    expect(times).toEqual(["2026-12-10T10:00:00.000Z", "2026-12-10T10:15:00.000Z", "2026-12-10T10:30:00.000Z"]);
  });

  it("never starts in the past", () => {
    expect(planQueue(1, at("2026-12-10T08:00:00Z"), 15, null, now)[0]).toEqual(now);
  });

  it("starts one gap after what is already queued", () => {
    const times = planQueue(2, now, 15, at("2026-12-10T11:00:00Z"), now).map((d) => d.toISOString());
    expect(times).toEqual(["2026-12-10T11:15:00.000Z", "2026-12-10T11:30:00.000Z"]);
  });
});

function lead(overrides: Partial<QueueLead> = {}, outreach: Partial<QueueLead["outreach"][number]> = {}): QueueLead {
  return {
    id: "l1",
    company_name: "Acme",
    status: "approved",
    domain: "acme.com",
    contacts: [{ id: "c1", full_name: "Dana", email: "Dana@Acme.com", email_status: "valid", is_primary: true }],
    outreach: [
      {
        id: "o1",
        channel: "email",
        status: "approved",
        subject: "Your Bubble app",
        draft_body: `Hi Dana\n\n${SIGN_OFF}`,
        final_body: null,
        contact_id: "c1",
        scheduled_for: null,
        created_at: "2026-12-01T00:00:00Z",
        ...outreach,
      },
    ],
    ...overrides,
  };
}

describe("queueCheck", () => {
  it("queues an approved draft to its contact", () => {
    expect(queueCheck(lead(), [], false)).toMatchObject({ ok: true, to: "dana@acme.com", contactId: "c1" });
  });

  it.each([
    [lead({}, { status: "draft" }), "Draft not approved"],
    [lead({}, { status: "sent" }), "Already sent"],
    [lead({ outreach: [] }), "No email draft"],
    [lead({}, { scheduled_for: "2026-12-10T10:00:00Z" }), "Already queued"],
    [lead({ status: "rejected" }), "Lead is rejected"],
    [lead({}, { subject: " " }), "No subject"],
    [lead({}, { draft_body: SIGN_OFF }), "Empty draft"],
    [lead({ contacts: [] }), "No contact with an email address"],
  ])("refuses %#: %s", (l, reason) => {
    expect(queueCheck(l, [], false)).toEqual({ ok: false, reason });
  });

  it("needs includeRisky for risky and unverified addresses, and never takes invalid ones", () => {
    const risky = lead({ contacts: [{ id: "c1", full_name: null, email: "a@acme.com", email_status: "risky", is_primary: true }] });
    expect(queueCheck(risky, [], false).ok).toBe(false);
    expect(queueCheck(risky, [], true).ok).toBe(true);
    const invalid = lead({ contacts: [{ id: "c1", full_name: null, email: "a@acme.com", email_status: "invalid", is_primary: true }] });
    expect(queueCheck(invalid, [], true).ok).toBe(false);
  });

  it("refuses addresses and domains on do-not-contact", () => {
    expect(queueCheck(lead(), [{ email: "dana@acme.com", domain: null }], false)).toEqual({
      ok: false,
      reason: "dana@acme.com is on do-not-contact",
    });
    expect(queueCheck(lead(), [{ email: null, domain: "acme.com" }], false).ok).toBe(false);
    expect(queueCheck(lead(), [{ email: "other@acme.com", domain: null }], false).ok).toBe(true);
  });

  it("uses the same lead statuses as the migration", () => {
    const sql = readFileSync(
      fileURLToPath(new URL("../../../supabase/migrations/20261216090000_send_queue.sql", import.meta.url)),
      "utf8",
    );
    const list = sql.match(/select status in \(([^)]*)\)/)?.[1];
    expect(list?.split(",").map((s) => s.trim().replace(/'/g, ""))).toEqual([...QUEUE_LEAD_STATUSES]);
  });
});
