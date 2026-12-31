# Evaluation decisions

## Status

| Feature | State | Evidence |
| --- | --- | --- |
| EVL-1 · Dev set v0 | Done (2026-12-15), after hand review | 50 questions in `evals/datasets/dev.jsonl`; `make check-dataset` passes; 18 tests in `tests/test_dataset.py`. |
| EVL-2 · Eval runner | Done (2026-12-15) | `evals/run.py`, `agents/system.py`; 16 tests in `tests/test_run.py`; `make eval-fast` runs the abstain floor (accuracy 0.12, abstention recall 1.0). |
| EVL-3 · Numeric grader | Done (2026-12-15) | `evals/graders.py`; 32 tests in `tests/test_graders.py`, including all 41 numeric dev gold answers grading correct. Since D-EVL-22 to D-EVL-25: oil and gas volume prefixes and per-question `accept` ranges, 43 more tests. |
| EVL-4 · Retrieval metrics | Done (2026-12-16) | `recall_at_k`, `reciprocal_rank`, `writes_value` and `bears` in `evals/graders.py`, `retrieval_metrics` in `evals/run.py`, `repeated_quotes` in `evals/dataset.py`; 15 new tests. BM25 on dev: chunk recall@10 0.65, MRR 0.354 (20 questions); answer-bearing recall@10 0.71 on chunk gold, 0.58 on XBRL gold (29 questions). |
| Dev set v1 (extends EVL-1) | Done (2026-12-24), after hand review | 28 questions appended as dev-051 to dev-078 (D-EVL-19, D-EVL-21); `make check-dataset`, `make test` and `make lint` pass. BM25 reference run `20261225T065730Z_rag-bm25_53cbe09`: accuracy 0.530, chunk answer-bearing recall@10 0.569 (46 questions). |
| EVL-5 – EVL-10 | Not started | |

Since ING-6, `run.json` records the index build ID (D-ING-14) rather than the chunk-set hash (D-EVL-13), plus an `index` block holding its spec.

Dev set composition (v0 = dev-001 to dev-050, v1 = v0 + dev-051 to dev-078). Hard-case counts overlap: a question can carry several.

| Type | v0 | v1 | Hard case | v0 | v1 |
| --- | --- | --- | --- | --- | --- |
| lookup | 9 | 17 | calculation | 17 | 25 |
| cross-year | 11 | 15 | fiscal-year | 11 | 25 |
| cross-company | 8 | 13 | confusable-metric | 9 | 22 |
| text | 9 | 12 | units-sign | 7 | 14 |
| mixed | 7 | 10 | restatement | 2 | 3 |
| unanswerable | 4 | 7 | | | |
| false-premise | 2 | 4 | | | |
| **total** | 50 | 78 | | | |

Questions with chunk gold: v0 20, v1 46 (all 23 new answerable questions, plus unanswerable dev-076 and false-premise dev-077 and dev-078).

## Decisions

### D-EVL-1 · Dataset format: one JSON object per line, validated by `evals/dataset.py`
_2026-12-13 · EVL-1 · accepted_

**Decision:** Fields: `id`, `question`, `answer_type` (numeric | text | abstain), `answer` (gold as a person would write it), `value` + `unit` (numeric only, base units, not millions), optional `calc`, `evidence`, `type` (exactly one), `hard` (zero or more), `notes`. Types and hard cases come from fixed vocabularies; units are `USD`, `USD/share`, `%`, `shares` or `count`. Percentage-point changes use `%`.
**Why:** Per-tag reporting (README) needs a closed tag set. Base units make the numeric grader (EVL-3) independent of how a filing scales its tables.
**Rejected:** Pydantic models (not installed; adding a dependency needs approval). Plain dataclasses match `ingest/`.
**Revisit when:** AGT-2 adds Pydantic; the dataset could then share its schemas.

### D-EVL-2 · Text evidence is a chunk ID plus a verbatim quote
_2026-12-13 · EVL-1 · accepted_

**Decision:** Each chunk evidence entry stores `chunk:{accession}:{n}` and a short quote from that chunk. `make check-dataset` fails if a chunk no longer contains its quote (whitespace-insensitive). `make check-dataset FIX=1` re-points the ID to the one chunk of the same filing that now holds the quote, and leaves it alone when the quote is ambiguous. It rewrites only the lines whose IDs changed, keeping every other line (field order, hand edits, line endings) byte for byte, because dev.jsonl is hand-reviewed.
**Why:** Chunk IDs are positional (D-ING-12) and will shift when RET-1 changes the tokenizer. Quotes survive re-chunking, and EVL-4 can still compare IDs directly.
**Rejected:** IDs only (every re-chunk means fixing gold by hand); quotes only (EVL-4 would need a resolve step on every run).

### D-EVL-3 · XBRL evidence means "as first reported", with an explicit opt-in for restatements
_2026-12-13 · EVL-1 · accepted_

**Decision:** `xbrl:{ticker}:{concept}:{fy}` is the annual fact (duration of 330–380 days, or an instant) for the period ending fiscal year `fy`, taken from that year's own 10-K. That period is the latest period end among the concept's facts with `fy == fy` in company facts. An `accession` field selects a later 10-K's value for the same period instead. Concepts are bare names, searched across taxonomies.
**Why:** Later 10-Ks restate earlier years (CLAUDE.md). Walmart's FY2023 diluted EPS is $4.27 in its FY2023 10-K and $1.42 in its FY2024 10-K after the 3-for-1 split; both versions are dev questions (dev-012, dev-013).
**Rejected:** Matching any 10-K's value for the period (hides restatements); the `fy` field alone (a 10-K also tags prior-year comparatives with its own `fy`).
**Revisit when:** RET-7's `retrieval/periods.py` exists; the checker should use it instead of its own period rule.

