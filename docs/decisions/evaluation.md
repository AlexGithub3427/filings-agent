# Evaluation decisions

## Status

| Feature | State | Evidence |
| --- | --- | --- |
| EVL-1 · Dev set v0 | Done (2026-12-15), after hand review | 50 questions in `evals/datasets/dev.jsonl`; `make check-dataset` passes; 18 tests in `tests/test_dataset.py`. |
| EVL-2 · Eval runner | Done (2026-12-15) | `evals/run.py`, `agents/system.py`; 16 tests in `tests/test_run.py`; `make eval-fast` runs the abstain floor (accuracy 0.12, abstention recall 1.0). |
| EVL-3 · Numeric grader | Done (2026-12-15) | `evals/graders.py`; 32 tests in `tests/test_graders.py`, including all 41 numeric dev gold answers grading correct. |
| EVL-4 · Retrieval metrics | Done (2026-12-16) | `recall_at_k`, `reciprocal_rank`, `writes_value` and `bears` in `evals/graders.py`, `retrieval_metrics` in `evals/run.py`, `repeated_quotes` in `evals/dataset.py`; 15 new tests. BM25 on dev: chunk recall@10 0.65, MRR 0.354 (20 questions); answer-bearing recall@10 0.71 on chunk gold, 0.58 on XBRL gold (29 questions). |
| EVL-5 – EVL-10 | Not started | |

Since ING-6, `run.json` records the index build ID (D-ING-14) rather than the chunk-set hash (D-EVL-13), plus an `index` block holding its spec.

Dev set v0 composition:

| Type | Count | Hard case | Count |
| --- | --- | --- | --- |
| lookup | 9 | calculation | 17 |
| cross-year | 11 | fiscal-year | 11 |
| cross-company | 8 | confusable-metric | 9 |
| text | 9 | units-sign | 7 |
| mixed | 7 | restatement | 2 |
| unanswerable | 4 | | |
| false-premise | 2 | | |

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
_2026-12-13 · EVL-1 · revisit_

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

## Review notes for EVL-1 (resolved 2026-12-15)

- dev-032: confirmed. The 2024 10-K states that the Corporate & Investment Bank and Commercial Banking were combined into the Commercial & Investment Bank, effective Q2 2024. That chunk is now gold evidence, since the 2025 10-K only lists three segments.
- dev-037: replaced. The installed-base sentence appeared in both Item 1 and Item 1A, and the question gave the answer away. The new question asks why Greater China sales fell in fiscal 2023, which the filing answers in one chunk.
- dev-039: kept as is; the duplicate ID is handled by D-EVL-8.
- dev-009, dev-013, dev-025, dev-034, dev-043, dev-045: revised in hand review; facts in their notes verified against the filings.
