-- Settings page limits (owner's request, 2026-12-19): three numbers team
-- members set from the dashboard instead of code or SQL.
--
-- * app_settings.apollo_contact_lookups_per_run (new): how many scored leads
--   per source run Apollo looks up a contact email for (was the code constant
--   MAX_LOOKUPS_PER_RUN["apollo"] = 20). 0 leaves Apollo out of contact
--   finding; Prospeo and Hunter still run.
-- * app_settings.queue_gap_minutes: minutes between queued emails (5-240).
--   It existed but could only be changed in SQL. A new gap applies to batches
--   queued after the change; emails already queued keep their times.
-- * Apollo new companies per day: source_configs (database_search, default)
--   config.apollo_enrich_per_run, which team members can already edit.
--
-- Apply to dev and prod before merging: the agent reads the new column (and
-- falls back to 20 when it can't).

alter table public.app_settings
  add column if not exists apollo_contact_lookups_per_run integer not null default 20
    check (apollo_contact_lookups_per_run between 0 and 100);

grant update (queue_gap_minutes, apollo_contact_lookups_per_run) on public.app_settings to authenticated;
