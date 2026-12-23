# TrendPulse Intelligence — enquiry email

## Current implementation: Google Apps Script

The Global Intelligence enquiry form posts directly to the Google Apps Script Web App URL configured as `lead_api_url` in the repository's `config.json`.

The Apps Script handler is in `google-apps-script/Code.gs`. It validates the submitted fields, rejects a filled honeypot field and sends the enquiry using `MailApp.sendEmail()` to the address stored in Apps Script **Project Settings → Script Properties → ENQUIRY_TO**.

Required setup:

1. Create/open the `TrendPulse Enquiry Mailer` project at https://script.google.com/home.
2. Paste the current `google-apps-script/Code.gs` into the editor and save.
3. Set Script Property `ENQUIRY_TO` to the inbox that should receive enquiries.
4. Deploy as a **Web app**, executing as **Me**, with access set to **Anyone**.
5. Copy the deployed URL ending in `/exec` into `config.json` as `lead_api_url`.
6. After changing Apps Script code, deploy a **New version** of the existing Web App deployment.

No database, Cloudflare Worker, Resend account, D1 binding or shared secret is required for the current direct-submission flow. Do not add credentials or Script Properties to the website.

## Verification

Run the Apps Script test function (if present) to verify the mail permission and recipient configuration. Then test the actual website form on a preview of the feature branch. A successful Apps Script-only test does not prove that the browser form-to-iframe integration works.

The public Web App endpoint has basic field validation and a honeypot, but no robust rate limiting. Monitor unexpected submissions and Google's account-specific MailApp quotas. Do not ask visitors to submit confidential or sensitive information.

## Legacy Worker files

`src/index.js`, `wrangler.toml` and the `intelligence-worker.yml` workflow are retained as legacy code/history only. They are not part of the current website enquiry path and should not be deployed or enabled unless the architecture is deliberately changed later.
