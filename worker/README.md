# TrendPulse Intelligence Enquiry API

This is the private lead-capture backend for the static Global Intelligence Lab page. It stores enquiries in Cloudflare D1; it does not require a server in the website repository.

## 1. Create the database

1. Create a Cloudflare D1 database named `trendpulse-enquiries`.
2. Copy its database ID into `wrangler.toml`.
3. Run the schema:

```sh
npx wrangler d1 execute trendpulse-enquiries --remote --file=./schema.sql
```

## 2. Configure secrets and environment

Set these Worker variables/secrets:

- `ADMIN_TOKEN` — long random secret used to access the lead-management API.
- `ALLOWED_ORIGINS` — exact website origins, comma-separated, e.g. `https://trendpulseindia.com,https://www.trendpulseindia.com`.
- `NOTIFY_EMAIL` — destination for new lead notifications.
- `RESEND_API_KEY` — optional Resend API key for email notifications.
- `EMAIL_FROM` — optional verified sender, e.g. `TrendPulse Intelligence <leads@your-verified-domain>`.

Never put `ADMIN_TOKEN` or `RESEND_API_KEY` in the website JavaScript or `config.json`.

## 3. Deploy the Worker

From this directory:

```sh
npm install -g wrangler
wrangler login
wrangler secret put ADMIN_TOKEN
wrangler secret put RESEND_API_KEY
wrangler deploy
```

Configure the other non-secret variables in the Cloudflare Worker settings. Add `DB` as the D1 binding using the same binding name.

## 4. Connect the static website

Set `lead_api_url` in the website's `config.json` to the deployed Worker origin, for example:

```json
"lead_api_url": "https://trendpulse-enquiry-api.YOUR-SUBDOMAIN.workers.dev"
```

The page will then POST enquiries to `/api/leads`. Until this URL is configured, the form clearly reports that submissions are not stored.

## 5. Manage leads

List newest leads (protect this URL and token):

```sh
curl -H "Authorization: Bearer $ADMIN_TOKEN" "https://YOUR-WORKER.workers.dev/api/admin/leads?limit=50"
```

Filter by status: `?status=new`, `contacted`, `qualified`, `proposal_sent`, `won`, `lost`, or `spam`.

Update status and internal notes:

```sh
curl -X PATCH -H "Authorization: Bearer $ADMIN_TOKEN" -H "Content-Type: application/json" \
  -d '{"status":"contacted","notes":"Sent initial response; follow up next week."}' \
  "https://YOUR-WORKER.workers.dev/api/admin/leads/LEAD_UUID"
```

## Data and privacy

The API stores the contact details and research brief submitted by a visitor, along with the originating page and referrer. Access to list/update endpoints requires the admin token. Configure a retention period and publish a privacy notice before accepting real customer data. Do not collect payment-card data or sensitive personal information here.
