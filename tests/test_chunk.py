import json
from pathlib import Path

from ingest.chunk import (
    Chunk,
    ChunkConfig,
    _split,
    chunk_all,
    chunk_filing,
    count_tokens,
    pack,
)
from ingest.parse import Heading, ParsedFiling, Section, html_to_lines, split_sections

FIXTURES = Path(__file__).parent / "fixtures"
TITLE = "Item 7. Management's Discussion and Analysis"
SMALL = ChunkConfig(min_tokens=10, max_tokens=30)  # pieces are capped at 19 tokens


def body(tokens: int) -> str:
    """A line of exactly ``tokens`` tokens."""
    return ("abc " * tokens).strip()


def section(*lines: str | tuple[str, int], item: str = "7") -> Section:
    """Lines of an Item; a (text, rank) tuple is a sub-heading."""
    texts, headings = [], []
    for i, line in enumerate(lines):
        if isinstance(line, tuple):
            texts.append(line[0])
            headings.append(Heading(i, line[1]))
        else:
            texts.append(line)
    return Section(item, TITLE, "\n".join(texts), headings=headings)


def filing(*sections: Section) -> ParsedFiling:
    return ParsedFiling(
        ticker="AAPL",
        cik=320193,
        accession="0000320193-24-000123",
        filing_date="2024-11-01",
        report_date="2024-09-28",
        source_path="x.htm",
        fiscal_year=2024,
        sections=list(sections),
    )


def chunks(*lines: str | tuple[str, int]) -> list[Chunk]:
    return chunk_filing(filing(section(*lines)), SMALL)


# --- boundaries ------------------------------------------------------------------


def test_breaks_at_a_heading_once_min_tokens_reached() -> None:
    out = chunks(("Overview", 0), body(12), ("Results", 0), body(12))
    assert [c.text.split("\n")[0] for c in out] == ["Overview", "Results"]
    assert [c.section_path for c in out] == [(TITLE, "Overview"), (TITLE, "Results")]


def test_small_subsections_merge_under_their_common_parent() -> None:
    out = chunks(("Segments", 0), ("Americas", 1), body(3), ("Europe", 1), body(3))
    assert len(out) == 1
    assert out[0].section_path == (TITLE, "Segments")


def test_packs_whole_lines_up_to_max_tokens() -> None:
    out = chunks(body(12), body(12), body(12))
    assert [c.text.count("\n") + 1 for c in out] == [2, 1]
    assert all(c.tokens <= SMALL.max_tokens for c in out)


def test_short_last_chunk_merges_into_the_previous_one() -> None:
    out = chunks(body(15), body(5))  # 5 < min, and 15 + 5 fits
    assert len(out) == 1


def test_short_last_chunk_stays_when_merging_would_exceed_max() -> None:
    out = chunks(body(18), body(10), body(5))
    assert [c.tokens for c in out] == [count_tokens(f"{body(18)}\n{body(10)}"), 5]


def test_chunks_never_cross_items() -> None:
    parsed = filing(
        section(body(5), item="7"), section(body(5), item="7A"), section("", item="8")
    )
    out = chunk_filing(parsed, SMALL)
    assert [(c.item, c.text) for c in out] == [("7", body(5)), ("7A", body(5))]


def test_long_lines_split_at_sentences_then_words() -> None:
    sentences = "Revenue grew in 2024. " * 10
    pieces = _split(sentences.strip(), 19)
    assert len(pieces) > 1
    assert all(count_tokens(p) <= 19 and p.endswith(".") for p in pieces)
    assert " ".join(pieces) == sentences.strip()

    words = body(50)  # one sentence, no sentence ends
    pieces = _split(words, 19)
    assert all(count_tokens(p) <= 19 for p in pieces)
    assert " ".join(pieces) == words


def test_a_chunk_short_of_min_always_fits_the_next_piece() -> None:
    lines = [body(9), body(60), body(3), body(25), body(14)]
    groups = pack(section(*lines), SMALL)
    tokens = [count_tokens("\n".join(p.text for p in g)) for g in groups]
    assert all(t <= SMALL.max_tokens for t in tokens)
    assert all(t >= SMALL.min_tokens for t in tokens[:-1])


# --- section paths and metadata --------------------------------------------------


def test_section_path_pops_headings_of_equal_or_lower_rank() -> None:
    out = chunks(
        ("Results", 0),
        ("Segment", 1),
        ("Americas", 2),
        body(12),
        ("Europe", 2),  # replaces its sibling
        body(12),
        ("Liquidity", 0),  # closes every open heading
        body(12),
    )
    assert [c.section_path for c in out] == [
        (TITLE, "Results"),  # holds the "Results" and "Segment" heading lines
        (TITLE, "Results", "Segment", "Europe"),
        (TITLE, "Liquidity"),
    ]


def test_every_chunk_has_metadata_and_a_stable_id() -> None:
    parsed = filing(
        section(("Overview", 0), body(12), ("Results", 0), body(12)),
        section(body(5), item="7A"),
    )
    out = chunk_filing(parsed, SMALL)
    assert [c.chunk_id for c in out] == [
        "chunk:0000320193-24-000123:0",
        "chunk:0000320193-24-000123:1",
        "chunk:0000320193-24-000123:2",
    ]
    first = out[0]
    assert (first.ticker, first.fiscal_year, first.item) == ("AAPL", 2024, "7")
    assert first.header == f"AAPL 10-K FY2024 | {TITLE} > Overview"
    assert out[2].section_path == (TITLE,)


def test_chunk_all_writes_jsonl(tmp_path: Path) -> None:
    chunk_all([filing(section(body(5)))], tmp_path, SMALL)
    rows = (tmp_path / "AAPL" / "0000320193-24-000123.jsonl").read_text().splitlines()
    assert [json.loads(r)["section_path"] for r in rows] == [[TITLE]]


# --- real filing -----------------------------------------------------------------


def aapl() -> ParsedFiling:
    html = (FIXTURES / "aapl-20240928-pages.htm").read_text(encoding="utf-8")
    return filing(*split_sections(html_to_lines(html)))


def test_real_filing_aapl_sizes_and_metadata() -> None:
    config = ChunkConfig()
    out = chunk_filing(aapl(), config)

    assert all(c.tokens <= config.max_tokens for c in out)
    by_item: dict[str, list[Chunk]] = {}
    for c in out:
        by_item.setdefault(c.item, []).append(c)
    for item_chunks in by_item.values():  # only an Item's last chunk may be short
        assert all(c.tokens >= config.min_tokens for c in item_chunks[:-1])
    for c in out:
        assert c.ticker and c.fiscal_year and c.item and c.section_path
        assert c.section_path[0].startswith(f"Item {c.item}.")


def test_real_filing_aapl_section_paths() -> None:
    # The trimmed fixture's Items are short: smaller chunks reach the sub-headings.
    out = chunk_filing(aapl(), ChunkConfig(min_tokens=100, max_tokens=200))
    paths = [c.section_path[1:] for c in out if c.item == "1"]
    assert ("Products",) in paths
    assert ("Available Information",) in paths
