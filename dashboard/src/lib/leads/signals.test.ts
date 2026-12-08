import { describe, expect, it } from "vitest";

import { enrichmentSummary, signalFacts } from "./signals";

describe("signalFacts", () => {
  it("shows useful metadata and hides bookkeeping", () => {
    const facts = signalFacts({
      feed: "https://x/feed",
      ai_prompts: { score: "score_v2" },
      amount: 1700000,
      currency: "EUR",
      investors: ["Kaknäs Invest", "Other VC"],
      employment_type: "Contract",
      published_at: "2026-10-29T09:30:00+00:00",
      empty: [],
      nested: { a: 1 },
    });
    expect(facts).toEqual([
      ["Amount", "1,700,000"],
      ["Currency", "EUR"],
      ["Investors", "Kaknäs Invest, Other VC"],
      ["Employment type", "Contract"],
      ["Published at", "29 Oct, 14:30"],
    ]);
    expect(signalFacts(null)).toEqual([]);
  });
});

describe("enrichmentSummary", () => {
  it("describes each outcome", () => {
    expect(enrichmentSummary({})).toBeNull();
    expect(enrichmentSummary({ enrichment: { skipped: "score below 6" } })).toBe(
      "Contact search skipped: score below 6.",
    );
    expect(
      enrichmentSummary({
        enrichment: { provider: "hunter", method: "email_finder", found: true, verified: { "a@x.com": "catch_all" } },
      }),
    ).toBe("Contact found by name (Hunter); verified a@x.com: catch_all.");
    expect(enrichmentSummary({ enrichment: { method: "domain_search", found: false } })).toBe(
      "No contact found (Hunter).",
    );
    expect(enrichmentSummary({ enrichment: { error: "Hunter returned HTTP 429" } })).toBe(
      "Contact search failed: Hunter returned HTTP 429",
    );
  });

  it("names the provider and the ones asked before it", () => {
    const attempts = [
      { provider: "apollo", method: "domain_search", found: false },
      { provider: "prospeo", error: "Prospeo returned HTTP 400: INSUFFICIENT_CREDITS" },
      { provider: "hunter", method: "domain_search", found: true },
    ];
    expect(
      enrichmentSummary({
        enrichment: { provider: "hunter", method: "domain_search", found: true, verified: { "a@x.com": "ok" }, attempts },
      }),
    ).toBe("Contact found by domain (Hunter, after Apollo, Prospeo); verified a@x.com: ok.");
    expect(
      enrichmentSummary({
        enrichment: { provider: "prospeo", method: "domain_search", found: false, verified: {}, attempts: attempts.slice(0, 2) },
      }),
    ).toBe("No contact found (Apollo, Prospeo).");
    expect(
      enrichmentSummary({ enrichment: { provider: "apollo", method: "email_finder", found: true, verified: {} } }),
    ).toBe("Contact found by name (Apollo).");
    expect(
      enrichmentSummary({ enrichment: { error: "Apollo returned HTTP 401", attempts: [{ provider: "apollo" }, { provider: "hunter" }] } }),
    ).toBe("Contact search failed (Apollo, Hunter): Apollo returned HTTP 401");
  });
});
