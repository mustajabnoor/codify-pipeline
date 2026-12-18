-- Form D: more website lookups (2026-12-18). The first real run saved 25
-- companies but looked up websites for only 10 (apollo_lookups_per_run), so
-- most of its best leads had no website and no email search. Every new
-- company now gets an Apollo lookup (an empty search costs no credit), and
-- Hunter's Domain Search by company name is asked when Apollo doesn't know it
-- (hunter_lookups_per_run: Hunter's free plan has 50 credits a month, shared
-- with contact finding). Values edited in the dashboard are kept.
update public.source_configs
set config = jsonb_set(config, '{form_d,apollo_lookups_per_run}', '25'::jsonb)
where source = 'funding' and name = 'default'
  and config #>> '{form_d,apollo_lookups_per_run}' = '10';

update public.source_configs
set config = jsonb_set(config, '{form_d,hunter_lookups_per_run}', '2'::jsonb)
where source = 'funding' and name = 'default'
  and config ? 'form_d' and not config -> 'form_d' ? 'hunter_lookups_per_run';
