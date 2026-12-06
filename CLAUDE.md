# Codify Pipeline — Project Brief for Claude

Read this file fully at the start of every session. It holds every product and technical decision made so far. If a task conflicts with this file, stop and ask before proceeding.

## 1. What this is

**Codify Pipeline** is an internal lead-generation system for **Codify Labs**, a software development agency based in Lahore, Pakistan (owner: Mustajab Noor, Co-founder / Tech Lead).

An agent runs on a schedule, watches the web for **buying signals** (someone who needs a developer *right now*), turns each signal into a qualified lead with business + contact details, scores it with AI, drafts a personalized outreach message, and stores everything in one database. A dashboard at **https://pipeline.codify-labs.com** lets the team review, approve and track leads from desktop or phone.

**Nothing is ever sent to a lead automatically.** A human reviews every message and sends it with a click.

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
| Scheduling | **GitHub Actions** cron workflows (one workflow per source) |
| Alerts | **Slack** — daily summary + run alerts via an Incoming Webhook (phase 2); `/run <source>` slash command via a dashboard API route that triggers the source's GitHub workflow (phase 3) |
| Email sending | Planned (decided 2026-12-06): a **Send** button on each reviewed email in the dashboard, sending through **Gmail** (Gmail API) or an **Apollo sequence**, picked with a toggle in Settings. Replaces the earlier Instantly/Smartlead plan |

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

## 4. Lead sources (all 7 are in scope; Upwork is deliberately EXCLUDED)

| # | Source | Buying signal | How to collect | Cadence |
|---|---|---|---|---|
| 1 | **Job postings** | Company hiring a Bubble / Shopify / React / full-stack / mobile developer | RemoteOK JSON API (its RSS is gone), We Work Remotely RSS, Apify job scrapers (LinkedIn Jobs, Indeed), Wellfound | Daily |
| 2 | **Funding news** | Startup just raised pre-seed / seed / Series A | Full-text funding-news RSS (EU-Startups, Tech Funding News, Crunchbase News); Claude extracts company, website, amount, round, founders | Daily |
| 3 | **Social listening** | Public post asking for a developer/agency or describing a broken app | Reddit (public RSS for now; API once keys are approved) — r/forhire, r/startups, r/SaaS, r/Entrepreneur, r/Bubble, r/lovable, r/SideProject; F5Bot alerts, Indie Hackers later | Every 4 hours |
| 4 | **Tech-stack detection** | Site on Bubble / Shopify / WordPress that is slow or broken | BuiltWith / Wappalyzer / Store Leads lists + Google PageSpeed Insights API | Weekly batch |
| 5 | **Google Maps** | Local business with no website or a broken/outdated one | Google Places API or Apify Google Maps scraper, by city + category | Weekly |
| 6 | **Product launches** | New product launched, founder likely needs help scaling/fixing | Product Hunt API (GraphQL), BetaList feed | Daily |
| 7 | **Agency partners** | Marketing/design agency with no development service | Clutch + Google Maps searches; check service list on their site | Weekly |

Search keywords, subreddits, cities, categories and job titles live in the `source_configs` table, **not in code**, so they can be edited from the dashboard.

Each source collects from one or more **source platforms** (RemoteOK, We Work Remotely, EU-Startups, Reddit, ...), listed in the `source_platforms` table with an on/off switch on the dashboard's Sources page. Platforms not built yet are listed with `available = false` and can't be switched on (a check constraint enforces it); the migration that ships a platform flips it to available.

## 5. Pipeline (same for every source)

```
collect → normalize → dedupe → AI: extract + score fit + explain
        → enrich (decision-maker + email) → verify email → AI: draft message
        → save as status "new" → human approves in dashboard → contacted via email / DM / WhatsApp
```

Enrichment runs after scoring (not before) so rejects and weak leads spend no lookup credits, and before drafting so the draft can address the contact found.

