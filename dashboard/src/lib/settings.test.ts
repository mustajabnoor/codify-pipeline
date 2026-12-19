import { describe, expect, it } from "vitest";

import {
  APOLLO_COMPANIES,
  APOLLO_CONTACTS,
  apolloCompaniesNote,
  apolloContactsNote,
  apolloPages,
  parseLimit,
  QUEUE_GAP,
  storedLimit,
} from "./settings";

describe("parseLimit", () => {
  it("accepts whole numbers in range", () => {
    expect(parseLimit("20", APOLLO_COMPANIES, "Companies")).toEqual({ ok: true, value: 20 });
    expect(parseLimit(" 5 ", QUEUE_GAP, "Gap")).toEqual({ ok: true, value: 5 });
    expect(parseLimit(0, APOLLO_CONTACTS, "Lookups")).toEqual({ ok: true, value: 0 });
    expect(parseLimit(240, QUEUE_GAP, "Gap")).toEqual({ ok: true, value: 240 });
  });

  it("refuses anything else with a reason", () => {
    expect(parseLimit("", QUEUE_GAP, "Gap")).toEqual({ ok: false, error: "Gap: enter a whole number." });
    expect(parseLimit("7.5", QUEUE_GAP, "Gap").ok).toBe(false);
    expect(parseLimit("-3", APOLLO_CONTACTS, "Lookups").ok).toBe(false);
    expect(parseLimit("abc", APOLLO_COMPANIES, "Companies").ok).toBe(false);
    expect(parseLimit(null, APOLLO_COMPANIES, "Companies").ok).toBe(false);
    expect(parseLimit("0", APOLLO_COMPANIES, "Companies")).toEqual({
      ok: false,
      error: "Companies: choose between 1 and 100.",
    });
    expect(parseLimit("241", QUEUE_GAP, "Gap").ok).toBe(false);
  });
});

describe("storedLimit", () => {
  it("falls back to the default when missing or out of range", () => {
    expect(storedLimit(35, APOLLO_COMPANIES)).toBe(35);
    expect(storedLimit(undefined, APOLLO_COMPANIES)).toBe(20);
    expect(storedLimit("20", APOLLO_COMPANIES)).toBe(20);
    expect(storedLimit(500, APOLLO_COMPANIES)).toBe(20);
    expect(storedLimit(0, APOLLO_CONTACTS)).toBe(0);
  });
});

describe("Apollo notes", () => {
  it("matches the agent's page limit (auto_pages)", () => {
    expect([1, 20, 25, 26, 50, 100].map(apolloPages)).toEqual([2, 2, 2, 3, 3, 5]);
  });

  it("states the credits", () => {
    expect(apolloCompaniesNote(20)).toBe(
      "Up to 20 company lookups (1 credit each) and 2 search pages (1 credit each) a day, plus Claude scoring and a draft for each new lead.",
    );
    expect(apolloContactsNote(0)).toBe("Apollo isn't asked for contacts; Prospeo and Hunter still are.");
    expect(apolloContactsNote(1)).toBe("Up to 1 lead per source run, up to 2 email reveals (1 credit each) per lead.");
  });
});
