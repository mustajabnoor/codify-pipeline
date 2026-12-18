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
  if (select count(*) from public.v_source_performance) <> 8 then
    raise exception 'v_source_performance should list all 8 sources';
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
-- Sending: a team member claims an approved draft and records where it went.
insert into public.outreach (lead_id, channel, subject, draft_body, status)
select id, 'email', 'Hi', 'Body', 'approved' from public.leads where domain = 'beta.io';
do $$
begin
  update public.outreach set status = 'sent', sent_at = now(), sent_via = 'gmail',
    sent_from = 'hello@example.com', sent_to = 'dana@beta.io'
  where status = 'approved';
  update public.outreach set provider_message_id = 'm1', provider_thread_id = 't1' where status = 'sent';
  if (select count(*) from public.outreach where provider_thread_id = 't1') <> 1 then
    raise exception 'team member should record a sent email';
  end if;
  begin
    update public.outreach set sent_via = 'pigeon';
    raise exception 'unknown sent_via should have failed';
  exception when check_violation then
    null;
  end;
end;
$$;
-- Source platform switches: available ones can be flipped, planned ones can't
-- be switched on, and run fields / availability are the agent's alone.
do $$
begin
  if (select count(*) from public.source_platforms) <> 22 then
    raise exception 'team member should see 22 source platforms';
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
  -- Sender setting: Apollo needs a sequence and a mailbox first.
  begin
    update public.app_settings set email_sender = 'apollo';
    raise exception 'Apollo without a sequence should have failed';
  exception when check_violation then
    null;
  end;
  update public.app_settings set email_sender = 'apollo', apollo_sequence_id = 'seq1',
    apollo_sequence_name = 'Codify first touch', apollo_email_account_id = 'acc1',
    apollo_email_account = 'hello@example.com', updated_by = 'owner@example.com';
  begin
    update public.app_settings set email_sender = 'pigeon';
    raise exception 'unknown sender should have failed';
  exception when check_violation then
    null;
  end;
  update public.outreach set provider_contact_id = 'c1' where provider_thread_id = 't1';
  -- Do-not-contact: add with an author, remove.
  insert into public.do_not_contact (domain, reason, added_by)
    values ('optout.example', 'Unsubscribed', 'owner@example.com');
  insert into public.do_not_contact (email, added_by) values ('gone@example.com', 'owner@example.com');
  delete from public.do_not_contact where email = 'gone@example.com';
  if (select count(*) from public.do_not_contact where added_by = 'owner@example.com') <> 1 then
    raise exception 'team member should add and remove do-not-contact entries';
  end if;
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
  if (select count(*) from public.do_not_contact) <> 0 then
    raise exception 'non-member must not see do-not-contact entries';
  end if;
  -- RLS hides the row, so this deletes nothing (checked in 6).
  delete from public.do_not_contact;
  -- RLS hides the row, so this changes nothing (checked in 6).
  update public.app_settings set ai_enabled = false, email_sender = 'gmail';
  begin
    insert into public.leads (company_name, first_source) values ('Evil', 'social');
    raise exception 'non-member insert should have failed';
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

-- 6. updated_at trigger fired on the update above.
do $$
begin
  if (select updated_at <= created_at from public.leads where domain = 'beta.io') then
    raise exception 'updated_at trigger did not fire';
  end if;
  if not (select ai_enabled from public.app_settings)
     or (select email_sender from public.app_settings) <> 'apollo' then
    raise exception 'non-member update of app_settings must not apply';
  end if;
  if not exists (select 1 from public.do_not_contact where domain = 'optout.example') then
    raise exception 'non-member delete of do_not_contact must not apply';
  end if;
  if (select updated_by from public.source_platforms where key = 'remoteok') <> 'owner@example.com' then
    raise exception 'source_platforms.updated_by not saved';
  end if;
end;
$$;

-- Workflow scheduler: the schedule is seeded, and only postgres can read it
-- or start a workflow.
do $$
begin
  if (select count(*) from private.workflow_schedules) <> 7 then
    raise exception 'private.workflow_schedules should list 7 workflows';
  end if;
end;
$$;
set role authenticated;
do $$
begin
  begin
    perform 1 from private.workflow_schedules;
    raise exception 'authenticated must not read private.workflow_schedules';
  exception when insufficient_privilege then null;
  end;
  begin
    perform private.dispatch_workflow('daily-summary.yml');
    raise exception 'authenticated must not start workflows';
  exception when insufficient_privilege then null;
  end;
end;
$$;
reset role;
set role anon;
do $$
begin
  begin
    perform private.dispatch_workflow('daily-summary.yml');
    raise exception 'anon must not start workflows';
  exception when insufficient_privilege then null;
  end;
end;
$$;
reset role;

-- Send queue: only approved drafts can be queued; the anon-callable queue
-- functions refuse without the secret (CI has no Vault, so always); anon
-- can't call the private helpers or read outreach directly.
do $$
declare
  lead uuid;
begin
  select id into lead from public.leads where domain = 'beta.io';
  begin
    insert into public.outreach (lead_id, channel, status, scheduled_for)
    values (lead, 'email', 'draft', now());
    raise exception 'a draft that is not approved must not be queued';
  exception when check_violation then null;
  end;
