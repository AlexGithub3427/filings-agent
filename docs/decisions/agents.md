# Agent decisions

## Status

| Feature | State | Evidence |
| --- | --- | --- |
| AGT-1 · Single-shot RAG baseline | Done (2026-12-16) | `agents/baseline.py`, `llm/prompts/answer_v1.md`, `configs/baseline.yaml`; 7 tests in `tests/test_baseline.py`. Dev run `20261216T060909Z_rag-bm25_de418fb`: see below. |
| AGT-2 · Typed schemas | Done (2026-12-16) | `agents/schemas.py` (`Evidence`, `Claim`, `Answer`, `Verdict`, `parse_with_repair`), `output_schema` in `llm/client.py`, `llm/prompts/answer_v2.md`, `configs/baseline_structured.yaml`; 17 tests in `tests/test_schemas.py`, 2 in `tests/test_baseline.py`, 1 in `tests/test_llm_client.py`. Dev run `20261217T040036Z_rag-bm25-structured_fc18308`: see below. |
| AGT-3 – AGT-8 | Not started | |

`agents/system.py` holds the eval runner's system interface and the always-abstain floor (D-EVL-10), now run with `configs/abstain.yaml`.

AGT-1 dev results (run `20261216T060909Z_rag-bm25_de418fb`, 50 questions × 1), against the always-abstain floor (`20261216T055503Z_baseline_ff00ee4`):

| Metric | Abstain floor | AGT-1 |
| --- | --- | --- |
| Accuracy (graded) | 0.12 (6/50) | 0.488 (20/41; the 9 text answers await EVL-7) |
| Numeric within 1% | 0.0 | 0.40 (14/35) |
| Abstention recall | 1.0 | 1.0 (6/6) |
| False abstention rate | 1.0 | 0.25 (11/44) |
| Cost per query | $0 | $0.024 ($1.21 per run) |
| Latency p50 / p95 | 0 s | 1.9 s / 3.5 s |

By tag: lookup 0.78, mixed 0.71, confusable-metric 0.64, fiscal-year 0.50, units-sign 0.29, cross-year 0.18, calculation 0.0 (expected, D-AGT-7), cross-company 0.0; restatement, unanswerable and false-premise 1.0 (small n).
Of the 21 graded misses: 11 abstentions on answerable questions, 7 "Calculation required" answers, 3 wrong answers. One of those three (dev-004) is a grader false negative: the answer gives JPMorgan's $(42,012) million as "net cash used", but the direction word sits too far before the number (a known limit of D-EVL-9). Without it, numeric within 1% would be 15/35.

AGT-2 dev results: the same retrieval and model as AGT-1, but answering as a typed `Answer` (`configs/baseline_structured.yaml`, run `20261217T040036Z_rag-bm25-structured_fc18308`). Text output was rerun with the new code (`20261217T040030Z_rag-bm25_fc18308`): every call was a cache hit and the metrics are identical to AGT-1's, so the text path is unchanged. Both runs are at commit `fc18308` and were served from the LLM cache. They are reruns of identical uncommitted-tree runs (same responses, same metrics), so the latencies below come from the original live run.

| Metric | AGT-1 text | AGT-2 structured |
| --- | --- | --- |
| Accuracy (graded) | 0.488 (20/41) | 0.512 (21/41) |
| Numeric within 1% | 0.40 (14/35) | 0.43 (15/35) |
| Abstention recall | 1.0 (6/6) | 1.0 (6/6) |
| False abstention rate | 0.25 (11/44) | 0.30 (13/44) |
| Cost per query | $0.024 | $0.026 |
| Latency p50 / p95 | 1.9 s / 3.5 s | 2.1 s / 3.5 s |
| Repair retries used | n/a | 0 of 50 |
| Unique evidence IDs cited (total) | 108 | 68 |

