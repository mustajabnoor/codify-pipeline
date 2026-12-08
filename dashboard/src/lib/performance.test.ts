import { describe, expect, it } from "vitest";

import { barWidth, formatPercent, funnel, rankSources, ratio, toSourceRows, totals, type ViewRow } from "./performance";

function view(source: ViewRow["source"], counts: Partial<ViewRow> = {}): ViewRow {
  return {
    source,
    leads: 0,
    approved: 0,
    contacted: 0,
    replied: 0,
    meetings: 0,
    won: 0,
    reply_rate: null,
    win_rate: null,
    ...counts,
  };
}

const RAW: ViewRow[] = [
  view("job_posting", { leads: 40, approved: 10, contacted: 8, replied: 2, meetings: 1, won: 0 }),
  view("funding", { leads: 20, approved: 6, contacted: 5, replied: 3, meetings: 2, won: 1 }),
  view("social", { leads: 10, approved: 2, contacted: 2, replied: 0 }),
];

describe("toSourceRows", () => {
  it("lists every source in enum order, missing ones as zeros", () => {
    const rows = toSourceRows(RAW);
    expect(rows.map((r) => r.source)).toEqual([
      "job_posting",
      "funding",
      "social",
      "tech_stack",
      "google_maps",
      "product_launch",
      "agency_partner",
      "database_search",
    ]);
    expect(rows[3]).toMatchObject({ leads: 0, won: 0, replyRate: null, winRate: null });
  });

  it("computes rates over contacted and reads null or string counts", () => {
    const rows = toSourceRows([
      view("funding", { leads: "7" as unknown as number, contacted: 4, replied: 1, won: null }),
    ]);
    const funding = rows.find((r) => r.source === "funding")!;
    expect(funding).toMatchObject({ leads: 7, contacted: 4, replied: 1, won: 0, replyRate: 0.25, winRate: 0 });
  });

  it("ignores rows without a source", () => {
    expect(toSourceRows([view(null, { leads: 5 })]).every((r) => r.leads === 0)).toBe(true);
  });
});

describe("totals and funnel", () => {
  const rows = toSourceRows(RAW);

  it("adds up every source", () => {
    expect(totals(rows)).toEqual({
      leads: 70,
      approved: 18,
      contacted: 15,
      replied: 5,
      meetings: 3,
      won: 1,
      replyRate: 5 / 15,
      winRate: 1 / 15,
    });
  });

  it("gives each step its share of found and of the step before", () => {
    const steps = funnel(rows);
    expect(steps.map((s) => s.label)).toEqual(["Found", "Approved", "Contacted", "Replied", "Meeting", "Won"]);
    expect(steps[0]).toMatchObject({ count: 70, ofFound: 1, ofPrevious: null });
    expect(steps[2]).toMatchObject({ count: 15, ofPrevious: 15 / 18 });
    expect(steps[5]).toMatchObject({ count: 1, ofFound: 1 / 70, ofPrevious: 1 / 3 });
  });

  it("has no shares when nothing was found", () => {
    const steps = funnel(toSourceRows([]));
    expect(steps.every((s) => s.count === 0 && s.ofFound === null)).toBe(true);
    expect(steps.slice(1).every((s) => s.ofPrevious === null)).toBe(true);
  });
});

describe("rankSources", () => {
  it("ranks by meetings, then wins, replies and leads, ties in enum order", () => {
    const ranked = rankSources(toSourceRows(RAW)).map((r) => r.source);
    expect(ranked.slice(0, 3)).toEqual(["funding", "job_posting", "social"]);
    expect(ranked.slice(3)).toEqual([
      "tech_stack",
      "google_maps",
      "product_launch",
      "agency_partner",
      "database_search",
    ]);
  });
});

describe("formatting", () => {
  it("formats percentages", () => {
    expect(formatPercent(null)).toBe("—");
    expect(formatPercent(0)).toBe("0%");
    expect(formatPercent(0.045)).toBe("4.5%");
    expect(formatPercent(0.05)).toBe("5%");
    expect(formatPercent(0.333)).toBe("33%");
    expect(formatPercent(1)).toBe("100%");
  });

  it("sizes bars against the largest value", () => {
    expect(barWidth(0, 10)).toBe("0%");
    expect(barWidth(5, 0)).toBe("0%");
    expect(barWidth(5, 10)).toBe("50%");
    expect(barWidth(1, 1000)).toBe("1%");
  });

  it("divides only by more than zero", () => {
    expect(ratio(1, 0)).toBeNull();
    expect(ratio(1, 4)).toBe(0.25);
  });
});
