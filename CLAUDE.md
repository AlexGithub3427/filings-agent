# CLAUDE.md

Guidance for Claude when working in this repository.

## What this project is

FilingsAgent answers multi-hop questions over SEC 10-K filings with cited, verifiable answers. It's a portfolio project for AI engineering roles. **Measured improvements are the deliverable.** Every change to retrieval, prompts or agents must be justified by eval numbers, not by intuition.

See `README.md` for the architecture and `FEATURES.md` for the feature checklist and current status. Design decisions and their reasons are in `docs/decisions/`, one file per feature category.

## Core principles

1. **Simplest thing first.** Default to the single agent. Never add an agent role (planner, workers, verifier, router) unless an experiment justifies it, and every role must be switchable off in config.
2. **Evals gate everything.** After any change to `retrieval/`, `agents/`, `llm/prompts/` or `ingest/` that can affect behavior (not comment-only or formatting edits), run `make eval-fast` and report the before/after numbers in your summary.
3. **No arithmetic in the model.** All calculations go through the Python calculator tool.
4. **Cite or abstain.** Every factual claim in an answer carries evidence IDs. If the evidence isn't found, the system abstains.
5. **Results over infrastructure.** Don't build dashboards, custom front ends or deploy tooling unless the current `FEATURES.md` item asks for it.

## Hard rules

- **Never read, open, search or print anything under `$HELDOUT_DIR`**, and never copy held-out questions into the repo, prompts or few-shot examples. Only `make eval-test` touches it, and only when the user asks.
- Never tune prompts or parameters against test-set results.
- Don't hand-edit `evals/results/`. Results are written only by the eval runner.
- Don't add dependencies without asking. Add them with `uv add` and say why.
- All model calls go through `llm/client.py`, never directly through an SDK, so that caching, cost tracking and tracing work.
- EDGAR requests must send `SEC_USER_AGENT` and stay under 10 requests per second. Cache raw downloads in `data/raw/` and never re-download what's cached.
- Never commit `.env`, `data/` or index files.

## Commands

```bash
uv sync                       # install
make test                     # unit tests (pytest)
make lint                     # ruff check + ruff format --check + mypy
make ingest                   # fetch + parse filings into data/
make index                    # build BM25, vector, DuckDB indexes
make eval-fast                # dev set, default config
make eval-fast CONFIG=configs/ablations/dense.yaml
make eval-test                # held-out set: only when the user asks
make serve                    # FastAPI + Streamlit locally
```

## Code conventions

- Python 3.13, type hints everywhere, `ruff` for lint and format, `mypy` in strict mode on `agents/`, `retrieval/` and `evals/`.
- Agent inputs and outputs are Pydantic models in `agents/schemas.py`. Validate every model output and allow one repair retry.
- Prompts live in `llm/prompts/` as versioned files (`planner_v3.md`). Never edit a prompt that a recorded result depends on: create a new version.
- System variants are YAML in `configs/`. A new component means a new config flag, not a code fork.
- Tools return typed results with stable evidence IDs (`chunk:{filing}:{n}`, `table:{id}:{row}`, `xbrl:{ticker}:{concept}:{fy}`).
- SQL tools are read-only, limited to approved tables, and capped on rows.
- Keep functions small and testable. Parsers, graders and tools need unit tests with fixtures from real filings under `tests/fixtures/`.

## Domain gotchas

- Fiscal years differ by company, so never assume "2023" means the calendar year. RET-7 will add `retrieval/periods.py`; once it exists, resolve every calendar reference through it.
- Filing tables state their units ("in millions", "in thousands"), and parentheses mean negative. Normalize at ingestion.
- Easy-to-confuse metric pairs: operating vs net income, total vs segment revenue, GAAP vs non-GAAP, basic vs diluted EPS.
- Later 10-Ks can restate earlier years. Store the filing year with every value.

## Workflow for a task

1. Pick the next unchecked item in `FEATURES.md` (or the one the user names) and read its acceptance criteria.
2. Read the item's decision file in `docs/decisions/` (ingestion, retrieval, agents, evaluation, observability, demo, writeup). Follow its accepted decisions; if the task conflicts with one, raise it before coding.
3. Make a short plan, then implement it with tests.
4. Run `make test`, `make lint` and, if behavior changed, `make eval-fast`.
5. Record each design decision you made in that file (format in `docs/decisions/README.md`), with eval numbers when behavior changed, and update its status table. Supersede, don't edit, an accepted decision.
6. Summarize: what changed, the eval delta (accuracy, recall@10, cost, latency) and any regressions by question tag.
7. Tick the item in `FEATURES.md` only when its acceptance criteria are met and its decision file is updated.

## Behavioral guidelines

Guidelines to reduce common LLM coding mistakes. Where they overlap with the project rules above, the project rules win.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

### 1. Think before coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly.
- If multiple interpretations would change what gets built, present them and ask - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- Ask before starting when the answer would change what gets built, the acceptance criteria are ambiguous, or the choice is hard to undo (schemas, evidence ID formats, eval dataset format, new dependencies).
- For small, reversible choices, pick one, state the assumption in your summary, and continue.

### 2. Simplicity first

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested. **Exception:** every component you add (retriever stage, agent role, verifier) gets an on/off flag in `configs/`, because ablations need it.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

### 3. Surgical changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

### 4. Goal-driven execution

Turn each task into checks you can verify: the item's "Done when" criteria in FEATURES.md, a unit test, or an eval delta. For multi-step tasks, state the plan as `step → verify: check` before coding, and loop until every check passes.

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.