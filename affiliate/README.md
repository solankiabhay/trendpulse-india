# TrendPulse Affiliate Foundation

## Current status
This is a foundation/preview only. The catalogue is intentionally empty and marked `not_live`.
Do not add merchant links until the publisher account is approved, the destination is verified,
the applicable programme terms are checked, and the disclosure is visible.

## Categories
- Technology and gadgets
- Software and AI tools
- Finance and business tools
- Home and appliances
- Education and career
- Travel and lifestyle

## Product catalogue contract
Edit `products.json`. Each product should have:
- `id`: stable unique slug
- `name`, `category`, `merchant`
- `summary`: factual, concise and editorially reviewed
- `price`: numeric INR amount or null
- `price_checked_at`: ISO-8601 timestamp or null
- `product_url`: canonical merchant destination
- `affiliate_url`: approved tracked destination or null
- `approved`: boolean; only true after manual checks

Only products with `approved: true` and a valid HTTPS affiliate URL render an outbound offer link.
Never commit private account credentials, API keys, personal identifiers or affiliate dashboard exports.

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
- Keep the existing news pipeline and Hindi publishing workflow independent of this module.

## Go-live checklist
1. Affiliate programme approval confirmed.
2. Publisher identity/payment/tax onboarding completed privately with the network.
3. Real product and tracked links verified.
4. Product price and stock checked.
5. Editorial review and disclosure completed.
6. Analytics event tested in the live tag manager with consent settings.
7. Remove page-level `noindex` only after the page contains substantial original content and verified offers.