Three questions changed. dev-019 went from wrong to right: the cross-year minimum, with no hedging about missing years. dev-015 and dev-017 stayed wrong, but switched from "Calculation required" to an abstention. That raises the false-abstention rate. Every tag scores the same except cross-year, which went from 0.18 to 0.27 (that's dev-019). A one-question gain in one repeat is within noise. The finding is that typed output costs nothing measurable. It is not an improvement. No answer failed validation, so the repair retry never fired (judged from cost: no question cost twice a single call). Citations dropped by 37%. Whether that means better precision or lost recall has to wait for EVL-4.

## Standing decisions (set at project setup)

### D-AGT-1 · Single agent by default; extra roles must earn their place
_2026-12-11 · AGT-4 to AGT-8 · accepted_

**Decision:** The default system is one tool-using agent (AGT-4). The planner with parallel workers, verifier and router are each a config flag, and each is kept only if the dev and held-out evals show a gain worth its cost.
**Why:** Measured improvement is the deliverable, not the number of agents. AGT-5 is built only if AGT-4 fails on cross-company or multi-year questions.

### D-AGT-2 · No arithmetic in the model
_2026-12-11 · AGT-3 · accepted_

**Decision:** All calculations go through a deterministic, sandboxed Python calculator tool with a timeout.
**Why:** 17 of 50 dev questions need calculation, and model arithmetic on financial figures is a known failure mode.

### D-AGT-3 · Cite or abstain
_2026-12-11 · AGT-2, AGT-7 · accepted_

**Decision:** Every factual claim carries evidence IDs. Without evidence the system answers "not in the filings". Outputs are typed models (`Evidence`, `Claim`, `Answer`, `Verdict`), validated, with one repair retry.
**Why:** Verifiable answers are the project's premise. AGT-7's target is abstention recall of at least 80%.

### D-AGT-4 · Agent budgets
_2026-12-11 · AGT-4 · accepted_

**Decision:** At most 25 tool calls, 150k tokens and 60 s per question.

### D-AGT-5 · Versioned prompts
_2026-12-11 · all · accepted_

**Decision:** Prompts live in `llm/prompts/` as `{name}_v{n}.md`. A prompt that a recorded result depends on is never edited; a change makes a new version.
**Why:** Results must stay reproducible.

### D-AGT-6 · AGT-1 answers once from BM25's top 10, in free text with inline citations
_2026-12-15 · AGT-1 · accepted_

**Decision:** `RagBaseline` retrieves the top 10 chunks with BM25 (D-RET-4) and makes one call to `claude-sonnet-5-5` at effort `medium`, with prompt `answer_v1`. Excerpts go in `<excerpt id=... source=...>` tags as data, with any `</excerpt` in filing text defused (D-OBS-3). The answer is free text that leads with the figure (the numeric grader reads the first number, D-EVL-9) and cites chunk IDs in square brackets; the runner records the unique cited IDs. An answer that starts with "Not in the filings." is an abstention, and so is a false premise. Every setting is in `configs/baseline.yaml` (`retrieval.method`, `retrieval.top_k`, `models.answer`, `effort`, `prompts.answer`).
**Why:** The simplest system that can answer with citations, as the floor for AGT-4. Free text plus a fixed abstain phrase works before AGT-2's typed schemas exist. Sonnet 5.5 was the user's choice of model: half Opus 5.5's price, and it leaves room for later configs to show gains.
**Rejected:** Structured JSON output (AGT-2 owns the schemas); Opus 5.5 or Haiku 5.5 (user's choice).
**Revisit when:** AGT-2 adds `Answer`; parse that instead of text.

### D-AGT-7 · The baseline does no arithmetic: calculation questions say "Calculation required"
_2026-12-15 · AGT-1, AGT-3 · accepted_

**Decision:** AGT-1 has no calculator. When a question needs a sum, difference, ratio, margin or growth rate, the prompt tells the model not to compute it but to begin with "Calculation required:" and list the cited input figures. Those answers are graded like any other answer, so most of the 17 calculation questions will score wrong.
**Why:** CLAUDE.md and D-AGT-2 allow no arithmetic in the model, and AGT-1 is no exception. The calculation tag's score at AGT-1 then measures what AGT-3's calculator adds.
**Rejected:** Letting the baseline compute in its head (breaks D-AGT-2, and mixes retrieval quality with model arithmetic in the baseline's score).

### D-AGT-8 · Four typed models; evidence IDs checked by regex; cite or abstain enforced in the schema
_2026-12-16 · AGT-2 · accepted_

**Decision:** `agents/schemas.py` defines frozen Pydantic models that forbid extra fields. `Evidence` (`id`, `source`, `text`) is what tools return. `Claim` (`text`, `evidence_ids`, with at least one ID). `Answer` (`answer`, `claims`, `abstained`): `answer` is the one graded sentence, `abstained` holds exactly when `claims` is empty, and, given `context={"allowed_ids": ...}`, every cited ID must be one the model was shown. `Verdict` (`supported`, `issues: [Issue(claim_index, problem)]`) is one object per answer for AGT-6, with `supported` true exactly when there are no issues. Evidence IDs must match `chunk:{10-2-6 accession}:{n}`, `table:{[\w.-]+}:{row}` or `xbrl:{TICKER}:{concept}:{yyyy}`. The table ID's form is provisional until ING-5 defines it.
**Why:** D-AGT-3. Putting cite-or-abstain in the schema means a violation is a validation error that the repair retry can fix, not a silent bad answer. The allowed-IDs check catches hallucinated or mistyped chunk IDs, which the text baseline could not detect. A per-answer `Verdict` lets the verifier return one object.
**Rejected:** Per-claim verdicts returned as a list (the user chose per-answer). Allowing claims on an abstention, so a false-premise answer could cite what the filings say instead (simpler to keep the rule exact; revisit if AGT-7 needs it). Numeric fields on `Claim`: AGT-3's calculator results will carry their own evidence.
**Revisit when:** ING-5 fixes the table ID format, or AGT-7 needs evidence on false-premise abstentions.

### D-AGT-9 · API structured outputs plus one repair retry for semantic errors
_2026-12-16 · AGT-2, OBS-1 · accepted_

**Decision:** `LLMClient.complete` takes an optional `output_schema` (a Pydantic model). The client converts it with the SDK's `transform_schema` and sends it as `output_config.format` (`json_schema`). The request, schema included, is the cache key, so a request without a schema is byte-identical to before and old cache entries still hit. `parse_with_repair` validates the reply with Pydantic. On a `ValidationError` it calls again once, with the same system prompt and the user message plus `<previous_output>` and `<validation_error>`. A second failure raises, and the eval runner scores the question as an error. Constraints the API can't enforce (the ID regex, `minItems`, the model validators) are checked only by Pydantic.
**Why:** Structured outputs make malformed JSON impossible, so the single retry is spent on what the API can't check: unknown evidence IDs and cite-or-abstain. The dev run used 0 retries in 50 questions, at +$0.002 per query.
**Rejected:** Prompted JSON parsed from text (the retry would be spent on syntax errors). A multi-turn repair conversation (the client takes a single user message, and one retry doesn't need more).
**Revisit when:** Repairs fire often enough to show up in cost, or a second failure's cost needs recording: it currently counts toward `spent_usd` but not toward the row's `cost_usd`.

### D-AGT-10 · The baseline gets an `output` flag; the recorded AGT-1 config stays text
_2026-12-16 · AGT-1, AGT-2 · accepted_

**Decision:** `RagBaseline` reads `output: text | structured` (default `text`). Structured output uses prompt `answer_v2`. It returns `Answer.answer` as the graded text and the claims' unique evidence IDs, validated against the retrieved chunk IDs. `configs/baseline.yaml` stays `text` with `answer_v1`, and `configs/baseline_structured.yaml` is the structured variant. This answers D-AGT-6's "Revisit when" without superseding it: the text baseline stays the AGT-1 floor.
**Why:** It's a config flag, not a code fork (CLAUDE.md). Keeping the recorded AGT-1 config unchanged keeps its numbers reproducible. On dev, structured output was within noise of text (21/41 vs 20/41 graded correct), so there is no measured reason to change the floor.
**Revisit when:** AGT-4 is built. It returns `Answer` natively, and its comparison should be against whichever baseline variant is stronger over repeats.
