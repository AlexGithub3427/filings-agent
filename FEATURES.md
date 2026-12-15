# Feature list

Each feature has an ID, a target week, a priority and acceptance criteria. Tick a box only when its criteria pass.
**P0** = required for the headline result · **P1** = strong to have · **P2** = stretch.

## 1. Ingestion (weeks 1–2)

- [x] **ING-1 · P0 · W1 — EDGAR fetcher.** Downloads 10-Ks and XBRL company facts for a ticker list, with User-Agent, rate limiting and an on-disk cache.
  _Done when:_ 5 companies × 4 years fetch with no errors, and a re-run makes zero network calls.
- [x] **ING-2 · P0 · W1 — Section parser.** Splits each filing by Item (1, 1A, 7, 7A, 8).
  _Done when:_ Items are found in ≥ 95% of filings; failures are logged, not fatal.
- [x] **ING-3 · P0 · W1 — Structure-aware chunker.** 400–800-token chunks within an Item, context headers, full metadata.
  _Done when:_ unit tests cover the chunk boundaries; every chunk has ticker, fiscal_year, item and section_path.
- [ ] **ING-4 · P0 · W2 — Scale corpus.** Grow to ~30 companies across 3 sectors × 4 years.
  _Done when:_ about 120 filings are indexed; build time and corpus size are recorded.
- [ ] **ING-5 · P0 · W3 — Table extraction.** Financial tables go to DuckDB with units and signs normalized, plus an embedded table summary.
  _Done when:_ 20 hand-checked tables match the filing exactly.
- [ ] **ING-6 · P1 · W2 — Index versioning.** Every index build gets an ID, recorded with every eval run.

## 2. Retrieval (weeks 1–3)

- [ ] **RET-1 · P0 · W1 — Dense search baseline.** Vector search over chunks.
- [ ] **RET-2 · P0 · W2 — Metadata filters.** Filter by ticker, fiscal year and Item before search.
- [ ] **RET-3 · P0 · W2 — Hybrid search.** BM25 + dense, merged with reciprocal rank fusion.
- [ ] **RET-4 · P0 · W2 — Reranker.** Cross-encoder rerank of the top 50 down to the top 10.
  _Done when:_ RET-1 through RET-4 each show their effect on recall@10 in the ablation table.
- [ ] **RET-5 · P0 · W3 — Table tools.** `find_tables` and read-only `query_table`.
- [ ] **RET-6 · P0 · W3 — XBRL tool.** `get_fact(ticker, concept, fiscal_year)`.
- [ ] **RET-7 · P0 · W3 — Period alignment.** Maps calendar references to each company's fiscal year.
  _Done when:_ unit tests cover Apple (Sep), Microsoft (Jun) and Walmart (Jan) year-ends.
- [ ] **RET-8 · P1 · W2 — Query rewriting.** Finance-synonym expansion; 1–3 queries per sub-question.

## 3. Agents (weeks 1, 4–5)

- [ ] **AGT-1 · P0 · W1 — Single-shot RAG baseline.** Retrieve top 10 and answer with citations.
- [ ] **AGT-2 · P0 · W1 — Typed schemas.** Pydantic `Evidence`, `Claim`, `Answer` and `Verdict`, with one repair retry.
- [ ] **AGT-3 · P0 · W3 — Python calculator tool.** Deterministic, sandboxed, with a timeout.
- [ ] **AGT-4 · P0 · W4 — Single agent.** A ReAct loop with all tools, with budgets of ≤ 25 calls, ≤ 150k tokens and ≤ 60 s.
  _Done when:_ it beats AGT-1 on the dev set, or the reason it doesn't is documented.
- [ ] **AGT-5 · P1 · W4 — Planner + parallel workers** _(only if AGT-4 fails on cross-company or multi-year questions)._
  _Done when:_ it beats AGT-4 on those tags without losing ground on the others, or it's cut and the reason documented.
- [ ] **AGT-6 · P1 · W5 — Verifier.** Checks every claim against its evidence and recomputes numbers; max 2 revision loops.
  _Done when:_ citation precision improves by a margin worth its cost, or it's cut.
- [ ] **AGT-7 · P0 · W5 — Abstention.** Returns "not in the filings" when evidence is missing.
  _Done when:_ abstention recall ≥ 80% on unanswerable questions.
- [ ] **AGT-8 · P2 · W5 — Router.** Sends simple questions down a cheaper path. Kept only if cost or latency improves with no accuracy loss.

## 4. Evaluation (weeks 1–5, continuous)

- [x] **EVL-1 · P0 · W1 — Dev set v0.** 50 questions with tags (type and hard cases), gold answers and gold evidence IDs.
- [ ] **EVL-2 · P0 · W1 — Eval runner.** `make eval-fast` runs any config and writes results with commit SHA, index ID, models and prompts.
- [ ] **EVL-3 · P0 · W1 — Numeric grader.** Within 1%, with units normalized.
- [ ] **EVL-4 · P0 · W2 — Retrieval metrics.** Recall@10 and MRR against gold evidence.
- [ ] **EVL-5 · P0 · W2–3 — XBRL question generator.** Templated questions, capped at 30% of the dataset; 20 spot-checked by hand.
- [ ] **EVL-6 · P0 · W3 — Held-out test set.** ~140 questions, mostly hand-written, stored in `$HELDOUT_DIR`, then frozen.
- [ ] **EVL-7 · P0 · W4 — LLM judge.** Rubric-graded, calibrated on 50 hand-graded answers (agreement ≥ 85%).
- [ ] **EVL-8 · P0 · W5 — Ablation runner.** Runs every config three times on the test set and outputs a table of mean ± spread.
- [ ] **EVL-9 · P1 · W5 — Failure taxonomy.** Labels failures with codes R1–B1, pre-labeled by an LLM and confirmed by hand.
- [ ] **EVL-10 · P2 · W5 — FinanceBench subset.** Run on a public benchmark for comparison.

## 5. Observability and reliability (weeks 1–5)

- [ ] **OBS-1 · P0 · W1 — LLM client.** Retries with backoff, timeouts, response cache, cost tracking.
- [ ] **OBS-2 · P0 · W1 — Tracing.** A Langfuse span per step and tool call, tagged with eval run and question ID.
- [ ] **OBS-3 · P1 · W5 — Cost and latency report.** p50/p95 latency, cost per query and calls per query, for each config.
- [ ] **OBS-4 · P1 · W5 — Prompt-injection hygiene.** Filing text is delimited and treated as data; a test case covers it.

## 6. Demo (week 6, capped at 3 days)

- [ ] **DEM-1 · P0 — FastAPI endpoint.** Streams the answer and returns citations and a trace link.
- [ ] **DEM-2 · P0 — Streamlit UI.** Question box, answer, clickable citations that open the excerpt or table row.
- [ ] **DEM-3 · P1 — Trace view.** Shows the plan, tool calls and verifier verdicts.
- [ ] **DEM-4 · P1 — Deploy.** Public URL with per-IP rate limit and daily spend cap; 5–6 example questions.

## 7. Write-up (week 7)

- [ ] **DOC-1 · P0 — Final held-out run.** Three repeats; README results table filled in.
- [ ] **DOC-2 · P0 — Write-up.** Headline, ablation table, failure analysis, dead ends, cost (`docs/writeup.md` + blog post).
- [ ] **DOC-3 · P0 — Architecture doc.** `docs/architecture.md` with the final diagram, matching what was actually kept.
- [ ] **DOC-4 · P1 — Interview prep.** Three stories: the hardest bug, the biggest win, a design the evals proved wrong.