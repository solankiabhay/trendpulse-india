# TrendPulse Multi-Category Affiliate Foundation

## Current status
The affiliate catalogue is still a preview and contains no live product offers. Amazon Associates India
has been registered with Associate ID `trendpulseind-21`; Associates Central access is available, but
Amazon says the application will be reviewed after qualified referred sales. The programme is therefore
recorded as `pending_review`, not approved, and Amazon product links remain disabled. No automatic
publishing is enabled. Do not publish Amazon Special Links until Amazon accepts the account, each link
is generated in Associates Central, the destination is verified, and the applicable terms are checked.

## Supported categories
- Technology and gadgets
- Software and AI tools
- Finance and business tools
- Home and appliances
- Education and career
- Travel and lifestyle

## Multi-network design
`programs.json` is the source of truth for approved affiliate programmes. Keep one record per
network or direct brand programme. Each record has a stable ID, supported categories, integration
type, approval status, and the permitted product-data source. Never store API keys, passwords,
publisher IDs, PAN, bank details, or private dashboard exports in the repository.

Supported integration types are deliberately descriptive until a provider adapter is implemented:
- `affiliate_feed`: an official product feed supplied by the programme
- `official_api`: a documented merchant/network API
- `manual_verified`: manually entered offer with a verification timestamp

Do not scrape merchant pages or generate tracking URLs unless the programme explicitly permits it.
A programme marked `approved` is not enough by itself to publish: each product must also pass
the product-level approval and URL checks.

## Product catalogue contract
Edit `products.json`. Each product should have:
- `id`: stable unique slug
- `name`, `category`, `merchant`
- `summary`: factual, concise and editorially reviewed
- `price`: numeric INR amount or null
- `price_checked_at`: ISO-8601 timestamp or null
- `availability`: `in_stock`, `out_of_stock`, or `unknown`
- `program_id`: ID from `programs.json`
- `product_url`: canonical merchant destination
- `affiliate_url`: approved tracked destination or null
- `approved`: boolean; only true after manual checks

Only products with `approved: true` and a valid HTTPS affiliate URL render an outbound offer link.
A product is publishable only when its programme exists and is approved, its category is supported
by that programme, and its price/availability metadata is either verified or explicitly unknown.
Never invent commission rates, discounts, prices, stock, ratings or product tests.

## Automation rollout
1. **Foundation (current PR):** isolated catalogue, six categories, disclosure, safe outbound-link
   rendering, and click-event hook.
2. **Provider onboarding:** user applies to networks and brands privately; approved programme
   terms and official feed/API access are recorded without secrets.
3. **Product ingestion:** adapters ingest only permitted feed/API data; manual verification remains
   available where no feed/API exists. Deduplicate by merchant + canonical product URL.
4. **AI research and drafting:** create sourced product briefs and buying-guide drafts. AI must
   distinguish manufacturer claims from independent testing and must not fabricate hands-on tests.
5. **Review queue:** low-risk factual product updates can be queued for approval; finance, investment,
   credit, insurance and other regulated/sensitive topics require human compliance review.
6. **Scheduling and publishing:** publish only approved content and approved product links. Keep
   affiliate pages noindex until they contain substantial original content and verified offers.
7. **Reporting:** measure outbound clicks with consent-aware analytics; reconcile sales and
   commissions from each programme's own reports. Clicks are not conversions.

## Click measurement
The page pushes `affiliate_outbound_click` to `window.dataLayer` when a tag manager is present.
This is an event hook, not a backend conversion tracker. Configure and test a consent-aware GTM/GA4
container before relying on click counts. Purchases and commission are measured in each affiliate
network's own reporting; do not infer sales from outbound clicks.

## Editorial and compliance rules
- Keep a clear affiliate disclosure near commercial links.
- Use `rel="sponsored nofollow noopener"` on affiliate links.
- Do not fabricate product tests, ratings, review counts, prices, discounts or commissions.
- Show price-check timestamps and remove expired or broken offers.
- Separate financial education from recommendations to buy financial products.
- Have Indian legal/compliance review before promoting regulated financial products or services.
- Keep the existing news pipeline, homepage, and Hindi publishing workflow independent and untouched.

## Go-live checklist
1. Affiliate programme approval confirmed.
2. Publisher identity/payment/tax onboarding completed privately with the network.
3. Official feed/API permission and terms verified, where applicable.
4. Real product and tracked links verified.
5. Product price and availability checked and timestamped.
6. Editorial review and disclosure completed.
7. Analytics event tested in the live tag manager with consent settings.
8. Remove page-level `noindex` only after substantial original content and verified offers exist.

## Product discovery engine (initial offline stage)
Run `python affiliate/discovery.py --input permitted_feed_export.json --output affiliate/review_queue.json`.
The input must be a JSON array exported from a programme-approved feed/API or manually
verified source. The tool classifies products into the six supported categories, removes
duplicate canonical URLs, applies a transparent heuristic discovery score, and writes
an unapproved human-review queue. It never fetches merchant pages, invents tracked URLs,
approves products, generates AI copy, or publishes content. The score is a triage aid, not
a prediction of sales or earnings. Commission rates are used only when explicitly present
in the source record.
