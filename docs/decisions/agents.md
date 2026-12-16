# Agent decisions

## Status

Nothing built. `agents/system.py` holds the eval runner's system interface and an always-abstain stub (D-EVL-10). `agents/baseline.py` and `agents/schemas.py` are empty stubs, and `llm/prompts/answer_v1.md` is empty. AGT-1 to AGT-8 are not started.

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
