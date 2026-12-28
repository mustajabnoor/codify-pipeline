# Codify Pipeline — Project Brief for Claude

Read this file fully at the start of every session. It holds every product and technical decision made so far. If a task conflicts with this file, stop and ask before proceeding.

## 1. What this is

**Codify Pipeline** is an internal lead-generation system for **Codify Labs**, a software development agency based in Lahore, Pakistan (owner: Mustajab Noor, Co-founder / Tech Lead).

An agent runs on a schedule, watches the web for **buying signals** (someone who needs a developer *right now*), turns each signal into a qualified lead with business + contact details, scores it with AI, drafts a personalized outreach message, and stores everything in one database. A dashboard at **https://pipeline.codify-labs.com** lets the team review, approve and track leads from desktop or phone.

**Nothing is ever sent to a lead automatically.** Humans approve every outreach, and an email goes out only when a team member sends it from the dashboard: Send on one lead, or a confirmed batch from the Leads list that goes out one email every 15 minutes (with Apollo as sender, each send enrolls the contact in a sequence, which then sends its steps on its own schedule).

### Services Codify Labs sells (used for scoring and messaging)
- MVP / web and mobile app development (incl. Bubble.io — 5+ yrs, Stripe Connect marketplaces)
- App / SaaS development for startups
- AI integration into existing apps and businesses
- Shopify store development and optimization
- Fast, high-converting lead-generation landing pages
- 3D animated business websites
- White-label development for agencies without in-house devs

### Users
- Mustajab only (single user, private tool). Timezone: Asia/Karachi (UTC+5). Dashboard access is limited to emails in the `team_members` table, so another user can be added later without code changes.

## 2. Tech stack (decided — do not change without asking)

