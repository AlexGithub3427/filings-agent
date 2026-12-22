# FilingsAgent

Agentic RAG over SEC 10-K filings that answers multi-hop financial questions with cited, verifiable answers, and measures what each component actually contributes.

> **Status:** Week 0. Project scaffolding. No results yet.

## Why this project

Simple RAG breaks on real financial questions like *"How did Apple's and Microsoft's R&D as a share of revenue change from FY2021 to FY2024?"*. Questions like this need:

- facts from several filings, companies and fiscal years
- exact figures from tables, with units and signs handled correctly
- arithmetic that the model shouldn't do in its head
- awareness that fiscal years differ (Apple ends in September, Microsoft in June)
- abstaining when the filings simply don't say

FilingsAgent starts from the simplest system that could work and adds complexity only where the evals show it helps. The point of the project is the measured gains in accuracy, reliability and cost. The number of agents is not the point.

## Results

_To be filled in from `evals/results/`. Every number comes from the frozen held-out test set and is the mean of 3 runs._

| System | Accuracy | Numeric within 1% | Citation precision | Abstention | Cost / query | p50 latency |
| --- | --- | --- | --- | --- | --- | --- |
| Single-shot RAG | – | – | – | – | – | – |
| Single agent + tools | – | – | – | – | – | – |
| + planner and parallel workers | – | – | – | – | – | – |
| + verifier | – | – | – | – | – | – |

The ablation table and failure analysis go in [`docs/writeup.md`](docs/writeup.md).

## How it works

```mermaid
flowchart LR
  Q[Question] --> A[Agent]
  A -->|tools| T[search_text / find_tables / query_table / get_fact / list_filings]
  T --> I[(Text chunks: BM25 + vectors)]
  T --> S[(Financial tables: DuckDB)]
  T --> X[(XBRL facts: DuckDB)]
  A --> C[Python calculator]
  A --> V{Verifier}
  V -->|pass| R[Cited answer or abstain]
  V -->|fail, max 2| A
```

- **Ingestion:** EDGAR 10-Ks are split by Item. Tables are parsed into DuckDB instead of being chunked as text. Text chunks get context headers and metadata (ticker, fiscal year, Item).
- **Retrieval:** metadata filters, then hybrid BM25 + dense search, merged with reciprocal rank fusion and reranked with a cross-encoder. XBRL facts handle standard metrics.
- **Agent:** one tool-using agent by default. A planner with parallel workers, a verifier and a router are separate configs, each kept only if it improves the evals.
- **Math:** all arithmetic runs as deterministic Python, never in the model.

## Evaluation

About 200 questions, split into a dev set (78 questions in v1, `docs/decisions/evaluation.md` D-EVL-20) and a 140-question held-out test set.

| Type | Share | Graded by |
| --- | --- | --- |
| Templated from XBRL | ≤ 30% | Exact numeric check |
| Hand-written multi-hop (cross-company, cross-year, text + table) | ~50% | Numeric check or calibrated LLM judge |
| Unanswerable / false premise | ~15% | Abstention check |

Every question is tagged with its hard cases (confusable metrics, fiscal-year traps, units and signs, restatements), and accuracy is reported per tag. The held-out set is stored outside this repo and is run only at checkpoints. The LLM judge is calibrated against 50 hand-graded answers.

## Quickstart

```bash
# requirements: Python 3.13, uv, make
uv sync
cp .env.example .env          # add API keys and SEC_USER_AGENT
make ingest                   # download and parse filings (30 companies, configs/tickers.txt)
make index                    # build BM25, vector, and DuckDB indexes
make eval-fast                # dev set, ~10 min
make serve                    # API + Streamlit demo on localhost
```

Environment variables:

| Variable | Purpose |
| --- | --- |
| `ANTHROPIC_API_KEY` | Model calls |
| `SEC_USER_AGENT` | Required by EDGAR, e.g. `Jane Doe jane@example.com` |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | Tracing |
| `HELDOUT_DIR` | Path to the held-out test set (outside the repo) |

## Repository layout

```
ingest/      fetch, parse, tables, chunk, index
retrieval/   hybrid search + rerank, table SQL tool, XBRL facts
agents/      agent loop, planner, workers, verifier, schemas
llm/         model client (retries, caching, cost, tracing), versioned prompts
evals/       dev dataset, question generators, graders, judge, runner, results
api/         FastAPI service
ui/          Streamlit demo
configs/     one YAML per system variant and ablation
docs/        architecture, write-up, figures, decisions/ (design decision log per feature area)
tests/       unit tests
```

## Roadmap

| Week | Focus | Gate |
| --- | --- | --- |
| 1 | Dataset + single-shot RAG baseline on 5 companies | Baseline recorded |
| 2 | Hybrid retrieval, filters, reranking; grow to 30 companies | |
| 3 | XBRL tool, tables to SQL, Python calculations | Test set frozen |
| 4 | Single agent; add planner + workers only where it fails | Single vs multi compared |
| 5 | Verifier, abstention, ablations, first test run | Ablations done |
| 6 | Demo (capped at 3 days) | |
| 7 | Final held-out eval, failure analysis, write-up | |

The full feature checklist is in [`FEATURES.md`](FEATURES.md).

## Data and disclaimer

Filings come from SEC EDGAR, a public source, and are fetched with a declared User-Agent within EDGAR's rate limits. This is a research project, not investment advice.