# Ingestion decisions

## Status

| Feature | State | Evidence |
| --- | --- | --- |
| ING-1 · EDGAR fetcher | Done (2026-12-12) | 5 companies × 4 years fetched; a re-run makes zero network calls. 10 tests in `tests/test_fetch.py`. |
| ING-2 · Section parser | Done (2026-12-13) | Required Items (1, 1A, 7, 7A, 8) found in 100/100 filing-Items (20 filings). 18 tests in `tests/test_parse.py`. |
| ING-3 · Structure-aware chunker | Done (2026-12-13) | 4,219 chunks; 3,930 (93%) are 400–800 tokens, none above 800. 13 tests in `tests/test_chunk.py`. |
| ING-4 · Scale corpus | Done (2026-12-18) | 30 companies, 4 sectors, 120 filings (D-ING-16). Required Items found in 600/600 filing-Items after the D-ING-17 parser fixes (was 524/600, 87%). 23,600 chunks indexed: `bm25-67ee72f38cd9`, `dense-e70915e8686a`. Build: fetch 81 s, parse 107 s, chunk 3 s, embed 1,697 s (13.18M tokens, $1.58). A rerun of `make ingest` makes 0 network calls, and a rerun of `make index` sends 0 tokens and keeps both IDs. The original 5 companies' chunks are byte-identical, so dev gold IDs are unchanged. Tests: 2 in `tests/test_fetch.py`, 7 in `tests/test_parse.py`. |
| ING-5 · Table extraction | Not started | |
| ING-6 · Index versioning | Done (2026-12-17) | `make index` writes `data/index/manifest.json` with one build ID per method (`bm25-4bafd3fad7eb`, `dense-f7002a421443`); a rerun keeps both IDs and makes no embedding calls. `run.json` records `index_id` and the index spec (D-ING-14). 11 tests in `tests/test_index_id.py`, 1 in `tests/test_run.py`. |

Current corpus: 30 companies, four most recent 10-Ks each, 120 filings (`configs/tickers.txt`, D-ING-16). Tech: AAPL, MSFT, ORCL, CSCO, NVDA, ADBE, GOOGL, META. Retail: WMT, TGT, TJX, HD, LOW, COST, KR, AMZN. Banks: JPM, BAC, C, GS, MS, PNC. Energy: CVX, XOM, COP, EOG, OXY, PSX, VLO, SLB. On disk: raw 823 MB (10-Ks 638, company facts 135, submissions 51), parsed 58 MB, chunks 68 MB, 23,600 chunks; the embedding cache adds 568 MB in 23,655 files. `DATA_DIR` and `LLM_CACHE_DIR` now point outside the OneDrive-synced repo (a machine setting in `.env`).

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

### D-ING-16 · A 30-company corpus in 4 sectors, chosen for fiscal-year variety, close peers and layout variety
_2026-12-18 · ING-4 · accepted_

**Decision:** 30 companies, four most recent original 10-Ks each (D-ING-4), in 4 sectors rather than ING-4's "3 sectors": tech 8, retail 8, banks 6, energy 8. The 5 original companies stay, since dev gold depends on them, and they already span 4 sectors. Picks favor:
- **Fiscal year-ends** (a tagged hard case, needed by RET-7): May (ORCL), June (MSFT), last Saturday of July (CSCO), Sunday nearest Aug 31 (COST), last Saturday of September (AAPL), Friday nearest Nov 30 (ADBE, whose FY2023 ended Dec 1, 2023), and January/February years named by the year they end in (WMT, NVDA, TJX) or start in (TGT, HD, LOW, KR). TGT and TJX share a calendar but name the same year differently. 52/53-week years: AAPL, CSCO, NVDA, ADBE, COST, TGT, TJX, HD, LOW, KR. Every year-end was checked against `fiscalYearEnd` in the submissions file, and every fiscal year against the parsed filings.
- **Close peers**, so cross-company and confusable-metric questions come naturally: GOOGL/META, ORCL/MSFT, HD/LOW, WMT/TGT/COST/KR, JPM/BAC, GS/MS, CVX/XOM, COP/EOG/OXY, PSX/VLO.
- **Layouts**: back-section filers (JPM, CVX), an index-only cross-reference layout (C) and contents table (MS), Part IV financial statements (ORCL, NVDA, TJX, EOG), and combined Items 1 and 2 (COP, OXY, PSX, VLO). These drove D-ING-17.