### D-EVL-4 · Derived gold values are recomputed by the checker
_2026-12-13 · EVL-1 · accepted_

**Decision:** Numeric answers computed from several figures carry `calc`, a Python expression over `e0, e1, …` (the evidence values in order). The checker evaluates it with no builtins and fails if it is more than 0.5% from `value`. All 17 calculation questions use it.
**Why:** "No arithmetic in the model" applies to gold answers too. A wrong gold value silently corrupts every eval run.

### D-EVL-5 · Claude drafts dev v0; the user reviews it; the held-out set is the user's
_2026-12-13 · EVL-1 · accepted_

**Decision:** Claude wrote all 50 dev questions from the local corpus, each checked against XBRL or chunk text. EVL-1 is ticked only after a hand review. The held-out set (EVL-6) is written mostly by hand and never seen by Claude.
**Why:** Gold quality needs a human pass, and questions written by the same model that runs the system may share its blind spots; the held-out set guards against that.

### D-EVL-6 · Unanswerable questions are verified absent from the corpus
_2026-12-13 · EVL-1 · accepted_

**Decision:** Each `unanswerable` question was checked by searching every chunk of the relevant company for the fact (for example, Azure revenue in dollars and iPhone unit sales). `false-premise` questions cite the evidence that contradicts the premise.
When the fact is public outside 10-Ks (earnings releases, calls, press), the question names the 10-K as its source ("According to its fiscal 2025 10-K, …"), so a model that knows the outside figure isn't marked wrong for a true answer. dev-045 is the case: Microsoft first gave Azure revenue in dollars (over $75 billion) in its FY2025 Q4 earnings release, but none of its 10-Ks does.
**Why:** An "unanswerable" question that the filings actually answer turns correct answers into scored errors, and so does one that only the outside world answers.

### D-EVL-7 · Dev set size is 50, per FEATURES.md
_2026-12-13 · EVL-1 · superseded by D-EVL-20_

**Decision:** 50 questions, not the README's 60. Abstention questions are 6 (12%), short of the README's ~15%.
**Revisit when:** EVL-5 adds templated XBRL questions; add 2 or more abstention questions and reconcile the README.

### D-EVL-8 · Gold evidence is scored as a set of unique IDs, and each fact has one gold chunk
_2026-12-15 · EVL-1, EVL-4 · superseded by D-EVL-17_

**Decision:** A question may list the same evidence ID more than once with different quotes, when each quote supports a different part of the answer (dev-039: the Intelligent Cloud revenue figure and its driver, both in chunk 63). EVL-4 computes recall@10 and MRR over the set of unique gold IDs. Gold facts are drawn from passages that appear in one chunk only. When a filing repeats a sentence in several chunks, the notes name the alternatives and the question is scoped to one of them, or replaced.
**Why:** Counting a duplicate ID twice inflates or deflates recall for a single retrieval. A gold fact that the filing repeats elsewhere penalizes a system that cites an equally correct copy.
**Revisit when:** EVL-4 is built. If many questions need repeated passages, add an any-of form to evidence instead of picking one copy.

### D-EVL-9 · Numeric grader reads the first number of the gold's kind from free text
_2026-12-15 · EVL-3 · accepted_

