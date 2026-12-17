# Ingestion decisions

## Status

| Feature | State | Evidence |
| --- | --- | --- |
| ING-1 · EDGAR fetcher | Done (2026-12-12) | 5 companies × 4 years fetched; a re-run makes zero network calls. 10 tests in `tests/test_fetch.py`. |
| ING-2 · Section parser | Done (2026-12-13) | Required Items (1, 1A, 7, 7A, 8) found in 100/100 filing-Items (20 filings). 18 tests in `tests/test_parse.py`. |
| ING-3 · Structure-aware chunker | Done (2026-12-13) | 4,219 chunks; 3,930 (93%) are 400–800 tokens, none above 800. 13 tests in `tests/test_chunk.py`. |
| ING-4 · Scale corpus | Not started | |
| ING-5 · Table extraction | Not started | |
| ING-6 · Index versioning | Done (2026-12-17) | `make index` writes `data/index/manifest.json` with one build ID per method (`bm25-4bafd3fad7eb`, `dense-f7002a421443`); a rerun keeps both IDs and makes no embedding calls. `run.json` records `index_id` and the index spec (D-ING-14). 11 tests in `tests/test_index_id.py`, 1 in `tests/test_run.py`. |

Current corpus: AAPL, MSFT, WMT, JPM, CVX, four most recent 10-Ks each (`configs/tickers.txt`). On disk: raw 165 MB, parsed 11 MB, chunks 13 MB.

## Decisions

### D-ING-1 · Standard library HTTP with an injectable transport
_2026-12-12 · ING-1 · accepted_

**Decision:** Fetch with `urllib` behind a `Transport` callable `(url, headers) -> bytes`; tests inject a fake transport.
**Why:** No new dependency, and tests need no network or mocking library.
**Rejected:** `requests`/`httpx` (a dependency for one GET call); `edgartools`-style libraries (hide the cache and rate limiting we must control).
**Revisit when:** we need concurrency or HTTP/2.

### D-ING-2 · URL-keyed on-disk cache; a cached URL is never re-requested
_2026-12-12 · ING-1 · accepted_

**Decision:** Every response is written to `$DATA_DIR/raw/edgar/...` at a path derived from the URL, atomically (temp file, then rename). If the file exists, no request is made.
**Why:** CLAUDE.md requires never re-downloading cached data; atomic writes mean an interrupted run never leaves a truncated file that would be treated as cached.
**Rejected:** HTTP conditional requests / TTLs (10-Ks are immutable; company facts can go stale, see below).
**Consequence:** `companyfacts` and `submissions` JSON are frozen at first fetch. New filings require deleting those files by hand.
**Revisit when:** ING-4 adds companies, or a newer 10-K needs to be picked up.

### D-ING-3 · Rate limit below EDGAR's cap, with bounded retries
_2026-12-12 · ING-1 · accepted_

**Decision:** Request starts are spaced `1/max_rps` apart, default 8 rps (`EDGAR_MAX_RPS`), and values ≥ 10 are refused. Status 429/5xx retries up to 3 attempts with exponential backoff. `SEC_USER_AGENT` is sent on every request.
**Why:** EDGAR allows 10 rps and blocks clients that exceed it; the margin absorbs clock jitter.

### D-ING-4 · Original 10-Ks only, most recent N per company
_2026-12-12 · ING-1 · accepted_

**Decision:** Select `form == "10-K"` from the submissions index (amendments `10-K/A` excluded), sorted by filing date, newest `--years` kept. Older submission pages are read only when `recent` holds too few 10-Ks (needed for frequent filers such as JPM).
**Why:** Amendments are often partial (e.g. only Part III) and would duplicate or replace Items unpredictably.
**Revisit when:** a dev/test question depends on a 10-K/A restatement.

### D-ING-5 · Fiscal year from `dei:DocumentFiscalYearFocus`
_2026-12-13 · ING-2 · accepted_

**Decision:** A filing's `fiscal_year` comes from its inline XBRL `DocumentFiscalYearFocus` tag, falling back to the report date's year with a warning.
**Why:** Fiscal-year naming can't be derived from the period end: Walmart calls the year ending January 2025 "fiscal 2025", Target calls a year ending February 2024 "fiscal 2023". All 20 current filings have the tag.
**Consequence:** Corpus years differ by company: AAPL/MSFT/WMT FY2023–2026, JPM/CVX FY2022–2025.

### D-ING-6 · Split by Items with page-cited cross-references resolved
_2026-12-13 · ING-2 · accepted_

