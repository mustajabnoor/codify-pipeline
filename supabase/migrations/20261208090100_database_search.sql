-- Phase 4.3: database search (agent/sources/database.py). Saved company
-- searches run weekly on Apollo and Prospeo; matches become leads with source
-- database_search. Data only.
--
-- Both platforms are available but ship switched off: switch them on from the
-- dashboard's Sources page once APOLLO_API_KEY / PROSPEO_API_KEY are set as
-- GitHub Actions secrets. The default config below equals the collector's
-- DatabaseSearchSource.default_config (a test checks it); edit the searches
-- in source_configs. Prospeo filters can be copied from its dashboard
-- ("Search API"); Apollo filters are its query parameters, with "today-N"
-- for dates.

insert into public.source_platforms (key, source, name, available, enabled, needs_ai, sort_order) values
  ('apollo',  'database_search', 'Apollo',  true, false, false, 10),
  ('prospeo', 'database_search', 'Prospeo', true, false, false, 20)
on conflict (key) do nothing;

insert into public.source_configs (source, name, config, schedule, enabled) values
(
  'database_search', 'default',
  $config$
{
  "searches": [
    {
      "name": "Recently funded (Prospeo)",
      "platform": "prospeo",
      "signal": "raised a pre-seed, seed or Series A round in the last 30 days",
      "filters": {
        "company_funding": {
          "stage": [
            "Pre seed",
            "Seed",
            "Series A"
          ],
          "funding_date": 30
        },
        "company_headcount_range": [
          "1-10",
          "11-20",
          "21-50"
        ],
        "company_industry": {
          "include": [
            "Software Development",
            "IT Services and IT Consulting",
            "Technology, Information and Internet"
          ]
        },
        "company_location_search": {
          "include": [
            "United States",
            "United Kingdom",
            "Canada",
            "Australia",
            "United Arab Emirates",
            "Germany",
            "Netherlands",
            "France",
            "Ireland",
            "Sweden",
            "Denmark",
            "Norway",
            "Finland",
            "Spain",
            "Belgium"
          ]
        }
      }
    },
    {
      "name": "Hiring developers (Prospeo)",
      "platform": "prospeo",
      "signal": "hiring for a developer role we can fill",
      "filters": {
        "company_job_posting_hiring_for": {
          "include": [
            "bubble developer",
            "shopify developer",
            "react developer",
            "full stack developer",
            "fullstack developer",
            "mobile developer",
            "react native developer",
            "flutter developer"
          ],
          "match_type": "contains"
        },
        "company_headcount_range": [
          "1-10",
          "11-20",
          "21-50",
          "51-100",
          "101-200"
        ],
        "company_location_search": {
          "include": [
            "United States",
            "United Kingdom",
            "Canada",
            "Australia",
            "United Arab Emirates",
            "Germany",
            "Netherlands",
            "France",
            "Ireland",
            "Sweden",
            "Denmark",
            "Norway",
            "Finland",
            "Spain",
            "Belgium"
          ]
        }
      }
    },
    {
      "name": "Bubble / Shopify users (Prospeo)",
      "platform": "prospeo",
      "signal": "runs on Bubble or Shopify",
      "filters": {
        "company_technology": {
          "include": [
            "Bubble",
            "Shopify"
          ]
        },
        "company_headcount_range": [
          "1-10",
          "11-20",
          "21-50"
        ],
        "company_location_search": {
          "include": [
            "United States",
            "United Kingdom",
            "Canada",
            "Australia",
            "United Arab Emirates",
            "Germany",
            "Netherlands",
            "France",
            "Ireland",
            "Sweden",
            "Denmark",
            "Norway",
            "Finland",
            "Spain",
            "Belgium"
          ]
        }
      }
    },
    {
      "name": "Fast-growing (Prospeo)",
      "platform": "prospeo",
      "signal": "headcount grew 20%+ in the last 6 months",
      "filters": {
        "company_headcount_growth": {
          "timeframe_month": 6,
          "min": 20
        },
        "company_headcount_range": [
          "11-20",
          "21-50",
          "51-100",
          "101-200"
        ],
        "company_industry": {
          "include": [
            "Software Development",
            "IT Services and IT Consulting",
            "Technology, Information and Internet"
          ]
        },
        "company_location_search": {
          "include": [
            "United States",
            "United Kingdom",
            "Canada",
            "Australia",
            "United Arab Emirates",
            "Germany",
            "Netherlands",
            "France",
            "Ireland",
            "Sweden",
            "Denmark",
            "Norway",
            "Finland",
            "Spain",
            "Belgium"
          ]
        }
      }
    },
    {
      "name": "Recently funded (Apollo)",
      "platform": "apollo",
      "signal": "raised a round in the last 30 days",
      "filters": {
        "latest_funding_date_range[min]": "today-30",
        "organization_num_employees_ranges[]": [
          "1,50"
        ],
        "organization_industries[]": [
          "information technology & services",
          "computer software",
          "internet"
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
        "organization_industries[]": [
          "information technology & services",
          "computer software",
          "internet"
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
  ],
  "max_new_per_run": 25,
  "apollo_enrich_per_run": 20
}
  $config$::jsonb,
  '45 2 * * 1', true
)
on conflict (source, name) do nothing;
