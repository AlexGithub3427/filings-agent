"""Index build: ``python -m ingest.index [--model voyage-finance-2]``.

BM25 is built in memory at system start (D-RET-4). Dense vectors (RET-1) live in
the LLM client's embedding cache, keyed by model and chunk text, so this step
embeds every chunk once and a rerun or an unchanged chunk makes no call.
"""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

from llm.client import LLMClient
from retrieval.search import document_text, load_chunks


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="voyage-finance-2")
    args = parser.parse_args(argv)

    chunks = load_chunks(Path(os.environ.get("DATA_DIR", "data")))
    started = time.monotonic()
    e = LLMClient().embed(args.model, [document_text(c) for c in chunks], "document")
    print(
        f"{len(chunks)} chunks embedded with {args.model}: {e.tokens} tokens sent, "
        f"${e.cost_usd:.4f}, {time.monotonic() - started:.1f} s"
    )


if __name__ == "__main__":
    main()
