# AI Research & Article Drafting

This module generates sourced Markdown and JSON drafts from reviewed affiliate candidates.
It is intentionally not a publisher and does not fetch product/merchant pages.

## Run

1. Export a candidate queue from the discovery engine and enrich each candidate with an `evidence` array. Each evidence item can contain `title`, `publisher`, `url`, `published_at`, and a `facts` array. Evidence URLs must be HTTPS.
2. Set the AI provider key privately in your shell or CI secret:
   - `TRENDPULSE_AI_API_KEY` (or `OPENAI_API_KEY`)
   - optional `TRENDPULSE_AI_MODEL` (default: `gpt-4.1-mini`)
   - optional `TRENDPULSE_AI_ENDPOINT` (default: `https://api.openai.com/v1`; OpenAI-compatible chat completions endpoint)
3. Run:

```bash
python affiliate/article_generator.py --input affiliate/review_queue_with_evidence.json --output-dir affiliate/drafts --type buying_guide
```

Supported types: `buying_guide`, `product_comparison`, `software_guide`.

## Safety and limitations

- Input evidence must be supplied from permitted, verified sources; this tool does not browse or scrape.
- Only source URLs included in the input evidence can survive citation validation.
- The model is instructed not to invent tests, prices, discounts, ratings, availability, features, commissions or competitor comparisons.
- Model output is a draft; prompt instructions are not a substitute for editorial fact-checking.
- Finance/investment/credit/insurance content must receive qualified human compliance review and this tool is not for personalized financial advice.
- Affiliate links are not attached by this tool. Disclosure is included in the draft.
- Nothing is published, indexed, scheduled, or sent to the existing news pipeline.
- Never commit API keys or other credentials. Use GitHub Actions Secrets or a secret manager for future automation.