end;
$$;
set role authenticated;
do $$ begin perform set_config('request.jwt.claims', '{"email": "owner@example.com"}', false); end $$;
do $$
declare
  lead uuid;
  n int;
begin
  select id into lead from public.leads where domain = 'beta.io';
  insert into public.outreach (lead_id, channel, status) values (lead, 'email', 'approved');
  update public.outreach set scheduled_for = now(), queued_at = now(), queued_by = 'owner@example.com'
  where lead_id = lead and status = 'approved';
  get diagnostics n = row_count;
  if n <> 1 then
    raise exception 'a team member should be able to queue an approved draft';
  end if;
  begin
    perform public.send_queue_claim(repeat('a', 40));
    raise exception 'authenticated must not call send_queue_claim';
  exception when insufficient_privilege then null;
  end;
end;
$$;
do $$ begin perform set_config('request.jwt.claims', '{"email": "stranger@example.com"}', false); end $$;
do $$
declare
  n int;
begin
  update public.outreach set scheduled_for = null where scheduled_for is not null;
  get diagnostics n = row_count;
  if n <> 0 then
    raise exception 'a non-member must not change the send queue';
  end if;
end;
$$;
reset role;
set role anon;
do $$
begin
  begin
    perform public.send_queue_claim('wrong');
    raise exception 'send_queue_claim must refuse a wrong secret';
  exception when insufficient_privilege then null;
  end;
  begin
    perform public.send_queue_claim(null);
    raise exception 'send_queue_claim must refuse a missing secret';
  exception when insufficient_privilege then null;
  end;
  begin
    perform public.send_queue_fail('wrong', gen_random_uuid(), 'x', false, true);
    raise exception 'send_queue_fail must refuse a wrong secret';
  exception when insufficient_privilege then null;
  end;
  begin
    perform private.send_queue_tick();
    raise exception 'anon must not run the send queue tick';
  exception when insufficient_privilege then null;
  end;
  begin
    perform 1 from public.outreach;
    raise exception 'anon must not read outreach';
  exception when insufficient_privilege then null;
  end;
end;
$$;
reset role;
do $$
begin
  if (select count(*) from public.outreach where scheduled_for is not null) <> 1 then
    raise exception 'the queued draft should still be queued';
  end if;
end;
$$;

-- Google Maps places: members read and change only status / notes /
-- updated_by; non-members and anon see nothing.
insert into public.places (place_id, country, city, category)
values ('ChIJtest123', 'United States', 'Austin', 'plumber');
set role authenticated;
do $$ begin perform set_config('request.jwt.claims', '{"email": "owner@example.com"}', false); end $$;
do $$
declare
  n int;
begin
  if (select count(*) from public.places) <> 1 then
    raise exception 'a team member should see places';
  end if;
  update public.places set status = 'called', notes = 'left a voicemail', updated_by = 'owner@example.com';
  get diagnostics n = row_count;
  if n <> 1 then
    raise exception 'a team member should be able to set status and notes';
  end if;
  begin
    update public.places set city = 'Dallas';
    raise exception 'team members must not change a place''s labels';
  exception when insufficient_privilege then null;
  end;
  begin
    insert into public.places (place_id, country, city, category) values ('x', 'a', 'b', 'c');
    raise exception 'team members must not add places';
  exception when insufficient_privilege then null;
  end;
  begin
    update public.places set status = 'bogus';
    raise exception 'status must be one of the listed values';
  exception when check_violation then null;
  end;
  update public.places
  set status = 'messaged', messaged_at = now(), messaged_by = 'owner@example.com', followed_up_at = now();
  get diagnostics n = row_count;
  if n <> 1 then
    raise exception 'a team member should be able to mark a place messaged';
  end if;
  -- WhatsApp templates: team members read and edit them.
  if (select count(*) from public.whatsapp_templates where category = '*') <> 4 then
    raise exception 'the default WhatsApp templates should be seeded';
  end if;
  insert into public.whatsapp_templates (kind, category, language, body, updated_by)
  values ('follow_up', 'plumber', 'en', 'Hi {name}', 'owner@example.com');
  update public.whatsapp_templates set body = 'Hello {name}' where kind = 'follow_up' and category = 'plumber';
  delete from public.whatsapp_templates where kind = 'follow_up' and category = 'plumber';
  begin
    insert into public.whatsapp_templates (kind, category, language, body) values ('first', '*', 'fr', 'Bonjour');
    raise exception 'language must be en or ar';
  exception when check_violation then null;
  end;
end;
$$;
do $$ begin perform set_config('request.jwt.claims', '{"email": "stranger@example.com"}', false); end $$;
do $$
begin
  if (select count(*) from public.places) <> 0 then
    raise exception 'a non-member must not see places';
  end if;
  if (select count(*) from public.whatsapp_templates) <> 0 then
    raise exception 'a non-member must not see WhatsApp templates';
  end if;
end;
$$;
reset role;
set role anon;
do $$
begin
  begin
    perform 1 from public.places;
    raise exception 'anon must not read places';
  exception when insufficient_privilege then null;
  end;
  begin
    perform 1 from public.whatsapp_templates;
    raise exception 'anon must not read WhatsApp templates';
  exception when insufficient_privilege then null;
  end;
end;
$$;
reset role;

select 'rls smoke test passed' as result;
