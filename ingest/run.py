"""Ingestion entry point: ``python -m ingest.run --tickers configs/tickers.txt --years 4``.

Fetches 10-Ks into ``$DATA_DIR/raw/edgar``, splits them by Item into ``$DATA_DIR/parsed``
and chunks the Items into ``$DATA_DIR/chunks``.
"""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

from ingest.chunk import ChunkConfig, chunk_all
from ingest.fetch import EdgarClient, fetch_all
from ingest.parse import parse_all

log = logging.getLogger("ingest")


def read_tickers(path: Path) -> list[str]:
    lines = (line.split("#")[0].strip() for line in path.read_text().splitlines())
    return [line for line in lines if line]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tickers", type=Path, required=True, help="one ticker per line"
    )
    parser.add_argument(
        "--years", type=int, default=4, help="most recent 10-Ks per ticker"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s: %(message)s"
    )

    data_dir = Path(os.environ.get("DATA_DIR", "data"))
    client = EdgarClient(
        root=data_dir / "raw" / "edgar",
        user_agent=os.environ.get("SEC_USER_AGENT", ""),
        max_rps=float(os.environ.get("EDGAR_MAX_RPS", "8")),
    )
    filings = fetch_all(client, read_tickers(args.tickers), args.years)
    log.info("fetched %d filings; network_calls=%d", len(filings), client.network_calls)
    parsed = parse_all(client.root, data_dir / "parsed", filings)
    chunk_all(parsed, data_dir / "chunks", ChunkConfig())


if __name__ == "__main__":
    main()
