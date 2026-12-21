# Dashboard

Private lead-review app for Codify Labs: Next.js 16 (App Router, Cache
Components) + TypeScript + Tailwind 4 + shadcn/ui, deployed to Vercel at
https://pipeline.codify-labs.com. See CLAUDE.md §8 for the screens.

## Run locally

Needs Node 22.

```bash
cd dashboard && npm install
```

```bash
cp .env.example .env.local   # pipeline-dev URL + anon key
```

```bash
npm run dev
```

Checks (same as CI):

```bash
npm run lint && npm run typecheck && npm test && npm run build
```

## How access works

- Sign-in is by email: a magic link, or the 6-digit code from the same email
  (useful in the installed app, where links open in the browser instead).
- The form never creates accounts (`shouldCreateUser: false`). Add a user once
  in Supabase → Authentication → Users → **Add user**, and add their email to
  `team_members`.
- Signed-in accounts that aren't in `team_members` see "No access". The
  database enforces the same rule with row level security, so the anon key is
  safe in the browser.
- The dashboard never uses the service-role key (CI fails if it appears in `src/`).

## Production

Live at https://pipeline.codify-labs.com (Vercel, owner's account).

- Vercel project: root directory `dashboard`; `main` deploys to production.
- Environment variables: **Production** = pipeline-prod `NEXT_PUBLIC_SUPABASE_URL`
  and `NEXT_PUBLIC_SUPABASE_ANON_KEY`; **Preview** = the pipeline-dev values, so
  PR previews never touch live data. Never add the service-role key. The
  `GMAIL_*`, `APOLLO_API_KEY` and `SEND_QUEUE_SECRET` settings (below) go in
  **Production** only, so previews can't send.
- Domain: `pipeline.codify-labs.com` (DNS record as shown in Vercel → Domains).
- To give someone access: add them in pipeline-prod Supabase → Authentication →
  Users, then insert their email into `team_members`.

## Sending with Gmail

The lead page's **Send** button sends an approved email draft with the sender
chosen on the **Settings** page: Gmail (this section) or an Apollo sequence
(next section). It only acts on that click, after a confirm step.

With Gmail, the email goes out at once from the team mailbox
(`hello@codifylabs.org`) through the Gmail API.

What it checks before sending:

- The draft is `approved` and an email draft.
- The contact has an email that the verifier didn't reject. Risky and
  unverified addresses need an extra **Send anyway**; invalid ones are blocked.
- The address, its domain and the lead's domain aren't on do-not-contact.
- The draft is claimed (`approved` → `sent`) before Gmail is called, so a double
  click or a second tab can't send twice.
- If Gmail refuses the email, the draft goes back to `approved`. If Gmail may
  have sent it but didn't confirm, it stays `sent` and the page says to check
  the mailbox's Sent folder.

After a send, the outreach row keeps `sent_from`, `sent_to` and Gmail's message
and thread ids (for reply import later). The lead moves to **Contacted** if it
was new, reviewing or approved, and the timeline records it.

### One-time setup

This assumes `hello@codifylabs.org` is a Google Workspace mailbox.

