"""Ingestion entry point: ``python -m ingest.run --tickers configs/tickers.txt --years 4``."""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

from ingest.fetch import EdgarClient, fetch_all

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

    client = EdgarClient(
        root=Path(os.environ.get("DATA_DIR", "data")) / "raw" / "edgar",
        user_agent=os.environ.get("SEC_USER_AGENT", ""),
        max_rps=float(os.environ.get("EDGAR_MAX_RPS", "8")),
    )
    filings = fetch_all(client, read_tickers(args.tickers), args.years)
    log.info("fetched %d filings; network_calls=%d", len(filings), client.network_calls)


if __name__ == "__main__":
    main()
