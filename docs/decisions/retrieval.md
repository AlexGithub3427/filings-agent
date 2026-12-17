# Retrieval decisions

## Status

`retrieval/search.py` has BM25 over chunk header + text (D-RET-4), built in memory in about 1 s for 4,219 chunks; 6 tests in `tests/test_search.py`. It is AGT-1's retriever. Measured by EVL-4 on dev: chunk recall@10 0.65, MRR 0.354 over the 20 questions with chunk gold (D-EVL-15). Answer-bearing recall@10, which counts top-10 chunks that hold the gold figure or quote, is 0.71 on chunk gold and 0.58 on XBRL gold (D-EVL-16). RET-1 to RET-4 are judged on chunk answer-bearing recall@10, with ID recall and MRR as checks (D-EVL-17). RET-1 to RET-8 are not started.

## Standing decisions (set at project setup)

### D-RET-1 · Each retrieval stage is added separately and measured
_2026-12-11 · RET-1 to RET-4 · superseded by D-RET-4_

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

### D-RET-4 · BM25 is the first retrieval stage; dense search is added and measured after it
_2026-12-15 · AGT-1, RET-1 to RET-4 · accepted · supersedes D-RET-1_

**Decision:** Stages in order: BM25 (built with AGT-1), dense search (RET-1), metadata filters (RET-2), BM25 + dense fused with reciprocal rank fusion (RET-3), then a cross-encoder reranker, top 50 down to top 10 (RET-4). Each stage is a config value or flag (`retrieval.method`, ...), and each must show its effect on recall@10. BM25 indexes `header + text`, so the ticker and fiscal year in the context header (D-ING-11) are searchable; tokens are lowercased letters and digits, with thousands separators dropped. k1 = 1.5, b = 0.75, not tuned. The index is built in memory at system start (about 1 s), not by `make index`.
**Why:** AGT-1 needs a retriever now, and dense search first needs an embedding model, an open question that also re-numbers chunk IDs (D-ING-10). BM25 needs no dependency and no choice that is hard to undo. A spot check before any tuning: 13 of the 20 dev questions with chunk gold evidence have at least one gold chunk in BM25's top 10 (EVL-4 will measure this properly).
**Rejected:** Dense first with Voyage (new dependency, API key and embedding cost before there is a baseline); dense first with a local BGE model (pulls in torch).
**Revisit when:** RET-1 picks an embedder. Then `make index` should persist both indexes, and ING-6 gives them a build ID.

## Open questions

- Embedding model (RET-1). Choosing it fixes the tokenizer and re-numbers chunk IDs (D-ING-10).
- Local BGE reranker or Cohere Rerank (`.env.example` allows either).
