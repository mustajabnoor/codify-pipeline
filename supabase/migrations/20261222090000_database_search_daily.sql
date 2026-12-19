-- Database search (Apollo / Prospeo) runs daily instead of weekly (owner's
-- decision, 2026-12-18). Same time, 07:45 Asia/Karachi (02:45 UTC), every day.
-- The daily summary and the Health page now treat it as a daily source: no run
-- in 26h is flagged (agent/summary.py, dashboard/src/lib/health.ts).
--
-- Data only. The time changes only where it is still the weekly default, so a
-- time set by hand is kept. Then, on PROD only (dev has no jobs), move the
-- pg_cron job:
--   select * from private.schedule_workflows();
--
-- Each run is capped as before (per saved search max_pages pages of 25 from
-- page 1; max_new_per_run new companies per platform; apollo_enrich_per_run
-- Apollo lookups), so a daily run spends up to the credits a weekly run did.

insert into private.workflow_schedules as s (workflow, cron, note) values
  ('database-search.yml', '45 2 * * *', '07:45 Asia/Karachi')
on conflict (workflow) do update
  set cron = excluded.cron, note = excluded.note, updated_at = now()
  where s.cron = '45 2 * * 1';

-- Informational (the schedule lives in private.workflow_schedules).
update public.source_configs
set schedule = '45 2 * * *'
where source = 'database_search'
  and name = 'default'
  and schedule = '45 2 * * 1';
