import json
import urllib.error
from pathlib import Path

import pytest

from ingest.fetch import EdgarClient, RateLimiter, fetch_all
from ingest.run import read_tickers

UA = "Test User test@university.edu"


def columns(*filings: tuple[str, str, str, str, str]) -> dict[str, list[str]]:
    keys = ["form", "accessionNumber", "filingDate", "reportDate", "primaryDocument"]
    return {k: [f[i] for f in filings] for i, k in enumerate(keys)}


def ten_k(year: int, form: str = "10-K") -> tuple[str, str, str, str, str]:
    return (
        form,
        f"0000320193-{year % 100:02d}-000106",
        f"{year}-11-03",
        f"{year}-09-30",
        f"aapl-{year}0930.htm",
    )


class FakeEdgar:
    """Serves canned EDGAR responses and records every request."""

    def __init__(
        self, recent: dict[str, list[str]], older: dict[str, list[str]] | None = None
    ):
        files = [{"name": "CIK0000320193-submissions-001.json"}] if older else []
        self.responses: dict[str, bytes] = {
            "https://www.sec.gov/files/company_tickers.json": json.dumps(
                {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}
            ).encode(),
            "https://data.sec.gov/submissions/CIK0000320193.json": json.dumps(
                {"filings": {"recent": recent, "files": files}}
            ).encode(),
            "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json": b'{"facts": {}}',
        }
        if older:
            self.responses[
                "https://data.sec.gov/submissions/CIK0000320193-submissions-001.json"
            ] = json.dumps(older).encode()
        self.requests: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, headers: dict[str, str]) -> bytes:
        self.requests.append((url, headers))
        if url.startswith("https://www.sec.gov/Archives/"):
            return b"<html>10-K</html>"
        return self.responses[url]


def client(root: Path, transport: FakeEdgar) -> EdgarClient:
    return EdgarClient(root, UA, transport=transport, sleep=lambda _: None)


def test_fetches_latest_ten_ks_and_facts_with_user_agent(tmp_path: Path) -> None:
    fake = FakeEdgar(
        columns(ten_k(2024), ten_k(2023, "10-K/A"), ten_k(2023), ten_k(2022))
    )
    filings = fetch_all(client(tmp_path, fake), ["aapl"], years=2)

    assert [f.report_date for f in filings] == ["2024-09-30", "2023-09-30"]
    assert all(f.form == "10-K" for f in filings)
    assert all(h["User-Agent"] == UA for _, h in fake.requests)
    assert (
        "https://www.sec.gov/Archives/edgar/data/320193/000032019324000106/aapl-20240930.htm"
        in [u for u, _ in fake.requests]
    )
    assert (tmp_path / "companyfacts" / "CIK0000320193.json").exists()
    assert (tmp_path / filings[0].path).read_bytes() == b"<html>10-K</html>"
    manifest = (tmp_path / "manifest.jsonl").read_text().splitlines()
    assert json.loads(manifest[0])["accession"] == "0000320193-24-000106"


def test_rerun_makes_zero_network_calls(tmp_path: Path) -> None:
    fake = FakeEdgar(columns(ten_k(2024), ten_k(2023)))
    first = client(tmp_path, fake)
    expected = fetch_all(first, ["AAPL"], years=2)
    assert first.network_calls == 5  # tickers, facts, submissions, 2 documents

    second = client(tmp_path, fake)
    assert fetch_all(second, ["AAPL"], years=2) == expected
    assert second.network_calls == 0
    assert len(fake.requests) == 5


def test_reads_older_submission_pages_when_recent_is_short(tmp_path: Path) -> None:
    fake = FakeEdgar(columns(ten_k(2024)), older=columns(ten_k(2023), ten_k(2022)))
    filings = fetch_all(client(tmp_path, fake), ["AAPL"], years=3)
    assert [f.report_date[:4] for f in filings] == ["2024", "2023", "2022"]


def test_older_pages_skipped_when_recent_suffices(tmp_path: Path) -> None:
    fake = FakeEdgar(columns(ten_k(2024), ten_k(2023)), older=columns(ten_k(2022)))
    fetch_all(client(tmp_path, fake), ["AAPL"], years=2)
    assert not any("submissions-001" in u for u, _ in fake.requests)


def test_unknown_ticker_raises(tmp_path: Path) -> None:
    with pytest.raises(KeyError, match="ZZZZ"):
        fetch_all(client(tmp_path, FakeEdgar(columns())), ["ZZZZ"], years=1)


def test_cik_override_replaces_ticker_map(tmp_path: Path) -> None:
    # The map has no "OLD"; the override pins it to Apple's CIK in the fake.
    fake = FakeEdgar(columns(ten_k(2024)))
    filings = fetch_all(
        client(tmp_path, fake), ["old"], years=1, cik_overrides={"OLD": 320193}
    )
    assert [(f.ticker, f.cik) for f in filings] == [("OLD", 320193)]
    assert filings[0].path.startswith("10k/OLD/")


def test_read_tickers_parses_optional_cik(tmp_path: Path) -> None:
    path = tmp_path / "tickers.txt"
    path.write_text("# comment\naapl\n\nXOM 34088  # old CIK\n")
    assert read_tickers(path) == {"AAPL": None, "XOM": 34088}


def test_retries_transient_errors(tmp_path: Path) -> None:
    calls: list[str] = []

    def flaky(url: str, headers: dict[str, str]) -> bytes:
        calls.append(url)
        if len(calls) == 1:
            raise urllib.error.HTTPError(url, 503, "busy", {}, None)  # type: ignore[arg-type]
        return b"ok"

    c = EdgarClient(tmp_path, UA, transport=flaky, sleep=lambda _: None)
    assert c.get("https://x", tmp_path / "x") == b"ok"
    assert c.network_calls == 2


def test_does_not_retry_not_found(tmp_path: Path) -> None:
    def missing(url: str, headers: dict[str, str]) -> bytes:
        raise urllib.error.HTTPError(url, 404, "nope", {}, None)  # type: ignore[arg-type]

    c = EdgarClient(tmp_path, UA, transport=missing, sleep=lambda _: None)
    with pytest.raises(urllib.error.HTTPError):
        c.get("https://x", tmp_path / "x")
    assert c.network_calls == 1
    assert not (tmp_path / "x").exists()


@pytest.mark.parametrize("ua", ["", "Your Name your.email@example.com"])
def test_rejects_missing_or_placeholder_user_agent(tmp_path: Path, ua: str) -> None:
    with pytest.raises(ValueError, match="SEC_USER_AGENT"):
        EdgarClient(tmp_path, ua)


def test_rate_limiter_spaces_requests() -> None:
    now = [100.0]
    slept: list[float] = []

    def sleep(s: float) -> None:
        slept.append(s)
        now[0] += s

    limiter = RateLimiter(8, clock=lambda: now[0], sleep=sleep)
    for _ in range(3):
        limiter.wait()
    assert slept == pytest.approx([0.125, 0.125])


@pytest.mark.parametrize("rps", [0, 10, 12])
def test_rate_limiter_rejects_unsafe_rates(rps: float) -> None:
    with pytest.raises(ValueError):
        RateLimiter(rps)
