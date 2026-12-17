# Original editorial workflow

This document defines a safe editorial path for adding original value alongside TrendPulse's automated source-linked digests. It does not change or authorize changes to the Hindi publishing pipeline.

## Two distinct content types

### Source-linked digest
- Summarizes what linked publishers report.
- Clearly labels publisher excerpts and links each source.
- Does not claim independent reporting, verification or original analysis.
- Must not be presented as an original explainer merely because an HTML body or structured-data block exists.

### Original explainer
A separately commissioned and human-reviewed article that adds useful context beyond the source excerpts.

Required editorial sections:
1. **What happened:** concise, fact-checked account with source attribution.
2. **What is established:** specific facts supported by cited sources.
3. **Context:** background written by the editor and supported by reliable sources.
4. **Why it matters in India:** explain a concrete implication only where evidence supports it; otherwise say the impact is unclear.
5. **What remains uncertain:** distinguish confirmed information from claims, forecasts and unknowns.
6. **Sources and further reading:** direct links, publisher names and publication dates.

## Required metadata

Each explainer record should identify:
- content type: `original_explainer`
- responsible human editor/reviewer
- original publication and last-reviewed timestamps
- language
- source records supporting factual claims
- editorial status: draft, reviewed, published, withdrawn

Do not infer an editor's identity or approval from an automated workflow run.

## Editorial review checklist

- [ ] Headline accurately represents the article.
- [ ] Every factual claim has a traceable source.
- [ ] No source excerpt is presented as original prose.
- [ ] Repeated or near-identical excerpts have been removed or clearly consolidated.
- [ ] Numbers, dates, names and quotes have been checked against the source.
- [ ] Context adds meaningful reader value and is itself sourced.
- [ ] India relevance is evidence-based, not boilerplate.
- [ ] Uncertainty and conflicting accounts are clearly stated.
- [ ] Images are licensed/authorized and have accurate alt text.
- [ ] The editor has reviewed the final rendered page.

## Publication rules

- Automated RSS digests remain labelled as digests.
- An explainer must not be published unless all mandatory fields and human review are complete.
- A long word count alone does not establish quality.
- Do not use AI to invent missing context, citations, quotes or facts.
- Do not translate English explainers into Hindi for automatic publication. Hindi publication requires its own language review and explicit approval.
- Do not bulk-convert existing digests. An editor must create a new explainer from independently checked source material.

## Search indexing

Search indexing is a separate decision from publication. A published page may remain `noindex` until editorial completeness and technical checks pass. Sitemap inclusion must follow the page's actual indexability state, not merely its publication status.
