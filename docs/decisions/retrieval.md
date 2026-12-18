# Retrieval decisions

## Status

`retrieval/search.py` has two first-stage retrievers, chosen by `retrieval.method`:

| Stage | State | Evidence |
| --- | --- | --- |
| BM25 (with AGT-1) | Built (2026-12-15) | Header + text (D-RET-4), built in memory in about 1 s for 4,219 chunks. Dev: chunk answer-bearing recall@10 0.708, ID recall@10 0.65, MRR 0.354 (D-EVL-15 to D-EVL-17). |
| RET-1 · Dense search | Done (2026-12-17) | Voyage finance-2 over header + text (D-RET-5), `configs/ablations/dense.yaml`. Dev: chunk answer-bearing recall@10 0.95, ID recall@10 0.95, MRR 0.606; accuracy 0.537 vs 0.488. The shared RET-1 to RET-4 criterion (effect in the ablation table) is a group check once RET-4 and EVL-8 exist; the config is in `configs/ablations/` so `make ablations` includes it. |
| RET-2 to RET-8 | Not started | |

Reference point for RET-2 to RET-4 since ING-4 (30 companies, 23,600 chunks, D-ING-16): `20261218T102836Z_rag-bm25_dc410e5` (`bm25-67ee72f38cd9`) has chunk answer-bearing recall@10 0.708, ID recall@10 0.65 and MRR 0.324. `20261218T103027Z_rag-dense_dc410e5` (`dense-e70915e8686a`) has 0.95, 0.95 and 0.606. At start-up, BM25 builds in 5.4 s and dense loads in 15.9 s (D-RET-6).

`configs/baseline.yaml` stays on BM25 so AGT-1's recorded results stay comparable; RET-3 (hybrid) decides the default retriever. Tests: `tests/test_search.py` (7), plus embedding tests in `tests/test_llm_client.py` and `tests/test_baseline.py`.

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

### D-RET-5 · Dense search: Voyage finance-2 over header + text, vectors kept in the client's embedding cache
_2026-12-17 · RET-1 · accepted_

**Decision:** `retrieval.method: dense` embeds each chunk's header + text (the same text BM25 indexes, D-RET-4) with `voyage-finance-2` as a `document`, embeds the question as a `query`, and ranks all chunks by cosine similarity (exact search with numpy, no ANN index). The model is a config value, `models.embed`, so the runner records it. Embedding calls go through `LLMClient.embed` (batches of 64, SDK retries, `truncation=False`, cost toward the spend cap, a Langfuse `embedding` observation). It caches one vector per (model, input type, text) under `LLM_CACHE_DIR/embed/`. That cache *is* the stored index: `make index` (`ingest/index.py`) embeds every chunk once, and the system loads vectors from the cache at start. Changed chunk text gets a new key, so stored vectors can never go stale, and no separate index file or build ID is needed until ING-6. Chunks are not re-chunked with Voyage's tokenizer (D-ING-13), so chunk IDs and dev gold are unchanged.
**Why:** On dev, against BM25 at the same commit (`20261217T083228Z_rag-bm25_9306b68` vs `20261217T083006Z_rag-dense_9306b68`, one run each):

| Metric | BM25 | Dense | Δ |
| --- | --- | --- | --- |
| Chunk answer-bearing recall@10 (decides, D-EVL-17) | 0.708 | 0.95 | +0.24 |
| Chunk ID recall@10 (n = 20) | 0.65 | 0.95 | +0.30 |
| Chunk MRR | 0.354 | 0.606 | +0.25 |
| XBRL answer-bearing recall@10 (n = 29) | 0.585 | 0.891 | +0.31 |
| Accuracy (41 graded) | 0.488 | 0.537 | +2 questions |
| Numeric within 1% | 0.40 | 0.457 | |
| False abstention | 0.25 | 0.068 | |
| Cost per run | $1.21 | $1.18 | |

ID and answer-bearing recall move the same way, so dense isn't ranking copies over gold (D-EVL-17's check). The one chunk-gold miss is dev-012 (stock-split sentence, gold chunk 64 of JPM's 2024 10-K). Per question, there are no regressions. dev-010 and dev-019 (cross-year) flip to correct. Seven questions that BM25 abstained on now get an answer, but a wrong one: dev-006, 016, 020, 021, 022, 023, 027, all but one tagged calculation and four of them cross-company. Better retrieval turns "not found" into failed arithmetic, which is AGT-3's job (calculator), not retrieval's. By tag, cross-year rises 0.18 → 0.36 and calculation 0 → 0.06; every other tag is unchanged. With n = 20 chunk-gold questions, +0.24 is worth about 5 questions. Retrieval is deterministic, so the uncertainty comes from the small sample, not from run-to-run variation. The accuracy gain (2 of 41) is within noise.
Cost and latency: embedding the corpus once took 3.03M tokens, $0.36 and 606 s, rate-limited. A query embedding costs about $0.000003 and is not added to per-question cost. Dense adds about 0.13 s per question (one Voyage call) and 2.8 s at start to read 4,219 cached vectors. The run's p50 latency of 2.1 s is mostly the answer call. The BM25 run's 0.015 s p50 means every answer came from the LLM cache, so the two latencies are not comparable.
**Rejected:** Local BGE through fastembed (truncates at 512 tokens, so the tail of long chunks would be lost unless we re-chunk and re-number chunk IDs). OpenAI text-embedding-3-small (general-purpose, 8k context). A separate `.npy` index file (a second copy of the same vectors that can go stale). An ANN index (one matrix product over 4k × 1024 vectors is small next to the 0.13 s Voyage call; reconsider at ING-4's ~30k chunks).
**Revisit when:** ING-4 grows the corpus about 7× (start-up then reads about 30k cache files; a packed matrix file may be worth it). Also if RET-3's fusion shows BM25 adds nothing over dense.

### D-RET-6 · Keep loading dense vectors from the embedding cache at 23,600 chunks; no packed matrix or ANN index yet
_2026-12-18 · RET-1, ING-4 · accepted · revisits D-RET-5_

**Decision:** D-RET-5 is unchanged: vectors still load from the per-text cache files at start, with exact numpy search.
**Why:** Measured outside OneDrive, three runs each, $0 spent:
- 4,219 chunks: 3.3 s. The 2.8 s recorded in D-RET-5 was measured differently, so 3.3 s is the like-for-like baseline.
- 23,600 chunks: 15.9 s, roughly linear in chunk count.
- A profile of the 16.4 s: 9.6 s is JSON-decoding the vectors, about 3 s is opening and statting 23.6k files, and 0.7 s is building the matrix.

The cost is paid once per process. A dev eval run makes 50 answer calls of about 2 s each, so 16 s is a small share, and `make index` and runs stay correct with no second copy of the vectors to keep in sync. A query is one 23,600 × 1,024 matrix product, small next to the 0.13 s Voyage call, so an ANN index isn't needed. BM25's in-memory build (D-RET-4) also grew, from 1.0 s to 5.4 s.
**Rejected for now:** A packed float32 matrix (`.npy`) next to the manifest. It would load in well under a second, but it is a second copy of the vectors that can go stale, and its hash would have to join the dense build ID (D-ING-14).
**Revisit when:** start-up is paid often enough to matter. That means EVL-8's ablation runner (every config × 3 repeats starts the system each time), `make serve` restarts during the demo, or the corpus grows again. Build the packed matrix then, keyed by the dense build ID.

## Open questions

- Local BGE reranker or Cohere Rerank (`.env.example` allows either).
