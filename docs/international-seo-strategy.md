# TrendPulse international SEO strategy

## Audience priorities

1. **India — primary market and core editorial identity.** Prioritise India news, Hindi coverage, Indian technology and AI adoption, business, economy, stock markets and developments that materially affect Indian readers.
2. **Global markets — secondary audience.** Cover international developments when they have clear relevance to India or strong independent reader value. Keep English coverage accessible to a global audience without diluting the India-first focus.
3. **United States, United Kingdom, Canada, Australia and Europe — selective reach.** Publish and optimise for these markets only where stories have genuine audience relevance; do not treat them as primary markets or manufacture local angles.

## Language and hreflang rules

- Keep the HTML lang attribute accurate (en for English and hi for Hindi).
- Use hi-IN only for a Hindi page genuinely intended for India; do not create artificial Hindi country variants.
- Use en-US, en-GB, en-CA or en-AU only when there are genuinely distinct, locally adapted page versions. Do not label the same generic English page as every country variant.
- Use generic en for English pages intended for a broad international audience when no country-specific equivalent exists.
- Emit reciprocal hreflang links only for real, equivalent language/region alternatives. Never guess a pairing.
- Keep canonical URLs self-referencing and do not canonicalise a localised page to an unrelated language edition.

## Content and keyword coverage

- Build topic coverage around reader intent, not giant keyword lists: breaking/latest news, world and India news, politics, business, economy, stock markets, technology, AI, science, health, sports, climate and entertainment.
- Use specific long-tail phrases naturally in the headline, opening, headings and article copy when the story actually answers that query.
- AI coverage may include AI agents, agentic workflows, LLMs, reasoning, multimodal systems, RAG, embeddings, inference, GPUs/NPUs, robotics and AI regulation when relevant to the story.
- Market coverage may include indices, IPOs, earnings, central-bank policy, inflation, GDP, bonds, currencies and funds when supported by the source material.
- Do not create pages that only swap a country name, city name or keyword. Do not generate empty category archives or keyword doorway pages.
- Avoid meta keywords; Google Search does not use that tag for ranking. Write unique titles and concise, accurate descriptions instead.

## Technical and measurement checklist

- Keep one accurate canonical per indexable page; exclude noindex pages from XML sitemaps.
- Maintain a standard sitemap for indexable URLs and a separate Google News sitemap limited to eligible stories published in the previous 48 hours.
- Validate News sitemap publication name, language, publication timestamp, title and URL; submit it in Search Console only after the deployed URL is verified.
- Preserve mobile viewport metadata, crawlable HTML links, valid internal destinations, responsive layout and optimised image dimensions.
- Validate structured data against the actual page type. Do not mark source-linked digests as original reporting.
- Track Search Console queries, pages, country, device, impressions, clicks, CTR and indexing status. Use Analytics for on-site engagement, not as a substitute for Search Console.
- Review US performance separately from UK, Canada, Australia, Europe and India. Expand topics based on real impressions and reader engagement, not assumptions.

## Production domain

- Use `https://trendpulseindia.com` as the single production origin for canonical URLs, hreflang, Open Graph, structured data, RSS feeds, robots.txt and XML sitemaps.
- Keep the repository-root `CNAME` file set to `trendpulseindia.com` for GitHub Pages custom-domain publishing.
- After changing the domain, regenerate every checked-in HTML page and discovery file from the source data before submitting the new sitemap in Search Console.
- DNS records and domain ownership verification must be completed with the registrar and GitHub Pages settings; a repository commit alone cannot configure DNS.

## Editorial guardrails

TrendPulse must provide original context, useful synthesis and clear source attribution. A country target is not a reason to manufacture a local angle. No SEO implementation can guarantee a ranking or inclusion in Google News.
