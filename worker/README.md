# TrendPulse Intelligence — Gmail enquiry delivery

The Global Intelligence enquiry form sends each submission to your Gmail inbox using **Google Apps Script MailApp**. No Resend account, database, D1 binding, or lead dashboard is required.

## 1. Create the Google Apps Script mail endpoint

1. Sign in to the Google account that should send the enquiry notifications.
2. Open https://script.google.com/home and create a project named `TrendPulse Enquiry Mailer`.
3. Copy `google-apps-script/Code.gs` from this repository into the Apps Script editor.
4. Open **Project Settings → Script Properties** and add:
   - `ENQUIRY_SHARED_SECRET`: a long random secret (at least 32 characters).
   - `ENQUIRY_TO`: the Gmail inbox that should receive enquiries.
5. Deploy → **New deployment** → choose **Web app**:
   - Execute as: **Me**
   - Who has access: **Anyone**
6. Authorize the mail permission and copy the deployed Web app URL ending in `/exec`.

Keep the shared secret private. Do not put it in the website, repository, or chat.

## 2. Configure the Cloudflare Worker

Deploy from this directory:

```sh
npx wrangler deploy
```

Add these Worker secrets:

```sh
npx wrangler secret put GOOGLE_APPS_SCRIPT_URL
npx wrangler secret put GOOGLE_APPS_SCRIPT_SECRET
```

Set `GOOGLE_APPS_SCRIPT_URL` to the Apps Script Web app URL and `GOOGLE_APPS_SCRIPT_SECRET` to the exact same value as `ENQUIRY_SHARED_SECRET`.

Set this non-secret Worker variable:

- `ALLOWED_ORIGINS`: `https://trendpulseindia.com,https://www.trendpulseindia.com`

## 3. Connect the website

Set `lead_api_url` in website `config.json` to the deployed Worker origin:

```json
"lead_api_url": "https://YOUR-WORKER.YOUR-SUBDOMAIN.workers.dev"
```

The website posts to `/api/leads`. The Worker validates and forwards the enquiry to Apps Script. Apps Script sends the email through the Google account that deployed the script, with the visitor's email set as Reply-To.

## Privacy and security

- No enquiry is written to a database or persistent lead store.
- The recipient and shared secret stay in Apps Script Script Properties; the shared secret is also stored as a Cloudflare Worker secret.
- The Worker enforces an origin allowlist, validates fields, and honours the honeypot field.
- Never put the shared secret or Google credentials in website JavaScript or `config.json`.
- Google applies account-specific Apps Script email quotas. Actual delivery begins only after Apps Script deployment and Worker configuration are completed.
