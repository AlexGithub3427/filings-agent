"""Index build: ``python -m ingest.index [--model voyage-finance-2]``.

BM25 is built in memory at system start (D-RET-4); this step only times one build
and records it. Dense vectors (RET-1) live in the LLM client's embedding cache,
keyed by model and chunk text, so this step embeds every chunk once and a rerun or
an unchanged chunk makes no call.

Each index gets a build ID (ING-6, ``retrieval/index_id.py``), recorded in
``$DATA_DIR/index/manifest.json``. An ID already in the manifest keeps its first
entry, so a rerun does not overwrite the original build's cost with $0.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from llm.client import LLMClient
from retrieval.index_id import (
    build_id,
    chunk_set_hash,
    index_spec,
    load_manifest,
    manifest_path,
)
from retrieval.search import BM25, document_text, load_chunks


def build(data_dir: Path, model: str, llm: Any) -> dict[str, Any]:
    """Build (or verify) the BM25 and dense indexes; return the updated manifest."""
    chunks = load_chunks(data_dir)
    chunks_sha = chunk_set_hash(data_dir)
    if not chunks or chunks_sha is None:
        raise SystemExit(f"no chunks under {data_dir / 'chunks'}; run `make ingest`")
    manifest = load_manifest(data_dir)
    now = datetime.now(UTC).isoformat(timespec="seconds")

    started = time.monotonic()
    BM25(chunks)
    bm25 = index_spec(chunks_sha, "bm25", None)
    entries = {
        build_id(bm25): {
            **bm25,
            "created_at": now,
            "n_chunks": len(chunks),
            "build_seconds": round(time.monotonic() - started, 2),
        }
    }

    started = time.monotonic()
    e = llm.embed(model, [document_text(c) for c in chunks], "document")
    dense = index_spec(chunks_sha, "dense", model)
    entries[build_id(dense)] = {
        **dense,
        "created_at": now,
        "n_chunks": len(chunks),
        "tokens": e.tokens,
        "cost_usd": round(e.cost_usd, 4),
        "build_seconds": round(time.monotonic() - started, 2),
    }

    for bid, entry in entries.items():
        state = "unchanged" if bid in manifest else "new"
        manifest.setdefault(bid, entry)
        print(f"{bid}  {state}  {len(chunks)} chunks")
    print(f"{model}: {e.tokens} tokens sent, ${e.cost_usd:.4f}")
    path = manifest_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="voyage-finance-2")
    args = parser.parse_args(argv)
    build(Path(os.environ.get("DATA_DIR", "data")), args.model, LLMClient())


if __name__ == "__main__":
    main()
