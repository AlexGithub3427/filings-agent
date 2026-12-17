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


def record(
    data_dir: Path,
    manifest: dict[str, Any],
    spec: dict[str, Any],
    stats: dict[str, Any],
) -> None:
    """Add the build under its ID unless already there, then save the manifest."""
    bid = build_id(spec)
    print(f"{bid}  {'unchanged' if bid in manifest else 'new'}")
    manifest.setdefault(bid, {**spec, **stats})
    path = manifest_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)  # atomic: an interrupted build never leaves broken JSON


def build(data_dir: Path, model: str, llm: Any) -> dict[str, Any]:
    """Build (or verify) the BM25 and dense indexes; return the updated manifest.

    BM25 is recorded before embedding, so a failed embed (no Voyage key, the
    spend cap) still leaves BM25 configs with a manifest entry."""
    chunks = load_chunks(data_dir)
    chunks_sha = chunk_set_hash(data_dir)
    if not chunks or chunks_sha is None:
        raise SystemExit(f"no chunks under {data_dir / 'chunks'}; run `make ingest`")
    manifest = load_manifest(data_dir)
    now = datetime.now(UTC).isoformat(timespec="seconds")

    started = time.monotonic()
    BM25(chunks)
    stats = {"created_at": now, "n_chunks": len(chunks)}
    record(
        data_dir,
        manifest,
        index_spec(chunks_sha, "bm25", None),
        {**stats, "build_seconds": round(time.monotonic() - started, 2)},
    )

    started = time.monotonic()
    e = llm.embed(model, [document_text(c) for c in chunks], "document")
    record(
        data_dir,
        manifest,
        index_spec(chunks_sha, "dense", model),
        {
            **stats,
            "tokens": e.tokens,
            "cost_usd": round(e.cost_usd, 4),
            "build_seconds": round(time.monotonic() - started, 2),
        },
    )
    print(f"{len(chunks)} chunks; {model}: {e.tokens} tokens sent, ${e.cost_usd:.4f}")
    return manifest


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="voyage-finance-2")
    args = parser.parse_args(argv)
    build(Path(os.environ.get("DATA_DIR", "data")), args.model, LLMClient())


if __name__ == "__main__":
    main()
