# Codify Pipeline

Internal lead-generation system for Codify Labs: an agent watches the web for
buying signals, turns them into scored leads with drafted outreach, and stores
them in Supabase. A dashboard (Phase 3) at https://pipeline.codify-labs.com is
used to review and approve leads. **Nothing is ever sent automatically.**

See [CLAUDE.md](CLAUDE.md) for the full product and technical brief.

## Layout

```
agent/        Python collector (python -m agent run <source> [--dry-run])
  core/       config, models, normalize, dedupe, db, runs, pipeline, http, text
  sources/    one module per source (job_posts.py, ...), registry.py, fixture.py (dev only)
  enrich/     contact finding (Apollo, Prospeo, Hunter) + email verification (MillionVerifier)
  ai/         Claude client, versioned prompts, extract -> score -> draft
  tests/
dashboard/    Next.js app: lead review (see dashboard/README.md)
supabase/     migrations (schema source of truth), seed.sql, tests/ (CI only)
.github/      CI + per-source cron workflows
```

## Agent

Requires [uv](https://docs.astral.sh/uv/). Python 3.12 is installed by uv.

```bash
uv sync
```

```bash
cp .env.example .env   # fill in what you need; missing keys only fail their source
```

```bash
uv run python -m agent sources
```

```bash
uv run python -m agent run fixture --dry-run
```

```bash
uv run python -m agent run job_posting --dry-run
```

```bash
uv run python -m agent run funding --dry-run
```

```bash
uv run python -m agent run social --dry-run --no-ai
```

```bash
uv run python -m agent run database_search --dry-run --no-ai
```

The funding source needs AI to read articles, so it can't run with `--no-ai`.
Database search runs saved company searches on Apollo and Prospeo
(`APOLLO_API_KEY`, `PROSPEO_API_KEY`; each platform without its key is skipped
with an error). Every search page costs a credit, and Apollo spends one more
per new company it looks up, so even a dry run spends credits.

New leads are extracted, scored and drafted by Claude (see CLAUDE.md §6). That
needs `ANTHROPIC_API_KEY` (or `CODIFY_ANTHROPIC_API_KEY`); real runs fail without
it, dry runs skip AI. Add `--no-ai` to a dry run to skip it on purpose. Cost is
roughly $0.03 per new lead; known posts and companies cost nothing.

Both can be switched from the dashboard's **Sources** page: each source platform
(RemoteOK, We Work Remotely, EU-Startups, ...) has an on/off switch, and the
Claude API switch turns AI off for every run. With AI off, leads are saved
without score, draft or contact, funding news is paused, and once AI is back on
each source's next run scores up to 20 of the waiting leads.

```bash
uv run python -m agent run job_posting --dry-run --no-ai
```

Drafts may only cite proof points listed in `agent/ai/prompts/company_profile.md`.

Leads scoring 6+ get a decision-maker's email from Apollo, Prospeo or
Hunter.io (asked in that order, each only with its key: `APOLLO_API_KEY`,
`PROSPEO_API_KEY`, `HUNTER_API_KEY`; each has its own lookup cap per run),
verified by MillionVerifier (`MILLIONVERIFIER_API_KEY`). Real runs do this
whenever one of the provider keys is set; dry runs only with `--enrich`, so
trying out a source spends no credits:

```bash
uv run python -m agent run job_posting --dry-run --enrich
```

`--dry-run` never writes to the database. It prints each would-be insert as a
JSON line on stdout (logs go to stderr). If `SUPABASE_URL` and
`SUPABASE_SERVICE_ROLE_KEY` are set, it reads the real database for dedupe so
it reports the same create / add-signal / skip decisions a real run would.

Exit codes: `0` success or partial (some items failed; see `agent_runs.errors`),
`1` run failed, `2` usage or configuration error.

Checks (same as CI):

```bash
uv run ruff check . && uv run ruff format --check . && uv run pytest
```

## Scheduled runs (GitHub Actions)

Job postings run at 08:00 and funding news at 08:30 Pakistan time, social
listening every 4 hours and database search on Mondays at 07:45, and a Slack
summary follows at 09:15 (see CLAUDE.md §9). Failed or partial runs post a Slack
alert. To run a source by hand: GitHub → **Actions** → pick the workflow →
**Run workflow** (tick *dry_run* to write nothing).

The workflows need these repository secrets (Settings → Secrets and variables
→ Actions), with **pipeline-prod** values: `SUPABASE_URL`,
`SUPABASE_SERVICE_ROLE_KEY`, `ANTHROPIC_API_KEY`, `SLACK_WEBHOOK_URL`, and for
contact finding and database search `APOLLO_API_KEY`, `PROSPEO_API_KEY`,
`HUNTER_API_KEY` and `MILLIONVERIFIER_API_KEY`.

Preview the daily summary without posting it:

```bash
uv run python -m agent summary --dry-run
```

## Dashboard

Next.js app in `dashboard/` (Node 22), live at https://pipeline.codify-labs.com
(Vercel). Setup, sign-in, deployment and the Supabase Auth settings it needs are
in [dashboard/README.md](dashboard/README.md).

```bash
cd dashboard && npm install && npm run dev
```

## Database

Migrations live in `supabase/migrations` and are applied with the Supabase CLI:

```bash
supabase link --project-ref <your-project-ref>
```

```bash
supabase db push
```

Seed the starter source configs once (SQL editor or `psql`) with `supabase/seed.sql`.

Dashboard access is limited to emails in `team_members`. After signing in once
with the magic link, add yourself in the SQL editor:

```sql
insert into public.team_members (email) values ('you@example.com');
```

The agent uses the service-role key, which bypasses RLS. Never put that key in
the dashboard or any `NEXT_PUBLIC_*` variable.
