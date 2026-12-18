"""EDGAR fetcher: 10-K primary documents and XBRL company facts for a list of tickers.

Every response is cached under the client's root directory. A URL whose cache file
exists is never requested again, so a re-run makes zero network calls.

Cache layout (root is ``$DATA_DIR/raw/edgar``)::

    company_tickers.json                      ticker -> CIK map
    submissions/CIK##########.json            filing index per company (+ older pages)
    companyfacts/CIK##########.json           XBRL company facts
    10k/{TICKER}/{accession}/{primary_doc}    10-K primary document
    manifest.jsonl                            one line per fetched 10-K (rewritten each run)
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/{name}"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/{name}"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})

# (url, headers) -> response body
Transport = Callable[[str, dict[str, str]], bytes]


def urllib_transport(url: str, headers: dict[str, str]) -> bytes:
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:
        body: bytes = response.read()
    return body


class RateLimiter:
    """Spaces request starts at least ``1 / max_rps`` seconds apart."""

    def __init__(
        self,
        max_rps: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not 0 < max_rps < 10:
            raise ValueError(
                f"EDGAR allows < 10 requests/second; got max_rps={max_rps}"
            )
        self._interval = 1.0 / max_rps
        self._clock = clock
        self._sleep = sleep
        self._next_start = float("-inf")

    def wait(self) -> None:
        now = self._clock()
        if now < self._next_start:
            self._sleep(self._next_start - now)
            now = self._next_start
        self._next_start = now + self._interval


class EdgarClient:
    """Cached, rate-limited GET for EDGAR. Counts every network attempt in ``network_calls``."""

    def __init__(
        self,
        root: Path,
        user_agent: str,
        max_rps: float = 8.0,
        transport: Transport = urllib_transport,
        sleep: Callable[[float], None] = time.sleep,
        max_attempts: int = 3,
    ) -> None:
        if "@" not in user_agent or "example.com" in user_agent:
            raise ValueError(
                "SEC_USER_AGENT must be a real name and contact email (set it in .env)"
            )
        self.root = root
        self.network_calls = 0
        self._headers = {"User-Agent": user_agent}
        self._transport = transport
        self._sleep = sleep
        self._limiter = RateLimiter(max_rps, sleep=sleep)
        self._max_attempts = max_attempts

    def get(self, url: str, path: Path) -> bytes:
        if path.exists():
            return path.read_bytes()
        body = self._download(url)
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(path.name + ".part")
        partial.write_bytes(body)
        partial.replace(
            path
        )  # atomic: an interrupted run never leaves a truncated cache file
        return body

    def get_json(self, url: str, path: Path) -> Any:
        return json.loads(self.get(url, path))

    def _download(self, url: str) -> bytes:
        for attempt in range(1, self._max_attempts + 1):
            self._limiter.wait()
            self.network_calls += 1
            try:
                return self._transport(url, self._headers)
            except (urllib.error.URLError, TimeoutError) as err:
                retryable = (
                    not isinstance(err, urllib.error.HTTPError)
                    or err.code in RETRY_STATUSES
                )
                if not retryable or attempt == self._max_attempts:
                    raise
                log.warning("GET %s failed (%s); retry %d", url, err, attempt)
                self._sleep(2.0**attempt)
        raise AssertionError("unreachable")


@dataclass(frozen=True)
class Filing:
    ticker: str
    cik: int
    form: str
    accession: str
    filing_date: str
    report_date: str
    primary_document: str
    path: str  # relative to the client root


def cik_name(cik: int) -> str:
    return f"CIK{cik:010d}.json"


def lookup_ciks(client: EdgarClient) -> dict[str, int]:
    data = client.get_json(TICKERS_URL, client.root / "company_tickers.json")
    return {row["ticker"].upper(): int(row["cik_str"]) for row in data.values()}


def _ten_k_rows(columns: dict[str, list[str]]) -> list[dict[str, str]]:
    rows = zip(
        columns["form"],
        columns["accessionNumber"],
        columns["filingDate"],
        columns["reportDate"],
        columns["primaryDocument"],
        strict=True,
    )
    return [
        {"form": f, "accession": a, "filing_date": fd, "report_date": rd, "document": d}
        for f, a, fd, rd, d in rows
        if f == "10-K"  # original annual reports only; amendments (10-K/A) are excluded
    ]


def latest_ten_ks(client: EdgarClient, cik: int, count: int) -> list[dict[str, str]]:
    """The ``count`` most recent 10-Ks, reading older submission pages only if needed."""
    submissions_dir = client.root / "submissions"
    index = client.get_json(
        SUBMISSIONS_URL.format(name=cik_name(cik)), submissions_dir / cik_name(cik)
    )
    rows = _ten_k_rows(index["filings"]["recent"])
    # Frequent filers (e.g. banks issuing prospectuses) push old 10-Ks out of "recent".
    for page in index["filings"].get("files", []):
        if len(rows) >= count:
            break
        name = page["name"]
        rows += _ten_k_rows(
            client.get_json(SUBMISSIONS_URL.format(name=name), submissions_dir / name)
        )
    rows.sort(key=lambda r: r["filing_date"], reverse=True)
    return rows[:count]


def fetch_company(
    client: EdgarClient, ticker: str, cik: int, years: int
) -> list[Filing]:
    client.get(
        FACTS_URL.format(name=cik_name(cik)),
        client.root / "companyfacts" / cik_name(cik),
    )
    rows = latest_ten_ks(client, cik, years)
    if len(rows) < years:
        log.warning("%s: only %d of %d 10-Ks available", ticker, len(rows), years)
    filings = []
    for row in rows:
        accession = row["accession"].replace("-", "")
        relative = Path("10k", ticker, accession, row["document"])
        url = ARCHIVE_URL.format(cik=cik, accession=accession, document=row["document"])
        client.get(url, client.root / relative)
        filings.append(
            Filing(
                ticker=ticker,
                cik=cik,
                form=row["form"],
                accession=row["accession"],
                filing_date=row["filing_date"],
                report_date=row["report_date"],
                primary_document=row["document"],
                path=relative.as_posix(),
            )
        )
    return filings


def fetch_all(
    client: EdgarClient,
    tickers: Iterable[str],
    years: int,
    cik_overrides: Mapping[str, int] | None = None,
) -> list[Filing]:
    """``cik_overrides`` pins a ticker to a CIK the ticker map no longer gives it
    (XOM now maps to a new holding company with no 10-Ks)."""
    ciks = lookup_ciks(client) | {
        t.upper(): c for t, c in (cik_overrides or {}).items()
    }
    filings: list[Filing] = []
    for ticker in (t.upper() for t in tickers):
        if ticker not in ciks:
            raise KeyError(f"ticker {ticker!r} not found in SEC company_tickers.json")
        company = fetch_company(client, ticker, ciks[ticker], years)
        log.info("%s: %d 10-Ks + company facts", ticker, len(company))
        filings += company
    manifest = client.root / "manifest.jsonl"
    manifest.write_text(
        "".join(json.dumps(asdict(f)) + "\n" for f in filings), encoding="utf-8"
    )
    return filings
