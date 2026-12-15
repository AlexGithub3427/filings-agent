# FilingsAgent — task shortcuts. Real logic lives in Python; each target is a thin wrapper.
# Usage: make help

SHELL := /bin/bash
.DEFAULT_GOAL := help

# Load .env into every `uv run` if it exists
ENV_FILE := $(if $(wildcard .env),--env-file .env,)
RUN      := uv run $(ENV_FILE)

# Overridable settings, e.g. `make eval-fast CONFIG=configs/ablations/no_reranker.yaml`
CONFIG   ?= configs/baseline.yaml
TICKERS  ?= configs/tickers.txt
YEARS    ?= 4
REPEATS  ?= 3
SPLIT    ?= dev

.PHONY: help setup test lint format ingest index check-dataset eval-fast eval-test ablations api ui serve clean

help: ## Show available commands
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

setup: ## Install dependencies and create .env from the example
	uv sync
	@test -f .env || (cp .env.example .env && echo "Created .env; add your keys")

test: ## Run unit tests
	$(RUN) pytest -q

lint: ## Lint, format check, type check
	$(RUN) ruff check .
	$(RUN) ruff format --check .
	$(RUN) mypy agents retrieval evals

format: ## Auto-format and fix lint issues
	uv run ruff format .
	uv run ruff check --fix .

ingest: ## Download and parse filings (TICKERS=..., YEARS=...)
	$(RUN) python -m ingest.run --tickers $(TICKERS) --years $(YEARS)

index: ## Build BM25, vector and DuckDB indexes
	$(RUN) python -m ingest.index

check-dataset: ## Check dev-set gold evidence against the corpus (FIX=1 re-maps chunk IDs)
	$(RUN) python -m evals.dataset evals/datasets/dev.jsonl $(if $(FIX),--fix,)

eval-fast: ## Evaluate CONFIG on the dev set
	$(RUN) python -m evals.run --split dev --config $(CONFIG)

eval-test: ## Evaluate CONFIG on the held-out test set (checkpoints only)
	@read -r -p "Run the HELD-OUT test set with $(CONFIG)? Only at checkpoints. [y/N] " ans; \
		[[ "$$ans" == "y" ]] || { echo "Cancelled."; exit 1; }
	$(RUN) python -m evals.run --split test --config $(CONFIG) --repeats $(REPEATS)

ablations: ## Run every config in configs/ablations on SPLIT (default dev)
	@for cfg in configs/baseline.yaml configs/ablations/*.yaml; do \
		echo "=== $$cfg ==="; \
		$(RUN) python -m evals.run --split $(SPLIT) --config $$cfg --repeats $(REPEATS) || exit 1; \
	done
	$(RUN) python -m evals.report --split $(SPLIT)

api: ## Start the FastAPI server on :8000
	$(RUN) uvicorn api.main:app --reload --port 8000

ui: ## Start the Streamlit demo on :8501
	$(RUN) streamlit run ui/app.py

serve: ## Start API and UI together (Ctrl-C stops both)
	@trap 'kill 0' EXIT; \
		$(RUN) uvicorn api.main:app --port 8000 & \
		$(RUN) streamlit run ui/app.py & \
		wait

clean: ## Remove caches (keeps data/ and indexes)
	rm -rf .pytest_cache .mypy_cache .ruff_cache
	find . -type d -name __pycache__ -prune -exec rm -rf {} +