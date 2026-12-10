-- Queued bulk send (Phase 4.7): a team member selects approved email drafts on
-- the Leads list and confirms once; they then go out one at a time, a gap
-- apart (app_settings.queue_gap_minutes, default 15).
--
-- How it runs:
-- - Queueing sets outreach.scheduled_for (only on approved drafts; a check
--   enforces it) and records who queued it.
-- - Every minute pg_cron runs private.send_queue_tick(). Only when a draft is
--   due does it call the dashboard (POST /api/send-queue) with a shared
--   secret; with nothing queued, the dashboard is never called.
-- - That route sends ONE email through the same Gmail / Apollo code as the
--   Send button. It holds only the anon key: the three public.send_queue_*
--   functions below check the shared secret and each does one step (claim,
--   finish, fail), so the service-role key stays out of the dashboard.
-- - The claim checks the draft again right before it goes: still approved,
--   the lead not moved on (rejected, replied, ...), a sendable address and
--   not on do-not-contact. Nothing is retried: a failed or unconfirmed send
--   is recorded on the lead's timeline, never sent again by itself.
--
-- This migration schedules nothing by itself. On PROD only, after storing the
-- secret in Vault as 'send_queue_secret' and the same value in Vercel
-- Production as SEND_QUEUE_SECRET, run:
--   select private.schedule_send_queue();
-- (dashboard/README.md, "Send queue"). CI's plain Postgres has no Vault,
-- pg_cron or pg_net: the functions then refuse when called.

alter table public.outreach
  add column scheduled_for     timestamptz,
  add column queued_at         timestamptz,
  add column queued_by         text,
  add column queue_send_anyway boolean not null default false,
  -- Set while the queue is sending this draft (claim -> finish / fail).
  add column sending_since     timestamptz,
  add constraint outreach_queued_only_approved check (scheduled_for is null or status = 'approved');

create index outreach_scheduled_for_idx on public.outreach (scheduled_for) where scheduled_for is not null;

alter table public.app_settings
  add column queue_gap_minutes integer not null default 15 check (queue_gap_minutes between 5 and 240);

-- Lead statuses a queued email may still go to; any other (rejected, replied,
-- meeting, ...) takes it out of the queue.
create or replace function private.send_queue_lead_ok(status public.lead_status)
returns boolean
language sql
immutable
set search_path = ''
as $$
  select status in ('new', 'reviewing', 'approved', 'contacted', 'nurture');
$$;

-- The next draft due, or null. One at a time: nothing while another is being
-- sent, and not before the gap since the queue's last send has passed (so a
-- queue that fell behind catches up at one email per gap, not all at once).
create or replace function private.send_queue_due()
returns uuid
language sql
stable
security definer
set search_path = ''
as $$
  select o.id
  from public.outreach o
  where o.scheduled_for <= now()
    and o.status = 'approved'
    and not exists (select 1 from public.outreach s where s.sending_since is not null)
    and not exists (
      select 1 from public.outreach s
      where s.queued_at is not null
        and s.status = 'sent'
        and s.sent_at > now() - make_interval(mins => (select a.queue_gap_minutes from public.app_settings a)) + interval '30 seconds'
    )
  order by o.scheduled_for, o.id
  limit 1;
$$;

create or replace function private.send_queue_secret_ok(secret text)
returns boolean
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  stored text;
begin
  if to_regclass('vault.decrypted_secrets') is null then
    return false;
  end if;
  select decrypted_secret into stored from vault.decrypted_secrets where name = 'send_queue_secret';
  return stored is not null and length(stored) >= 32 and secret is not distinct from stored;
end;
$$;

