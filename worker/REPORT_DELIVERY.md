# Premium research enquiry-to-delivery workflow

This is the first operating workflow for the Global Intelligence Lab. It intentionally uses the existing business inbox and email thread instead of adding a database, customer account system or admin dashboard.

## Current system boundary

- Website enquiries are submitted to the Google Apps Script Web App configured in `config.json`; Apps Script sends them to the configured Gmail inbox using MailApp.
- No database or lead dashboard is used. The inbox thread is the working record.
- The public form endpoint uses basic validation and a honeypot, not robust rate limiting; avoid collecting sensitive client information.
- Quotations, payment confirmation, research production and delivery are handled manually.
- No payment gateway, automated invoice, customer portal, download token or report storage service is integrated.
- Do not describe an enquiry as paid, a report as ready, or a delivery as complete until the relevant action has actually happened.

## Operating stages

1. **Receive and qualify**
   - Review the enquiry email and reply using the acknowledgement template below.
   - Confirm decision-maker, business objective, target geography, industry, comparison cities, intended use and required decision date.
   - Ask for clarification before estimating effort if the brief is incomplete.
   - Do not request passwords, card details, identity documents or other sensitive information by email.

2. **Define scope**
   - Write down research questions, geography, time period, deliverables, evidence requirements, exclusions, assumptions and delivery date.
   - Separate facts that can be evidenced from hypotheses that need validation.
   - State whether primary research/interviews are included; never imply they are included by default.

3. **Send proposal and quotation**
   - Send a written scope and fixed-fee quotation with currency, taxes (where applicable), payment milestones, validity date, revision allowance, delivery schedule and cancellation/refund terms.
   - Start paid research only after written acceptance and payment confirmation under the agreed terms.
   - Use the business's chosen payment method and verify receipt in its own provider/bank account. Never rely only on a customer screenshot.

4. **Produce and quality-check**
   - Maintain a source register with publisher, URL, publication/access date, geography and the claim supported.
   - Label estimates, assumptions, confidence and data gaps.
   - Reconcile currency, units, dates and city definitions across comparisons.
   - Check calculations, citations, spelling, confidentiality and that the executive recommendation follows from the evidence.
   - Do not invent market size, customer counts, competitor revenue, rankings or forecasts.

5. **Deliver**
   - Export the approved report as a branded PDF.
   - Deliver it to the agreed recipient using an access-controlled file-sharing method chosen by the business, or an encrypted attachment for a suitably small file. Send any password through a separate channel.
   - Confirm the recipient, file/version, delivery date and any agreed support session in the email thread.
   - Do not put confidential client material on a public website or in a public repository.

6. **Close and follow up**
   - Ask the client to confirm receipt and offer the agreed clarification/revision window.
   - Keep the email thread and working files only as long as needed under the business's retention and privacy policy.
   - Remove temporary/public links when the agreed access period ends.

## Email templates

### 1. Enquiry acknowledgement

Subject: We received your research enquiry — TrendPulse Intelligence

Hello [Client name],

Thank you for contacting TrendPulse Intelligence. We have received your enquiry about [research topic].

We will review the objective, target markets and requested deliverables. If anything needs clarification, we will reply with focused questions before preparing a scope and quotation.

This acknowledgement is not a confirmation that research has started or that a delivery date has been agreed.

Regards,  
TrendPulse Intelligence

### 2. Scope and quotation

Subject: Research proposal — [Project name]

Hello [Client name],

Based on our discussion, the proposed engagement is:

- Objective: [business decision to support]
- Geography and comparison markets: [cities/countries]
- Research questions: [questions]
- Deliverables: [PDF/report, comparison matrix, presentation, workshop]
- Evidence approach: [public sources, licensed datasets, interviews if agreed]
- Exclusions and assumptions: [items]
- Delivery schedule: [milestones]
- Professional fee: [amount and currency]
- Taxes/payment milestones: [details]
- Proposal validity: [date]
- Revisions/support: [agreed allowance]

Work will begin after written acceptance and confirmation of the agreed initial payment. Any change to scope, timing or fee will be agreed in writing.

Please reply with your acceptance or requested changes.

Regards,  
TrendPulse Intelligence

### 3. Payment received

Subject: Payment confirmed — [Project name]

Hello [Client name],

We confirm receipt of [amount and currency] for [Project name]. The agreed research scope is attached/below. Our current target delivery date is [date], subject to the assumptions and client inputs listed in the proposal.

We will contact you if a material data limitation affects the agreed scope.

Regards,  
TrendPulse Intelligence

### 4. Report delivery

Subject: Your research report is ready — [Project name]

Hello [Client name],

Your [report title] is ready.

- Project: [project name]
- Version: [version/date]
- Coverage: [markets and period]
- Delivery method: [secure link or encrypted attachment]
- Access expiry (if applicable): [date]
- Included deliverables: [list]

The report reflects the scope and evidence limitations stated in the document. Please confirm receipt. Any included clarification or revision request should be sent by [date].

Regards,  
TrendPulse Intelligence

## Before automating further

Do not build an admin dashboard or database for this workflow unless the manual inbox process becomes unmanageable. The next technical dependency for live enquiries is configuring Resend and deploying the Worker; the website's `lead_api_url` is currently empty, so the form is not live-connected.
