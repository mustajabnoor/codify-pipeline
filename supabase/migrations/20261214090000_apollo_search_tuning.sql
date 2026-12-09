-- Database search: tune the Apollo searches after the first live dry run
-- (2026-12-09). "Fast-growing (Apollo)" returned 20 companies, 15 of them
-- auto-rejected: mostly staffing / recruiting firms (the keyword "software"
-- matches "software recruitment") and companies with their own engineering
-- teams. So:
--
-- * Apollo keyword tags name the kinds of product we build (marketplace,
--   no-code, bubble, shopify, mvp) instead of "saas" / "software".
-- * "Fast-growing (Apollo)" looks at 11-50 people (was 11-200) and excludes
--   NAICS 5613, employment services (not_organization_naics_codes[], allowed on
--   the free plan, checked live).
-- * exclude_industries (new, default staffing / recruiting): companies whose
--   industry contains one of these are dropped before any AI call, for every
--   platform. Added only where the config doesn't have it yet.
--
-- Data only. The Apollo searches are replaced by name, as in
-- 20261213090000_apollo_free_plan_searches.sql; Prospeo searches and anything
-- else are left as they are. The array below equals the Apollo entries of
-- DatabaseSearchSource.default_config (a test checks it).

with apollo(search) as (
  select jsonb_array_elements(
    $searches$
[
  {
    "name": "Recently funded (Apollo)",
    "platform": "apollo",
    "enabled": false,
    "note": "needs a paid Apollo plan: the free plan rejects these filters",
    "signal": "raised a round in the last 30 days",
    "filters": {
      "latest_funding_date_range[min]": "today-30",
      "organization_num_employees_ranges[]": [
        "1,50"
      ],
      "q_organization_keyword_tags[]": [
        "marketplace",
        "no-code",
        "bubble",
        "shopify",
        "mvp"
      ],
      "organization_locations[]": [
        "united states",
        "united kingdom",
        "canada",
        "australia",
        "united arab emirates",
        "germany",
        "netherlands",
        "france",
        "ireland",
        "sweden",
        "denmark",
        "norway",
        "finland",
        "spain",
        "belgium"
      ]
    }
  },
  {
    "name": "Hiring developers (Apollo)",
    "platform": "apollo",
    "enabled": false,
    "note": "needs a paid Apollo plan: the free plan rejects these filters",
    "signal": "posted a developer job we can fill in the last 14 days",
    "filters": {
      "q_organization_job_titles[]": [
        "bubble developer",
        "shopify developer",
        "react developer",
        "full stack developer",
        "fullstack developer",
        "mobile developer",
        "react native developer",
        "flutter developer"
      ],
      "organization_job_posted_at_range[min]": "today-14",
      "organization_num_employees_ranges[]": [
        "1,200"
      ],
      "organization_locations[]": [
        "united states",
        "united kingdom",
        "canada",
        "australia",
        "united arab emirates",
        "germany",
        "netherlands",
        "france",
        "ireland",
        "sweden",
        "denmark",
        "norway",
        "finland",
        "spain",
        "belgium"
      ]
    }
  },
  {
    "name": "Bubble / Shopify users (Apollo)",
    "platform": "apollo",
    "enabled": false,
    "note": "needs a paid Apollo plan: the free plan rejects these filters",
    "signal": "runs on Bubble or Shopify",
    "filters": {
      "currently_using_any_of_technology_uids[]": [
        "bubble",
        "shopify"
      ],
      "organization_num_employees_ranges[]": [
        "1,50"
      ],
      "organization_locations[]": [
        "united states",
        "united kingdom",
        "canada",
        "australia",
        "united arab emirates",
        "germany",
        "netherlands",
        "france",
        "ireland",
        "sweden",
        "denmark",
        "norway",
        "finland",
        "spain",
        "belgium"
      ]
    }
  },
  {
    "name": "Fast-growing (Apollo)",
    "platform": "apollo",
    "signal": "headcount grew 20%+ in the last 6 months",
    "filters": {
      "organization_headcount_growth_past_n_months": "6",
      "organization_headcount_growth_range[min]": "20",
      "organization_num_employees_ranges[]": [
        "11,50"
      ],
      "q_organization_keyword_tags[]": [
        "marketplace",
        "no-code",
        "bubble",
        "shopify",
        "mvp"
      ],
      "not_organization_naics_codes[]": [
        "5613"
      ],
      "organization_locations[]": [
        "united states",
        "united kingdom",
        "canada",
        "australia",
        "united arab emirates",
        "germany",
        "netherlands",
        "france",
        "ireland",
        "sweden",
        "denmark",
        "norway",
        "finland",
        "spain",
        "belgium"
      ]
    }
  }
]
    $searches$::jsonb
  )
)
update public.source_configs c
set config = jsonb_set(
  c.config,
  '{searches}',
  (
    select jsonb_agg(coalesce(a.search, s.elem) order by s.ord)
    from jsonb_array_elements(c.config -> 'searches') with ordinality as s (elem, ord)
    left join apollo a
      on a.search ->> 'name' = s.elem ->> 'name' and s.elem ->> 'platform' = 'apollo'
  )
)
where c.source = 'database_search'
  and c.name = 'default'
  and jsonb_typeof(c.config -> 'searches') = 'array'
  and jsonb_array_length(c.config -> 'searches') > 0;

update public.source_configs
set config = config || jsonb_build_object('exclude_industries', '["staffing", "recruiting"]'::jsonb)
where source = 'database_search'
  and name = 'default'
  and not config ? 'exclude_industries';
