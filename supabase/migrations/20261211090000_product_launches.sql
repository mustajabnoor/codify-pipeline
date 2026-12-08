-- Phase 4.5: product launches (agent/sources/launches.py). Data only.
--
-- Product Hunt stays LOCKED (available = false, so its switch can't be turned
-- on): its API terms say "The Product Hunt API must not be used for commercial
-- purposes. If you would like to use it for your business, please contact us
-- at hello@producthunt.com", and finding sales leads is commercial. The
-- collector is built and tested; once Product Hunt agrees in writing, set the
-- PRODUCTHUNT_TOKEN GitHub secret and ship a migration with:
--
--   update public.source_platforms set available = true
--   where key = 'product_hunt';
--
-- then switch it on from the dashboard's Sources page.
--
-- BetaList stays unavailable: its terms allow its pages for "personal,
-- non-commercial transitory viewing" only.
--
-- The default config equals ProductLaunchSource.default_config (a test checks
-- it) and replaces the placeholder seed.sql wrote (producthunt_topics,
-- betalist, min_votes); a config already edited is kept. The source is
-- enabled: the platform switch decides whether anything is read, so the daily
-- run is a no-op while Product Hunt is locked.

insert into public.source_configs (source, name, config, schedule, enabled) values
(
  'product_launch', 'default',
  $config$
{
  "topics": [
    "SaaS",
    "Productivity",
    "Artificial Intelligence",
    "No-Code",
    "E-Commerce",
    "Marketing",
    "Fintech"
  ],
  "exclude_keywords": [
    "open source",
    "open-source",
    "nft",
    "web3"
  ],
  "min_votes": 0,
  "lookback_hours": 36,
  "max_posts": 20,
  "request_delay_seconds": 1
}
  $config$::jsonb,
  '45 3 * * *', true
)
on conflict (source, name) do update
set
  config = case
    when public.source_configs.config ? 'producthunt_topics' then excluded.config
    else public.source_configs.config
  end,
  schedule = excluded.schedule,
  enabled = true;