- **Dedupe key:** normalized website domain (lowercase, no `www.`, no path). Leads without a domain (e.g. a Reddit user) dedupe on `source_url`. If a known company appears via a new source, **add a new signal to the existing lead** — never create a duplicate lead.
- **Do-not-contact:** check `do_not_contact` (by email and domain) before inserting or enriching. Skip matches.
- **Enrichment:** contact finders Hunter.io, Apollo and Prospeo, tried in that order (a waterfall). Verify with MillionVerifier (or NeverBounce). Store the verification result; never mark an email valid without a verifier response.
  - Implemented in `agent/enrich/` (`providers.py`: Hunter, Apollo, Prospeo, MillionVerifier; `enricher.py`: the waterfall). A finder is used when its key is set (env var or Settings page); `build_finders` in `agent/main.py` sets the order. Only new leads with a domain and `fit_score` ≥ 6 (`MIN_SCORE`) are searched, at most 10 leads per run (`MAX_LOOKUPS_PER_RUN`). For each finder: a founder/CEO named in the signal is looked up by name (`find_person`); otherwise a domain search (`search_domain`) picks the most senior person (founder/CEO → CTO/COO → engineering/product heads, then generic inboxes like info@; `agent/enrich/ranking.py`). The next finder is tried when one finds nothing usable; earlier attempts are kept under `metadata.enrichment.tried`.
  - Apollo: `mixed_people/api_search` (free, no emails) ranked by title, then `people/match` reveals the best 2 (one credit each; `reveal_personal_emails` false; `email_not_unlocked@…` counts as not found). Prospeo: `enrich-person` by name + company website only (it can't list a company's people here); `NO_MATCH` is not an error. Both were built from third-party descriptions of the APIs (their docs are blocked in cloud sessions): check a live dry run with `--enrich` once a key is saved.
  - Each lead gets at most one found contact (primary, unless it already has one), verified by MillionVerifier: ok → valid, catch_all → catch_all, unknown → risky, invalid/disposable → invalid (that address is dropped and the next person tried, 2 verifications max). Without a verifier response the email stays `unverified`. Found emails on `do_not_contact` are never used.
  - The outcome (or the reason it was skipped) is stored in the signal's `metadata.enrichment`, including the verifier's raw verdicts.
  - A failed lookup is recorded in `agent_runs.errors` and the next finder is tried; with none left the lead is saved without a contact. A rejected key or used-up credits (HTTP 401/402/403/429, or an error mentioning credits) turns that finder off for the rest of the run (one error, so the run is `partial` and Slack alerts).
  - Real runs enrich when any finder key (`HUNTER_API_KEY`, `APOLLO_API_KEY`, `PROSPEO_API_KEY`) is set (none only logs a warning; a missing `MILLIONVERIFIER_API_KEY` leaves emails unverified). Dry runs enrich only with `--enrich`, so testing a source spends no credits.
