import type { Database } from "@/lib/database.types";
import { LEAD_SOURCES, type LeadSource } from "@/lib/labels";

/**
 * The Funnel and Source performance screen, read from `v_source_performance`:
 * one row per lead source (all 8, even with no leads). Stages are cumulative,
 * so a lead in `meeting` also counts as approved, contacted and replied.
 */

export type ViewRow = Database["public"]["Views"]["v_source_performance"]["Row"];

export type StageKey = "leads" | "approved" | "contacted" | "replied" | "meetings" | "won";

export const STAGES: readonly { key: StageKey; label: string }[] = [
  { key: "leads", label: "Found" },
  { key: "approved", label: "Approved" },
  { key: "contacted", label: "Contacted" },
  { key: "replied", label: "Replied" },
  { key: "meetings", label: "Meeting" },
  { key: "won", label: "Won" },
];

export type SourceRow = { source: LeadSource } & Record<StageKey, number> & {
    replyRate: number | null;
    winRate: number | null;
  };

export type FunnelStep = {
  key: StageKey;
  label: string;
  count: number;
  /** Share of all leads found, 0–1; null when no leads. */
  ofFound: number | null;
  /** Share of the step before; null for the first step or when that step is 0. */
  ofPrevious: number | null;
};

/** n / d, or null when d is 0. */
export function ratio(n: number, d: number): number | null {
  return d > 0 ? n / d : null;
}

function count(value: number | string | null | undefined): number {
  const n = Number(value ?? 0);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

/** View rows as numbers, one per lead source in enum order (missing ones as zeros). */
export function toSourceRows(raw: readonly ViewRow[]): SourceRow[] {
  const bySource = new Map(raw.filter((r) => r.source).map((r) => [r.source as LeadSource, r]));
  return LEAD_SOURCES.map((source) => {
    const r = bySource.get(source);
    const row = {
      source,
      leads: count(r?.leads),
      approved: count(r?.approved),
      contacted: count(r?.contacted),
      replied: count(r?.replied),
      meetings: count(r?.meetings),
      won: count(r?.won),
    };
    return { ...row, replyRate: ratio(row.replied, row.contacted), winRate: ratio(row.won, row.contacted) };
  });
}

/** All sources added up, with reply and win rates over contacted like the view. */
export function totals(rows: readonly SourceRow[]): Omit<SourceRow, "source"> {
  const sum = (key: StageKey) => rows.reduce((total, r) => total + r[key], 0);
  const t = {
    leads: sum("leads"),
    approved: sum("approved"),
    contacted: sum("contacted"),
    replied: sum("replied"),
    meetings: sum("meetings"),
    won: sum("won"),
  };
  return { ...t, replyRate: ratio(t.replied, t.contacted), winRate: ratio(t.won, t.contacted) };
}

/** Found → Approved → Contacted → Replied → Meeting → Won, with the share kept at each step. */
export function funnel(rows: readonly SourceRow[]): FunnelStep[] {
  const t = totals(rows);
  return STAGES.map(({ key, label }, i) => ({
    key,
    label,
    count: t[key],
    ofFound: ratio(t[key], t.leads),
    ofPrevious: i === 0 ? null : ratio(t[key], t[STAGES[i - 1].key]),
  }));
}

/**
 * Sources ranked by what matters: meetings, then wins, then replies, then
 * leads found; ties keep enum order.
 */
export function rankSources(rows: readonly SourceRow[]): SourceRow[] {
  const order = (r: SourceRow) => LEAD_SOURCES.indexOf(r.source);
  return [...rows].sort(
    (a, b) =>
      b.meetings - a.meetings || b.won - a.won || b.replied - a.replied || b.leads - a.leads || order(a) - order(b),
  );
}

/** "42%", "4.5%" under 10%, "0%", or "—" when there is nothing to divide by. */
export function formatPercent(value: number | null): string {
  if (value === null) return "—";
  const pct = value * 100;
  if (pct === 0) return "0%";
  if (pct < 10) return `${Number(pct.toFixed(1))}%`;
  return `${Math.round(pct)}%`;
}

/** Bar width as a CSS percentage of the largest value; 0 draws no bar. */
export function barWidth(value: number, max: number): string {
  if (value <= 0 || max <= 0) return "0%";
  return `${Math.max((value / max) * 100, 1)}%`;
}
