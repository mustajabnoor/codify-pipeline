import type { Metadata } from "next";
import { Suspense } from "react";

import { requireMember } from "@/lib/auth";
import { createClient } from "@/lib/supabase/server";

import { PerformanceView } from "./performance-view";

export const metadata: Metadata = { title: "Funnel" };

export default function PerformancePage() {
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">Funnel and sources</h1>
        <p className="text-sm text-muted-foreground">
          Every lead so far, by the source that first found it. Stages add up: a lead at Meeting also counts as
          approved, contacted and replied.
        </p>
      </div>
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading the funnel…</p>}>
        <Performance />
      </Suspense>
    </div>
  );
}

async function Performance() {
  await requireMember();
  const supabase = await createClient();
  const { data, error } = await supabase.from("v_source_performance").select("*");
  if (error) throw new Error(`Could not load source performance: ${error.message}`);

  return <PerformanceView data={data} />;
}
