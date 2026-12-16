# Agent decisions

## Status

| Feature | State | Evidence |
| --- | --- | --- |
| AGT-1 · Single-shot RAG baseline | Built (2026-12-15), not yet evaluated | `agents/baseline.py`, `llm/prompts/answer_v1.md`, `configs/baseline.yaml`; 7 tests in `tests/test_baseline.py`. Waiting for API credentials to run `make eval-fast`. |
| AGT-2 – AGT-8 | Not started | `agents/schemas.py` is an empty stub. |

`agents/system.py` holds the eval runner's system interface and the always-abstain floor (D-EVL-10), now run with `configs/abstain.yaml`.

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
