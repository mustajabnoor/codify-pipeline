-- CI smoke test, run after migrations + seed. Any failure raises an error.

-- 1. RLS is enabled on every public table.
do $$
declare
  missing text;
begin
  select string_agg(c.relname, ', ') into missing
  from pg_class c
  join pg_namespace n on n.oid = c.relnamespace
  where n.nspname = 'public' and c.relkind = 'r' and not c.relrowsecurity;
  if missing is not null then
    raise exception 'RLS disabled on: %', missing;
  end if;
end;
$$;

-- 2. Fixture data (as the superuser, like the service role).
insert into public.team_members (email) values ('owner@example.com');
insert into public.leads (company_name, domain, first_source, status, fit_score, last_contacted_at, next_follow_up_at)
values
  ('Acme', 'acme.com', 'job_posting', 'meeting', 9, now() - interval '3 days', now() - interval '1 hour'),
  ('Beta', 'beta.io', 'funding', 'new', 6, null, null);
insert into public.signals (lead_id, source, source_url, signal_type)
select id, 'job_posting', 'https://example.com/job/1', 'job_post' from public.leads where domain = 'acme.com';

-- 3. Team member sees everything.
set role authenticated;
do $$ begin perform set_config('request.jwt.claims', '{"email": "Owner@Example.com"}', false); end $$;
do $$
begin
  if (select count(*) from public.leads) <> 2 then
    raise exception 'team member should see 2 leads';
  end if;
  if (select meetings from public.v_source_performance where source = 'job_posting') <> 1 then
    raise exception 'v_source_performance meetings wrong';
  end if;
  if (select count(*) from public.v_source_performance) <> 7 then
    raise exception 'v_source_performance should list all 7 sources';
  end if;
  if (select count(*) from public.v_followups_due) <> 1 then
    raise exception 'v_followups_due should have 1 row';
  end if;
  if (select sum(high_score_leads) from public.v_daily_stats) <> 1 then
    raise exception 'v_daily_stats high_score_leads wrong';
  end if;
end;
$$;
update public.leads set notes = 'checked' where domain = 'beta.io';
-- Source platform switches: available ones can be flipped, planned ones can't
-- be switched on, and run fields / availability are the agent's alone.
do $$
begin
  if (select count(*) from public.source_platforms) <> 19 then
    raise exception 'team member should see 19 source platforms';
  end if;
  update public.source_platforms set enabled = false, updated_by = 'owner@example.com' where key = 'remoteok';
  if (select enabled from public.source_platforms where key = 'remoteok') then
    raise exception 'team member should be able to switch a platform off';
  end if;
  update public.source_platforms set enabled = true where key = 'remoteok';
  begin
    update public.source_platforms set enabled = true where key = 'f5bot';
    raise exception 'enabling a platform that is not available should have failed';
  exception when check_violation then
    null;
  end;
  begin
    update public.source_platforms set available = true where key = 'f5bot';
    raise exception 'team member should not change availability';
  exception when insufficient_privilege then
    null;
  end;
  begin
    update public.source_platforms set last_run_status = 'success' where key = 'remoteok';
    raise exception 'team member should not write run fields';
  exception when insufficient_privilege then
    null;
  end;
  update public.app_settings set ai_enabled = false, updated_by = 'owner@example.com';
  if (select ai_enabled from public.app_settings) then
    raise exception 'team member should be able to switch AI off';
  end if;
  update public.app_settings set ai_enabled = true;
