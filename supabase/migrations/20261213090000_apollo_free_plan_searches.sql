-- Apollo's free plan rejects "advanced filters" with HTTP 422 ("Cannot access
-- advanced filters ... on free plan"): funding dates, job titles / posting
-- dates and technologies, checked live 2026-12-09. So:
--
-- * "Recently funded", "Hiring developers" and "Bubble / Shopify users" (Apollo)
--   get "enabled": false and a note. On a paid Apollo plan, switch them back
--   on by setting "enabled" to true in their config.
-- * "Fast-growing (Apollo)" stays on. Its industry filter used
--   organization_industries[], which Apollo doesn't have (it was silently
--   ignored); it now filters by company keywords (q_organization_keyword_tags[]),
--   which every plan allows.
--
-- Data only. The four Apollo searches are replaced by name in the default
-- config; Prospeo searches and anything else in it are left as they are. The
-- array below equals the Apollo entries of DatabaseSearchSource.default_config
-- (a test checks it).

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
        "saas",
        "software",
        "marketplace",
        "e-commerce"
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
        "11,200"
      ],
      "q_organization_keyword_tags[]": [
        "saas",
        "software",
        "marketplace",
        "e-commerce"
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
