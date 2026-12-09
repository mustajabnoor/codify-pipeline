-- Start the scheduled GitHub Actions workflows from Supabase (pg_cron + pg_net)
-- instead of GitHub's own cron, which ran our jobs hours late and skipped some
-- (2026-12-09: job postings set for 03:00 UTC started 11:00-14:00 UTC; social
-- ran about 3 times a day instead of 6).
--
-- At each workflow's time, pg_cron calls private.dispatch_workflow(), which
-- asks GitHub to run that workflow on main (POST .../dispatches, the same as
-- the "Run workflow" button). The workflows, their secrets and the agent are
-- unchanged.
--
-- This migration schedules nothing by itself: run
--   select private.schedule_workflows();
-- once, on PROD only, after storing the GitHub token in Vault as
-- 'github_workflow_token' (README, "Scheduled runs"). Dev never gets the token
-- or the jobs, so it can't start prod's workflows.
--
-- CI applies migrations to plain Postgres without pg_cron, pg_net or Vault:
-- the extensions are created only where available, and plpgsql checks
-- function bodies only when they run.

do $$
begin
  if exists (select 1 from pg_available_extensions where name = 'pg_cron') then
    create extension if not exists pg_cron;
  end if;
  if exists (select 1 from pg_available_extensions where name = 'pg_net') then
    create extension if not exists pg_net;
  end if;
end;
$$;

-- Not exposed by Supabase's REST API; only postgres (SQL editor, pg_cron) uses it.
create schema if not exists private;
revoke all on schema private from public;
revoke all on schema private from anon, authenticated, service_role;

-- When each workflow runs. Cron times are UTC (Asia/Karachi = UTC+5).
-- Change a time here, then run private.schedule_workflows() again.
create table if not exists private.workflow_schedules (
  workflow text primary key check (workflow ~ '^[a-z0-9-]+\.yml$'),
  cron text not null check (array_length(regexp_split_to_array(trim(cron), '\s+'), 1) = 5),
  enabled boolean not null default true,
  note text,
  updated_at timestamptz not null default now()
);
revoke all on private.workflow_schedules from public, anon, authenticated, service_role;

insert into private.workflow_schedules (workflow, cron, note) values
  ('job-posting.yml',     '0 3 * * *',    '08:00 Asia/Karachi'),
  ('funding.yml',         '30 3 * * *',   '08:30 Asia/Karachi'),
  ('product-launch.yml',  '45 3 * * *',   '08:45 Asia/Karachi; no-op while Product Hunt is locked'),
  ('social.yml',          '17 */4 * * *', 'every 4 hours at :17'),
  ('database-search.yml', '45 2 * * 1',   'Monday 07:45 Asia/Karachi'),
  ('daily-summary.yml',   '15 4 * * *',   '09:15 Asia/Karachi, after the morning runs')
on conflict (workflow) do nothing;

-- Ask GitHub to run one workflow on main. Returns pg_net's request id; the
-- answer (204 on success) lands in net._http_response.
create or replace function private.dispatch_workflow(workflow text)
returns bigint
language plpgsql
security definer
set search_path = ''
as $$
declare
  token text;
begin
  if not exists (select 1 from private.workflow_schedules s where s.workflow = dispatch_workflow.workflow) then
    raise exception 'unknown workflow %: not in private.workflow_schedules', workflow;
  end if;
  select decrypted_secret into token
  from vault.decrypted_secrets
  where name = 'github_workflow_token';
  if token is null or token = '' then
    raise exception 'no GitHub token: store it with vault.create_secret(<token>, ''github_workflow_token'')';
  end if;
  return net.http_post(
    url := 'https://api.github.com/repos/mustajabnoor/codify-pipeline/actions/workflows/'
           || workflow || '/dispatches',
    body := jsonb_build_object('ref', 'main'),
    headers := jsonb_build_object(
      'Authorization', 'Bearer ' || token,
      'Accept', 'application/vnd.github+json',
      'X-GitHub-Api-Version', '2022-11-28',
      'User-Agent', 'codify-pipeline-scheduler',
      'Content-Type', 'application/json'
    ),
    timeout_milliseconds := 10000
  );
end;
$$;

-- (Re)create one pg_cron job per enabled workflow, named dispatch:<workflow>,
-- and remove dispatch:* jobs no longer wanted. Safe to run again.
create or replace function private.schedule_workflows()
returns table (jobname text, schedule text)
language plpgsql
security definer
set search_path = ''
as $$
declare
  w record;
  j record;
begin
  for j in
    select c.jobname from cron.job c
    where c.jobname like 'dispatch:%'
      and c.jobname not in (
        select 'dispatch:' || s.workflow from private.workflow_schedules s where s.enabled
      )
  loop
    perform cron.unschedule(j.jobname);
  end loop;
  for w in select s.workflow, s.cron from private.workflow_schedules s where s.enabled order by s.workflow loop
    perform cron.schedule(
      'dispatch:' || w.workflow,
      w.cron,
      format('select private.dispatch_workflow(%L)', w.workflow)
    );
  end loop;
  return query
    select c.jobname::text, c.schedule::text from cron.job c
    where c.jobname like 'dispatch:%' order by c.jobname;
end;
$$;

-- Remove every dispatch:* job (back to manual runs only).
create or replace function private.unschedule_workflows()
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  j record;
begin
  for j in select c.jobname from cron.job c where c.jobname like 'dispatch:%' loop
    perform cron.unschedule(j.jobname);
  end loop;
end;
$$;

revoke all on function private.dispatch_workflow(text) from public, anon, authenticated, service_role;
revoke all on function private.schedule_workflows() from public, anon, authenticated, service_role;
revoke all on function private.unschedule_workflows() from public, anon, authenticated, service_role;