- **Every run** writes a row to `agent_runs` with counts and errors.
- **Source platforms:** every lead and signal records its platform (`leads.source_platform` = the platform of the signal that created it, `signals.platform`), mapped from the feed's host in `agent/core/platforms.py` (`PLATFORM_HOSTS`; a test checks it against the migration). A collector lists its platforms in `Source.platforms` and skips feeds of platforms switched off; a feed from an unknown host is still read, with no platform. When every platform of a source is off, its run is a no-op. At the end of a run each platform that was on gets `last_run_at`, `last_run_status` (failed = its feed never answered, partial = some of its items failed), item / new-lead counts and its first error.
- **Claude AI switch** (`app_settings.ai_enabled`, Sources page): off means runs still collect, but new leads are saved **unscored** (no score, draft or contact search), and sources that need AI to read (`needs_ai`, funding news) are skipped. Once it's back on, each run of a source then scores, enriches and drafts up to 20 (`BACKLOG_PER_RUN`) of its unscored `new` leads, oldest first (`score_backlog` in `agent/main.py`). Unscored = `fit_score is null and status = 'new'`; leads moved on by hand are left alone. Dry runs honour the switch too.
- **Every collector supports `--dry-run`** (no DB writes, prints what it would insert as JSON lines; reads Supabase for dedupe when credentials are set).
- **Company domain from text:** collectors whose source gives no website (job boards) take the company's domain from links in the post, accepting only hosts that contain the company name (`company_domain_from_text` in `agent/core/normalize.py`). When unsure it returns none: a wrong domain would merge two companies.
- **Domain-less duplicates are accepted:** the same company reported by two sources without a domain (e.g. a funding round covered by two outlets, one without a company link) becomes two leads; merge or reject them in the dashboard. Matching by company name was considered and rejected (risk of merging different companies).
- **Funding news:** a website counts only if the article itself shows it (`verified_domain` in `agent/sources/funding.py`). Rounds kept: those in `rounds`, plus unnamed rounds up to `unnamed_round_max`. `funding_amount` is stored only for USD; other currencies stay in the signal's metadata. FinSMEs blocks automated requests, so it isn't used.
- **Social listening (Reddit)** (`agent/sources/social.py`): reads `https://www.reddit.com/r/<sub>/new/.rss?limit=100` per subreddit in config (Reddit's search feeds proved unreliable), 2 s apart (`request_delay_seconds`). Filters in code before any AI call:
  - drops posts older than `max_age_days` (3) and posts tagged `[For Hire]` (service offers);
  - in `hiring_subreddits` (r/forhire) keeps only `[Hiring]` posts with a `hiring_keywords` match;
  - elsewhere keeps posts whose title or text has a `keywords` phrase;
  - drops posts with an `exclude_keywords` phrase or a URL already stored.
  - At most `max_posts` (15) new posts per run go to AI.
  - A lead is named `u/<author>`, with no domain (dedupe on the post URL, no email lookup). Its contact is the poster's profile (`other_url`), and the draft is a reply a human sends.
  - On a 429 after retries the run stops asking Reddit until the next run.
  - Only `fetch_subreddit` talks to Reddit, so moving to the official API (once approved keys exist) changes that one method.
- **Domain normalization** drops platform hosts (reddit.com, linkedin.com, github.com, producthunt.com, job-board / ATS hosts like greenhouse.io, …) so a link to them never becomes a company domain; customer subdomains on hosting platforms (`acme.myshopify.com`) are kept. List lives in `agent/core/normalize.py`.

## 6. AI steps (Claude API)

Keep prompts in `/agent/ai/prompts/` as versioned files. Request structured JSON output and validate with pydantic.

1. **Extract** — from raw text/page, pull: company name, website, industry, country, size, description, tech stack, funding, people/roles mentioned.
2. **Score** — `fit_score` 1–10 plus `score_reason` (1–2 sentences) and `service_fit` (one or more services from §1). Scoring guide:
   - 9–10: explicit, urgent need matching our services + clear budget signal (funded, hiring, paying business)
   - 7–8: strong signal, likely budget, decision-maker findable
   - 4–6: plausible need, weak budget or unclear contact
   - 1–3: hobby/test project, no budget, or poor fit → auto-status `rejected`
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
- `lead_source`: job_posting, funding, social, tech_stack, google_maps, product_launch, agency_partner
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
- `outreach` — lead_id, contact_id, channel, subject, draft_body, final_body, status (draft/approved/sent/replied/bounced), sent_at, replied_at, reply_text, reply_category (interested/not_now/unsubscribe/wrong_person/other)
- `activities` — lead_id, type, note, actor, created_at (timeline/audit for each lead)
- `source_configs` — source, name, config jsonb (keywords, subreddits, cities, categories…), schedule text, enabled bool, last_run_at
- `agent_runs` — source (text: lead sources plus non-collector jobs like `fixture`), started_at, finished_at, status run_status, items_seen, leads_new, leads_updated, leads_skipped, errors jsonb, tokens_used, cost_estimate
- `do_not_contact` — email, domain, reason, created_at
- `source_platforms` — key (PK, e.g. `remoteok`), source, name, available, enabled, needs_ai, sort_order, last_run_at, last_run_status, last_run_items, last_run_leads_new, last_run_error, updated_by. Team members may only update `enabled` / `updated_by` (column grants); the agent writes the run fields.
- `app_settings` — one row (`id = true`): ai_enabled, updated_by. Team members may only update `ai_enabled` / `updated_by`.
- `integration_keys` — key (PK, the agent's Settings field, e.g. `apollo_api_key`), is_set, hint (last 4 chars, only for values ≥ 12 chars), updated_by. Values live in **Supabase Vault** (secret `codify_<key>`), never in a table. Team members read this table and call `set_integration_key` / `clear_integration_key` / `reveal_integration_key` (security definer, `is_team_member()` checked); the agent calls `integration_keys_for_agent()` (service role only). CI stubs the vault in `ci_bootstrap.sql`.
- `leads.source_platform` and `signals.platform` reference `source_platforms(key)`.

**Views** (for the dashboard)
- `v_source_performance` — per `first_source` (all 7 listed, even with 0 leads): leads, approved, contacted, replied, meetings, won, reply rate, win rate. Stages are cumulative (a lead in `meeting` also counts as contacted and replied); reply/win rate are over contacted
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
9. **Settings** — API keys and tokens per source, hidden by default.

Implementation (`dashboard/`, details in `dashboard/README.md`):
- Next.js 16 with **Cache Components** on (it becomes the default in the next major). Pages render a static frame and stream user data behind `<Suspense>`; never read cookies or the session at the top of a layout. Next's bundled docs (`node_modules/next/dist/docs/`) are the reference; this version differs from older Next.js.
- Supabase via `@supabase/ssr` with the **anon key only**; every query runs as the signed-in user under RLS. `src/proxy.ts` refreshes the session and sends signed-out visitors to `/login`. `requireMember()` (`src/lib/auth.ts`) checks `is_team_member()` and sends other accounts to `/no-access`; every page and Server Action calls it.
- Sign-in: email magic link or the 6-digit code from the same email. The form never creates accounts (`shouldCreateUser: false`); users are added in Supabase Auth and `team_members`.
- Changes go through Server Actions that write an `activities` row with `actor` = the user's email.
- Leads list (`src/app/(app)/leads/`): filters live in the URL (`src/lib/leads/filters.ts`) and one query builder serves the list and the export (`src/lib/leads/query.ts`). Bulk approve/reject only changes leads still in `new` / `reviewing` (others count as skipped); approving also sets the lead's `draft` outreach to `approved`. Nothing is sent.
- Lead detail (`/leads/[id]`): approving (any status) also approves the lead's draft, saving unsaved edits first; the status menu sets any status. Draft edits go to `outreach.final_body` (`draft_body` keeps the AI's original); the sign-off with the opt-out line is shown read-only and always re-appended by code (`src/lib/outreach.ts` mirrors `SIGN_OFF`, and a test checks they match). Only `draft` / `approved` outreach can be edited. Follow-up dates are picked as a day and stored as 09:00 Asia/Karachi.
- Today (`/`): new leads and 8+ leads today come from `v_daily_stats` for today's Karachi date; follow-ups due from `v_followups_due`; "replies waiting" counts leads in status `replied` (until reply import in Phase 5). Top new leads = the 10 best-scored `new` leads from the last 24h.
- Sources (`/sources`, `src/app/(app)/sources/`): the Claude API switch (with how many leads wait to be scored), then each source's platforms with an on/off switch, last run time, status, counts and error. Planned platforms show "Not available" with a locked switch; funding platforms show "Paused: needs Claude" while AI is off. Switches apply from the next scheduled run. "Run now" and config editing come later.
- Leads list, lead detail and export show the platform ("Job posting via RemoteOK").
- Agent health (`/health`): runs from the last 7 days per source (enabled sources always listed; `fixture` hidden), last run's counts, tokens, cost and errors, and the same "no run in 26h" warning as the Slack summary (`src/lib/health.ts`). Sources with every platform off, or paused while AI is off, aren't flagged (`expectedSources` in `src/lib/platforms.ts` mirrors `expected_sources` in `agent/core/db.py`).
- Export (`/leads/export?format=xlsx|csv&<filters>`): all matching leads up to 5,000, one row per lead with the primary contact and the latest draft (edited `final_body` if any, else `draft_body`). CSV neutralises cells that spreadsheets would run as formulas. `.xlsx` uses exceljs (its old `uuid` is overridden in `package.json`).
- `src/lib/database.types.ts` is generated from the migrations (`npm run gen:types`); CI fails when it's stale.
- Settings (`/settings`, `src/app/(app)/settings/`): one card per source with its API keys (`KEY_SECTIONS` in `src/lib/integrations.ts`; a test checks it against the migration). Inputs are password fields; Show fetches a saved key only when pressed and hiding clears it from the page. Saving replaces the key, Remove falls back to the GitHub secret.
- Hosting: Vercel project in the owner's own Vercel account (not the client account linked to the same GitHub login), root directory `dashboard`, deploying `main` to production. Env vars: Production = pipeline-prod URL + anon key; Preview = pipeline-dev. pipeline-prod Supabase Auth: Site URL `https://pipeline.codify-labs.com`, redirect URL `https://pipeline.codify-labs.com/**`; users added in Auth → Users and `team_members`.
- shadcn/ui components are in `src/components/ui` (new-york style). The shadcn registry (ui.shadcn.com) is blocked in Claude Code cloud sessions, so components there are copied from the shadcn GitHub repo.

## 9. Scheduling (GitHub Actions)

One workflow per source in `.github/workflows/`, each runnable manually (`workflow_dispatch`) and on cron (times in UTC; team is UTC+5). Secrets live in GitHub Actions secrets. Add a CI workflow for lint (ruff, eslint) and tests (pytest) on every PR.

Current schedule (cron in UTC → Asia/Karachi):

| Workflow | Cron | PKT | Command |
|---|---|---|---|
| `job-posting.yml` | `0 3 * * *` | 08:00 | `python -m agent run job_posting` |
| `funding.yml` | `30 3 * * *` | 08:30 | `python -m agent run funding` |
| `social.yml` | `17 */4 * * *` | every 4h at :17 (04:17, 08:17, …) | `python -m agent run social` |
| `daily-summary.yml` | `15 4 * * *` | 09:15 | `python -m agent summary` |

- Source workflows call the shared `run-source.yml` (`workflow_call`); a new source only needs a small caller file with its cron and a `concurrency` group. Manual runs have a `dry_run` checkbox.
- **GitHub cron is the source of truth** for when a source runs; `source_configs.schedule` is informational until the dashboard's "Run now" (Phase 3) triggers workflows. `enabled = false` in `source_configs` still makes a scheduled run a no-op, and so does switching every platform of a source off.
- Required GitHub Actions secrets (prod values): `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `ANTHROPIC_API_KEY`, `SLACK_WEBHOOK_URL`. Enrichment: `HUNTER_API_KEY`, `MILLIONVERIFIER_API_KEY` (optional; without them leads are saved with no contact / unverified emails).
- **Slack alerts** (`agent/core/slack.py`): a real run that ends `failed` or `partial` (or can't start, e.g. missing secrets) posts one alert with counts, the first 5 errors and a link to the Actions run. Successful and dry runs post nothing. Posting never raises, and the webhook URL is never logged.
- **Daily summary** (`agent/summary.py`): new leads in the last 24h per source, 8+ count, auto-rejected count, top 5 leads, last run per enabled source (flagged when a source hasn't run in 26h; sources switched off or paused aren't), follow-ups due and AI cost. While Claude AI is off it says so. A quiet day still posts, so silence means the summary itself failed. `python -m agent summary --dry-run` prints the message instead of posting it.

## 10. Environment variables (document all in `.env.example`, never commit real values)

```
SUPABASE_URL=
SUPABASE_SERVICE_ROLE_KEY=        # agent only, never in the dashboard client
NEXT_PUBLIC_SUPABASE_URL=
NEXT_PUBLIC_SUPABASE_ANON_KEY=
ANTHROPIC_API_KEY=
APIFY_TOKEN=
HUNTER_API_KEY=
APOLLO_API_KEY=
MILLIONVERIFIER_API_KEY=
GOOGLE_PAGESPEED_API_KEY=
GOOGLE_PLACES_API_KEY=
REDDIT_CLIENT_ID=                 # not used yet: social reads public RSS until API access is approved
REDDIT_CLIENT_SECRET=
REDDIT_USER_AGENT=
PRODUCTHUNT_TOKEN=
PROSPEO_API_KEY=
SLACK_WEBHOOK_URL=                # Slack Incoming Webhook for the alerts channel
```

API keys can also be saved on the dashboard's Settings page (Supabase Vault). At the start of every run the agent reads them (`agent/core/keys.py`) and a saved key **wins over** the env var of the same name; if they can't be read it logs a warning and uses the env vars. `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` always come from env vars.

In Claude Code cloud sessions, these are set in the environment's settings. If a key is missing, the code must fail clearly for that source only, not crash the whole run.

Two dev and prod Supabase projects exist: **pipeline-dev** (Claude Code cloud sessions, dry runs, testing new sources and migrations) and **pipeline-prod** (GitHub Actions secrets, live dashboard). Apply every new migration to dev first, then prod.

**Anthropic key in Claude Code cloud sessions:** the key is stored as `CODIFY_ANTHROPIC_API_KEY` there (so Claude Code itself never picks it up); GitHub Actions uses `ANTHROPIC_API_KEY`. The agent accepts either. Those sessions also set `ANTHROPIC_BASE_URL` for Claude Code's own traffic, which the Anthropic SDK reads by default — the agent must always pass `base_url="https://api.anthropic.com"` explicitly.

## 11. Guardrails (non-negotiable)

- **Never send outreach automatically.** The system only drafts. An email is sent only when a human clicks Send on that reviewed email (Gmail or Apollo sequence). No bulk or scheduled sending.
- **Never scrape LinkedIn** directly or log into any site with personal credentials. Use official APIs, RSS, Apify actors, or search APIs.
- Respect each API's rate limits and terms; add backoff and retries.
- Always honor `do_not_contact`; every outreach draft must allow an opt-out line.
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
- **Phase 4 — More sources:** Social listening, then (decided 2026-12-06, ahead of the rest) Apollo + Prospeo and in-app sending; Product launches, Google Maps, Tech-stack and Agency partners are paused until those ship.
  - 4.1 Social listening: Reddit via public RSS (done; ships switched off. The Reddit API keys in the cloud environment are placeholders, and on 2026-11-03 Reddit answered 429 to unauthenticated feed requests from a cloud IP, so check a manual dry run from GitHub Actions before relying on it. F5Bot and Indie Hackers come later)
  - 4.2 Settings page: API keys per source in Supabase Vault, read by the agent (done; migration `20261206100000_integration_keys.sql` must be applied to dev and prod)
  - 4.3 Apollo + Prospeo as contact finders after Hunter (done; each is used once its key is saved, so Prospeo stays off until then. Not yet checked live)
  - 4.4 Prospect database source: Apollo + Prospeo company/people search with filters from `source_configs` (new `lead_source`)
  - 4.5 Send from the dashboard: Send button on approved email drafts, provider toggle Gmail / Apollo sequence
- **Phase 5 — Outreach:** reply import + AI reply categorization, follow-up reminders, source performance view.

## 13. How Claude should work in this repo

- Start each task by restating the goal and the files you'll touch. Use plan mode for anything touching the schema or more than a few files.
- One phase step per branch/PR. Keep PRs small and reviewable.
- Write tests for dedupe, normalization, scoring JSON parsing, and each source's parser (use saved fixture responses, not live calls).
- Prefer simple, readable code over clever abstractions. Type everything (pydantic models in Python, strict TypeScript).
- When something in this file is outdated or a decision needs to change, propose an update to CLAUDE.md in the same PR.
