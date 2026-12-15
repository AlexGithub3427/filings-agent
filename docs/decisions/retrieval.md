# Retrieval decisions

## Status

Nothing built. `retrieval/search.py` is an empty stub. RET-1 to RET-8 are not started.

## Standing decisions (set at project setup)

### D-RET-1 · Each retrieval stage is added separately and measured
_2026-12-11 · RET-1 to RET-4 · accepted_

**Decision:** Dense baseline, then metadata filters, hybrid BM25 + dense with reciprocal rank fusion, then a cross-encoder reranker (top 50 down to top 10). Each stage gets an on/off flag in `configs/`.
**Why:** RET-4's acceptance criterion is each stage's effect on recall@10 in the ablation table. A stage that doesn't move it gets cut.

### D-RET-2 · Fiscal years resolve through `retrieval/periods.py`
_2026-12-11 · RET-7 · accepted_

**Decision:** Any calendar reference ("2023") is mapped to each company's fiscal year in one module, tested on Apple (September), Microsoft (June) and Walmart (January) year-ends.
**Why:** Fiscal-year mismatches are a tagged hard case (11 of 50 dev questions). The dev-set checker currently has its own period rule (D-EVL-3) and should move to this module once it exists.

### D-RET-3 · Stable typed evidence IDs from every tool
_2026-12-11 · RET-5, RET-6 · accepted_

**Decision:** `chunk:{accession}:{n}`, `table:{id}:{row}`, `xbrl:{ticker}:{concept}:{fy}`. SQL tools are read-only, limited to approved tables and capped on rows.
**Why:** Citations, retrieval metrics (EVL-4) and gold evidence all compare these IDs.

## Open questions

- Embedding model (RET-1). Choosing it fixes the tokenizer and re-numbers chunk IDs (D-ING-10).
- Local BGE reranker or Cohere Rerank (`.env.example` allows either).