| Part | Choice |
|---|---|
| Agent / collectors | **Python 3.12** (managed with **uv**), `httpx`, `pydantic`, `supabase` client, `playwright` (only where a real browser is needed) |
| AI | **Claude API** (Anthropic Python SDK) for extraction, scoring, message drafting |
| Database + auth | **Supabase** (Postgres, Supabase Auth, Row Level Security) |
| Dashboard | **Next.js (App Router) + TypeScript + Tailwind + shadcn/ui**, hosted on **Vercel** at `pipeline.codify-labs.com`; npm, Node 22, exact versions pinned |
| Scheduling | **GitHub Actions** workflows (one per source), started on time by **Supabase pg_cron** via `workflow_dispatch` (GitHub's own cron ran hours late) |
| Alerts | **Slack** — daily summary + run alerts via an Incoming Webhook (phase 2); `/run <source>` slash command via a dashboard API route that triggers the source's GitHub workflow (phase 3) |
| Email sending | **Send button** on lead detail and a **send queue** from the Leads list (approved drafts only, human click / confirmed batch, one email per 15 min), with the sender chosen on the dashboard's Settings page: the **Gmail API** from `hello@codifylabs.org` (sends at once) or an **Apollo sequence** (enrolls the contact). Instantly/Smartlead dropped |

## 3. Repository layout

```
/agent                 Python lead collector
  /sources             one module per source (job_posts.py, funding.py, ...)
  /enrich              contact finding + email verification
  /ai                  Claude prompts: extract, score, draft
  /core                db client, dedupe, models, config, logging
  main.py              CLI: python -m agent run <source> [--dry-run]
  tests/
/dashboard             Next.js app
/supabase
  /migrations          SQL migrations (source of truth for schema)
  seed.sql
/.github/workflows     cron jobs per source + CI (lint, tests)
CLAUDE.md
README.md
.env.example           every required variable, no real values
```

## 4. Lead sources (all 8 are in scope; Upwork is deliberately EXCLUDED)

| # | Source | Buying signal | How to collect | Cadence |
|---|---|---|---|---|
| 1 | **Job postings** | Company hiring a Bubble / Shopify / React / full-stack / mobile developer | RemoteOK JSON API (its RSS is gone), We Work Remotely RSS, Apify job scrapers (LinkedIn Jobs, Indeed), Wellfound | Daily |
| 2 | **Funding** | Startup just raised pre-seed / seed / Series A | **SEC Form D** filings (EDGAR, public data), website via Apollo. The news feeds (EU-Startups, Tech Funding News, Crunchbase News) are **locked**: two block bots, Crunchbase's terms forbid automated reading (§5) | Daily |
| 3 | **Social listening** | Public post asking for a developer/agency or describing a broken app | Reddit (public RSS for now; API once keys are approved) — r/forhire, r/startups, r/SaaS, r/Entrepreneur, r/Bubble, r/lovable, r/SideProject; F5Bot alerts, Indie Hackers later | Every 4 hours |
| 4 | **Tech-stack detection** | Site on Bubble / Shopify / WordPress that is slow or broken | BuiltWith / Wappalyzer / Store Leads lists + Google PageSpeed Insights API | Weekly batch |
| 5 | **Google Maps** | Local business with no website on Google Maps | Google Places API (New) Text Search by city + business type; **place IDs only** are stored (Google's terms), details shown live on the Local businesses page (§5, §8). Apify's Google Maps scraper is out (Google's terms forbid scraping) | Weekly |
| 6 | **Product launches** | New product launched, founder likely needs help scaling/fixing | Product Hunt API (GraphQL), **locked** until Product Hunt allows commercial use (§5). BetaList dropped: its terms forbid commercial use | Daily |
| 7 | **Agency partners** | Marketing/design agency with no development service | Clutch + Google Maps searches; check service list on their site | Weekly |
| 8 | **Database search** | Company matching a saved search: recently funded, hiring developers, on Bubble / Shopify, growing fast | Apollo and Prospeo company search APIs (B2B databases) | Daily |

Search keywords, subreddits, cities, categories and job titles live in the `source_configs` table, **not in code**, so they can be edited from the dashboard.

Each source collects from one or more **source platforms** (RemoteOK, We Work Remotely, EU-Startups, Reddit, ...), listed in the `source_platforms` table with an on/off switch on the dashboard's Sources page. Platforms not built yet are listed with `available = false` and can't be switched on (a check constraint enforces it); the migration that ships a platform flips it to available.

## 5. Pipeline (same for every source)

```
collect → normalize → dedupe → AI: extract + score fit + explain
        → enrich (decision-maker + email) → verify email → AI: draft message
        → save as status "new" → human approves in dashboard → contacted via email / DM / WhatsApp
```

Enrichment runs after scoring and before drafting, so the draft can address the contact found. **Every lead is searched and drafted, whatever its score** (owner's decision, 2026-12-21: all leads should have an email and be ready to send); a score of 1–3 still marks the lead `rejected`, so it stays out of the send queue until someone approves it.

- **Dedupe key:** normalized website domain (lowercase, no `www.`, no path). Leads without a domain (e.g. a Reddit user) dedupe on `source_url`. If a known company appears via a new source, **add a new signal to the existing lead** — never create a duplicate lead.
- **Do-not-contact:** check `do_not_contact` (by email and domain) before inserting or enriching. Skip matches.
- **Enrichment:** Apollo, Prospeo and Hunter.io find the contact; MillionVerifier verifies it. Store the verification result; never mark an email valid without a verifier response (a provider's own "verified" doesn't count).
  - Implemented in `agent/enrich/`. Every new lead is searched (no score threshold since 2026-12-21; Reddit leads, a person not a company, are skipped as "no company"). Providers are asked in `PROVIDER_ORDER` (Apollo → Prospeo → Hunter; only those with a key) until one gives a usable email, each with its own per-run cap (`MAX_LOOKUPS_PER_RUN`: Apollo 20, Prospeo 20, Hunter 10; Hunter's free plan has 50 credits a month). Apollo's cap is set on the dashboard's Settings page ("Contact lookups per run", `app_settings.apollo_contact_lookups_per_run`, 0–100; 0 leaves Apollo out of contact finding); `build_enricher` in `agent/main.py` reads it and falls back to 20 when it can't.
  - **Leads without a website:** (1) the website is looked up by company name (`agent/enrich/website.py`, shared with Form D: Apollo company search + Organization Enrichment, then Hunter's domain by company name, exact normalized-name match only, city as tie-break; `WEBSITE_LOOKUPS_PER_RUN` Apollo 20, Hunter 2; not for SEC Form D leads, whose source already tried), then the usual domain search; (2) with none found, a named decision-maker (a Form D executive, a founder named in a post) is looked up by name and company (`ContactFinder.name_finder`: Apollo People Match with `organization_name`, Prospeo Enrich Person with `company_name`, Hunter Email Finder with `company`). Such an email is kept only when the provider lists the same company as the person's employer and the address isn't at a free email provider (`FREE_MAIL_DOMAINS` in `agent/core/normalize.py`); its domain becomes the lead's website (`metadata.enrichment.domain_from`, e.g. `apollo:name_finder`). A domain that is already another lead's merges the new candidate into that lead (the usual duplicate path); for a stored lead it's left unset and only the contact is added. With neither a website nor a named person the note is `no website or named person`.
  - **Email catch-up** (`email_backlog` in `agent/main.py`, after `score_backlog`): each source run also takes up to 30 (`EMAIL_BACKLOG_PER_RUN`) of its scored leads (new, reviewing or rejected) that have no email and whose first signal shows no finished search under the current rules (no note; `score below 6` / `no domain` / `run limit reached` / `provider stopped`; or an `error` note, where every lookup failed: `needs_email_search` in `agent/core/db.py`), oldest first. Each gets the contact search and, if it has no draft (the leads once rejected without one), a draft (`Assessor.complete`), saved by `repo.save_enrichment` with a `contact_search` activity. It uses the run's enricher, so it comes out of the same per-run caps after the new leads; leads cut by a cap are retried on a later run. Once no provider has lookups left (every one stopped, e.g. out of credits, or at its cap: `Enricher.can_search`), the catch-up stops and leaves the rest as they are. A website lookup that only met stopped or failing providers counts as not done (`run limit reached`), not as `no website or named person`. No catch-up when the run has no contact search (no keys, or a dry run without `--enrich`). Started 2026-12-21 with about 219 leads without an email.
  - A founder/CEO named in the signal is looked up by name (Hunter email finder, Apollo People Enrichment by name + domain, Prospeo Enrich Person by name + website); otherwise a domain search lists people, ranked most senior first (founder/CEO → CTO/COO → engineering/product heads, then generic inboxes like info@).
  - Apollo's People Search (no credits) and Prospeo's Search Person (1 credit per page with results) return people **without** emails; the enricher ranks them and reveals one at a time (Apollo match by id, Prospeo enrich by `person_id` with `only_verified_email`, 1 credit each), so credits go only on people actually tried. Masked emails (`*`) are ignored, and an email must be at the lead's domain (Apollo also matches people who used to work there).
  - Each lead gets at most one found contact (primary, unless it already has one), verified by MillionVerifier: ok → valid, catch_all → catch_all, unknown → risky, invalid/disposable → invalid (that address is dropped and the next person tried: 2 people per provider and lead, and an address rejected once isn't checked again by the next provider). Without a verifier response the email stays `unverified`. Found emails on `do_not_contact` are never used. `contacts.found_via` is `<provider>:<method>`, e.g. `apollo:domain_search`.
  - The outcome (or the reason it was skipped) is stored in the signal's `metadata.enrichment`: the provider that found it (or the last one asked), the method, the verifier's raw verdicts, and `attempts` when more than one provider was asked.
  - A failed lookup is recorded in `agent_runs.errors` and the next provider is asked. A rejected key, used-up credits, a plan without the endpoint or a rate limit turns that provider off for the rest of the run (one error, so the run is `partial` and Slack alerts); the others carry on.
  - Real runs enrich when any of `APOLLO_API_KEY`, `PROSPEO_API_KEY`, `HUNTER_API_KEY` is set (with none, a warning is logged; a missing `MILLIONVERIFIER_API_KEY` leaves emails unverified). Dry runs enrich only with `--enrich`, so testing a source spends no credits.
- **Every run** writes a row to `agent_runs` with counts and errors.
- **Source platforms:** every lead and signal records its platform (`leads.source_platform` = the platform of the signal that created it, `signals.platform`), mapped from the feed's host in `agent/core/platforms.py` (`PLATFORM_HOSTS`; a test checks it against the migration). A collector lists its platforms in `Source.platforms` and skips feeds of platforms switched off; a feed from an unknown host is still read, with no platform. When every platform of a source is off, its run is a no-op. At the end of a run each platform that was on gets `last_run_at`, `last_run_status` (failed = its feed never answered, partial = some of its items failed), item / new-lead counts and its first error.
- **Claude AI switch** (`app_settings.ai_enabled`, Sources page): off means runs still collect, but new leads are saved **unscored** (no score, draft or contact search), and sources that need AI to read (`needs_ai`, funding news) are skipped. Once it's back on, each run of a source then scores, enriches and drafts up to 20 (`BACKLOG_PER_RUN`) of its unscored `new` leads, oldest first (`score_backlog` in `agent/main.py`). Unscored = `fit_score is null and status = 'new'`; leads moved on by hand are left alone. Dry runs honour the switch too.
- **Every collector supports `--dry-run`** (no DB writes, prints what it would insert as JSON lines; reads Supabase for dedupe when credentials are set).
- **Company domain from text:** collectors whose source gives no website (job boards) take the company's domain from links in the post, accepting only hosts that contain the company name (`company_domain_from_text` in `agent/core/normalize.py`). When unsure it returns none: a wrong domain would merge two companies.
- **Domain-less duplicates are accepted:** the same company reported by two sources without a domain (e.g. a funding round covered by two outlets, one without a company link) becomes two leads; merge or reject them in the dashboard. Matching by company name was considered and rejected (risk of merging different companies).
- **Funding (SEC Form D)** (`agent/sources/form_d.py`, platform `sec_form_d`, read by the funding source; settings in the config's `form_d` block):
  - Reads EDGAR's daily form index for the last `lookback_days` (3; weekends skipped; no index for a day, a holiday or not published yet, is a 404 or, from EDGAR's archive, a 403 with an XML `AccessDenied` error: `no_such_index`) and keeps new filings (form `D`; `D/A` amendments skipped). Companies already stored and names with an `exclude_name_keywords` word (fund, L.P., SPV, capital, partners, REIT, …) are skipped before any download.
  - Downloads each remaining `primary_doc.xml`, `request_delay_seconds` (0.25 s) apart. SEC's fair-access policy: under 10 requests/second, and a User-Agent naming the company and a contact address (`user_agent`, "Codify Labs hello@codifylabs.org"). Any other 403 (SEC's block page is HTML) stops Form D for the run.
  - Kept: `industries` (Other Technology, Computers, Telecommunications), not a Limited Partnership, incorporated within 5 years, amount sold $50k–$20M, first sale within `max_age_days` (120); at most `max_new_per_run` (25). First live read (2026-12-17): 633 filings over 3 days, 22 kept, all young tech companies.
  - Website (`agent/enrich/website.py`, also used by contact finding): Apollo company search by name without its legal suffix (`q_organization_name`, `search_name`; 1 credit when it finds something, 0 when empty: companies from the last year are often not in Apollo yet), accepted only when the normalized names are equal (Inc/LLC/Corp/punctuation dropped; several matches → only the one in the filing's city), then Organization Enrichment (1 credit) for description, industry and size; at most `apollo_lookups_per_run` (25, i.e. every new company; raised from 10 on 2026-12-18 after the first run left 6 of its 7 best leads without a website). When Apollo doesn't know the company, Hunter's Domain Search by company name (`Hunter.company_domain`, 1 credit when it returns an email) is asked, accepted only when the organization Hunter lists has the same normalized name; at most `hunter_lookups_per_run` (2; Hunter's free plan has 50 credits a month, shared with contact finding). `metadata.website_from` says which found it. Without a match, keys or budget, the lead is saved without a website (no email search).
  - One Form D signal per company: `source_url` is its EDGAR filings page (`browse-edgar?action=getcompany&CIK=…&type=D`); CIK and accession are in the metadata. `funding_amount` = amount sold (USD), `funding_round` = "SAFE" when the securities say so (else none), contacts = the executive officers named (the signer's title, e.g. CEO, as role). The AI extract step is skipped (`ai_prompts.extract = "provider_data"`); enrichment treats "executive officer" as a buyer title.
  - The platform needs AI like the rest of the funding source (paused while Claude is off).
- **Google Maps (no website)** (`agent/sources/google_maps.py`, platform `google_maps`, `python -m agent run google_maps`, weekly):
  - **Google's terms:** Google Maps Platform Terms forbid copying business names, addresses or other places information out of Google ("No Scraping", "No Caching"); place IDs may be kept indefinitely. So the agent stores **only the place ID** plus our own search labels (country, city, category) in `places`; nothing from Google's responses is stored or logged. The dashboard's Local businesses page fetches details live (§8). Don't add columns holding Google's data.
  - Config (`source_configs` google_maps): `countries` (country → cities; the largest by population, up to 50 per country: US, UK, Canada, Australia, UAE, Saudi Arabia, Qatar; 246 cities), `categories` (10 business types), `max_searches_per_run` (200), `request_delay_seconds`.
  - **Inside Google's free quota (owner's decision, 2026-12-21):** Text Search with this field mask is an Enterprise SKU, free for 1,000 requests a calendar month (Pacific time), then $35 per 1,000. Every search first reserves one from the month's budget, `public.use_google_quota('text_search', 1)` (limit `app_settings.google_text_search_monthly_limit`, 900, at most 1,000 by a check); the run stops quietly when it's used up (info, not an error, so no Slack alert) and continues next month. Failed searches stay counted. At most `max_searches_per_run` (200) a weekly run, so a 4-Tuesday month uses 800 and a 5-Tuesday month 900. Dry runs do at most 10 searches and only while the month has them left; they aren't recorded (the 100 below 1,000 covers them). December 2026 used 1,230 (the 18 Dec dry run and real run, 615 each, under the old weekly rotation), so it's seeded at that.
  - Each run continues through the 2,460 (country, city, category) pairs where the last one stopped (cursor `source_configs.state.pairs` = `{next, list}`, the list's hash; wrapping to the start; an edited list starts over), so a full pass takes about 3 months: `POST places:searchText`, field mask `places.id,places.websiteUri,places.businessStatus`. Kept: OPERATIONAL (or no status) and no `websiteUri`. New place IDs are added; known ones get `last_seen_at`. A failed search moves the cursor on (searched again on the next pass); a stopped run leaves it on that pair.
  - A rejected key, a disabled API, billing or quota errors (400 API_KEY_INVALID, 401, 403, 429 after retries) stop the run; one failed search is recorded and the rest run. `--dry-run` prints `add_place` lines.
  - These businesses are a worklist, not leads: no AI scoring, no contact search. Owner names aren't in Google's data. Needs `GOOGLE_PLACES_API_KEY` (GitHub secret).
- **Funding news (locked):** EU-Startups and Tech Funding News answer automated requests with a Cloudflare bot challenge; Crunchbase's Terms forbid automated crawling of any page; tech.eu and UKTN disallow their feeds in robots.txt, GeekWire blocks AI crawlers, AlleyWatch and BetaKit forbid it in their terms (checked 2026-12-17). The three platforms are unavailable and `rss_feeds` ships empty; the code stays for a feed we may use. A website counts only if the article itself shows it (`verified_domain` in `agent/sources/funding.py`). Rounds kept: those in `rounds`, plus unnamed rounds up to `unnamed_round_max`. `funding_amount` is stored only for USD; other currencies stay in the signal's metadata. FinSMEs blocks automated requests, so it isn't used.
- **Social listening (Reddit)** (`agent/sources/social.py`): reads `https://www.reddit.com/r/<sub>/new/.rss?limit=100` per subreddit in config (Reddit's search feeds proved unreliable), 2 s apart (`request_delay_seconds`). Filters in code before any AI call:
  - drops posts older than `max_age_days` (3) and posts tagged `[For Hire]` (service offers);
  - in `hiring_subreddits` (r/forhire) keeps only `[Hiring]` posts with a `hiring_keywords` match;
  - elsewhere keeps posts whose title or text has a `keywords` phrase;
  - drops posts with an `exclude_keywords` phrase or a URL already stored.
  - At most `max_posts` (15) new posts per run go to AI.
  - A lead is named `u/<author>`, with no domain (dedupe on the post URL, no email lookup). Its contact is the poster's profile (`other_url`), and the draft is a reply a human sends.
  - On a 429 after retries the run stops asking Reddit until the next run.
  - Only `fetch_subreddit` talks to Reddit, so moving to the official API (once approved keys exist) changes that one method.
- **Database search (Apollo, Prospeo)** (`agent/sources/database.py`): saved searches in `source_configs.config.searches`, each with a `platform`, a short `signal` and the provider's own `filters` (Prospeo's can be copied from its dashboard's "Search API" button; Apollo's are query parameters, with `"today-N"` for dates), `max_pages` per run (default: enough pages for the run's new companies plus one, `auto_pages`; see Page cursors).
  - Prospeo `/search-company` (1 credit per page of 25) returns full company records. Apollo `/mixed_companies/search` (1 credit per page) returns only names and domains, so each company that isn't a lead yet (and isn't on do-not-contact) gets an Organization Enrichment lookup (1 credit), up to `apollo_enrich_per_run` (default 20, 0–100), which is Apollo's **new companies per day**, set on the dashboard's Settings page. Known companies get their signal without one.
  - A company matched by several searches of a platform is one candidate whose signal lists them all; company facts come from the provider (funding amounts in USD only), so the AI extract step is skipped (`metadata.ai_prompts.extract = "provider_data"`). Prospeo takes at most `max_new_per_run` (25) new companies per run; Apollo's cap is `apollo_enrich_per_run` alone.
  - **Page cursors** (`source_configs.state.pages`, one per saved search, keyed `<platform>:<search name>`): a run continues each search where the last one stopped. It reads the cursor's page, then the next ones only while it has found fewer new companies than it can take (Prospeo: `max_new_per_run`; Apollo: `apollo_enrich_per_run`; a platform's searches share that in config order), up to `max_pages`, or when a search sets none `auto_pages` = ⌈room / 25⌉ + 1 (max 10): a daily Apollo run of 20 new companies reads at most 2 pages, 50 at most 3. New companies left by a cap or a stopped provider keep the cursor on their page; after the last page it goes back to page 1, where companies that failed (a lookup, the AI step) are tried again. Editing a search's filters restarts it at page 1 (the cursor stores a hash of them). Dry runs read the cursors but never save them (they print a `save_state` line).
  - The signal's `source_url` is the company's site (`https://<domain>`): neither provider has a public company page, so a company gets one database-search signal, from whichever platform found it first; the provider's id is in `metadata.provider_id`.
  - A search can be switched off with `"enabled": false` (and a `note` saying why). **Apollo's free plan** rejects "advanced filters" (funding dates, job titles / posting dates, technologies, number of jobs, total funding) with HTTP 422, so "Recently funded", "Hiring developers" and "Bubble / Shopify users" (Apollo) ship switched off; set `enabled` to true on a paid plan. "Fast-growing (Apollo)" runs on every plan: headcount growth 20%+ in 6 months, 11–50 people, location, company keywords `q_organization_keyword_tags[]` naming what we build (marketplace, no-code, bubble, shopify, mvp; "software" / "saas" matched recruiting firms and companies with in-house engineering), and NAICS 5613 (staffing) excluded via `not_organization_naics_codes[]`. Apollo has no `organization_industries[]`. Apollo's specific reason (its `error` field) is shown in the run's errors (migrations `20261213090000_apollo_free_plan_searches.sql`, `20261214090000_apollo_search_tuning.sql`).
  - `exclude_industries` (default staffing, recruiting): companies whose provider industry contains one of these are dropped before any AI call, on every platform.
  - A platform switched on without its key fails alone; a rejected key, used-up credits or a rate limit stops that platform for the run; Prospeo's `PLAN_REQUIRED` / `INVALID_FILTERS` and Apollo's 422 fail only that search. Both platforms ship switched off. The Apollo/Prospeo HTTP and error handling is shared with contact finding (`agent/core/b2b.py`).
- **Product launches (Product Hunt)** (`agent/sources/launches.py`): built and tested with fixtures, but **locked**. Product Hunt's API terms forbid commercial use unless Product Hunt agrees (hello@producthunt.com), so `product_hunt` stays `available = false` until it does; the migration `20261211090000_product_launches.sql` gives the one-line unlock. Until then the daily run is a no-op.
  - The collector reads Product Hunt only when its switch is known to be on, so a dry run without a database doesn't call it.
  - One GraphQL query per run: `posts(order: NEWEST, postedAfter: now - lookback_hours)`, pages of 20, up to 5 pages, with `PRODUCTHUNT_TOKEN` as a bearer token.
  - Filters before any lookup or AI call: `topics` (name or slug; empty keeps all), `exclude_keywords`, `min_votes`, and post URLs already stored. At most `max_posts` (20) new posts per run.
  - A post's `website` is a Product Hunt redirect. For new posts only, it is requested without following redirects (up to 3 hops, `request_delay_seconds` apart), and the first Location on a company domain becomes the lead's website. With no such redirect the lead has no domain and dedupes on the post URL. The token is sent to the API only, never to those sites.
  - The lead is named after the product. The signal text holds the tagline, votes, topics, the site, the makers the API doesn't redact and the description, so the AI extract step can name a founder for the contact search.
  - A missing or rejected token, a 429 or a GraphQL error stops Product Hunt for the run. A failed website lookup saves the lead without a domain and records an error.
  - BetaList was dropped: its terms allow its pages for "personal, non-commercial transitory viewing" only. It stays unavailable.
- **Domain normalization** drops platform hosts (reddit.com, linkedin.com, github.com, producthunt.com, job-board / ATS hosts like greenhouse.io, …) so a link to them never becomes a company domain; customer subdomains on hosting platforms (`acme.myshopify.com`) are kept. List lives in `agent/core/normalize.py`.

## 6. AI steps (Claude API)

Keep prompts in `/agent/ai/prompts/` as versioned files. Request structured JSON output and validate with pydantic.

1. **Extract** — from raw text/page, pull: company name, website, industry, country, size, description, tech stack, funding, people/roles mentioned.
2. **Score** — `fit_score` 1–10 plus `score_reason` (1–2 sentences) and `service_fit` (one or more services from §1). Scoring guide:
   - 9–10: explicit, urgent need matching our services + clear budget signal (funded, hiring, paying business)
   - 7–8: strong signal, likely budget, decision-maker findable
   - 4–6: plausible need, weak budget or unclear contact
   - 1–3: hobby/test project, no budget, or poor fit → auto-status `rejected` (still given a contact search and a draft, so it can be approved and sent by hand)
3. **Pain point** — one concrete, observable issue (e.g. "mobile PageSpeed 31/100", "hiring a Bubble dev for 6 weeks", "post says Stripe checkout is broken").
4. **Draft** — subject + body, under 100 words, plain text, first line references the specific signal/pain, one relevant proof point, soft CTA (e.g. "worth a quick look?"). No links in the first email. Also pick `best_channel`: email / linkedin / x / reddit_reply / whatsapp / phone.

Use a cheaper model for extraction and the stronger model for scoring + drafting. Log token usage per run in `agent_runs`.

Implementation (`agent/ai/`):
- Models: extraction `claude-haiku-5-5` (effort low); scoring + drafting `claude-opus-5-5` (effort medium) with server-side refusal fallbacks (`fallbacks: "default"`). Settings per task live in `TASKS` in `agent/ai/client.py`. Always `base_url="https://api.anthropic.com"`.
- AI runs only for candidates that will become **new** leads (after dedupe and do-not-contact), so known companies and posts cost no tokens. Existing leads are not rescored.
- Output is JSON via structured outputs, validated with pydantic (`agent/ai/schemas.py`); an invalid answer is retried once. If any AI step fails for an item, the item is **not saved** and the error goes to `agent_runs.errors`; the next run retries it. A rejected key or unknown model stops the run.
- Real runs require the Anthropic key, unless Claude AI is switched off in the dashboard (§5): then leads are saved unscored and scored by a later run. Dry runs skip AI when there's no key or with `--no-ai`.
- Proof points: drafts may only cite what is in `agent/ai/prompts/company_profile.md`; keep that file current.
- The sign-off and opt-out line (`SIGN_OFF` in `agent/core/models.py`) are appended by code to every draft and don't count toward the 100 words.
- Sources that need AI to read their items (`needs_ai`, e.g. funding news) extract with their own prompt (`funding_extract_v1`, Haiku) before dedupe, skip article URLs already stored, and cap reads per run (`max_articles`). The generic extract step is then skipped. These sources can't run with `--no-ai`.
- Changing a prompt: add a new version file (`score_v3.md`) and bump the constant in `agent/ai/assess.py`; each signal records the prompt versions in `metadata.ai_prompts`.

## 7. Database (Supabase / Postgres)

Write schema as SQL migrations in `/supabase/migrations` (named `YYYYMMDDHHMMSS_name.sql`). Use `uuid` PKs (`gen_random_uuid()`), `created_at` / `updated_at timestamptz` with an `updated_at` trigger. Enable RLS on every table: signed-in users whose email is in `team_members` can read/write (`public.is_team_member()`); `anon` gets nothing; the agent uses the service-role key. Views use `security_invoker = true`. CI applies all migrations to plain Postgres (`supabase/tests/ci_bootstrap.sql` stubs the Supabase `auth` schema and roles) and runs `supabase/tests/rls_smoke.sql`.

**Enums**
- `lead_source`: job_posting, funding, social, tech_stack, google_maps, product_launch, agency_partner, database_search
- `lead_status`: new, reviewing, approved, rejected, contacted, replied, meeting, proposal, won, lost, nurture
- `email_status`: unverified, valid, risky, catch_all, invalid
- `channel`: email, linkedin, x, reddit_reply, whatsapp, phone, other
- `service`: mvp, saas, ai_integration, shopify, landing_page, website_3d, bubble, white_label
- `outreach_status`: draft, approved, sent, replied, bounced
- `reply_category`: interested, not_now, unsubscribe, wrong_person, other
- `run_status`: running, success, partial, failed

**Tables**
- `team_members` — email (PK, lowercase), display_name. Dashboard allow-list; managed from the SQL editor.
- `leads` — company_name, domain (unique where not null), website, industry, country, city, company_size, description, tech_stack text[], funding_amount numeric, funding_round, funding_date, pain_point, service_fit service[], fit_score int (1–10), score_reason, best_channel, status lead_status default 'new', owner (free text, optional — single user for now), first_source lead_source, last_contacted_at, next_follow_up_at, notes
- `signals` — lead_id → leads, source lead_source, source_url (unique), signal_type, title, raw_text, detected_at, metadata jsonb. One lead has many signals.
- `contacts` — lead_id → leads, full_name, role, email, email_status, phone, whatsapp, linkedin_url, x_url, other_url, is_primary bool, found_via
- `outreach` — lead_id, contact_id, channel, subject, draft_body, final_body, status (draft/approved/sent/replied/bounced), sent_at, replied_at, reply_text, reply_category (interested/not_now/unsubscribe/wrong_person/other); sent_via (gmail/apollo), sent_from, sent_to, provider_message_id, provider_thread_id (Gmail), provider_contact_id (Apollo) (written by the dashboard's Send button); send queue: scheduled_for (set only while approved; a check enforces it), queued_at, queued_by, queue_send_anyway, sending_since (set while the queue sends it)
- `activities` — lead_id, type, note, actor, created_at (timeline/audit for each lead)
- `source_configs` — source, name, config jsonb (keywords, subreddits, cities, categories…), state jsonb (written by the agent between runs, e.g. database search page cursors; not settings), schedule text, enabled bool, last_run_at
- `agent_runs` — source (text: lead sources plus non-collector jobs like `fixture`), started_at, finished_at, status run_status, items_seen, leads_new, leads_updated, leads_skipped, errors jsonb, tokens_used, cost_estimate
- `places` — Google Maps worklist: place_id (PK; the only Google value stored), country, city, category (our search labels), first_seen_at, last_seen_at, status (new / messaged / called / interested / not_interested / no_whatsapp / dismissed), notes, messaged_at, messaged_by, followed_up_at, updated_by. Team members may only update status / notes / the message dates / updated_by (column grants); the agent adds rows.
- `whatsapp_templates` — kind (first / follow_up), category (a Google Maps search type, or `*` for any type), language (en / ar), body (with `{name}`, `{city}`, `{type}`), updated_by; PK (kind, category, language). Team members read and edit them.
- `do_not_contact` — email, domain, reason, added_by (team member's email when added from the dashboard), created_at
- `source_platforms` — key (PK, e.g. `remoteok`), source, name, available, enabled, needs_ai, sort_order, last_run_at, last_run_status, last_run_items, last_run_leads_new, last_run_error, updated_by. Team members may only update `enabled` / `updated_by` (column grants); the agent writes the run fields.
- `app_settings` — one row (`id = true`): ai_enabled, email_sender (`gmail` / `apollo`), apollo_sequence_id, apollo_sequence_name, apollo_email_account_id, apollo_email_account, queue_gap_minutes (send queue, default 15, 5–240), apollo_contact_lookups_per_run (default 20, 0–100), google_text_search_monthly_limit / google_place_details_monthly_limit (default 900, at most 1,000: Google's free quota; not team-editable), updated_by. Team members may only update those (column grants); Apollo can be the sender only with a sequence and mailbox set (check constraint).
- `google_usage` — month (`YYYY-MM`, Pacific time), sku (`text_search` / `place_details`), used; PK (month, sku). Google calls counted against the free monthly quota; written only by `public.use_google_quota(sku, wanted)` (security definer: grants up to the month's limit, for the service role or team members; `google_quota_left(sku)` reads). Team members can read it.
- `leads.source_platform` and `signals.platform` reference `source_platforms(key)`.

**Views** (for the dashboard)
- `v_source_performance` — per `first_source` (all 8 listed, even with 0 leads): leads, approved, contacted, replied, meetings, won, reply rate, win rate. Stages are cumulative (a lead in `meeting` also counts as contacted and replied); reply/win rate are over contacted
- `v_daily_stats` — new leads per day (Asia/Karachi) per source, high-score (≥8) count
- `v_followups_due` — leads where `next_follow_up_at <= now()` and status not in (won, lost, rejected)

## 8. Dashboard (pipeline.codify-labs.com)

Supabase Auth (email magic link), restricted to team accounts. Mobile-first and responsive; installable as a PWA.

Screens:
1. **Today** — KPI cards: new leads today, 8+ score leads, follow-ups due, replies waiting. Short list of top new leads.
2. **Funnel** — Found → Approved → Contacted → Replied → Meeting → Won.
3. **Source performance** — table + chart from `v_source_performance` (the key view: which source produces *meetings and wins*, not just leads).
4. **Leads list** — filter by source, score, service fit, country, status, owner; search; bulk approve/reject; **Export to Excel (.xlsx) and CSV**.
5. **Lead detail** — business info, contacts, all signals (with links), AI score + reason + pain point, editable draft message, Approve / Reject / status change, activity timeline, notes.
6. **Sources** — edit `source_configs` (keywords, cities, subreddits), enable/disable, "Run now".
7. **Agent health** — last run per source, status, leads found, errors, token cost.
8. **Do-not-contact** — add/remove entries.
9. **Settings** — the Send button's sender: Gmail or an Apollo sequence (sequence + mailbox); Apollo's daily limits; the gap between queued emails.

Implementation (`dashboard/`, details in `dashboard/README.md`):
- Next.js 16 with **Cache Components** on (it becomes the default in the next major). Pages render a static frame and stream user data behind `<Suspense>`; never read cookies or the session at the top of a layout. Next's bundled docs (`node_modules/next/dist/docs/`) are the reference; this version differs from older Next.js.
- Supabase via `@supabase/ssr` with the **anon key only**; every query runs as the signed-in user under RLS. `createClient()` (`src/lib/supabase/server.ts`) awaits `connection()` after `cookies()`: link prefetches (`partialPrefetching`) prerender a per-session App Shell where cookies resolve but `Date.now()` is forbidden, and the Supabase client reads the time as soon as it's built. `src/proxy.ts` refreshes the session and sends signed-out visitors to `/login`. `requireMember()` (`src/lib/auth.ts`) checks `is_team_member()` and sends other accounts to `/no-access`; every page and Server Action calls it.
- Sign-in: email magic link or the 6-digit code from the same email. The form never creates accounts (`shouldCreateUser: false`); users are added in Supabase Auth and `team_members`.
- Changes go through Server Actions that write an `activities` row with `actor` = the user's email.
- Leads list (`src/app/(app)/leads/`): filters live in the URL (`src/lib/leads/filters.ts`) and one query builder serves the list and the export (`src/lib/leads/query.ts`). Bulk approve/reject only changes leads still in `new` / `reviewing` (others count as skipped); approving also sets the lead's `draft` outreach to `approved`. Nothing is sent.
- Lead detail (`/leads/[id]`): approving (any status) also approves the lead's draft, saving unsaved edits first; the status menu sets any status. Draft edits go to `outreach.final_body` (`draft_body` keeps the AI's original); the sign-off with the opt-out line is shown read-only and always re-appended by code (`src/lib/outreach.ts` mirrors `SIGN_OFF`, and a test checks they match). Only `draft` / `approved` outreach can be edited. Follow-up dates are picked as a day and stored as 09:00 Asia/Karachi.
- Send (`sendEmail` in `src/app/(app)/leads/[id]/actions.ts`; sender from `getSender` in `src/lib/sender.ts`; clients `src/lib/gmail.ts`, `src/lib/apollo.ts`): approved **email** drafts only, after a confirm panel showing Via / From / To / Subject.
  - The recipient is the draft's contact, else the primary contact with an email (`pickRecipient`). Valid and catch-all addresses send; risky and unverified need "Send anyway"; invalid is blocked (`sendCheck` in `src/lib/outreach.ts`).
  - `do_not_contact` is checked again by email, email domain and lead domain right before sending.
  - The draft is claimed `approved → sent` before the provider is called (no double sends). A refused send reverts it to `approved`; one the provider may have done without confirming (timeout, 5xx; `SendError.maybeSent` in `src/lib/sending.ts`) stays `sent` without a provider id (`sendConfirmed`), and the page says to check Gmail's Sent folder or the sequence in Apollo. No retries.
  - **Apollo sequence** ("Add to sequence"): `POST /contacts` with `run_dedupe` puts the subject and the body (with sign-off) into the contact custom fields **Codify subject** / **Codify body** (created by the Settings page's first save), then `add_contact_ids` enrolls the contact in the chosen sequence from the chosen mailbox (`sequence_unverified_email=true`; other skips, e.g. active in another sequence, are reported as not sent). Step 1 of that sequence is an automatic email made of those two variables, set up by hand in Apollo; Apollo sends it and the follow-ups on its schedule. 0 credits. Line breaks in the body haven't been checked live yet.
  - Gmail's email is plain text with `List-Unsubscribe` and exactly one sign-off with the opt-out line. `outreach` keeps `sent_via`, `sent_from`, `sent_to` and the provider ids (Gmail message + thread for reply import; Apollo contact). The lead moves to `contacted` if it was new / reviewing / approved, `last_contacted_at` is set, and the timeline records `email_sent` / `email_sequenced` (or `email_failed` / `email_unconfirmed` / `email_blocked`).
  - Env: server-only `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN`, `GMAIL_SENDER`, `GMAIL_SENDER_NAME` (Gmail) and `APOLLO_API_KEY` (Apollo; a separate scoped key), in Vercel **Production only** (previews can't send). Without the chosen sender's settings the button is disabled and says why. If the settings or the do-not-contact check can't be read (e.g. a migration not applied yet), lead detail still opens with Send disabled and the error shown (`senderForPage` in `src/lib/sender.ts`); `sendEmail` itself still refuses. Setup for both: `dashboard/README.md`.
- Send queue (Leads list → select → **Send…**; actions `previewQueue` / `queueSends` / `cancelQueued` in `src/app/(app)/leads/actions.ts`, rules in `src/lib/send-queue.ts`, route `src/app/api/send-queue/route.ts`, migration `20261216090000_send_queue.sql`): a confirm panel lists each email (company, To, subject, time in PKT) and the leads left out with the reason; Start now or at a PKT time; risky / unverified only with "Include risky / unverified addresses"; at most 50 per batch.
  - Queueing sets `outreach.scheduled_for` one gap apart (`app_settings.queue_gap_minutes`, default 15), after the last email already queued, and logs `email_queued`. Nothing is sent by the action.
  - Every minute pg_cron (prod only) runs `private.send_queue_tick()`, which calls `POST /api/send-queue` only when a draft is due. The route has no session and only the anon key: it checks `SEND_QUEUE_SECRET` (timing-safe, 404 otherwise) and calls `send_queue_claim` / `send_queue_finish` / `send_queue_fail`, security-definer functions that check the same secret in Vault (`send_queue_secret`). The service-role key stays out of the dashboard.
  - One email per call, one gap apart even after falling behind. The claim re-checks (still approved, lead in new / reviewing / approved / contacted / nurture, sendable address, risky/unverified only if allowed, do-not-contact by email, email domain and lead domain), takes failures out of the queue with the reason on the timeline (`email_not_sent` / `email_blocked`), and marks the draft `sent` before Gmail / Apollo is called (`src/lib/deliver.ts`, shared with `sendEmail`).
  - Results are recorded like the Send button's, with "(queued)" and the person who queued it as actor. No retries: a refused send goes back to approved; a maybe-sent one stays sent (`email_unconfirmed`); a send that never finishes is flagged unconfirmed after 10 minutes. A sender that isn't set up cancels the rest of the queue.
  - **Send queue page** (`/leads/queue`, `src/app/(app)/leads/queue/`; linked from the Leads page header and its queue strip): only the queued emails, in sending order, with time (PKT), company, recipient and email status, subject and who queued it; "Sending now" for one being sent; Remove per email and Cancel all.
  - Cancel: "Cancel all" on the Leads list's queue strip or the Send queue page, "Remove" there, "Remove from queue" on lead detail (`email_unqueued`). Send on a queued lead sends it now and takes it out of the queue. Setup: `dashboard/README.md`, "Send queue".
- Local businesses (`/places`, linked from the Leads page header; `src/app/(app)/places/`, Google client `src/lib/places.ts`): businesses without a website found by the Google Maps source, 20 per page, filters for status (default new), country, type and city.
  - The list shows our own fields only. A card's Google details (name, type, address, phone, Google Maps link, and whether it now lists a website or closed) and its WhatsApp buttons load when **Show details** is pressed (`loadPlaceDetails` in `actions.ts`, building with `buildPlaceView` in `src/lib/place-view.ts`): one Place Details request (Places API New, `cache: "no-store"`; Enterprise SKU: 1,000 free a month, then $20 per 1,000), reserved first with `use_google_quota('place_details', 1)` (limit 900). When the month's lookups are used up the card says when they come back (the 1st, Pacific time). Shown with "Google Maps" attribution, kept only in the browser tab, never saved. No export of them. The page header shows the month's searches and lookups against their limits (owner's choice, 2026-12-21: look up on open instead of 20 per page view).
  - A Call link comes from the international number. Status and notes are ours (`setPlaceStatus` / `savePlaceNotes`, recording `updated_by`).
  - **WhatsApp** (`src/lib/whatsapp.ts`; migration `20261220090000_places_whatsapp.sql`): these businesses have no email, so they're messaged on WhatsApp, but **never from code**. WhatsApp's Business Messaging Policy only allows businesses to message people who opted in, so there's no Cloud API or automation. "Message on WhatsApp" is a `https://wa.me/<number>?text=…` link that opens WhatsApp with the message typed in; the team member presses Send.
    - The message comes from `whatsapp_templates`: the business type's template, else the one for any type (`pickTemplate`), with `{name}` (Google's name, filled in at page view and never stored), `{city}` and `{type}` (`fillTemplate`).
    - Arabic by default for Saudi Arabia, UAE and Qatar (`ARABIC_COUNTRIES`), English elsewhere, switchable per business. WhatsApp messages carry no opt-out line (owner's decision, 2026-12-18; removed by `20261221090000_whatsapp_no_opt_out.sql`): someone who says no is set to Not interested and gets no button again.
    - Clicking marks the business `messaged` (`markMessaged`: `messaged_at`, `messaged_by`), with Undo. "Follow up on WhatsApp" (the follow-up template, `markFollowedUp`) appears once, 3 days after the first message (`FOLLOW_UP_AFTER_DAYS`); the status filter has "Follow-up due". `not_interested`, `no_whatsapp` and `dismissed` businesses get no WhatsApp button.
    - The page counts messages opened today (Karachi) and warns from 25 (`DAILY_MESSAGE_GUIDE`): WhatsApp restricts numbers that many people block or report.
    - Templates are edited at `/places/messages` (linked from the page header): a type picker, English and Arabic for the first message and the follow-up, a preview, and an empty type template falls back to the one for any type.
  - Env: server-only `GOOGLE_PLACES_API_KEY` in Vercel Production; without it the page lists the businesses without details and says why.
- Do not contact (`/do-not-contact`, `src/app/(app)/do-not-contact/`): the list with search (`?q=` over email, domain and reason, newest 500), Add and Remove (inline confirm).
  - One field takes an address, a domain or a website URL (`parseEntry` in `src/lib/dnc.ts`). Free email providers (gmail.com, outlook.com, …) are refused as domains: a domain entry blocks everyone at it. Suggested reasons: Unsubscribed, Asked not to be contacted, Bounced, Existing client, Competitor.
  - Entries record `added_by`. Adding and removing log `dnc_added` / `dnc_removed` on the timelines of matching leads: the lead's domain or contacts at it for a domain entry, contacts with the address for an email entry; at most 50.
  - Lead detail has a "Do not contact" card: the entries that apply to the lead, and one-click adds for its domain and its contacts' addresses. The lead's status isn't changed. A listed recipient or lead domain disables Send up front; `sendEmail` checks again at send time. Both use `matchFilter` in `src/lib/dnc.ts`.
- Settings (`/settings`, `src/app/(app)/settings/`): the sender (Gmail or Apollo sequence) and, for Apollo, the sequence and mailbox, listed live from Apollo. Saving checks they still exist, creates the two custom fields the first time and records `updated_by`. Applies to the next Send.
  - **Apollo** card (`saveApolloLimits`, limits in `src/lib/settings.ts`): "New companies per day" (1–100, written to the database_search `default` config's `apollo_enrich_per_run`) and "Contact lookups per run" (0–100, `app_settings.apollo_contact_lookups_per_run`), each with its credit cost in words. Apply from the next agent run.
  - **Send queue** card (`saveQueueGap`): minutes between queued emails (5–240, `app_settings.queue_gap_minutes`). Applies to batches queued after the change; emails already queued keep their times (owner's choice, 2026-12-19), though `send_queue_due` spaces sends by the current gap, so a longer gap can make them go later than shown.
- Funnel and sources (`/performance`, nav "Funnel"; `src/app/(app)/performance/`, logic in `src/lib/performance.ts`): screens 2 and 3 on one page, read from `v_source_performance` (all leads, no date range). The funnel totals every source (Found → Approved → Contacted → Replied → Meeting → Won) with each step's share of the one before; "Meetings by source" ranks sources with at least one meeting; the table lists all 8 sources ranked by meetings, then wins, replies and leads, with reply and win rate over contacted and an All sources row. Bars are plain CSS in one blue (`--chart-bar` in `globals.css`, checked for contrast on the card in light and dark), no chart library. Stages follow the lead's current status, so a lead moved to lost or nurture after a meeting no longer counts as a meeting.
- Today (`/`): new leads and 8+ leads today come from `v_daily_stats` for today's Karachi date; follow-ups due from `v_followups_due`; "replies waiting" counts leads in status `replied` (until reply import in Phase 5). Top new leads = the 10 best-scored `new` leads from the last 24h.
- Sources (`/sources`, `src/app/(app)/sources/`): the Claude API switch (with how many leads wait to be scored), then each source's platforms with an on/off switch, last run time, status, counts and error. Planned platforms show "Not available" with a locked switch; funding platforms show "Paused: needs Claude" while AI is off. Switches apply from the next scheduled run. "Run now" and config editing come later.
- Leads list, lead detail and export show the platform ("Job posting via RemoteOK").
- Agent health (`/health`): runs from the last 7 days per source (enabled sources always listed; `fixture` hidden), last run's counts, tokens, cost and errors, and the same "no run in 26h" warning as the Slack summary (a week for weekly sources: `MISSED_AFTER_HOURS_BY_SOURCE` in `src/lib/health.ts` mirrors `MISSED_AFTER_BY_SOURCE` in `agent/summary.py`). Sources with every platform off, or paused while AI is off, aren't flagged (`expectedSources` in `src/lib/platforms.ts` mirrors `expected_sources` in `agent/core/db.py`).
- Export (`/leads/export?format=xlsx|csv&<filters>`): all matching leads up to 5,000, one row per lead with the primary contact and the latest draft (edited `final_body` if any, else `draft_body`). CSV neutralises cells that spreadsheets would run as formulas. `.xlsx` uses exceljs (its old `uuid` is overridden in `package.json`).
- `src/lib/database.types.ts` is generated from the migrations (`npm run gen:types`); CI fails when it's stale.
- Hosting: Vercel project in the owner's own Vercel account (not the client account linked to the same GitHub login), root directory `dashboard`, deploying `main` to production. Env vars: Production = pipeline-prod URL + anon key + `GMAIL_*` + `APOLLO_API_KEY`; Preview = pipeline-dev (no sending settings). pipeline-prod Supabase Auth: Site URL `https://pipeline.codify-labs.com`, redirect URL `https://pipeline.codify-labs.com/**`; users added in Auth → Users and `team_members`.
- shadcn/ui components are in `src/components/ui` (new-york style). The shadcn registry (ui.shadcn.com) is blocked in Claude Code cloud sessions, so components there are copied from the shadcn GitHub repo.

## 9. Scheduling (GitHub Actions, started by Supabase pg_cron)

One workflow per source in `.github/workflows/`, each runnable manually (`workflow_dispatch`). They have no GitHub `schedule:` trigger: on prod, **pg_cron** starts each one at its time by calling GitHub's workflow-dispatch API (`private.dispatch_workflow`, migration `20261215090000_workflow_scheduler.sql`), because GitHub's cron started our jobs 8–11 hours late and skipped runs. Times are in UTC; team is UTC+5. Secrets live in GitHub Actions secrets. Add a CI workflow for lint (ruff, eslint) and tests (pytest) on every PR.

Current schedule (`private.workflow_schedules`, cron in UTC → Asia/Karachi):

| Workflow | Cron | PKT | Command |
|---|---|---|---|
| `job-posting.yml` | `0 3 * * *` | 08:00 | `python -m agent run job_posting` |
| `funding.yml` | `30 3 * * *` | 08:30 | `python -m agent run funding` |
| `social.yml` | `17 */4 * * *` | every 4h at :17 (04:17, 08:17, …) | `python -m agent run social` |
| `database-search.yml` | `45 2 * * *` | 07:45 | `python -m agent run database_search` (daily since 2026-12-18; weekly before) |
| `product-launch.yml` | `45 3 * * *` | 08:45 | `python -m agent run product_launch` (no-op while Product Hunt is locked) |
| `daily-summary.yml` | `15 4 * * *` | 09:15 | `python -m agent summary` |
| `google-maps.yml` | `15 5 * * 2` | Tuesday 10:15 | `python -m agent run google_maps` (at most 200 searches, inside the month's free-quota budget, §5) |

- **Send queue job** (`send-queue`, every minute, prod only): runs `private.send_queue_tick()` (§8). Created with `select * from private.schedule_send_queue();` once `send_queue_secret` is in Vault and `SEND_QUEUE_SECRET` in Vercel; removed with `private.unschedule_send_queue()`.
- Source workflows call the shared `run-source.yml` (`workflow_call`); a new source needs a small caller file with a `concurrency` group and a row in `private.workflow_schedules` (a test checks every workflow has one and none keeps a GitHub cron). Manual runs have a `dry_run` checkbox.
- **`private.workflow_schedules` is the source of truth** for when a source runs (schema `private`: not exposed by the REST API, only `postgres` can read it or call its functions). To change a time: update the row, then `select private.schedule_workflows();`. The jobs exist on **prod only** (dev never gets the token, so it can't start prod's workflows). The GitHub token (fine-grained, this repo only, Actions read/write) is in Supabase Vault as `github_workflow_token`; setup and checks are in `README.md` ("Scheduled runs"). A failed dispatch (e.g. expired token) shows up as the daily summary's "no run in 26h" flag. `source_configs.schedule` is informational. `enabled = false` in `source_configs` still makes a scheduled run a no-op, and so does switching every platform of a source off.
- Required GitHub Actions secrets (prod values): `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `ANTHROPIC_API_KEY`, `SLACK_WEBHOOK_URL`. Enrichment: `APOLLO_API_KEY`, `PROSPEO_API_KEY`, `HUNTER_API_KEY`, `MILLIONVERIFIER_API_KEY` (optional; without them leads are saved with no contact / unverified emails). Database search needs `APOLLO_API_KEY` / `PROSPEO_API_KEY` for its platforms. Product launches needs `PRODUCTHUNT_TOKEN`, once Product Hunt is unlocked. Google Maps needs `GOOGLE_PLACES_API_KEY`.
- **Slack alerts** (`agent/core/slack.py`): a real run that ends `failed` or `partial` (or can't start, e.g. missing secrets) posts one alert with counts, the first 5 errors and a link to the Actions run. Successful and dry runs post nothing. Posting never raises, and the webhook URL is never logged.
- **Daily summary** (`agent/summary.py`): new leads in the last 24h per source, 8+ count, auto-rejected count, top 5 leads, last run per enabled source (flagged when a source hasn't run in 26h, or 7 days + 2h for weekly ones like Google Maps; sources switched off or paused aren't), follow-ups due and AI cost. While Claude AI is off it says so. A quiet day still posts, so silence means the summary itself failed. `python -m agent summary --dry-run` prints the message instead of posting it.

## 10. Environment variables (document all in `.env.example`, never commit real values)

```
SUPABASE_URL=
SUPABASE_SERVICE_ROLE_KEY=        # agent only, never in the dashboard client
NEXT_PUBLIC_SUPABASE_URL=
NEXT_PUBLIC_SUPABASE_ANON_KEY=
ANTHROPIC_API_KEY=
APIFY_TOKEN=
HUNTER_API_KEY=
APOLLO_API_KEY=                   # agent; also the dashboard (server only) when Apollo sequences send
PROSPEO_API_KEY=
MILLIONVERIFIER_API_KEY=
GOOGLE_PAGESPEED_API_KEY=
GOOGLE_PLACES_API_KEY=            # Google Maps source (GitHub secret) and the Local businesses page (Vercel Production, server only)
REDDIT_CLIENT_ID=                 # not used yet: social reads public RSS until API access is approved
REDDIT_CLIENT_SECRET=
REDDIT_USER_AGENT=
PRODUCTHUNT_TOKEN=                # Product Hunt developer token; unused while Product Hunt is locked (§5)
SLACK_WEBHOOK_URL=                # Slack Incoming Webhook for the alerts channel
GMAIL_CLIENT_ID=                  # dashboard server only (Vercel Production): the Send button
GMAIL_CLIENT_SECRET=
GMAIL_REFRESH_TOKEN=
GMAIL_SENDER=                     # hello@codifylabs.org
GMAIL_SENDER_NAME=
SEND_QUEUE_SECRET=                # dashboard server only (Vercel Production): the send queue; same value as Vault's send_queue_secret on prod
```

In Claude Code cloud sessions, these are set in the environment's settings. If a key is missing, the code must fail clearly for that source only, not crash the whole run.

Two dev and prod Supabase projects exist: **pipeline-dev** (Claude Code cloud sessions, dry runs, testing new sources and migrations) and **pipeline-prod** (GitHub Actions secrets, live dashboard). Apply every new migration to dev first, then prod.

**Anthropic key in Claude Code cloud sessions:** the key is stored as `CODIFY_ANTHROPIC_API_KEY` there (so Claude Code itself never picks it up); GitHub Actions uses `ANTHROPIC_API_KEY`. The agent accepts either. Those sessions also set `ANTHROPIC_BASE_URL` for Claude Code's own traffic, which the Anthropic SDK reads by default — the agent must always pass `base_url="https://api.anthropic.com"` explicitly.

## 11. Guardrails (non-negotiable)

- **Never send outreach automatically.** The agent only drafts and never sends. An email goes out only from an approved draft a team member chose and confirmed in the dashboard: Send on lead detail, or a queued batch from the Leads list (changed 2026-12-10, owner's decision), which sends one email per gap (15 min) with the draft, the lead's status, the address and do-not-contact checked again right before each. Nothing else sends: no agent, retry or schedule sends a draft nobody queued, and a failed send is never retried. With Apollo as sender, that click enrolls the contact in the chosen sequence, and Apollo then sends step 1 and the sequence's follow-ups on its own schedule until the contact replies or is removed in Apollo (a deliberate choice, 2026-12-08). Do-not-contact is checked again at send time. **WhatsApp** messages to local businesses (2026-12-18, owner's decision) are never sent from code either: the dashboard only opens WhatsApp with a prefilled message, and a team member presses Send in WhatsApp; no WhatsApp API or automation (WhatsApp's policy forbids messaging people who didn't opt in).
- **Never scrape LinkedIn** directly or log into any site with personal credentials. Use official APIs, RSS, Apify actors, or search APIs.
- Respect each API's rate limits and terms; add backoff and retries.
- Always honor `do_not_contact`; every outreach **email** must allow an opt-out line. WhatsApp messages to local businesses carry none (owner's decision, 2026-12-18); a business that asks not to be contacted is set to Not interested and loses its WhatsApp button.
- Collect only business contact information relevant to B2B outreach. No sensitive personal data.
- Never commit secrets. Never expose the service-role key to the browser.

## 12. Build roadmap (do phases in order, small PRs)

- **Phase 1 — Foundation:** repo scaffold, Supabase migrations (all tables, enums, views, RLS), `.env.example`, agent core (db client, dedupe, models, run logging, `--dry-run`), CI.
- **Phase 2 — First sources:** Job postings + Funding news end-to-end (collect → enrich → score → draft → save), GitHub Actions crons, Slack daily summary.
  - 2.1 Job postings collector (RemoteOK + WWR), HTTP retry helper (done)
  - 2.2 AI layer: score + draft (+ extract), token/cost logging, `outreach` draft rows (done)
  - 2.3 Enrichment: Hunter + MillionVerifier (done; checked live on dev 2026-10-30. Hunter is on the Free plan: 50 credits/month)
  - 2.4 Funding news collector (done)
  - 2.5 Cron workflows per source, Slack alerts + daily summary (done)
  - Live runs are allowed once 2.2 is merged; crons come in 2.5. Apify job actors and Wellfound come after 2.5.
- **Phase 3 — Dashboard v1:** auth, Today, Leads list (filters + export), Lead detail (approve/edit), Agent health. Deploy to Vercel on `pipeline.codify-labs.com`.
  - 3.1 Scaffold, sign-in (magic link + code), team-only access, app shell, PWA manifest, CI job (done)
  - 3.2 Leads list: filters in the URL, bulk approve/reject, .xlsx/.csv export (done)
  - 3.3 Lead detail: contacts, signals, editable draft, approve/reject/status, notes, timeline (done)
  - 3.4 Today KPIs + Agent health (done)
  - 3.5 Vercel deploy (done; live at https://pipeline.codify-labs.com since 2026-10-30, signed in with magic link)
  - 3.6 Source platforms: platform on every lead/signal, Sources page with per-platform switches + last run, Claude API switch with score-later (done; migration `20261102100000_source_platforms.sql` must be applied to dev and prod before the code runs)
  - 3.7 Do-not-contact screen: list, search, add, remove, plus the card on lead detail (done; migration `20261212090000_do_not_contact_added_by.sql` must be applied to dev and prod before the code runs)
  - 3.8 Funnel and source performance page (`/performance`): funnel, meetings by source, per-source table (done; no migration)
- **Phase 4 — More sources:** Social listening, Product launches, then Google Maps, Tech-stack, Agency partners.
  - 4.1 Social listening: Reddit via public RSS (done; ships switched off. The Reddit API keys in the cloud environment are placeholders, and on 2026-11-03 Reddit answered 429 to unauthenticated feed requests from a cloud IP, so check a manual dry run from GitHub Actions before relying on it. F5Bot and Indie Hackers come later)
  - **Paused on 2026-12-06** (Product launches, Google Maps, Tech-stack, Agency partners) to add Apollo + Prospeo and sending from the dashboard:
  - 4.2 Apollo + Prospeo as contact finders next to Hunter (done; built from the providers' API docs and tested with fixtures, not yet checked live: do a `--dry-run --enrich` run once `APOLLO_API_KEY` / `PROSPEO_API_KEY` are set)
  - 4.3 Apollo + Prospeo as lead sources: database search, weekly (done; migrations `20261208090000_database_search_enum.sql` and `20261208090100_database_search.sql` must be applied to dev and prod before the code runs. Built from the providers' API docs and tested with fixtures, not yet checked live: the default searches' Prospeo location / technology names may need adjusting after a first manual dry run with keys. First Apollo dry run 2026-12-09: the account is on Apollo's free plan, so three of the four Apollo searches are switched off, see §5; the first live Apollo dry run gave 15 rejects out of 20, so its search was tuned in `20261214090000_apollo_search_tuning.sql`: apply to dev and prod)
  - 4.4 Send button on lead detail (approved drafts only, human click), replacing the Instantly/Smartlead export planned for Phase 5: Gmail (done; migration `20261209090000_outreach_sending.sql`) and Apollo sequences with the Settings page choosing the sender (done; migration `20261210090000_email_sender.sql`). Apply both migrations to dev and prod first. Gmail sending checked live on prod 2026-12-09 (test email to the owner). Apollo sequences tested with mocked answers only, not yet sent live: need `APOLLO_API_KEY` in Vercel Production and the sequence set up, see `dashboard/README.md`.
  - 4.6 Scheduler: Supabase pg_cron starts the workflows on time instead of GitHub cron (migration `20261215090000_workflow_scheduler.sql`; apply to dev and prod, then on **prod only** store the GitHub token in Vault and run `select private.schedule_workflows();`, see `README.md`)
  - 4.8 Funding from SEC Form D replaces the news feeds, which are locked (migration `20261217090000_sec_form_d.sql`: apply to dev and prod, then switch on **SEC Form D** on the Sources page)
  - 4.10 Form D website finder: every new Form D company gets an Apollo lookup (25 a run), then Hunter by company name for those Apollo doesn't know (migration `20261219090000_form_d_website_lookups.sql`: apply to dev and prod)
  - 4.9 Google Maps: weekly search for businesses with no website, place IDs only, Local businesses page with live Google details (migration `20261218090000_google_maps_places.sql`: apply to dev and prod, then on prod `select private.schedule_workflows();`; add `GOOGLE_PLACES_API_KEY` as a GitHub secret and in Vercel Production; switch on **Google Maps** in Sources. Built from Google's documented API and tested with recorded responses; not yet called live)
  - 4.11 WhatsApp for local businesses: prefilled WhatsApp messages from templates per business type (English / Arabic), messaged / follow-up tracking, template editor (migration `20261220090000_places_whatsapp.sql`: applied to dev and prod 2026-12-18); WhatsApp messages without the opt-out line (migration `20261221090000_whatsapp_no_opt_out.sql`: apply to dev and prod)
  - 4.12 Database search runs daily at 07:45 PKT instead of Mondays (owner's decision, 2026-12-18; migration `20261222090000_database_search_daily.sql`: applied to dev and prod 2026-12-18, and prod's pg_cron job moved with `select * from private.schedule_workflows();`), with page cursors so each daily run continues where the last stopped (migration `20261223090000_source_configs_state.sql`, adds `source_configs.state`, which the agent reads: applied to dev and prod 2026-12-19, before the merge)
  - 4.13 Settings page limits: Apollo new companies per day, Apollo contact lookups per run, minutes between queued emails (owner's request, 2026-12-19; migration `20261224090000_settings_limits.sql` adds `app_settings.apollo_contact_lookups_per_run` and lets team members update it and `queue_gap_minutes`: applied to dev and prod 2026-12-19, before the merge)
  - 4.14 Google Maps inside Google's free monthly quota (owner's decision, 2026-12-21): monthly budget per SKU (`google_usage`, `use_google_quota`, 900 of the free 1,000), 200 searches a weekly run with a pair cursor instead of the ISO-week rotation, Local businesses details on open (done; migration `20261225090000_google_quota.sql` applied to dev and prod 2026-12-21. The `google-maps.yml` schedule was paused on prod while it was built and switched back on after the merge the same day; December's searches were already used up, so the first budgeted searches run in January)
  - 4.15 Emails and drafts for every lead (owner's decision, 2026-12-21): no score gate for the contact search or the draft (1–3 still rejected), website lookup by company name and email lookup by person name + company for leads without a website, daily catch-up of older leads without an email (no migration). For everything to be searched, set **Contact lookups per run** on Settings above the daily volume.
  - 4.16 Fixes after the first week (2026-12-28, no migration): Apollo's 160 credits a month (cycle from the 18th) ran out on 22 Dec and Hunter's 50 on 24 Dec; the catch-up then marked 174 leads `provider stopped` for good, and since 25 Dec Form D stopped on EDGAR's 403 for the Christmas days without an index. Now the catch-up stops when no provider can search, `provider stopped` and failed searches are retried, and a missing index is skipped.
  - 4.5 Product launches: Product Hunt collector (done, but **locked**: its API terms forbid commercial use, so the platform stays unavailable until Product Hunt agrees in writing; email hello@producthunt.com, then add `PRODUCTHUNT_TOKEN` as a GitHub secret and unlock it with a one-line migration). BetaList dropped (its terms forbid commercial use). Migration `20261211090000_product_launches.sql` (default config, daily schedule); apply to dev and prod. Built from Product Hunt's published GraphQL schema and tested with fixtures, never called live.
  - 4.7 Send queue: select approved leads on the Leads list and confirm once; one email every 15 minutes via pg_cron + `/api/send-queue` (migration `20261216090000_send_queue.sql`; apply to dev and prod, then on **prod only** store `send_queue_secret` in Vault, set `SEND_QUEUE_SECRET` in Vercel Production, redeploy and run `select * from private.schedule_send_queue();`, see `dashboard/README.md`)
- **Phase 5 — Outreach:** reply import from Gmail (by `provider_thread_id`) + AI reply categorization, follow-up reminders.

## 13. How Claude should work in this repo

- Start each task by restating the goal and the files you'll touch. Use plan mode for anything touching the schema or more than a few files.
- One phase step per branch/PR. Keep PRs small and reviewable.
- Write tests for dedupe, normalization, scoring JSON parsing, and each source's parser (use saved fixture responses, not live calls).
- Prefer simple, readable code over clever abstractions. Type everything (pydantic models in Python, strict TypeScript).
- When something in this file is outdated or a decision needs to change, propose an update to CLAUDE.md in the same PR.