Banks get 6, not 8, because a big bank's 10-K is about 3× a tech filing's (JPM is 1,894 chunks). Banks are still 9,168 of the 23,600 chunks (39%). `tickers.txt` lines may now pin a CIK: XOM's ticker maps to ExxonMobil Holdings Corp (CIK 2115436, no 10-Ks yet), so `XOM 34088` keeps the operating company's 10-Ks.

**Why:** RET-2 to RET-4 need distractors to show an effect. EVL-6's held-out set is written against this corpus, so it covers the hard cases the system is meant to handle.

**Eval (distractor effect), dev, one run each:** 5-company runs `20261217T091343Z_rag-bm25_c812e2b` and `20261217T091351Z_rag-dense_c812e2b` against 30-company runs `20261218T102836Z_rag-bm25_dc410e5` (`bm25-67ee72f38cd9`) and `20261218T103027Z_rag-dense_dc410e5` (`dense-e70915e8686a`).

| Metric | BM25 5 → 30 | Dense 5 → 30 |
| --- | --- | --- |
| Chunk answer-bearing recall@10 (n = 20) | 0.708 → 0.708 | 0.95 → 0.95 |
| Chunk ID recall@10 | 0.65 → 0.65 | 0.95 → 0.95 |
| Chunk MRR | 0.354 → 0.324 | 0.606 → 0.606 |
| XBRL answer-bearing recall@10 (n = 29) | 0.585 → 0.688 | 0.891 → 0.891 |
| Accuracy (41 graded) | 0.488 → 0.488 | 0.537 → 0.537 |
| False abstention | 0.25 → 0.205 | 0.068 → 0.068 |
| Cost per run | $1.21 → $1.20 | $1.18 → $1.18 |

Accuracy by tag is unchanged for both methods. Dense is untouched: 42 of 50 top-10 lists are identical. In the other 8, 13 new-company chunks enter (dev-011, 013, 019, 021, 026, 027, 042, 044), and none of them displaces a gold chunk or changes an answer. Questions name their company, and the context header puts the ticker in every embedded chunk (D-ING-11). BM25's IDF changes with the corpus, so all 50 of its lists change. Chunk recall holds, but MRR falls. Gold drops out of the top 10 in one question: dev-034, whose CVX gold chunk was at rank 6 and is displaced by two XOM chunks. Gold rank falls in five more: dev-008 1 → 5 (6 COST, CSCO and META chunks enter), dev-036 2 → 5 (AMZN, GOOGL), dev-044 2 → 3 (XOM), and dev-035 6 → 9 (no new company, IDF only). It rises in dev-029 (none → 8), dev-039 (4 → 2) and dev-042 (2 → 1). BM25's XBRL gain is mostly a matching artifact: value matching credits any chunk that prints the number (D-EVL-17). dev-016 is credited by CSCO and TJX chunks, and dev-015 and 017 by re-ranked chunks of their own companies. dev-016 and dev-022 now answer instead of abstaining, but still wrong, which explains the false-abstention drop. Latencies aren't comparable: the 5-company runs were all cache hits. In the new runs, BM25's p50 is 1.86 s with fresh answer calls, and dense's p50 is 0.009 s, mostly cache hits.

So the bigger corpus barely moves dev retrieval. The dev questions all name one of the 5 original companies, so the distractors mostly come from a different company. These runs are the reference point for RET-2 to RET-4. A stage's effect will show mostly in rank (MRR) for BM25, and on held-out questions about the new companies, where peers are the distractors.

**Rejected:** Dropping to 3 sectors (loses JPM or CVX, whose dev gold is in use). 8 banks (banks would be half the corpus). WFC and USB (their 10-K primary document points Items 7 and 8 to an Exhibit 13 annual report that the fetcher doesn't download, so both Items would fail in every filing). MPC in place of XOM (XOM is CVX's closest peer; the override is one line).
**Consequence:** D-ING-2 stands. The new companies' submissions and company facts are frozen as of 2026-12-18, and the original 5 keep their files, so their 20 filings are unchanged.
**Revisit when:** a held-out question needs a company outside the list, or a frozen companyfacts file lacks a fact a question needs.

### D-ING-17 · Parser handles combined Items, footer page numbers, Part IV statements and index-only filings
_2026-12-18 · ING-4, ING-2 · accepted · extends D-ING-6_

