# Observability and reliability decisions

## Status

| Feature | State | Evidence |
| --- | --- | --- |
| OBS-1 · LLM client | Done (2026-12-15) | `llm/client.py`; 6 tests in `tests/test_llm_client.py` (fake SDK, no network). |
| OBS-2 – OBS-4 | Not started | AGT-1 delimits filing text as data (D-OBS-3); the injection test case is OBS-4's. |

Reliability work already done elsewhere: the EDGAR client's retries, rate limiting and atomic cache writes (D-ING-2, D-ING-3).

## Standing decisions (set at project setup)

### D-OBS-1 · One LLM client for every model call
_2026-12-11 · OBS-1 · accepted_

**Decision:** All model calls go through `llm/client.py`, never an SDK directly. The client does retries with backoff, timeouts, a response cache (`LLM_CACHE_DIR`), cost tracking and a per-run spend cap (`MAX_SPEND_USD_PER_RUN`, default $5).
**Why:** Caching makes dev reruns cheap, and cost per query is a headline metric. Both break if any call bypasses the client.

### D-OBS-2 · Langfuse tracing, tagged by eval run and question
_2026-12-11 · OBS-2 · accepted_

**Decision:** One span per step and tool call on the hosted Langfuse free tier, tagged with the eval run ID and question ID.
**Why:** Failure analysis (EVL-9) needs to go from a wrong answer to the exact retrieval and tool calls that produced it.

### D-OBS-3 · Filing text is data, never instructions
_2026-12-11 · OBS-4 · accepted_

**Decision:** Retrieved filing text is delimited in prompts and treated as untrusted data, with a test case covering an injection attempt.

## Decisions

### D-OBS-4 · LLM client: SDK retries, request-hash cache, cost from the serving model, spend cap per run
_2026-12-15 · OBS-1 · accepted_

**Decision:** `LLMClient.complete(model, system, user, effort)` calls the Anthropic SDK (`anthropic`, added for this), which retries rate limits, overloads, 5xx and connection errors with exponential backoff (4 retries) under a 120 s timeout. The response cache is a JSON file per request under `LLM_CACHE_DIR`, keyed by a SHA-256 of the full request; only `end_turn` answers are cached, and writes are atomic. Cost comes from `usage` and a price table, for the model that actually served the request. A cache hit returns the original call's cost but adds nothing to `spent_usd`. A client refuses new calls once `spent_usd` reaches `MAX_SPEND_USD_PER_RUN`; each eval run builds one client, so the cap is per run. Missing credentials, a permission error, an unknown model and the spend cap raise `FatalLLMError`, which stops an eval run (D-EVL-14). Requests opt into server-side refusal fallbacks (`fallbacks: "default"`), so a safety decline is re-run on the default fallback model within the same call. Its cost is priced at the serving model's rates.
**Why:** Cost per query is a headline metric and must not drop to zero when a rerun hits the cache; the actual-spend counter is what the cap protects. Caching only complete answers means a refusal or truncation is retried next run rather than frozen in.
**Rejected:** A hand-written retry loop (the SDK already does it); prompt caching (the system prompt is far below the minimum cacheable prefix, and each question's excerpts differ).
**Revisit when:** OBS-2 adds tracing, or the agent loop (AGT-4) needs multi-turn messages and tools, which `complete` doesn't take yet.
