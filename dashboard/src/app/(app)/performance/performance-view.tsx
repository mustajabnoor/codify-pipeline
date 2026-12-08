import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableFooter, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { SOURCE_LABELS } from "@/lib/labels";
import {
  barWidth,
  type FunnelStep,
  formatPercent,
  funnel,
  rankSources,
  type SourceRow,
  STAGES,
  toSourceRows,
  totals,
  type ViewRow,
} from "@/lib/performance";
import { cn } from "@/lib/utils";

/** The funnel, the meetings chart and the per-source table, from `v_source_performance` rows. */
export function PerformanceView({ data }: { data: readonly ViewRow[] }) {
  const rows = rankSources(toSourceRows(data));
  const steps = funnel(rows);

  return (
    <div className="space-y-4">
      <div className="grid gap-4 lg:grid-cols-2">
        <FunnelCard steps={steps} />
        <MeetingsCard rows={rows} />
      </div>
      <SourceTable rows={rows} />
      <p className="text-xs text-muted-foreground">
        Stages follow each lead&apos;s current status, so a lead later marked lost or nurture keeps contacted and
        replied but no longer counts as a meeting.
      </p>
    </div>
  );
}

/**
 * One horizontal bar per row: name (with an optional note under it), the bar
 * from a shared baseline, the figure at its end. Every figure is printed, so
 * the tooltip only repeats it.
 */
function BarRow({
  label,
  note,
  value,
  max,
  title,
}: {
  label: string;
  note?: string;
  value: number;
  max: number;
  title: string;
}) {
  return (
    <li
      className="grid grid-cols-[7.5rem_1fr_3rem] items-center gap-3 py-1.5 sm:grid-cols-[9rem_1fr_3.5rem]"
      title={title}
    >
      <div className="min-w-0">
        <div className="truncate text-sm">{label}</div>
        {note && <div className="truncate text-xs text-muted-foreground">{note}</div>}
      </div>
      <div className="flex h-6 items-center border-l border-border" aria-hidden>
        <div
          className="h-4 rounded-r-[4px] bg-chart-bar transition-opacity hover:opacity-80"
          style={{ width: barWidth(value, max) }}
        />
      </div>
      <div className="text-right text-sm font-medium tabular-nums">{value.toLocaleString("en-US")}</div>
    </li>
  );
}

function FunnelCard({ steps }: { steps: FunnelStep[] }) {
  const found = steps[0].count;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Funnel</CardTitle>
        <CardDescription>Leads at each stage, all sources together.</CardDescription>
      </CardHeader>
      <CardContent>
        {found === 0 ? (
          <p className="text-sm text-muted-foreground">No leads yet.</p>
        ) : (
          <ol>
            {steps.map((step, i) => {
              const note =
                i === 0 ? undefined : `${formatPercent(step.ofPrevious)} of ${steps[i - 1].label.toLowerCase()}`;
              return (
                <BarRow
                  key={step.key}
                  label={step.label}
                  note={note}
                  value={step.count}
                  max={found}
                  title={`${step.label}: ${step.count.toLocaleString("en-US")} (${formatPercent(step.ofFound)} of found${note ? `, ${note}` : ""})`}
                />
              );
            })}
          </ol>
        )}
      </CardContent>
    </Card>
  );
}

function MeetingsCard({ rows }: { rows: SourceRow[] }) {
  const max = Math.max(...rows.map((r) => r.meetings));
  const withMeetings = rows.filter((r) => r.meetings > 0);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Meetings by source</CardTitle>
        <CardDescription>Which sources turn into meetings, not just leads.</CardDescription>
      </CardHeader>
      <CardContent>
        {withMeetings.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No meetings yet. Once a lead reaches Meeting, its source is ranked here; the table below shows leads and
            replies per source until then.
          </p>
        ) : (
          <ol>
            {withMeetings.map((r) => (
              <BarRow
                key={r.source}
                label={SOURCE_LABELS[r.source]}
                note={`${r.won} won`}
                value={r.meetings}
                max={max}
                title={`${SOURCE_LABELS[r.source]}: ${r.meetings} ${r.meetings === 1 ? "meeting" : "meetings"}, ${r.won} won, from ${r.leads} leads`}
              />
            ))}
          </ol>
        )}
      </CardContent>
    </Card>
  );
}

const RATE_COLUMNS = [
  { key: "replyRate", label: "Reply rate" },
  { key: "winRate", label: "Win rate" },
] as const;

function SourceTable({ rows }: { rows: SourceRow[] }) {
  const total = totals(rows);
  return (
    <Card>
      <CardHeader>
        <CardTitle>By source</CardTitle>
        <CardDescription>
          Ranked by meetings, then wins, replies and leads. Rates are over leads contacted.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="divide-y rounded-lg border md:hidden">
          {rows.map((r) => (
            <MobileRow key={r.source} name={SOURCE_LABELS[r.source]} row={r} />
          ))}
          <MobileRow name="All sources" row={total} className="bg-muted/50" />
        </ul>

        <div className="hidden md:block">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Source</TableHead>
                {STAGES.map((s) => (
                  <TableHead key={s.key} className="text-right">
                    {s.label}
                  </TableHead>
                ))}
                {RATE_COLUMNS.map((c) => (
                  <TableHead key={c.key} className="text-right">
                    {c.label}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((r) => (
                <TableRow key={r.source}>
                  <TableCell className="font-medium">{SOURCE_LABELS[r.source]}</TableCell>
                  {STAGES.map((s) => (
                    <TableCell key={s.key} className="text-right tabular-nums">
                      {r[s.key].toLocaleString("en-US")}
                    </TableCell>
                  ))}
                  {RATE_COLUMNS.map((c) => (
                    <TableCell key={c.key} className="text-right tabular-nums">
                      {formatPercent(r[c.key])}
                    </TableCell>
                  ))}
                </TableRow>
              ))}
            </TableBody>
            <TableFooter>
              <TableRow>
                <TableCell className="font-medium">All sources</TableCell>
                {STAGES.map((s) => (
                  <TableCell key={s.key} className="text-right tabular-nums">
                    {total[s.key].toLocaleString("en-US")}
                  </TableCell>
                ))}
                {RATE_COLUMNS.map((c) => (
                  <TableCell key={c.key} className="text-right tabular-nums">
                    {formatPercent(total[c.key])}
                  </TableCell>
                ))}
              </TableRow>
            </TableFooter>
          </Table>
        </div>
      </CardContent>
    </Card>
  );
}

/** A source on phones: its name, then each figure kept on one line with its label. */
function MobileRow({ name, row, className }: { name: string; row: Omit<SourceRow, "source">; className?: string }) {
  const figures: [string, string][] = [
    ...STAGES.map((s): [string, string] => [s.label, row[s.key].toLocaleString("en-US")]),
    ["Reply rate", formatPercent(row.replyRate)],
    ["Win rate", formatPercent(row.winRate)],
  ];
  return (
    <li className={cn("space-y-1 p-3 text-sm", className)}>
      <div className="font-medium">{name}</div>
      <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-muted-foreground">
        {figures.map(([label, value]) => (
          <span key={label} className="whitespace-nowrap">
            {label} <span className="font-medium text-foreground tabular-nums">{value}</span>
          </span>
        ))}
      </div>
    </li>
  );
}
