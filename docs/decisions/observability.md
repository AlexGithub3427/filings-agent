# Observability and reliability decisions

## Status

Nothing built. `llm/client.py` is an empty stub. OBS-1 to OBS-4 are not started.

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