1. In [Google Cloud Console](https://console.cloud.google.com/), create a
   project (e.g. "Codify Pipeline") while signed in as a Workspace admin, then
   **APIs & Services → Library → Gmail API → Enable**.
2. **Google Auth Platform → Branding / Audience:** set the user type to
   **Internal**. With Internal, the refresh token doesn't expire after 7 days.
   **Data access:** add the scopes `https://www.googleapis.com/auth/gmail.send`
   and `https://www.googleapis.com/auth/gmail.readonly`. The read scope is for
   Phase 5 reply import, so that won't need a new token.
3. **Clients → Create client:** type **Web application**, with the authorized
   redirect URI `https://developers.google.com/oauthplayground`. Keep the
   client ID and secret.
4. Open the [OAuth Playground](https://developers.google.com/oauthplayground):
   - Under ⚙ (top right), tick **Use your own OAuth credentials** and paste
     the client ID and secret.
   - In step 1, enter both scopes from step 2 and click **Authorize APIs**,
     signing in as **hello@codifylabs.org**.
   - In step 2, click **Exchange authorization code for tokens** and copy the
     **Refresh token**.
5. In Vercel → Settings → Environment Variables, add these for **Production
   only**, then redeploy:
   - `GMAIL_CLIENT_ID`
   - `GMAIL_CLIENT_SECRET`
   - `GMAIL_REFRESH_TOKEN`
   - `GMAIL_SENDER` = `hello@codifylabs.org`
   - `GMAIL_SENDER_NAME` (the From name)
6. Check that codifylabs.org has SPF and DKIM set up for Google Workspace
   (Admin console → Apps → Gmail → Authenticate email), and a DMARC record.
   Cold email without them lands in spam.
7. Test the setup:
   - add yourself as a contact on a test lead and approve it;
   - press **Send** and check the email arrives;
   - check that the lead is now **Contacted**.

If Gmail says the access "expired or was revoked", repeat step 4 and replace
`GMAIL_REFRESH_TOKEN`. While any `GMAIL_*` variable is missing, the button is
disabled and says so.

## Sending with Apollo sequences

Choose **Apollo sequence** on the Settings page and the lead page's button
becomes **Add to sequence**. Apollo's API can't put per-contact text into a
sequence step, so pressing it:

1. Creates the Apollo contact, or updates the one with that email. The
   approved subject and body (with the sign-off and opt-out line) go into two
   contact custom fields, **Codify subject** and **Codify body**.
2. Adds the contact to the sequence chosen in Settings, sending from the
   mailbox chosen there.

Apollo then sends step 1 on the sequence's schedule, and the sequence's
follow-up steps after it, until the contact replies or you remove them in
Apollo. The same checks as Gmail apply first: the email status, do-not-contact,
and no double enrolment. The outreach row keeps `sent_via = 'apollo'`, the
mailbox, the address and the Apollo contact id (`provider_contact_id`).

None of these calls cost Apollo credits.

### One-time setup

1. In Apollo, go to **Settings → Integrations → API** and create an API key for
   the dashboard. It's best kept separate from the agent's key. Give it these
   endpoints (scopes):
   - create contact and update contact;
   - list fields and create custom field;
   - search sequences and add contacts to sequence;
   - list email accounts.

   Add it in Vercel as `APOLLO_API_KEY`, **Production only**, then redeploy.
2. Link the sending mailbox in Apollo (Settings → Mailboxes), if it isn't
   linked yet.
3. Open the dashboard's **Settings** page, choose **Apollo sequence**, pick any
   sequence and the mailbox, and press **Save**. The first save creates the
   two custom fields in Apollo.
4. In Apollo, create or edit the sequence. Step 1 must be an **automatic
   email**:
   - Subject: the **Codify subject** variable.
   - Body: only the **Codify body** variable. Insert both with `{ }` →
     Custom fields. Leave Apollo's signature off: the body already ends with
     the sign-off and the opt-out line.
   - Add follow-up steps as you like (they're generic templates).
   - Make the sequence active.
5. Back in Settings, pick that sequence and Save.
6. Test with your own address:
   - add yourself as the contact on a test lead, approve it and press **Add to
     sequence**;
   - in Apollo, check the contact's two custom fields and that the email
     arrives;
   - check that the paragraphs (line breaks) look right. This hasn't been
     checked live yet.

To stop follow-ups for one lead, remove or finish the contact in the sequence
in Apollo. Switching Settings back to **Gmail** affects only the next Send:
contacts already in a sequence stay there.

## Send queue (bulk send)

On the Leads list, select leads and press **Send…**. A panel lists every email
that would go (company, To, subject, time in PKT) and the leads left out with
the reason (no approved email draft, invalid or unverified address,
do-not-contact, already queued or sent, lead rejected, …). Choose **Start now**
or a start time, and whether to **include risky / unverified addresses**, then
**Queue N emails** (at most 50 per batch).

- The emails go **one at a time, 15 minutes apart** by default
  (`app_settings.queue_gap_minutes`, 5–240, set on the Settings page's **Send
  queue** card). A new gap applies to batches queued after the change. A new
  batch starts after the last email already queued.
- Each goes through the sender chosen on Settings, exactly like the Send
  button. Right before it goes it is checked again: still approved, the lead
  not moved on (rejected, replied, meeting, …), a sendable address, not on
  do-not-contact. One that fails a check is taken out of the queue and the
  reason goes on the lead's timeline.
- Nothing is retried. A failed send goes back to approved; one the provider
  may have sent without confirming stays sent and the timeline says to check
  Gmail's Sent folder or the sequence in Apollo. If the sender isn't set up,
  the rest of the queue is cancelled.
- **See the queue:** the **Send queue** page (`/leads/queue`, linked from the
  Leads page) lists only the queued emails, in the order they will go, with
  time, company, recipient, subject and who queued them.
- **Cancel:** "Cancel all" on the Leads list's Send queue strip or the Send
  queue page, "Remove" on that page, or "Remove from queue" on a lead. Pressing Send on a queued lead sends it now instead.
- The timeline records `email_queued`, `email_unqueued`, and the send itself
  as `email_sent` / `email_sequenced` "(queued)", with the person who queued
  it as the actor.

How it runs: every minute, pg_cron on prod runs `private.send_queue_tick()`.
Only when a draft is due does it call `POST /api/send-queue` with a shared
secret. That route has no session and only the anon key; the database
functions `send_queue_claim` / `send_queue_finish` / `send_queue_fail` check
the secret, and the claim marks the draft sent before Gmail / Apollo is
called, so it can't go twice (migration `20261216090000_send_queue.sql`).

### One-time setup (prod)

1. Apply `supabase/migrations/20261216090000_send_queue.sql` to dev, then prod.
2. Make a secret on your computer (don't paste it anywhere else):

   ```bash
   openssl rand -hex 32
   ```

3. In pipeline-prod's SQL editor, store it in Vault, then clear the editor:

   ```sql
   select vault.create_secret('<secret>', 'send_queue_secret');
   ```

4. In Vercel → Settings → Environment Variables, add `SEND_QUEUE_SECRET` with
   the same value, **Production** only, then redeploy production.
5. In pipeline-prod's SQL editor, start the every-minute job:

   ```sql
   select * from private.schedule_send_queue();
   ```

6. Test: approve a test lead whose contact is your own address, select it on
   the Leads list, **Send…** → Start now → **Queue 1 email**. It should arrive
   within about a minute, and the lead's timeline should show the send.

To check the job: `select * from cron.job_run_details where jobid = (select
jobid from cron.job where jobname = 'send-queue') order by start_time desc
limit 5;` and `select status_code, content from net._http_response order by id
desc limit 5;` (200 = handled; 404 = the secret in Vercel and Vault differ).
To stop it: `select private.unschedule_send_queue();`. Dev never gets the job.

## Local businesses (Google Maps)

`/places` (linked from the Leads page) lists the businesses with **no website on Google Maps** found by the weekly Google Maps source.

- **Only place IDs are stored.** Google Maps Platform Terms forbid copying names, addresses or phone numbers out of Google. The list shows the search a business came from, its status and notes; press **Show details** on a card and the server asks Google for that business's name, type, address, phone, Google Maps link, and whether it now lists a website or has closed, and builds its WhatsApp buttons. They are shown with "Google Maps" attribution and never saved. They can't be exported.
- **Status and notes are yours:** new, messaged, called, interested, not interested, no WhatsApp, dismissed. The default view shows new ones.
- **WhatsApp:** "Message on WhatsApp" opens WhatsApp (the app on a phone, WhatsApp Web or desktop on a computer) with a message already typed for that business. **You press Send**: nothing is sent from the dashboard, because WhatsApp's Business Messaging Policy doesn't allow automated messages to people who haven't opted in.
  - The business is then marked **Messaged** (with Undo). After 3 days **Follow up on WhatsApp** appears and opens the follow-up message (once). The status filter has **Follow-up due**.
  - Messages open in Arabic for Saudi Arabia, UAE and Qatar and in English elsewhere; the link next to the button switches language.
  - Use a **WhatsApp Business** number and keep to about 25 a day: WhatsApp restricts numbers that many people block or report. The page counts today's messages and warns past 25.
  - When someone replies STOP or isn't interested, set **Not interested**; if WhatsApp says the number isn't on WhatsApp, set **No WhatsApp**. Neither gets the button again.
- **Message templates** (`/places/messages`, linked from the page): one per business type, in English and Arabic, plus a follow-up. `{name}` is the business's name on Google Maps (filled in when the button is shown, never stored), `{city}` and `{type}` are the search's city and type. A type without its own message uses the one for any type. WhatsApp messages have no opt-out line; when someone says no, set **Not interested**.
- **Free quota only:** each **Show details** is one Place Details request, and Google gives 1,000 a month free. The dashboard allows 900 a month (counted in `google_usage`; the month is Pacific time); after that a card says when details come back. The weekly search has its own 900 searches a month. The page header shows both counts.

### Setup

1. Apply `supabase/migrations/20261218090000_google_maps_places.sql` to dev, then prod. On prod, run `select private.schedule_workflows();` to add the weekly job (Tuesday 10:15 PKT).
2. In Google Cloud, enable **Places API (New)** for the key and set a budget alert (e.g. $1 a month): the agent and the page stay inside the free quota, so any charge means something else used the key.
3. Add `GOOGLE_PLACES_API_KEY` as a GitHub Actions secret (the agent) and in Vercel **Production** (the page, server only), then redeploy.
4. Apply `supabase/migrations/20261220090000_places_whatsapp.sql` (WhatsApp messages and templates) and `20261221090000_whatsapp_no_opt_out.sql` to dev, then prod.
5. On the Sources page, switch on **Google Maps**. To fill the list sooner, run GitHub → Actions → **Google Maps** (try **Dry run** first).

## Do not contact

`/do-not-contact` lists the addresses and domains that are never contacted. The agent skips them before saving or enriching a lead, and the Send button refuses them (checked when the page loads and again at send time).

- **Add:** one field takes an address (`jane@acme.com`), a domain (`acme.com`) or a website URL. A domain blocks everyone at it, so email providers like gmail.com are refused as domains: add the person's address instead.
- **Remove:** after a confirm. The address or domain can then be contacted again.
- **Logging:** both are logged on the timelines of the leads they apply to.
- **From lead detail:** the "Do not contact" card adds the lead's domain or a contact's address in one click.

The screen writes `do_not_contact.added_by`: apply `20261212090000_do_not_contact_added_by.sql` before deploying.

## Funnel and sources

`/performance` ("Funnel" in the nav) shows which sources turn into meetings and wins, from the `v_source_performance` view:

- **Funnel:** all leads, Found → Approved → Contacted → Replied → Meeting → Won, with each step's share of the step before.
- **Meetings by source:** sources with at least one meeting, most first, with their wins.
- **By source:** every source with its count at each stage, reply rate and win rate (both over leads contacted), and an All sources row.

Stages add up (a lead at Meeting also counts as approved, contacted and replied) and follow each lead's current status. The charts are plain CSS bars; there's no chart library.

## Supabase Auth settings (dev and prod)

Authentication → URL Configuration:

- **Site URL:** `https://pipeline.codify-labs.com` (dev: `http://localhost:3000`)
- **Redirect URLs:** `https://pipeline.codify-labs.com/**`, `http://localhost:3000/**`

Authentication → Emails → **Magic Link** template (optional but recommended).
It adds the code and a link that works in any browser, not just the one that
asked for it:

```html
<h2>Sign in to Codify Pipeline</h2>
<p><a href="{{ .SiteURL }}/auth/callback?token_hash={{ .TokenHash }}&type=email">Sign in</a></p>
<p>Or enter this code: <strong>{{ .Token }}</strong></p>
```

## Database types

`src/lib/database.types.ts` is generated from `supabase/migrations`. After a
migration changes, regenerate it against any throwaway Postgres with
`supabase/tests/ci_bootstrap.sql` and the migrations applied:

```bash
DATABASE_URL="postgresql://postgres@localhost:5432/postgres?sslmode=disable" npm run gen:types
```

CI fails when the file is out of date.

## UI components

shadcn/ui components live in `src/components/ui` (new-york style, settings in
`components.json`). Add more with `npx shadcn@latest add <name>`.
