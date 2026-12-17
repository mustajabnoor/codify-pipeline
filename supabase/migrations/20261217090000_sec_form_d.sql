-- Funding source: SEC Form D filings replace the news feeds (Phase 4.8).
--
-- 2026-12-17: none of the three funding news feeds may be read by the agent.
-- EU-Startups and Tech Funding News answer automated requests with a
-- Cloudflare bot challenge (HTTP 403 from any server); Crunchbase's Terms of
-- Service forbid crawling or scraping any page of its sites by automated
-- means. They are locked (unavailable, switched off) like Product Hunt; the
-- news-feed code stays for feeds we are allowed to use.
--
-- SEC Form D (agent/sources/form_d.py) is public government data: a company
-- files it within 15 days of the first sale in a private round. The agent
-- reads EDGAR's daily form index and each new filing, keeps young tech
-- companies with small rounds and finds their website with Apollo (up to 10
-- companies a run, 2 credits each). SEC asks automated readers to name the
-- company and a contact address in the User-Agent (form_d.user_agent).
--
-- The platform ships switched off: turn it on on the Sources page.

insert into public.source_platforms (key, source, name, available, enabled, needs_ai, sort_order) values
  ('sec_form_d', 'funding', 'SEC Form D', true, false, true, 5)
on conflict (key) do nothing;

update public.source_platforms
set available = false, enabled = false
where key in ('eu_startups', 'tech_funding_news', 'crunchbase_news');

-- The default config: no news feeds, and the Form D settings. Edits made in
-- the dashboard are kept: form_d is only added where it is missing.
update public.source_configs
set config = config || jsonb_build_object(
  'rss_feeds', '[]'::jsonb,
  'form_d', $form_d$
{
  "user_agent": "Codify Labs hello@codifylabs.org",
  "lookback_days": 3,
  "industries": [
    "Other Technology",
    "Computers",
    "Telecommunications"
  ],
  "exclude_entity_types": [
    "Limited Partnership"
  ],
  "exclude_name_keywords": [
    "fund",
    "l.p.",
    "lp",
    "spv",
    "capital",
    "partners",
    "investments",
    "investors",
    "holdings llc",
    "reit",
    "properties",
    "realty",
    "trust",
    "series"
  ],
  "min_amount_sold": 50000,
  "max_amount_sold": 20000000,
  "max_age_days": 120,
  "max_new_per_run": 25,
  "apollo_lookups_per_run": 10,
  "request_delay_seconds": 0.25
}
$form_d$::jsonb
)
where source = 'funding' and name = 'default' and not config ? 'form_d';
