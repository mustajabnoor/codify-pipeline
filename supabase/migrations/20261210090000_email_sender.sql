-- Phase 4.4: choose the sender of the lead page's Send button. Gmail sends
-- the approved draft at once; Apollo enrolls the contact (with the draft in
-- two contact custom fields, "Codify subject" and "Codify body") in the
-- chosen sequence, whose step 1 template is made of those fields. Apollo then
-- sends step 1 and the sequence's follow-ups on its own schedule.
--
-- Team members choose on the dashboard's Settings page.

alter table public.app_settings
  add column email_sender            text not null default 'gmail'
    check (email_sender in ('gmail', 'apollo')),
  add column apollo_sequence_id      text,
  add column apollo_sequence_name    text,
  add column apollo_email_account_id text,
  add column apollo_email_account    text,
  -- Apollo needs both before it can be the sender.
  add constraint app_settings_apollo_ready check (
    email_sender <> 'apollo' or (apollo_sequence_id is not null and apollo_email_account_id is not null)
  );

grant update (
  email_sender, apollo_sequence_id, apollo_sequence_name, apollo_email_account_id, apollo_email_account
) on public.app_settings to authenticated;

-- The Apollo contact a draft was enrolled as (Apollo sends later, so there is
-- no message id at send time).
alter table public.outreach
  add column provider_contact_id text;
