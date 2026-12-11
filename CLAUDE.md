# CLAUDE.md

Guidance for Claude when working in this repository.

## What this project is

FilingsAgent answers multi-hop questions over SEC 10-K filings with cited, verifiable answers. It's a portfolio project for AI engineering roles. **Measured improvements are the deliverable.** Every change to retrieval, prompts or agents must be justified by eval numbers, not by intuition.

See `README.md` for the architecture and `FEATURES.md` for the feature checklist and current status.

## Core principles

1. **Simplest thing first.** Default to the single agent. Never add an agent role (planner, workers, verifier, router) unless an experiment justifies it, and every role must be switchable off in config.
2. **Evals gate everything.** After any change to `retrieval/`, `agents/`, `llm/prompts/` or `ingest/`, run `make eval-fast` and report the before/after numbers in your summary.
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
make eval-fast CONFIG=configs/ablations/no_reranker.yaml
make eval-test                # held-out set: only when the user asks
make serve                    # FastAPI + Streamlit locally
```

## Code conventions

- Python 3.12, type hints everywhere, `ruff` for lint and format, `mypy` in strict mode on `agents/`, `retrieval/` and `evals/`.
- Agent inputs and outputs are Pydantic models in `agents/schemas.py`. Validate every model output and allow one repair retry.
- Prompts live in `llm/prompts/` as versioned files (`planner_v3.md`). Never edit a prompt that a recorded result depends on: create a new version.
- System variants are YAML in `configs/`. A new component means a new config flag, not a code fork.
- Tools return typed results with stable evidence IDs (`chunk:{filing}:{n}`, `table:{id}:{row}`, `xbrl:{ticker}:{concept}:{fy}`).
- SQL tools are read-only, limited to approved tables, and capped on rows.
- Keep functions small and testable. Parsers, graders and tools need unit tests with fixtures from real filings under `tests/fixtures/`.

## Domain gotchas

- Fiscal years differ by company. Always resolve "2023" through `retrieval/periods.py`.
- Filing tables state their units ("in millions", "in thousands"), and parentheses mean negative. Normalize at ingestion.
- Easy-to-confuse metric pairs: operating vs net income, total vs segment revenue, GAAP vs non-GAAP, basic vs diluted EPS.
- Later 10-Ks can restate earlier years. Store the filing year with every value.

## Workflow for a task

1. Pick the next unchecked item in `FEATURES.md` (or the one the user names) and read its acceptance criteria.
2. Make a short plan, then implement it with tests.
3. Run `make test`, `make lint` and, if behavior changed, `make eval-fast`.
4. Summarize: what changed, the eval delta (accuracy, recall@10, cost, latency) and any regressions by question tag.
5. Tick the item in `FEATURES.md` only when its acceptance criteria are met.