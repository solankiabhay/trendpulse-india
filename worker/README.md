# TrendPulse Intelligence — Email Enquiry

The Global Intelligence enquiry form sends each submission directly to the configured business inbox. **No database, D1 binding, lead dashboard or stored lead records are used.**

## Configure email delivery

This lightweight endpoint uses Cloudflare Workers and Resend:

1. Create a Resend account and verify the sender domain you want to use.
2. Create a Cloudflare Worker from this directory using `wrangler deploy`.
3. Set the Worker secrets:
   ```sh
   npx wrangler secret put RESEND_API_KEY
   ```
4. In Cloudflare Worker settings, configure:
   - `NOTIFY_EMAIL`: the inbox that should receive enquiries.
   - `EMAIL_FROM`: a sender address on your verified Resend domain, e.g. `TrendPulse Intelligence <enquiries@your-domain.com>`.
   - `ALLOWED_ORIGINS`: exact website origins, e.g. `https://trendpulseindia.com,https://www.trendpulseindia.com`.
5. Set `lead_api_url` in the website `config.json` to the deployed Worker origin:
   ```json
   "lead_api_url": "https://YOUR-WORKER.YOUR-SUBDOMAIN.workers.dev"
   ```

The website POSTs the enquiry to `/api/leads`. The Worker validates the fields and sends an email to `NOTIFY_EMAIL`; it does not write enquiry data to persistent storage. The visitor's email is set as reply-to so you can reply directly.

## Security and privacy

Keep `RESEND_API_KEY` in Worker secrets only. Never put it in website JavaScript or `config.json`. Restrict `ALLOWED_ORIGINS` to the production website origins. The Worker processes submitted details to send the email and does not persist them. Publish a privacy notice explaining the email-based handling of enquiries. Do not ask visitors to submit sensitive personal or payment information.
