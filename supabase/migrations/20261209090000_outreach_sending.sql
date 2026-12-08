-- Phase 4.4: sending from the dashboard. A team member presses Send on an
-- approved email draft; the dashboard sends it through Gmail and records
-- where it went, so replies can be matched later (Phase 5). Nothing is sent
-- by the agent.
--
-- outreach.status goes approved -> sent when the Send button claims the row
-- (before Gmail is called), and back to approved if Gmail refuses it. A row
-- that is `sent` without provider_message_id means the dashboard stopped
-- between claiming and sending: check the mailbox's Sent folder.

alter table public.outreach
  add column sent_via            text check (sent_via in ('gmail', 'apollo')),
  add column sent_from           text,
  add column sent_to             text,
  add column provider_message_id text,
  add column provider_thread_id  text;

create index outreach_provider_thread_id_idx on public.outreach (provider_thread_id)
  where provider_thread_id is not null;
