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
  `GMAIL_*` settings (below) go in **Production** only, so previews can't send.
- Domain: `pipeline.codify-labs.com` (DNS record as shown in Vercel → Domains).
- To give someone access: add them in pipeline-prod Supabase → Authentication →
  Users, then insert their email into `team_members`.

## Sending with Gmail

The lead page's **Send** button sends an approved email draft from the
team mailbox (`hello@codifylabs.org`) through the Gmail API. It only ever
sends on that click, after a confirm step. Nothing sends on a schedule.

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
