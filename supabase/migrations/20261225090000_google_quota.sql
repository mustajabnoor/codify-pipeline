-- Google Maps inside Google's free monthly quota (owner's decision, 2026-12-21).
--
-- Places API (New) gives each Enterprise SKU 1,000 free requests a calendar
-- month (Pacific time). Two of them are used here:
-- * text_search: the weekly Google Maps source (agent/sources/google_maps.py).
-- * place_details: the Local businesses page, one lookup when a business is
--   opened (dashboard/src/app/(app)/places/actions.ts).
--
-- Every call reserves first with public.use_google_quota(sku, n), which
-- grants what is left of the month's limit (900 by default, 100 below the
-- free 1,000 for retries and dry runs) and counts it. A reserved call that
-- then fails is not given back. Limits can't be set above 1,000.
--
-- December 2026 already used 1,230 Text Search requests (the 18 Dec dry run and
-- real run, 615 each), so it is seeded at that: no more searches until January.
-- Place details for December aren't known here (Google Cloud's console has
-- them); they start at 0.

create table public.google_usage (
  month      text not null check (month ~ '^\d{4}-\d{2}$'),
  sku        text not null check (sku in ('text_search', 'place_details')),
  used       integer not null default 0 check (used >= 0),
  updated_at timestamptz not null default now(),
  primary key (month, sku)
);

alter table public.google_usage enable row level security;
create policy google_usage_read on public.google_usage
  for select to authenticated
  using ((select public.is_team_member()));
revoke all on public.google_usage from anon, authenticated;
grant select on public.google_usage to authenticated;
grant all on public.google_usage to service_role;

alter table public.app_settings
  add column if not exists google_text_search_monthly_limit integer not null default 900
    check (google_text_search_monthly_limit between 0 and 1000),
  add column if not exists google_place_details_monthly_limit integer not null default 900
    check (google_place_details_monthly_limit between 0 and 1000);

-- The month Google bills in: calendar month, Pacific time.
create or replace function public.google_quota_month()
returns text
language sql
stable
set search_path = ''
as $$
  select to_char(now() at time zone 'America/Los_Angeles', 'YYYY-MM');
$$;

create or replace function private.google_quota_limit(sku text)
returns integer
language sql
stable
security definer
set search_path = ''
as $$
  select case google_quota_limit.sku
    when 'text_search' then a.google_text_search_monthly_limit
    when 'place_details' then a.google_place_details_monthly_limit
  end
  from public.app_settings a
  limit 1;
$$;

create or replace function private.google_quota_caller_ok()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(auth.jwt() ->> 'role', '') = 'service_role' or public.is_team_member();
$$;

-- What is left of this month's limit for `sku` (0 or more). Reads only.
create or replace function public.google_quota_left(sku text)
returns integer
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  cap integer;
  spent integer;
begin
  if not private.google_quota_caller_ok() then
    raise exception 'not allowed' using errcode = '42501';
  end if;
  cap := coalesce(private.google_quota_limit(sku), 0);
  select u.used into spent
  from public.google_usage u
  where u.month = public.google_quota_month() and u.sku = google_quota_left.sku;
  return greatest(cap - coalesce(spent, 0), 0);
end;
$$;

-- Reserve up to `wanted` calls of `sku` for this month; returns how many were
-- granted (0 when the month's limit is reached). Make only that many calls.
create or replace function public.use_google_quota(sku text, wanted integer)
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  this_month text := public.google_quota_month();
  cap integer;
  spent integer;
  granted integer;
begin
  if not private.google_quota_caller_ok() then
    raise exception 'not allowed' using errcode = '42501';
  end if;
  if sku not in ('text_search', 'place_details') then
    raise exception 'unknown Google SKU %', sku;
  end if;
  cap := coalesce(private.google_quota_limit(sku), 0);
  insert into public.google_usage (month, sku, used)
  values (this_month, use_google_quota.sku, 0)
  on conflict on constraint google_usage_pkey do nothing;
  select u.used into spent
  from public.google_usage u
  where u.month = this_month and u.sku = use_google_quota.sku
  for update;
  granted := greatest(least(coalesce(wanted, 0), cap - spent), 0);
  if granted > 0 then
    update public.google_usage u
    set used = u.used + granted, updated_at = now()
    where u.month = this_month and u.sku = use_google_quota.sku;
  end if;
  return granted;
end;
$$;

revoke execute on function public.google_quota_left(text), public.use_google_quota(text, integer)
  from public, anon;
grant execute on function public.google_quota_left(text), public.use_google_quota(text, integer)
  to authenticated, service_role;
grant execute on function public.google_quota_month() to authenticated, service_role;

insert into public.google_usage (month, sku, used)
values ('2026-12', 'text_search', 1230)
on conflict (month, sku) do update set used = greatest(public.google_usage.used, excluded.used);

-- Weekly runs search at most 200 pairs (4-5 Tuesdays a month stay inside 900),
-- continuing where the last run stopped (source_configs.state.pairs) instead of
-- the ISO-week rotation, so rotation_weeks goes.
update public.source_configs
set config = (config - 'rotation_weeks') || '{"max_searches_per_run": 200}'::jsonb
where source = 'google_maps'
  and name = 'default'
  and (config ->> 'max_searches_per_run') = '700';