-- Take the next due draft and mark it sent (approved -> sent) before the
-- dashboard calls Gmail / Apollo, so it can't go twice. Returns what the
-- dashboard needs to send it, or null when nothing is due. A draft that fails
-- the checks is taken out of the queue (and logged) instead.
create or replace function public.send_queue_claim(secret text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  o public.outreach;
  l public.leads;
  c public.contacts;
  s public.app_settings;
  addr text;
  why text;
  why_type text := 'email_not_sent';
  due uuid;
  apollo_from text;
begin
  if not private.send_queue_secret_ok(secret) then
    raise exception 'not allowed' using errcode = '42501';
  end if;

  loop
    due := private.send_queue_due();
    if due is null then
      return null;
    end if;
    select * into o from public.outreach where id = due for update skip locked;
    if o.id is null then
      return null;
    end if;
    -- Re-read under the lock: it may have been sent or unqueued meanwhile.
    if o.status <> 'approved' or o.scheduled_for is null or o.scheduled_for > now() then
      return null;
    end if;

    select * into l from public.leads where id = o.lead_id;
    select * into c from public.contacts where id = o.contact_id and lead_id = o.lead_id;
    addr := lower(trim(c.email));
    why := null;
    why_type := 'email_not_sent';

    if o.channel <> 'email' then
      why := 'it is not an email draft';
    elsif not private.send_queue_lead_ok(l.status) then
      why := format('the lead is now %s', l.status);
    elsif c.id is null or addr is null or addr = '' then
      why := 'its contact has no email address';
    -- Same rule as isSendableAddress (dashboard/src/lib/outreach.ts).
    elsif addr !~ '^[a-z0-9_.!#$%&''*+/=?^`{|}~-]+@[a-z0-9-]+(\.[a-z0-9-]+)+$' then
      why := format('%s isn''t an address we can send to', addr);
    elsif c.email_status = 'invalid' then
      why := format('%s is marked invalid', addr);
    elsif c.email_status in ('risky', 'unverified') and not o.queue_send_anyway then
      why := format('%s is %s', addr, c.email_status);
    elsif exists (
      select 1 from public.do_not_contact d
      where d.email = addr
         or d.domain = split_part(addr, '@', 2)
         or (l.domain is not null and d.domain = l.domain)
    ) then
      why := format('%s is on do-not-contact', addr);
      why_type := 'email_blocked';
    end if;

    if why is null then
      exit;
    end if;
    update public.outreach set scheduled_for = null where id = o.id;
    insert into public.activities (lead_id, type, note, actor)
    values (o.lead_id, why_type, format('Queued email not sent: %s. Removed from the send queue.', why),
            coalesce(o.queued_by, 'send queue'));
  end loop;

  select * into s from public.app_settings;
  apollo_from := case
    when s.email_sender = 'apollo' then coalesce(s.apollo_email_account, 'the chosen Apollo mailbox')
    else null  -- the dashboard knows the Gmail sender (GMAIL_SENDER) and sets it in finish
  end;

  update public.outreach set
    status = 'sent',
    sent_at = now(),
    sent_via = s.email_sender,
    sent_from = apollo_from,
    sent_to = addr,
    scheduled_for = null,
    sending_since = now()
  where id = o.id;

  return jsonb_build_object(
    'outreach_id', o.id,
    'lead_id', o.lead_id,
    'to', addr,
    'subject', o.subject,
    'body', coalesce(o.final_body, o.draft_body),
    'contact_name', c.full_name,
    'contact_role', c.role,
    'company', l.company_name,
    'website', coalesce(l.website, case when l.domain is not null then 'https://' || l.domain end),
    'lead_status', l.status,
    'queued_by', o.queued_by,
    'sender', jsonb_build_object(
      'email_sender', s.email_sender,
      'apollo_sequence_id', s.apollo_sequence_id,
      'apollo_sequence_name', s.apollo_sequence_name,
      'apollo_email_account_id', s.apollo_email_account_id,
      'apollo_email_account', s.apollo_email_account
    )
  );
end;
$$;

-- The provider took the email: store its ids, move the lead to contacted
-- (from new / reviewing / approved, as the Send button does) and log it.
create or replace function public.send_queue_finish(
  secret text,
  outreach_id uuid,
  ids jsonb,
  sent_from text,
  activity_type text,
  note text
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  o public.outreach;
  before public.lead_status;
  moved text := '';
begin
  if not private.send_queue_secret_ok(secret) then
    raise exception 'not allowed' using errcode = '42501';
  end if;
  if activity_type not in ('email_sent', 'email_sequenced') then
    raise exception 'unknown activity type %', activity_type;
  end if;

  update public.outreach set
    sending_since = null,
    sent_from = coalesce(send_queue_finish.sent_from, outreach.sent_from),
    provider_message_id = ids ->> 'provider_message_id',
    provider_thread_id = ids ->> 'provider_thread_id',
    provider_contact_id = ids ->> 'provider_contact_id'
  where id = send_queue_finish.outreach_id and sending_since is not null and status = 'sent'
  returning * into o;
  if o.id is null then
    raise exception 'outreach % is not being sent by the queue', send_queue_finish.outreach_id;
  end if;

  select status into before from public.leads where id = o.lead_id;
  if before in ('new', 'reviewing', 'approved') then
    update public.leads set status = 'contacted', last_contacted_at = now() where id = o.lead_id;
    moved := format(' · %s → Contacted', initcap(before::text));
  else
    update public.leads set last_contacted_at = now() where id = o.lead_id;
  end if;

  insert into public.activities (lead_id, type, note, actor)
  values (o.lead_id, activity_type, note || moved || ' (queued)', coalesce(o.queued_by, 'send queue'));
end;
$$;

-- The send failed. maybe_sent (a timeout or 5xx: the provider may have sent
-- it): the draft stays sent and the timeline says to check the provider.
-- Otherwise it goes back to approved, out of the queue. Never retried.
-- cancel_rest takes every other queued draft out too (e.g. the sender isn't
-- set up, so the rest would fail the same way).
create or replace function public.send_queue_fail(
  secret text,
  outreach_id uuid,
  note text,
  maybe_sent boolean,
  cancel_rest boolean default false
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  o public.outreach;
begin
  if not private.send_queue_secret_ok(secret) then
    raise exception 'not allowed' using errcode = '42501';
  end if;

  if maybe_sent then
    update public.outreach set sending_since = null
    where id = send_queue_fail.outreach_id and sending_since is not null and status = 'sent'
    returning * into o;
  else
    update public.outreach set
      sending_since = null, status = 'approved', sent_at = null, sent_via = null, sent_from = null, sent_to = null
    where id = send_queue_fail.outreach_id and sending_since is not null and status = 'sent'
    returning * into o;
  end if;
  if o.id is null then
    raise exception 'outreach % is not being sent by the queue', send_queue_fail.outreach_id;
  end if;

  insert into public.activities (lead_id, type, note, actor)
  values (o.lead_id, case when maybe_sent then 'email_unconfirmed' else 'email_failed' end,
          note || ' (queued)', coalesce(o.queued_by, 'send queue'));

  if cancel_rest then
    insert into public.activities (lead_id, type, note, actor)
    select q.lead_id, 'email_unqueued', 'Removed from the send queue: ' || note, coalesce(q.queued_by, 'send queue')
    from public.outreach q where q.scheduled_for is not null;
    update public.outreach set scheduled_for = null where scheduled_for is not null;
  end if;
end;
$$;

-- Every minute (pg_cron): flag a send that never finished, then call the
-- dashboard if a draft is due.
create or replace function private.send_queue_tick()
returns bigint
language plpgsql
security definer
set search_path = ''
as $$
declare
  secret text;
begin
  -- Claimed over 10 minutes ago without a finish / fail: the route died
  -- mid-send. It may or may not have gone; it is never sent again.
  with stuck as (
    update public.outreach set sending_since = null
    where sending_since < now() - interval '10 minutes'
    returning lead_id, sent_to, queued_by
  )
  insert into public.activities (lead_id, type, note, actor)
  select lead_id, 'email_unconfirmed',
         format('The queued email to %s may not have gone: sending didn''t finish. Check the sender before sending it again.', sent_to),
         coalesce(queued_by, 'send queue')
  from stuck;

  if private.send_queue_due() is null then
    return null;
  end if;
  select decrypted_secret into secret from vault.decrypted_secrets where name = 'send_queue_secret';
  if secret is null or length(secret) < 32 then
    raise exception 'no send queue secret: store it with vault.create_secret(<secret>, ''send_queue_secret'')';
  end if;
  return net.http_post(
    url := 'https://pipeline.codify-labs.com/api/send-queue',
    body := '{}'::jsonb,
    headers := jsonb_build_object('Content-Type', 'application/json', 'x-send-queue-secret', secret),
    timeout_milliseconds := 30000
  );
end;
$$;

-- Create (or re-create) the every-minute 'send-queue' pg_cron job. PROD only.
create or replace function private.schedule_send_queue()
returns table (jobname text, schedule text)
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform cron.schedule('send-queue', '* * * * *', 'select private.send_queue_tick()');
  return query select c.jobname::text, c.schedule::text from cron.job c where c.jobname = 'send-queue';
end;
$$;

create or replace function private.unschedule_send_queue()
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  if exists (select 1 from cron.job c where c.jobname = 'send-queue') then
    perform cron.unschedule('send-queue');
  end if;
end;
$$;

revoke all on function private.send_queue_lead_ok(public.lead_status) from public, anon, authenticated, service_role;
revoke all on function private.send_queue_due() from public, anon, authenticated, service_role;
revoke all on function private.send_queue_secret_ok(text) from public, anon, authenticated, service_role;
revoke all on function private.send_queue_tick() from public, anon, authenticated, service_role;
revoke all on function private.schedule_send_queue() from public, anon, authenticated, service_role;
revoke all on function private.unschedule_send_queue() from public, anon, authenticated, service_role;

-- The dashboard's /api/send-queue route has no signed-in user: it calls these
-- with the anon key, and the shared secret is the guard.
revoke all on function public.send_queue_claim(text) from public, anon, authenticated;
revoke all on function public.send_queue_finish(text, uuid, jsonb, text, text, text) from public, anon, authenticated;
revoke all on function public.send_queue_fail(text, uuid, text, boolean, boolean) from public, anon, authenticated;
grant execute on function public.send_queue_claim(text) to anon, service_role;
grant execute on function public.send_queue_finish(text, uuid, jsonb, text, text, text) to anon, service_role;
grant execute on function public.send_queue_fail(text, uuid, text, boolean, boolean) to anon, service_role;