**Decision:** `grade_numeric(answer, gold_value, gold_unit)` takes free text (or a number in base units, for AGT-2's structured output). It grades the first number whose kind matches the gold unit: `$`/`USD` amounts for `USD` and `USD/share`; `%`, percent, percentage points or basis points for `%`; any other number for `shares` and `count`, skipping years and day-of-month numbers. Scale words and abbreviations (thousand, million, bn, M, ...) are applied. A minus sign, accounting parentheses (`$(42,012)`) or a direction word just before the number (fell by, net cash used of, a loss of, negative) make it negative, and the sign must match. Correct means within 1% of gold; a `%` answer also passes if gold rounds to it at the precision it was written.
**Why:** AGT-1 answers are free text. Taking the first matching number, not any number, stops an answer that lists several figures from passing by accident. The sign rule keeps the units-sign tag meaningful. The precision rule exists because small percentages fail 1% on correct rounding: dev-018's own gold answer, "1.6%" for 1.625, is 1.5% off. It applies to `%` only, so "$0.4 trillion" cannot match $391 billion.
**Rejected:** Any matching number (lenient); grading only a structured value (would block grading AGT-1); ignoring sign (misses units-sign errors); strict 1% only; an absolute 0.05-point band for `%`.
**Known limits:** The answer must lead with its figure. A dollar figure without `$` or `USD` ("391,035 million") is not read as USD. A direction word more than a few filler words before the number is missed ("net cash used in operating activities was $42 billion" reads as positive). Basic and diluted EPS can sit inside 1% of each other (Microsoft FY2025: $13.70 vs $13.64), so the grader cannot catch that confusion on dev-002.
**Revisit when:** AGT-2 adds a structured `value` to `Answer` (grade that instead of text), or failure analysis (EVL-9) shows parser misreads.

### D-EVL-10 · Systems plug into the runner through a config key and one method
_2026-12-15 · EVL-2 · accepted_

**Decision:** A config's `system` names an entry in `evals.run.SYSTEMS`, a constructor that takes the parsed config. A system implements `answer(question) -> SystemAnswer` (`text`, `abstained`, `evidence_ids`, `cost_usd`), defined in `agents/system.py`. Until AGT-1 exists, `configs/baseline.yaml` runs `abstain`, a no-LLM stub that always abstains. That makes it the floor every system must beat. If a system raises on one question, the runner records the error, scores the question wrong and continues.
**Why:** EVL-2 comes before any real system. A stub runs the whole pipeline (config, grading, metadata, results) today. "A new component means a new config flag, not a code fork": AGT-1 and later agents only add a registry entry.
**Rejected:** Building AGT-1 first (it would block the eval harness on the LLM client and the index); dotted import paths in configs (more flexible than needed).
**Revisit when:** AGT-2 adds Pydantic `Answer`; `SystemAnswer` should become it, or be built from it.

### D-EVL-11 · Abstain questions grade on the abstain flag; text answers wait for the judge
_2026-12-15 · EVL-2 · accepted_

**Decision:** An `abstain` question is correct when the system abstains. A numeric question is wrong if the system abstains, and otherwise goes to the numeric grader (D-EVL-9). A text question is wrong if the system abstains, and otherwise is `correct: null` and left out of accuracy until EVL-7. The run also reports numeric within 1%, abstention recall, false abstention rate, error count, cost and p50/p95 latency, overall and by every `type` and `hard` tag.
**Why:** Accuracy must not count ungraded answers as right or wrong. With the abstain flag, abstention recall (AGT-7's 80% target) doesn't depend on parsing phrasing.
**Rejected:** Detecting abstention from the answer text ("not in the filings"): it's brittle, and every system already knows when it abstains.
**Revisit when:** EVL-7 grades text answers.

### D-EVL-12 · One results directory per run, holding question IDs only
_2026-12-15 · EVL-2 · accepted_

**Decision:** Each run writes `evals/results/{split}/{UTC time}_{config name}_{sha7}/` with `run.json` and `answers.jsonl`. `run.json` holds the commit SHA, a dirty flag, the index ID, the config file and its full contents, the models (from the config), each prompt's file and SHA-256, the dataset's SHA-256, the repeat count and the metrics. `answers.jsonl` has one row per question per repeat: ID, answer, abstained, evidence IDs, correct, cost, latency and error. Rows never hold question text or gold answers, and `run.json` doesn't record the dataset path. The dirty flag ignores `evals/results/` itself, and a dirty run prints a warning but still runs.
**Why:** Per-question rows are what EVL-8 (mean ± spread) and EVL-9 (failure taxonomy) need. Holding IDs only keeps the hard rule that held-out questions never enter the repo, even when `make eval-test` writes results. Prompt and dataset hashes catch a prompt or gold edit that the version names alone would hide.
**Rejected:** One JSON file per run (large and awkward to diff); refusing dirty runs (blocks quick iteration; the flag is enough to spot them).

### D-EVL-13 · Index ID is a hash of `data/chunks` until ING-6
_2026-12-15 · EVL-2, ING-6 · superseded by D-ING-14 (index ID) and D-EVL-18 (held-out path)_

**Decision:** `index_id` is the first 12 hex digits of a SHA-256 over every file under `$DATA_DIR/chunks` (relative path and bytes, in sorted order), or null if there are no chunks. The held-out split is read from `$HELDOUT_DIR/test.jsonl`.
**Why:** No index exists yet, and gold chunk IDs depend on the chunking (D-ING-12), so a run must be tied to the chunk set it ran against.
**Revisit when:** ING-6 gives every index build an ID; record that ID instead. EVL-6 may also fix a different held-out file name.

### D-EVL-14 · Errors that would hit every question stop the run
_2026-12-15 · EVL-2, OBS-1 · accepted_

**Decision:** `FatalLLMError` (no credentials, a permission error, an unknown model, the spend cap) propagates out of the runner, and no results are written. Any other error on a question is still recorded and scored wrong (D-EVL-10). The always-abstain floor moved to `configs/abstain.yaml`; `configs/baseline.yaml` now runs AGT-1.
**Why:** Without this, a missing API key would write a complete-looking run of 50 errors, and hitting the spend cap halfway would record a half-scored run as a result.

### D-EVL-15 · Retrieval is scored on the system's ranked retrieved IDs, overall and per evidence kind
_2026-12-16 · EVL-4 · accepted_

**Decision:** `SystemAnswer` gains `retrieved_ids`: every evidence ID the system retrieved, best first (for AGT-1, the BM25 top-k chunk IDs). Each row of `answers.jsonl` records it. For each row whose question has gold evidence, recall@10 is the share of its unique gold IDs (D-EVL-8) in the first 10 retrieved, and reciprocal rank is 1 / the rank of the first gold ID anywhere in the list (0 if none). `run.json` reports their means as `metrics.retrieval`, under `all` (every gold ID) and under each evidence kind (`chunk`, `xbrl`, ...), where only that kind's gold IDs count, each with its row count `n`. Questions without gold (unanswerable) are left out. Retrieval is scored on what was retrieved, not on what was cited.
**Why:** RET-1 to RET-4 must each show their effect on recall@10, and those stages change the ranking, not the citations. Per-kind numbers are needed because 29 of the 46 questions with gold have only XBRL gold, which a chunk retriever can never return. On `all`, BM25 scores 0.26, a number that mixes ranking quality with the missing XBRL tool. `chunk` measures the current retriever (0.65), and `xbrl` will measure RET-6.
**Eval:** behavior is unchanged. Dev runs `20261217T050948Z_rag-bm25_cbeb4cc` and `20261217T050955Z_rag-bm25-structured_cbeb4cc` (answers from the LLM cache) match their AGT-2 runs: accuracy 0.4878 and 0.5122, numeric within 1% 0.40 and 0.4286. Both share retrieval, so both score: chunk recall@10 0.65, MRR 0.354 (n = 20); xbrl 0.0 (n = 29); all 0.261, MRR 0.154 (n = 46).
**Rejected:** Scoring cited IDs (that measures citation, which retrieval stages don't control; citation recall and precision are a separate metric for AGT-6). Only questions with chunk gold (hides that the system cannot reach XBRL gold at all). Hit rate (any gold in the top 10) instead of recall (multi-evidence questions need every piece).
**Revisit when:** RET-5/RET-6 or the agent loop (AGT-4) retrieve through several tool calls. `retrieved_ids` is then every ID returned, in order of first appearance, and "top 10" is ill-defined for a multi-call agent, so consider recall over everything retrieved. Also when retrieval breakdowns by tag are needed (RET-7 on fiscal-year questions).

### D-EVL-16 · Answer-bearing recall@10 is reported next to ID recall
_2026-12-16 · EVL-4 · accepted_

**Decision:** Each `metrics.retrieval` block also reports `answer_bearing_recall_at_10`. A gold item counts as found if its ID is in the top 10, or if a top-10 chunk's text holds it. Chunk gold is held when the chunk contains its quote (whitespace-insensitive) and comes from the same filing as the gold chunk. XBRL gold is held when the chunk writes its value in units, thousands, millions or billions, rounded at the precision written ("391,035" or "391.0" for $391,035 million). Sign is ignored, since tables show negatives in parentheses, and written numbers with fewer than three significant digits are skipped. The runner loads chunk texts from `$DATA_DIR/chunks` at the end of a run. ID recall (D-EVL-15) stays the headline.
**Why:** ID recall scores XBRL-only questions 0 even when a retrieved table holds the figure, so it can't tell "the retriever missed" from "the figure is there, the XBRL tool is missing". Answer-bearing recall measures what the model actually had to work with, which also prices RET-6 before it is built. Quotes are limited to their own filing because they are tied to it: dev-032 asks about the 2025 report, and the same "three reportable segments" sentence in the 2024 10-K would otherwise count. Values may come from any filing because a later 10-K's prior-year column is the same figure, and a restated figure (D-EVL-3) has a different value, so it does not match.
**Eval:** behavior is unchanged. The same dev runs as D-EVL-15 (`20261217T050948Z_rag-bm25_cbeb4cc`, `20261217T050955Z_rag-bm25-structured_cbeb4cc`), and for both:

| Gold kind | n | Recall@10 | Answer-bearing recall@10 | MRR |
| --- | --- | --- | --- | --- |
| all | 46 | 0.261 | 0.633 | 0.154 |
| chunk | 20 | 0.65 | 0.708 | 0.354 |
| xbrl | 29 | 0.0 | 0.585 | 0.0 |

A hand check of every item found by text but not by ID (before the same-filing rule) found every match to be the right company and figure. Examples: Chevron's 2025 net income in a return-on-capital table in Item 7A, and Walmart's restated $1.42 EPS in its FY2024 10-K. On chunk gold, the remaining 0.06 gain comes from two questions whose gold passage appears in a second chunk of the same filing: dev-032 (2022 10-K, "four major reportable business segments") and dev-041 (a Walmart table row). D-EVL-8's one-chunk rule missed both.
**Rejected:** An LLM relevance judge (costs, isn't deterministic, and needs the calibration EVL-7 is for; too noisy for ranking ablations). Matching values with the grader's `extract_quantities` (table scale is stated in a header, not next to the number, so it can't recover millions). Matching numbers under three digits (EPS like "4" would match by chance).
**Known limits:** A figure that appears with no context (a different line item with the same value) still counts. Values only, not derived figures: a calculated answer is held when its inputs are.
**Revisit when:** RET-5/RET-6 return table rows or XBRL facts, which need their own text in the `texts` map.

### D-EVL-17 · Gold passages may repeat within a filing; retrieval stages are judged on chunk answer-bearing recall
_2026-12-16 · EVL-1, EVL-4, RET-1 to RET-4 · accepted · supersedes D-EVL-8_

**Decision:** Kept from D-EVL-8: a question may list the same evidence ID more than once, and retrieval metrics count unique gold IDs. Replaced: gold facts no longer have to come from a passage that appears in one chunk only. A gold quote may also appear in other chunks of its filing. `make check-dataset` lists each such repeat as a warning, and the check still passes. Gold IDs still name one chunk, which fixes the filing; answer-bearing recall (D-EVL-16) credits any chunk of that filing that holds the quote. This is the any-of form D-EVL-8 anticipated, computed rather than written into the dataset. When RET-1 to RET-4 show "their effect on recall@10", the number that decides is **chunk answer-bearing recall@10**. Chunk ID recall@10 and MRR are reported next to it as checks. XBRL answer-bearing recall is not used for stage decisions: value matching is looser than quote matching, and it mainly sizes RET-6.
**Why:** EVL-4 found 8 of the 25 chunk gold items (in dev-012, 029, 032 ×3, 033, 036, 041) with their quote in a second chunk of the same filing. 10-Ks repeat standard disclosures by design: Item 1's segment description in Item 7, Item 8's policy notes in MD&A, income-statement lines in segment tables. Re-scoping can't remove these. For three items (dev-032 ×2, dev-041) BM25 retrieved the copy and not the gold chunk, so ID recall scored a miss on identical text: chunk recall@10 is 0.65 by ID and 0.708 answer-bearing. A stage that prefers the MD&A copy would look worse by ID without being worse, and those are exactly the RET-1 to RET-4 decisions.
**Rejected:** An `alternatives` list of IDs on each evidence item (changes the dataset format, and must be re-mapped on every re-chunking, which RET-1 will cause). Replacing the affected questions (loses the most natural text questions, and any standard disclosure brings the problem back). Using "all" answer-bearing recall for stage decisions (mixes strict quote matching with looser value matching).
**Open:** dev-012 and dev-036 quote the same stock-split sentence with different gold chunks (64 and 98). Both scores are unaffected under this rule, but aligning them is a gold edit for hand review.
**Revisit when:** a stage's chunk answer-bearing and ID recall disagree in direction; check whether it's ranking copies over gold or a matching artifact.

### D-EVL-18 · The held-out split is read from `$HELDOUT_DIR/{split}.jsonl`
_2026-12-17 · EVL-2, EVL-6 · revisit · supersedes D-EVL-13 (its held-out path)_

**Decision:** Restated without change from D-EVL-13, whose index ID part D-ING-14 replaced: the held-out split is read from `$HELDOUT_DIR/test.jsonl`, and the runner stops if `HELDOUT_DIR` is unset.
**Why:** D-ING-14 superseded D-EVL-13 for the index ID only. This entry keeps the held-out path rule live in the log.
**Revisit when:** EVL-6 fixes a different held-out file name.

### D-EVL-19 · Dev set v1 is appended to `dev.jsonl`; v0 is the ID range dev-001 to dev-050
_2026-12-18 · EVL-1 (v1) · accepted_

**Decision:** The 28 v1 questions are appended as dev-051 to dev-078. The first 50 lines stay byte-identical: their SHA-256 is still `db0ee5ac2887`, the `dataset_sha256` of every run before v1. The format gets no version field. A run is v0 if its `dataset_sha256` is `db0ee5ac2887`, and the v0 subset of any later run is IDs dev-001 to dev-050. Subset metrics are computed from a run's `answers.jsonl`, never by editing results.
**Why:** The runner and `make check-dataset` read only `dev.jsonl`. A frozen copy of v0 under another name would go unchecked, and its chunk IDs would go stale at the next re-chunking (RET-1), unless the runner and checker gained a new split. Appending keeps per-question comparisons with every earlier run. It also keeps the v0 subset comparable as an aggregate. The cost is that whole-set aggregates are not comparable across the boundary, so the v1 reference runs replace the ING-4 ones.
**Rejected:** Freezing v0 as `dev_v0.jsonl` (needs code to stay valid, and two dev files drift). A `version` field (changes D-EVL-1's format for information the ID range already carries).
**Revisit when:** a later version must change or drop existing questions; appending can't express that.

### D-EVL-20 · Dev set v1: 78 questions, 45 with chunk gold, 14% abstention
_2026-12-18 · EVL-1 (v1), RET-2 to RET-4 · superseded by D-EVL-21 · supersedes D-EVL-7_

**Decision:** v1 adds 28 questions to v0's 50. The types follow the agreed plan: 8 lookup, 4 cross-year, 5 cross-company, 3 text, 3 mixed, 3 unanswerable and 2 false-premise. The new questions' hard tags: 14 fiscal-year, 11 confusable-metric, 8 calculation, 6 units-sign, 1 restatement. That is more fiscal-year and confusable tags than the planned 8 and 7, because most peer-wording questions on the unusual year-ends earn both. Every new answerable question has chunk gold, and none is XBRL-only. 20 of the 23 are numeric, each with its inputs stated in the filing text, and the 3 text questions are left ungraded until EVL-7 (D-EVL-11). None of the 28 involves an original company. By sector: banks 4 (GS ×3, BAC with C), retail 9 (KR ×3, COST ×2, HD, LOW, HD with LOW, TGT with TJX), energy 6 (PSX ×2, XOM, COP, EOG, EOG with OXY), tech 9 (ORCL ×2, ADBE ×2, META ×2, CSCO, NVDA, GOOGL with AMZN). Each draws on a passage that sector peers word alike: CET1 ratios, comparable and identical sales, production and utilization, headcount, ARR and segment lists. Abstention is 11 of 78 (14.1%), up from 12%. Questions with chunk gold go from 20 to 45, so one question moves chunk recall by about 0.022, not 0.05.
**Why:** ING-4's distractor runs left dev recall unchanged (D-ING-16), because every v0 question names one of the original 5 companies and the new companies never competed with them. RET-2 to RET-4 are judged on chunk answer-bearing recall@10 (D-EVL-17), and at n = 20 a single question decides the result. Questions written from the filings, never from system output, keep the set unbiased.
**Rejected:** XBRL-only questions (EVL-5 generates them, and they don't decide retrieval stages). More text questions (ungraded until EVL-7). Questions on the original 5 companies (they add no new distractors).
**Revisit when:** EVL-5 adds templated XBRL questions, or the hand review drops or replaces questions.

### D-EVL-21 · Dev set v1 after hand review: 78 questions, 46 with chunk gold; BM25 reference run
_2026-12-24 · EVL-1 (v1), RET-2 to RET-4 · accepted · supersedes D-EVL-20_

**Decision:** D-EVL-20 stands with three revisions from the hand review: dev-066, dev-067 and dev-076 (see the review outcome below). dev-076 gains chunk gold, so 46 of 78 questions have chunk gold (v0 20, new 26). dev-066 gains `units-sign`, so v1 has 14 `units-sign` questions; the new questions add 7, not D-EVL-20's 6. Abstention is unchanged at 11 of 78 (14.1%). v0's 50 lines are untouched, so D-EVL-19's subset rule holds.
**Why:** The review confirmed the drafts' gold and fixed the three questions whose gold or grading was uncertain. dev-076's evidence sentence lets retrieval be scored on an abstain question whose trap is a passage, not a missing fact.
**Eval:** BM25 baseline, `configs/baseline.yaml`, reference run `20261225T065730Z_rag-bm25_53cbe09`: clean at commit `53cbe09`, with Langfuse traces. Its metrics are identical to the earlier runs on uncommitted changes, `20261225T063706Z` (before D-EVL-22) and `20261225T064243Z` (after). The ING-4 reference is `20261218T102836Z_rag-bm25_dc410e5` (v0 only).

| Metric | ING-4 run (v0, 50) | v1 run (78) | v1 run, v0 subset | v1 run, new 28 |
| --- | --- | --- | --- | --- |
| accuracy | 0.488 (20/41) | 0.530 (35/66) | 0.512 (21/41) | 0.56 (14/25) |
| numeric within 1% | 0.40 | 0.436 | | |
| abstention recall / false abstention | 1.0 / 0.205 | 1.0 / 0.254 | | |
| chunk recall@10 | 0.65 (n 20) | 0.50 (n 46) | 0.65 (n 20) | 0.385 (n 26) |
| chunk answer-bearing recall@10 | 0.708 (n 20) | 0.569 (n 46) | 0.708 (n 20) | 0.461 (n 26) |
| XBRL answer-bearing recall@10 | 0.688 (n 29) | 0.688 (n 29) | | |
| cost | $1.20 | $1.85 | | |
| latency p50 / p95 | 1.86 s / 3.39 s | 2.09 s / 3.43 s (first run; the rerun was served from cache) | | |

- **The new questions are harder for BM25, as intended:** answer-bearing recall is 0.461 on the 26 new chunk-gold questions, against 0.708 on v0. Calculation (0/25) and cross-company (0/13) stay at 0 accuracy.
- **On v0, retrieval is identical to the ING-4 run** for all 50 questions: the same top 10 IDs, in order. Only dev-019 changed result (wrong to right). That change is model sampling: the LLM cache was not carried over (see below), and 49 of 50 answers came back worded differently from the same retrieval.
- **By tag (v1):** lookup 0.82, mixed 0.70, restatement 0.67, confusable-metric 0.64, fiscal-year 0.50, units-sign 0.29, cross-year 0.20. Text questions stay ungraded (D-EVL-11).
- **Reproducibility:** this run was on a second machine. The corpus was re-ingested there from EDGAR into a folder outside iCloud, because the repo is under iCloud-synced Documents. The rebuild matches ING-4: 120 filings, the same accessions, 23,600 chunks, 21,930 (93%) within 400–800 tokens, and Items found in 120/120. Every gold quote is in its gold chunk. But the chunk-set hash differs (`8f4941296734`, against ING-4's `61fb3d861e04`), so the BM25 build ID is `bm25-467cbbfd146b`, not `bm25-67ee72f38cd9`, and the run carries a manifest warning. Some chunk file's bytes differ. Per-file SHA-256s are saved as `chunk_hashes_laptop.txt` in that machine's `DATA_DIR`. The dense index was not rebuilt.
- **The two earlier runs are marked dirty** (the dataset and grader changes were uncommitted) and have no traces, because Langfuse returned 401 until that machine's `LANGFUSE_BASE_URL` pointed at the US region. The reference run has neither problem.

**Rejected:** Waiting for the original machine to run the reference (it blocks v1 for no gain, since v0 retrieval matches exactly).
**Revisit when:** the per-file chunk hashes are compared on the original machine (record the cause in `ingestion.md`), or dense or later retrieval stages need a v1 reference.

### D-EVL-22 · The numeric grader reads oil and gas volume prefixes and honors a per-question `accept` range
_2026-12-24 · EVL-3, EVL-1 (v1) · accepted · refines D-EVL-9 and D-EVL-1_

**Decision:**
- **Oil and gas volume prefixes:** `M` and `MM` attached to boe, bbl, bo, bopd or cf mean thousand and million ("201.8 Mboe/d", "449.8 MMBoe"). A free-standing `M` still means million.
- **`accept` range:** a numeric question may set `accept: [lo, hi]` in base units. When it is set, an answer is correct if its first number of the gold's kind is in the range, replacing the 1% and stated-precision rules. The sign rule still applies. `make check-dataset` requires the range to contain `value`. dev-067 is the only question that uses it, at [15.8, 16.2].
**Why:** Two dev-066 and dev-067 grading notes were not enforced (review outcome below). Filings write production in Mboe/d, so a correct answer copying the filing's unit was graded wrong. dev-067 has two legitimate derivations, 16.12 pp from Note 10's dollars and 15.8 pp from the MD&A's rounded 20%, which are 2% apart. A general rule loose enough to pass both would pass wrong answers on every `%` question.
**Eval:** none on the baseline: runs `20261225T063706Z` (before) and `20261225T064243Z` (after) are identical, because BM25 abstains on both questions. Unit tests: 7 volume cases, 7 range cases, 4 schema cases.
**Rejected:**
  - An `alt_values` list graded at 1% each (looser, and can't express a band tighter than 1%).
  - Widening the tolerance for percentage-point differences (D-EVL-9 already rejected an absolute band).
  - Giving dev-066 a ±500 boe/d band: the user kept 1%.
**Known limits:** dev-076's note credits a non-abstaining answer that names Chase as outside information, but D-EVL-11 still grades it wrong. dev-059's "slowed by 4.1 points" is still graded positive.
**Revisit when:** EVL-7's judge grades abstain and text answers, or more questions need an `accept` range (then consider stating the rule in the dataset docstring's checklist).

### D-EVL-23 · Volume prefixes are read in any case, with k for thousand and B/T for gas
_2026-12-24 · EVL-3 · accepted · refines D-EVL-22_

**Decision:** A volume prefix written onto its unit is read case-insensitively:
- `k` and `M` mean thousand ("202 kboe/d", "201.8 mboe/d", "4,333 koebd"), and `MM` means million.
- `B` and `T` before `cf` mean billion and trillion ("1.2 Bcf", "12.5 Tcf").
- `oe` is added to the units, for Exxon's "koebd".
- A free-standing `M` ("201.8 M boe/d") still means million, as in "$5 M".

**Why:** Code review found that D-EVL-22's rule, which covered only uppercase `M`/`MM` and no gas prefixes, graded correct rewordings of dev-066 wrong. The user chose to keep a spaced `M` as million, so the grader's reading of "M" outside an attached unit doesn't change.
**Eval:** none on the baseline: run `20261225T071629Z_rag-bm25_456e09c` has the same per-question results as the reference run `20261225T065730Z`. Unit tests: 9 more volume cases.
**Rejected:** Reading a spaced `M` before a volume unit as thousand (the user kept it as million; it would also make "M" mean different things depending on the next word).
**Revisit when:** a dev or test answer writes volumes in another form (for example "thousand barrels of oil equivalent per day").

### D-EVL-24 · A volume prefix counts only before a whole unit that ends there
_2026-12-24 · EVL-3 · accepted · refines D-EVL-23_

**Decision:**
- **Whole units only:** a `k`/`M`/`MM` prefix scales a number only when a whole unit follows and the word ends there. The units are boe, boe/d, boed, boepd, bbl(s), bbl/d, bopd, bod, b/d, bpd, bd, oe, oebd, cf, cfe, cf/d, cfd and cfed.
- **Big prefixes:** `B` means billion before boe ("1.2 BBOE"). `B` and `T` before cf need a lowercase `cf` ("Bcf", "Tcf").
- **Bare "bo" dropped:** it is no longer a unit.
- **Year check:** a prefixed volume is not skipped as a year ("2010 Mboe/d").

**Why:** Code review found two gaps in D-EVL-23. Without an end-of-word check, names and acronyms after a number were read as units ("In 2021 TCF Financial" read 2021 as about 2×10¹⁵; "Koenig", "McFarland" and "MBO" did the same). Barrel-per-day forms were also missed, including Phillips 66's "MB/D", which read 1,000 times too small. "TCF" the bank and "Tcf" the unit differ only in case, so case decides. "MBO" is more often a buyout than thousand barrels of oil.
**Eval:** none on the baseline: runs `20261225T073609Z_rag-bm25_1c4a00a` (year check) and `20261225T074714Z_rag-bm25_45c960f` (whole units) have the same per-question results as the reference run `20261225T065730Z`. Unit tests: 2 year cases, 7 more volume forms, and 4 words that must not read as units.
**Rejected:** Keeping bare "bo" (it collides with "MBO"). Reading "BCF" in capitals as billion cubic feet (it can't be told apart from a name).
**Known limits:** "BCF" and "TCF" in capitals and "Mbo" are read without a prefix.
**Revisit when:** a dev or test answer writes volumes in a form not listed.

### D-EVL-25 · Dollar amounts are never volume-scaled; bare "oe" is not a unit
_2026-12-25 · EVL-3 · accepted · refines D-EVL-24_

**Decision:** A volume prefix is applied only to a plain number, never to a `$` amount, so "$3.50 Mcf" is $3.50. `oe` counts as a unit only as oebd, oe/d or oed, so Exxon's "koebd" still reads as thousand. Uppercase volume acronyms after a number ("2024 KBD", "5 MCFE") are still read as volumes.
**Why:** Code review found that "$3.50 Mcf" read as $3,500, because the prefix applied whether or not a dollar sign matched. Bare `oe` also matched names ("5 Moe's stores" read as 5,000; "MOE" did the same). Bare `oe` existed only for "koebd", which `oebd` already covers.
**Eval:** none on the baseline: run `20261225T091232Z_rag-bm25_ed12724` has the same per-question results as the reference run `20261225T065730Z`. Unit tests: 1 dollar test (2 cases) and 2 more name cases.
**Rejected:** A case-sensitive prefix, which the review suggested. It would break forms the filings use, such as "MBOE" and "MB/D", while "KBD" and "MCFE" after a number really are volumes.
**Revisit when:** a dev or test answer writes a price as a bare "$X Mcf" that should be read differently, or names after numbers still misread.

## Review notes for dev set v1 (resolved 2026-12-24)

Each new question, what it tests, and what was uncertain about its gold when drafted. All gold was written from chunk text; no draft was run through retrieval or the agent. The review outcome follows the table.

| ID | Tests | Uncertain or worth checking |
| --- | --- | --- |
| dev-051 | GS CET1 under the Advanced rules (14.3% Standardized in the same sentence) | None. |
| dev-052 | LOW FY2023 comparable sales −4.7%, against net sales −11.0% | None. |
| dev-053 | KR identical sales excluding fuel for the year ended Feb 3, 2024 (D-ING-18 override) | Gives the end date, not "fiscal 2023", so it tests the date-to-filing mapping; reword it if you want the fiscal-year name instead. |
| dev-054 | COST paid members (81.0M) vs cardholders (145.2M), table in thousands | The footnote says the counts include memberships expired within the last 12 months. Gold uses the figure as reported. |
| dev-055 | PSX worldwide utilization 94%, against regional rates | None. |
| dev-056 | ORCL headcount at May 31, 2025 (162,000; Apple's dev-008 figure is 164,000) | None. |
| dev-057 | ADBE FY2023 Digital Media ARR as first reported ($15.17B) | Paired with dev-062 (restatement), like dev-012/013. |
| dev-058 | XOM: Pioneer's net income after acquisition, $1,710M vs $17,008M revenue | None. |
| dev-059 | KR identical sales, FY2022 → FY2024, −4.1 pp | The gold answer first said "slowed by". The grader reads that as positive, so the answer now says "fell by". A system answering "slowed by 4.1 points" is graded wrong: a D-EVL-9 known limit worth adding to its list. |
| dev-060 | CSCO headcount FY2024 → FY2026, −8,000 | None. |
| dev-061 | EOG production 2023 → 2025, +25.1% | Gold uses MBoed rows; annual MMBoe gives the same percentage. |
| dev-062 | ADBE FY2024 ARR growth ($2.00B) on a revalued base (restatement) | A single stated value, so no `calc`. The plausible wrong answer is $2.16B (as-reported base). |
| dev-063 | Standardized CET1, Citi vs BAC, 1.8 pp | None. |
| dev-064 | Comparable sales, HD vs LOW, FY2024, 0.9 pp | None. |
| dev-065 | TJX FY2025 vs TGT FY2024, same year-end, different names, 3.9 pp | TJX rounds to whole percents, so 3.9 rests on a rounded 4%. |
| dev-066 | Production, OXY vs EOG, 2025, 201,800 boe/d | Stored with unit `count`: D-EVL-1 has no volume unit. |
| dev-067 | Segment growth, Google Cloud vs AWS, 15.8 pp | Lists chunk 131 twice with the same quote, because one table row gives both years. Counted once by ID (D-EVL-17), but it's the first exact duplicate pair in the file. |
| dev-068 | GS segments (text) | Item 1 and MD&A word it differently, so only Note 25 is credited by the quote. |
| dev-069 | Meta segments and FoA products (text) | None. |
| dev-070 | PSX Los Angeles Refinery idling (text) | Chunk 13 paraphrases it and isn't credited by the quote (chunks 8 and 69 are). |
| dev-071 | COST FY2025 membership fees and driver | None. |
| dev-072 | COP production +20% and drivers, worded like dev-044 (CVX/Hess) | The organic figure (+2.5%) is in the same chunk; gold is the reported 20%. |
| dev-073 | NVDA FY2025 Data Center +142%, against total +114% | None. |
| dev-074 | Unanswerable: WhatsApp revenue in Meta's 2025 10-K | Checked: all 24 mentions in 18 chunks, none in dollars. FoA other revenue (+$862M) is the trap. |
| dev-075 | Unanswerable: KR fiscal 2026 sales (the latest 10-K is FY2025, ended Jan 31, 2026) | None: fiscal 2026 hasn't ended, so no outside source answers it either. |
| dev-076 | Unanswerable: who takes over the Apple Card program, per GS's 2025 10-K | Checked: all 9 chunks with "Apple Card program" say "another issuer". The note says the issuer was named outside the 10-K; please confirm that from your own knowledge. |
| dev-077 | False premise: HD FY2023 comparable sales rose (they fell 3.2%) | None. |
| dev-078 | False premise: ORCL workforce grew in FY2026 (it fell 162k → 141k) | Reuses dev-056's chunk as second evidence. |

Also for review:
- **Carried over from D-EVL-17:** dev-012 and dev-036 quote the same stock-split sentence with different gold chunks (64 and 98). Unchanged.
- **New repeated-quote warnings** from `make check-dataset`: dev-067 (×2, chunk 101), dev-069 (chunk 193) and dev-070 (chunks 8 and 69). That made 12 warnings in all, the 8 from v0 included; the review added a 13th, dev-076 (chunk 156).
- **Held-out overlap:** not checked, by rule. The questions most likely to overlap are the peer-metric ones (CET1, comparable sales, production).

Outcome of the hand review:
- **Kept as drafted:** 25 of 28, including dev-053 (end-date wording), dev-059 ("fell by"), dev-065 (rounded TJX 4%) and the partial-quote cases dev-068 and dev-070.
- **dev-066: revised.** The answer gives 202 thousand boe/d and 201,800 boe/d, and the question gains the `units-sign` tag. The notes say OXY reports whole Mboe/d, so the true gap is 201.3–202.3 Mboe/d.
- **dev-067: revised.** AWS growth is now computed from Note 10's dollar row (chunk 108, `AWS 90,757 107,556 128,725`), not taken from the MD&A's rounded 20% (chunk 49). Gold moves from 15.8 to 16.12 pp, and the calc uses four evidence items. Chunk 108 holds both AWS rows; the quote is the products-and-services row.
- **dev-076: revised.** Confirmed that Goldman named Chase publicly on Jan 7, 2026, outside the 10-K. The answer adds the 24-month transition, and the question gains chunk gold: chunk 6, Item 1, the "another issuer" sentence. Its quote also appears in chunk 156.
- **Grading notes the grader didn't enforce** (checked with `grade_numeric`):
  - dev-067: the notes accept 15.8–16.2, but "15.8 percentage points" was graded wrong (1% of 16.12 is 0.16). Fixed by an `accept` range (D-EVL-22).
  - dev-066: "201.8 Mboe/d" was graded wrong, because "M" in a unit wasn't read as thousands. Fixed (D-EVL-22). dev-066 keeps the 1% band (±2,018 boe/d), by your choice, rather than the notes' ±500.
  - Still open: dev-076's credit for naming Chase as outside information (D-EVL-11 grades the abstain flag) and dev-059's "slowed by" (D-EVL-9).

## Review notes for EVL-1 (resolved 2026-12-15)

- dev-032: confirmed. The 2024 10-K states that the Corporate & Investment Bank and Commercial Banking were combined into the Commercial & Investment Bank, effective Q2 2024. That chunk is now gold evidence, since the 2025 10-K only lists three segments.
- dev-037: replaced. The installed-base sentence appeared in both Item 1 and Item 1A, and the question gave the answer away. The new question asks why Greater China sales fell in fiscal 2023, which the filing answers in one chunk.
- dev-039: kept as is; the duplicate ID is handled by D-EVL-8.
- dev-009, dev-013, dev-025, dev-034, dev-043, dev-045: revised in hand review; facts in their notes verified against the filings.
