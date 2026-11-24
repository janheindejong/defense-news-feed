# Prices

What the Claude API charges, in US dollars per million tokens (the API bills
in dollars). `app/costs.py` prices the tokens filed in `llm_calls` with this
table when a page is shown, so changing a price here also changes the cost
shown for past weeks. Check against Anthropic's pricing page
(https://platform.claude.com/docs/en/about-claude/pricing) when a model or price changes.

- **Model**: the model id as the API reports it in a response.
- **Input**: uncached input tokens.
- **Output**: output tokens (thinking included).
- **Cache read**: input tokens read from the prompt cache.
- **Cache write**: input tokens written to the prompt cache (5-minute cache).

Calls by a model that isn't listed are counted as "unpriced", not as free.
Haiku charges more for prompts over 100K tokens; this table doesn't model
that, as the intern's prompts stay far below it.

<!-- Checked against the pricing page on 2026-11-22; Claude Opus 5.5 added on
     2026-11-24 for the editor-in-chief. Claude Sonnet 5 is listed because the
     editor's calls can fall back to it. -->

| Model | Input | Output | Cache read | Cache write |
|---|---|---|---|---|
| claude-haiku-5-5 | 0.10 | 0.50 | 0.01 | 0.125 |
| claude-sonnet-5-5 | 2.00 | 10.00 | 0.10 | 2.50 |
| claude-sonnet-5 | 2.00 | 10.00 | 0.20 | 2.50 |
| claude-opus-5-5 | 4.00 | 20.00 | 0.20 | 5.00 |