**Decision:** Parse HTML into page-aware lines, locate Item headings (skipping table-of-contents entries and running headers), then resolve Items that are one-line pointers ("appears on pages 52–167") to the pages they cite, or via a later contents page when no pages are cited (CVX). Resolved pages are removed from whichever Item physically contained them.
**Why:** JPM and CVX put MD&A and the financial statements in a back section; splitting by position alone assigned Items 7 and 8 nearly empty bodies and dumped their text into the wrong Item.
**Rejected:** Positional split only (fails on JPM and CVX); an ML or LLM section classifier (cost and non-determinism for a structural problem).
**Revisit when:** ING-4's new filers drop Item coverage below 95%.

### D-ING-7 · Parse failures are logged, not fatal
_2026-12-13 · ING-2 · accepted_

**Decision:** A filing with no Items raises `ParseError`; `parse_all` logs it and continues. Missing required Items are recorded in `ParsedFiling.missing_items`.
**Why:** The ING-2 acceptance criterion; one odd filing shouldn't block a corpus build.

### D-ING-8 · Sub-headings from HTML emphasis
_2026-12-13 · ING-2/ING-3 · accepted_

**Decision:** A line wholly in one emphasized style (bold, italic or underline) outside a table is a sub-heading. Styles are ranked for nesting by font size, then by first appearance within the Item. These are skipped: lines repeated 3 or more times in the filing (running headers), lines over 300 characters, italic sentences, "(in millions …)" captions and lines with no letters.
**Why:** 10-Ks have no semantic heading tags; emphasis is the only consistent signal. Filers rank same-size styles differently (bold over italic at Apple, underlined capitals over bold at Microsoft), so there is no fixed style order. Sub-headings feed each chunk's `section_path`.

### D-ING-9 · 400–800-token chunks that never cross an Item
_2026-12-13 · ING-3 · accepted_

**Decision:** Pack lines into chunks of at most 800 tokens. Once a chunk holds 400 tokens it ends at the next sub-heading. An over-long line is split at sentences, then at words. A short trailing chunk merges into the previous one when it fits.
**Why:** Keeps a sub-section's argument together while bounding chunk size for the embedder and reranker. Only an Item's last chunk can fall below 400 tokens (289 of 4,219 chunks).
**Rejected:** Fixed-size sliding windows (split sub-sections and tables mid-way); one chunk per sub-section (unbounded size, and many tiny chunks from one-line sections).

### D-ING-10 · Token counts estimated at 4 characters per token
_2026-12-13 · ING-3 · superseded by D-ING-13_

**Decision:** `count_tokens = ceil(len(text) / 4)`.
**Why:** No embedding model is chosen yet, so there's no tokenizer to match.
**Revisit when:** RET-1 picks an embedder. Swapping in its tokenizer will re-number chunk IDs (see D-EVL-2); run `make check-dataset FIX=1` after re-chunking.

### D-ING-11 · Context header and full metadata on every chunk
_2026-12-13 · ING-3 · accepted_

**Decision:** Each chunk carries ticker, CIK, accession, fiscal_year, filing and report dates, item and section_path, plus a header `"{TICKER} 10-K FY{year} | {section path}"` to prepend at embedding time. The header is not part of `text`.
**Why:** Metadata filters (RET-2) need these fields. The header lets an isolated chunk say which company and year it describes. Keeping it out of `text` keeps quotes and offsets faithful to the filing.

### D-ING-12 · Positional chunk IDs
_2026-12-13 · ING-3 · accepted_

**Decision:** `chunk:{accession}:{n}`, with n counting from 0 through the filing.
**Why:** Stable and readable for a fixed chunker config, and matches the evidence-ID convention in CLAUDE.md.
**Consequence:** IDs shift whenever chunking changes; gold evidence carries quotes to survive that (D-EVL-2).

### D-ING-13 · Keep the 4-characters-per-token estimate after choosing Voyage; no re-chunk
_2026-12-17 · ING-3, RET-1 · accepted · supersedes D-ING-10_

**Decision:** `count_tokens` stays `ceil(len(text) / 4)`. Chunks are not rebuilt with Voyage's tokenizer, so chunk IDs and dev gold evidence are unchanged.
**Why:** RET-1 chose `voyage-finance-2` (D-RET-5). Its context is 32k tokens, so the 400–800 size limit is about retrieval granularity, not about fitting the embedder. Voyage counted 3,031,200 tokens for the 4,219 chunks (header + text), against 2,730,422 estimated: an 11% undercount, so the largest chunk is about 900 real tokens. Re-chunking would re-number every chunk ID (D-ING-12) to move chunk sizes by about 10%.
**Revisit when:** an embedder or reranker with a context near 1k tokens is used (a 512-token cross-encoder in RET-4 would truncate chunks).

### D-ING-14 · Index build IDs: one per retrieval method, `{method}-{12 hex}` over chunks, code version and method parameters
_2026-12-17 · ING-6 · accepted · supersedes D-EVL-13 (its index ID; D-EVL-18 restates its held-out path)_

