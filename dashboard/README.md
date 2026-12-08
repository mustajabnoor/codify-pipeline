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
  `GMAIL_*` and `APOLLO_API_KEY` settings (below) go in **Production** only, so
  previews can't send.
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