end;
$$;
-- API keys: saved, hinted, revealed and removed only through the functions.
do $$
begin
  if (select count(*) from public.integration_keys) <> 13 then
    raise exception 'team member should see 13 integration keys';
  end if;
  perform public.set_integration_key('apollo_api_key', '  apollo-test-key-1234  ');
  if (select hint from public.integration_keys where key = 'apollo_api_key') <> '1234'
     or not (select is_set from public.integration_keys where key = 'apollo_api_key')
     or (select updated_by from public.integration_keys where key = 'apollo_api_key') <> 'owner@example.com' then
    raise exception 'set_integration_key did not record the key';
  end if;
  perform public.set_integration_key('apollo_api_key', 'apollo-test-key-5678');
  if public.reveal_integration_key('apollo_api_key') <> 'apollo-test-key-5678' then
    raise exception 'reveal_integration_key should return the latest value';
  end if;
  perform public.set_integration_key('reddit_user_agent', 'short');
  if (select hint from public.integration_keys where key = 'reddit_user_agent') is not null then
    raise exception 'short values must not get a hint';
  end if;
  perform public.clear_integration_key('reddit_user_agent');
  if (select is_set from public.integration_keys where key = 'reddit_user_agent')
     or public.reveal_integration_key('reddit_user_agent') is not null then
    raise exception 'clear_integration_key did not remove the key';
  end if;
  begin
    perform public.set_integration_key('not_a_key', 'value-value-value');
    raise exception 'unknown keys should be refused';
  exception when invalid_parameter_value then
    null;
  end;
  begin
    perform public.set_integration_key('hunter_api_key', '   ');
    raise exception 'blank values should be refused';
  exception when invalid_parameter_value then
    null;
  end;
  begin
    update public.integration_keys set is_set = true where key = 'hunter_api_key';
    raise exception 'team member should not write integration_keys directly';
  exception when insufficient_privilege then
    null;
  end;
  begin
    perform 1 from vault.decrypted_secrets;
    raise exception 'team member should not read the vault';
  exception when insufficient_privilege then
    null;
  end;
  begin
    perform public.integration_keys_for_agent();
    raise exception 'integration_keys_for_agent is for the agent only';
  exception when insufficient_privilege then
    null;
  end;
end;
$$;
reset role;

-- 4. Signed-in stranger sees nothing and cannot write.
set role authenticated;
do $$ begin perform set_config('request.jwt.claims', '{"email": "stranger@example.com"}', false); end $$;
do $$
begin
  if (select count(*) from public.leads) <> 0 then
    raise exception 'non-member must not see leads';
  end if;
  if (select coalesce(sum(leads), 0) from public.v_source_performance) <> 0 then
    raise exception 'non-member must not see view data';
  end if;
  if (select count(*) from public.source_platforms) <> 0 or (select count(*) from public.app_settings) <> 0 then
    raise exception 'non-member must not see source platforms or settings';
  end if;
  -- RLS hides the row, so this changes nothing (checked in 6).
  update public.app_settings set ai_enabled = false;
  begin
    insert into public.leads (company_name, first_source) values ('Evil', 'social');
    raise exception 'non-member insert should have failed';
  exception when insufficient_privilege then
    null;
  end;
  if (select count(*) from public.integration_keys) <> 0 then
    raise exception 'non-member must not see integration keys';
  end if;
  begin
    perform public.reveal_integration_key('apollo_api_key');
    raise exception 'non-member must not reveal keys';
  exception when insufficient_privilege then
    null;
  end;
  begin
    perform public.set_integration_key('apollo_api_key', 'stranger-value-0000');
    raise exception 'non-member must not save keys';
  exception when insufficient_privilege then
    null;
  end;
end;
$$;
reset role;

-- 5. anon has no table access at all.
set role anon;
do $$
begin
  perform 1 from public.leads;
  raise exception 'anon should not read leads';
exception when insufficient_privilege then
  null;
end;
$$;
reset role;

-- 5b. anon can't call the key functions; the agent (service role) reads saved keys.
set role anon;
do $$
begin
  perform public.reveal_integration_key('apollo_api_key');
  raise exception 'anon should not reveal keys';
exception when insufficient_privilege then
  null;
end;
$$;
reset role;
set role service_role;
do $$
begin
  if (select value from public.integration_keys_for_agent() where key = 'apollo_api_key') <> 'apollo-test-key-5678'
     or (select count(*) from public.integration_keys_for_agent()) <> 1 then
    raise exception 'integration_keys_for_agent should return the one saved key';
  end if;
end;
$$;
reset role;

-- 6. updated_at trigger fired on the update above.
do $$
begin
  if (select updated_at <= created_at from public.leads where domain = 'beta.io') then
    raise exception 'updated_at trigger did not fire';
  end if;
  if not (select ai_enabled from public.app_settings) then
    raise exception 'non-member update of app_settings must not apply';
  end if;
  if (select updated_by from public.source_platforms where key = 'remoteok') <> 'owner@example.com' then
    raise exception 'source_platforms.updated_by not saved';
  end if;
end;
$$;

select 'rls smoke test passed' as result;