**Decision:** Four rules, each systematic for its filers and applied only where the D-ING-6 parser found nothing:
1. **"Items 1 and 2. Business and Properties"** is a heading for the first Item (COP, OXY, PSX, VLO; also "ITEMS 1. and 2.").
2. **Page numbers inside running footers** ("29 Bank of America", "Bank of America 74") count when bare numbers are found on fewer than half the pages. The footer's text without its number must end at least 3 pages. This lets BAC's Item 7A stub ("See Market Risk Management on page 75") resolve to that page.
3. **An Item 8 stub that cites no resolvable pages** ("See Part IV, Item 15", "pages F-1 through F-38") takes the pages from the first page after it whose top 3 lines hold "Report(s) of Independent Registered Public Accounting Firm", up to the next page that starts an Item heading or reads "Exhibit Index", "Exhibits" or "Signatures", or else the end of the document (ORCL, NVDA, TJX, EOG). Those pages leave Item 15 or 16, which physically held them.
4. **A filing with no Item headings at all** reads its Items from an index in the first 5 pages:
   - A cross-reference index ("7. Management's Discussion … 8–36, 64–120", with ranges continuing on following lines) (C).
   - Otherwise, a contents table where an Item number line ("1A", "II 7") sits between its title and its first page. There an Item runs until the next listed Item starts (MS).

   Each page goes to the Item whose listed range holding it is narrowest, ties to the earlier Item. A page no Item lists is left out. Printed numbers that break ascending order are ignored here (Citi's FY2022 front page reads "321").

**Why:** The first parse of the 120 filings found the required Items in 524/600 filing-Items (87%), below the 95% bar. Every failure was systematic, hitting all 4 filings of a filer:
- C and MS (8 filings): "no Item headings found"
- ORCL, NVDA, TJX, EOG (16): Item 8 missing
- BAC (4): Item 7A missing
- COP, OXY, PSX, VLO (16): Item 1 missing

After the fixes, coverage is 600/600, and the original 20 filings' parsed output and chunks are byte-identical. Each rule only triggers where the old parser failed, which is how existing chunk IDs stay put.

**Rejected:** Replacing C and MS with other banks (they are the closest peers to JPM and GS, and their layouts are what held-out questions should exercise). Letting a page belong to several Items in index-only filings (Citi lists about 140 pages under both 7A and 7/8, so that text would be chunked twice). An ML or LLM section classifier (D-ING-6's reason still holds).
**Known limits:**
- Citi's Item 7A becomes the notes its index cites (interest income, fees, derivatives, fair value), because its risk-management pages (64–120) tie with Item 7 and stay there.
- BAC's 7A is the single page its stub cites, not the whole Market Risk Management section; the rest stays in Item 7.
- EOG's Item 8 starts at the auditor's report, so the page before it (management's responsibility statement) stays in Item 16.
**Revisit when:** a new filer fails one of these rules, or a question's gold evidence sits in a page assigned to the wrong Item.

### D-ING-18 · Correct fiscal years where a filer mis-tags `DocumentFiscalYearFocus`
_2026-12-18 · ING-4 · accepted · refines D-ING-5_

**Decision:** `FISCAL_YEAR_OVERRIDES` in `ingest/parse.py` maps an accession to its fiscal year when the tag contradicts the filing's own text. There are two entries, both Kroger's:
- the 53 weeks ended Feb 3, 2024, tagged 2024, which the text calls "fiscal year 2023";
- the year ended Feb 1, 2025, tagged 2025, which the text treats as fiscal 2024.

Kroger tags its other filings by the start year. `parse_all` also warns when two filings of one company get the same fiscal year.

**Why:** Without the fix, KR had two "FY2025" filings and no FY2023. Fiscal years drive chunk metadata, the context header that is embedded and BM25-indexed, and RET-2's filters. Fiscal-year questions are a tagged hard case. Only the KR chunks' `fiscal_year` and header changed, not chunk IDs.
**Rejected:** Deriving the fiscal year from the period end (impossible, D-ING-5). Leaving the tags (wrong labels in a corpus the held-out set is written against).
**Revisit when:** the duplicate-year warning fires for another filer.

## Open issues

- `data/raw/edgar/companyfacts/CIK0002115436.json` (ExxonMobil Holdings) isn't in the manifest. It was fetched when the ticker map's XOM pointed there; XOM now pins CIK 34088 (D-ING-16). Harmless; delete when convenient.
- Financial tables are still chunked as text. ING-5 moves them to DuckDB.
