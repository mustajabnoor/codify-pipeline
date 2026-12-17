-- Starter source configs. Edit them from the dashboard (Sources screen) later.
-- Sources not built yet are disabled.

insert into public.source_configs (source, name, config, schedule, enabled) values
(
  'job_posting', 'default',
  '{
    "rss_feeds": ["https://weworkremotely.com/categories/remote-full-stack-programming-jobs.rss",
                  "https://weworkremotely.com/categories/remote-front-end-programming-jobs.rss"],
    "title_keywords": ["bubble", "shopify", "react", "next.js", "full stack", "fullstack",
                       "mobile developer", "mobile engineer", "mobile app", "flutter", "ios",
                       "android", "no-code", "nocode", "webflow", "wordpress", "frontend",
                       "front end", "web developer", "app developer", "mvp"],
    "exclude_keywords": ["senior staff", "unpaid", "equity only"],
    "max_age_days": 30,
    "job_titles": ["bubble developer", "bubble.io developer", "shopify developer",
                   "react developer", "full stack developer", "mobile app developer",
                   "react native developer", "flutter developer", "no-code developer"],
    "apify_actors": []
  }',
  '0 3 * * *', true
),
(
  'funding', 'default',
  '{
    "form_d": {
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
    },
    "rss_feeds": [],
    "title_keywords": [
      "raise",
      "secure",
      "closes",
      "lands",
      "bags",
      "nabs",
      "snags",
      "grabs",
      "picks up",
      "funding",
      "pre-seed",
      "seed",
      "series a",
      "backed"
    ],
    "exclude_keywords": [
      "series b",
      "series c",
      "series d",
      "series e",
      "series f",
      "ipo",
      "acquire",
      "acquisition",
      "layoffs",
      "fund ii",
      "fund iii",
      "fund iv",
      "second fund",
      "debut fund",
      "new fund",
      "interim close",
      "tracker"
    ],
    "rounds": [
      "pre-seed",
      "seed",
      "series a"
    ],
    "unnamed_round_max": 15000000,
    "max_age_days": 7,
    "max_articles": 40
  }',
  '30 3 * * *', true
),
(
  'social', 'default',
  '{
    "subreddits": ["forhire", "startups", "SaaS", "Entrepreneur", "Bubble", "lovable", "SideProject"],
    "keywords": ["looking for a developer", "need a developer", "hire a developer",
                 "looking for an agency", "bubble developer", "app is broken",
                 "stripe checkout", "need help with my app"],
    "hiring_subreddits": ["forhire"],
    "hiring_keywords": ["developer", "programmer", "engineer", "app", "website", "web site",
                        "landing page", "bubble", "shopify", "wordpress", "webflow", "react",
                        "next.js", "flutter", "mvp", "saas", "no-code", "nocode", "stripe",
                        "full stack", "fullstack", "frontend", "backend", "ai integration"],
    "exclude_keywords": ["unpaid", "equity only", "rev share", "revenue share", "for exposure"],
    "max_age_days": 3,
    "max_posts": 15,
    "request_delay_seconds": 2
  }',
  '17 */4 * * *', true
),
(
  'tech_stack', 'default',
  '{
    "technologies": ["bubble", "shopify", "wordpress"],
    "max_mobile_pagespeed": 50,
    "countries": ["US", "GB", "CA", "AU", "AE"]
  }',
  '0 4 * * 1', false
),
(
  'google_maps', 'default',
  '{
    "cities": ["Dubai", "London", "Toronto", "Sydney", "New York"],
    "categories": ["dentist", "law firm", "real estate agency", "restaurant", "gym"],
    "signals": ["no_website", "broken_website", "slow_website"]
  }',
  '0 5 * * 2', false
),
(
  'product_launch', 'default',
  '{
    "topics": ["SaaS", "Productivity", "Artificial Intelligence", "No-Code", "E-Commerce",
               "Marketing", "Fintech"],
    "exclude_keywords": ["open source", "open-source", "nft", "web3"],
    "min_votes": 0,
    "lookback_hours": 36,
    "max_posts": 20,
    "request_delay_seconds": 1
  }',
  '45 3 * * *', true
),
(
  'agency_partner', 'default',
  '{
    "agency_types": ["marketing agency", "design agency", "branding agency", "seo agency"],
    "cities": ["London", "New York", "Dubai", "Toronto", "Sydney"],
    "exclude_if_services": ["web development", "app development", "software development"]
  }',
  '0 6 * * 3', false
)
on conflict (source, name) do nothing;
