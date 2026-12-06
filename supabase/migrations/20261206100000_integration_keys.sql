-- API keys and tokens entered on the dashboard's Settings page.
--
-- Values live in Supabase Vault (encrypted at rest, secret name
-- 'codify_<key>'); public.integration_keys only lists which keys exist, whether
-- one is saved, and its last 4 characters. Team members never touch the vault
-- directly: they save, reveal and remove keys through the security-definer
-- functions below, which check public.is_team_member(). The agent (service
-- role) reads every saved key with public.integration_keys_for_agent(); a key
-- saved here wins over the env var / GitHub Actions secret of the same name.

-- Vault ships with every Supabase project; make sure it is on. (CI's plain
-- Postgres has no such extension: supabase/tests/ci_bootstrap.sql stubs it.)
do $$
begin
  if exists (select 1 from pg_available_extensions where name = 'supabase_vault') then
    create extension if not exists supabase_vault;
  end if;
end;
$$;

create table public.integration_keys (
  -- The agent's Settings field / env var name in lower case (apollo_api_key).
  key        text primary key check (key ~ '^[a-z][a-z0-9_]*$'),
  is_set     boolean not null default false,
  -- Last 4 characters of the saved value, so a key can be told apart without
  -- revealing it. Null for values too short to hint at safely.
  hint       text,
  updated_by text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- Keep in step with KEY_SECTIONS in dashboard/src/lib/integrations.ts and the
-- Settings fields in agent/core/config.py (tests check both).
insert into public.integration_keys (key) values
  ('anthropic_api_key'),
  ('hunter_api_key'),
  ('prospeo_api_key'),
  ('apollo_api_key'),
  ('millionverifier_api_key'),
  ('apify_token'),
  ('reddit_client_id'),
  ('reddit_client_secret'),
  ('reddit_user_agent'),
  ('producthunt_token'),
  ('google_pagespeed_api_key'),
  ('google_places_api_key'),
  ('slack_webhook_url');

create trigger set_updated_at before update on public.integration_keys
  for each row execute function public.set_updated_at();

alter table public.integration_keys enable row level security;
create policy team_read on public.integration_keys
  for select to authenticated
  using ((select public.is_team_member()));

revoke all on public.integration_keys from anon, authenticated;
grant select on public.integration_keys to authenticated;
grant all on public.integration_keys to service_role;

-- Save (or replace) a key.
create function public.set_integration_key(p_key text, p_value text)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_value  text := btrim(coalesce(p_value, ''));
  v_name   text := 'codify_' || p_key;
  v_secret uuid;
begin
  if not public.is_team_member() then
    raise exception 'not a team member' using errcode = '42501';
  end if;
  if not exists (select 1 from public.integration_keys where key = p_key) then
    raise exception 'unknown key: %', p_key using errcode = '22023';
  end if;
  if v_value = '' or length(v_value) > 4096 or v_value ~ '[[:cntrl:]]' then
    raise exception 'invalid value for %', p_key using errcode = '22023';
  end if;

  select id into v_secret from vault.secrets where name = v_name;
  if v_secret is null then
    perform vault.create_secret(v_value, v_name, 'Codify Pipeline: ' || p_key);
  else
    perform vault.update_secret(v_secret, v_value);
  end if;

  update public.integration_keys
  set is_set = true,
      hint = case when length(v_value) >= 12 then right(v_value, 4) end,
      updated_by = lower(auth.jwt() ->> 'email')
  where key = p_key;
end;
$$;

-- Remove a saved key; runs fall back to the env var / GitHub secret.
create function public.clear_integration_key(p_key text)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  if not public.is_team_member() then
    raise exception 'not a team member' using errcode = '42501';
  end if;
  if not exists (select 1 from public.integration_keys where key = p_key) then
    raise exception 'unknown key: %', p_key using errcode = '22023';
  end if;

  delete from vault.secrets where name = 'codify_' || p_key;
  update public.integration_keys
  set is_set = false, hint = null, updated_by = lower(auth.jwt() ->> 'email')
  where key = p_key;
end;
$$;

-- A saved key's value, for the Settings page's "show" button.
create function public.reveal_integration_key(p_key text)
returns text
language plpgsql
stable
security definer
set search_path = ''
as $$
begin
  if not public.is_team_member() then
    raise exception 'not a team member' using errcode = '42501';
  end if;
  return (select decrypted_secret from vault.decrypted_secrets where name = 'codify_' || p_key);
end;
$$;

-- Every saved key, for the agent (service role only).
create function public.integration_keys_for_agent()
returns table (key text, value text)
language sql
stable
security definer
set search_path = ''
as $$
  select k.key, s.decrypted_secret
  from public.integration_keys k
  join vault.decrypted_secrets s on s.name = 'codify_' || k.key
  where k.is_set;
$$;

revoke execute on function
  public.set_integration_key(text, text),
  public.clear_integration_key(text),
  public.reveal_integration_key(text),
  public.integration_keys_for_agent()
  from public, anon, authenticated;
grant execute on function
  public.set_integration_key(text, text),
  public.clear_integration_key(text),
  public.reveal_integration_key(text)
  to authenticated;
grant execute on function public.integration_keys_for_agent() to service_role;