**Decision:** Each retrieval index has a build ID, `{method}-{12 hex}`, such as `bm25-4bafd3fad7eb` or `dense-f7002a421443`. The hex is a SHA-256 over the canonical JSON of the index spec:
- `chunks`: the D-EVL-13 chunk-set hash, narrowed to the `*.jsonl` files `load_chunks` reads, so a stray file such as OneDrive's `desktop.ini` can't change it. On the current corpus it is unchanged (`bd65ed107cd7`).
- `retrieval_version`: `RETRIEVAL_VERSION` in `retrieval/search.py`, a constant bumped by hand
- `method`
- for BM25, `params` `{k1, b}`; for dense, `embed_model`

`top_k` is a query-time setting and stays out of the spec, since `run.json` already records it in the config. `make index` (`ingest/index.py`) writes `$DATA_DIR/index/manifest.json`, keyed by build ID. Each entry holds its spec, created time and chunk count, plus build seconds for BM25, and tokens, cost and build seconds for dense. An ID already in the manifest keeps its first entry. BM25 is written to the manifest before the dense embed, so a failed embed (no Voyage key, the spend cap) still records BM25. The runner recomputes the ID from the current chunks and config, rather than reading it from the manifest. It records `index_id` and an `index` block (the spec, plus `in_manifest`) in `run.json`. Systems that retrieve nothing (the abstain floor) record null for both. Code is in `retrieval/index_id.py`.

**Why:** The D-EVL-13 hash gave the same ID to runs on the same chunks with different embedding models, tokenizers or BM25 parameters. Making the ID per method means re-embedding with a second model leaves BM25 runs' IDs alone. A hand-bumped version changes only when behavior does. Tests pin `tokenize`, `document_text`, BM25 scores and Dense rankings (with a deterministic fake embedder, so normalization and input types are covered) on fixture chunks. A behavior change in `retrieval/search.py` without a bump then fails `make test`. Changes to the embedding request in `llm/client.py` (truncation, dimensions) are not pinned there; the comment on `RETRIEVAL_VERSION` says they need a bump too. The method prefix keeps new IDs apart from the bare 12-hex chunk hashes in older results, and the `chunks` field lets a new run be lined up with old ones.

**Eval:** behavior is unchanged. Clean dev runs `20261217T091343Z_rag-bm25_c812e2b` (`bm25-4bafd3fad7eb`) and `20261217T091351Z_rag-dense_c812e2b` (`dense-f7002a421443`) match `20261217T083228Z_rag-bm25_9306b68` and `20261217T083006Z_rag-dense_9306b68` on every metric except latency, which is near zero because answers came from the LLM cache. Per-question correctness and retrieved IDs match too. Both new runs are on chunk set `bd65ed107cd7`, the same index ID the old runs recorded. The first `make index` recorded 0 tokens and $0 for the dense build, since RET-1 had already cached every vector. A rerun printed `unchanged` for both IDs and made no embedding calls.

**Rejected:** One ID for the whole build (a new embedding model would re-label BM25 runs). Hashing the retrieval source code (comments and formatting would change the ID, and it misses changes from dependencies). Trusting the manifest's ID (it can be stale if chunks change after `make index`). Rewriting old results to the new IDs (hard rule; old `index_id` equals the new `index.chunks`).

**Known limits:** Dense vectors live in the LLM cache (D-RET-5), not under `data/index`. So the manifest cannot promise they are still cached: after the cache is cleared, a run re-embeds the corpus and pays for it, but still under the same, correct ID.

**Revisit when:** a packed vector matrix or ANN index is built (D-RET-5). Its file hash or parameters then join the dense spec. Also when k1 and b, or new stages (RET-2 to RET-4), become config values: add them to the spec.

### D-ING-15 · A config whose index is not in the manifest warns; it does not stop the run
_2026-12-17 · ING-6 · accepted_

**Decision:** If the recomputed build ID is missing from the manifest (no `make index`, chunks changed since the build, or a dense model never built), the runner prints a warning, records `index.in_manifest: false`, and runs.

**Why:** The recorded ID is computed from the real inputs, so the run is still labelled correctly. An unbuilt dense index only means embedding at startup, and that cost counts toward the spend cap, which stops the run when it's hit (D-EVL-14). Refusing would stop runs that are valid, and D-EVL-14 stops a run only for errors that would hit every question.

**Rejected:** Refusing to run (blocks BM25 runs, which need no build). Running `make index` automatically from the runner (hides a corpus-wide embedding cost inside an eval).

## Open issues

- `data/raw/edgar/companyfacts/CIK0002115436.json` (ExxonMobil Holdings) isn't in the manifest, left over from an earlier ticker list. Harmless; delete when convenient.
- Financial tables are still chunked as text. ING-5 moves them to DuckDB.
