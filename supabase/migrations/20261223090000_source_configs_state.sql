-- source_configs.state: what the agent keeps between runs of a source, apart
-- from its settings (config). First use: database search page cursors, so a
-- daily run continues each saved search where the last run stopped instead of
-- re-reading page 1:
--   {"pages": {"apollo:Fast-growing (Apollo)": {"next": 3, "filters": "<hash>"}}}
--
-- Written by the agent (service role) at the end of a real run; dry runs never
-- write it. The existing team-member policies cover the column. Additive: apply
-- to dev and prod before the agent code that reads it is merged.

alter table public.source_configs
  add column if not exists state jsonb not null default '{}'::jsonb;

comment on column public.source_configs.state is
  'Written by the agent between runs (e.g. database search page cursors); not settings.';
