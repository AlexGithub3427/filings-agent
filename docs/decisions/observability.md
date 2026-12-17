# Observability and reliability decisions

## Status

| Feature | State | Evidence |
| --- | --- | --- |
| OBS-1 · LLM client | Done (2026-12-15) | `llm/client.py`; 6 tests in `tests/test_llm_client.py` (fake SDK, no network). |
| OBS-2 · Tracing | Done (2026-12-17) | `llm/tracing.py`; 4 tests in `tests/test_tracing.py` (in-memory exporter, no network). Dev run `20261217T034224Z_rag-bm25_0965661`: 50 traces, metrics identical to AGT-1. |
| OBS-3 – OBS-4 | Not started | AGT-1 delimits filing text as data (D-OBS-3); the injection test case is OBS-4's. |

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

### D-OBS-5 · Tracing: a trace per question, the run as its session, off for the held-out split
_2026-12-17 · OBS-2 · accepted_

**Decision:** `llm/tracing.py` wraps the Langfuse SDK (`langfuse`, added for this; v5, OpenTelemetry-based). The runner opens one trace per question and repeat. The trace's name is the question ID, its session is the eval run ID (one Langfuse session per run), its tags are the config name and split, and its metadata holds `run_id`, `question_id` and `repeat`. The root span records the question, the answer, abstention and cited IDs, and an error as level `ERROR`. Graded questions get a boolean `correct` score. Each step is a child observation: `retrieve` (a retriever, with the query, method and top-k hit IDs and scores) and `llm` (a generation from `llm/client.py`, with model, effort, usage and cost). Later tool calls use the same `tracing.observe`. A generation's cost is the actual spend, so a cache hit records $0 plus `cached: true` and the original cost in metadata. Each answer row in `answers.jsonl` carries its `trace_id`. Tracing is on when both Langfuse keys are set; otherwise every call is a no-op. It is always off for `--split test`, and off in unit tests (`tests/conftest.py`).
**Why:** Failure analysis (EVL-9) starts from a wrong row in `answers.jsonl`. Its `trace_id`, or the `correct = false` score filter in Langfuse, leads straight to the retrieval and model calls behind it. Held-out questions must never reach a store that later analysis reads, so the test split is never traced. Recording actual spend keeps Langfuse's cost totals equal to the bill; the eval's comparable cost per query is in `run.json`.
**Eval:** tracing changes no behavior. Dev run `20261217T034224Z_rag-bm25_0965661` at 0965661 (every answer from the LLM cache): accuracy 0.4878, numeric within 1% 0.40, abstention recall 1.0, false abstention 0.25, cost $1.21 (original cost), errors 0. These are identical to AGT-1's run `20261216T060909Z_rag-bm25_de418fb`, with the same 50 answers. Latency p50 0.015 s against 1.862 s only because every call was a cache hit.
**Rejected:** a config flag (tracing doesn't change answers, so it isn't an ablation; unset the keys to turn it off). The `@observe` decorator (it records function arguments, which would put whole indexes and clients into traces). Storing trace URLs (building one needs an API call; the ID is enough).
**Revisit when:** the agent loop (AGT-4) adds tool calls, which each need a `tracing.observe(..., as_type="tool")`; or the demo (DEM-1) needs a trace link, via `Langfuse.get_trace_url`.
