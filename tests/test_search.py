"""Tests for BM25 chunk search, on four real chunks from Apple's FY2023 and
Microsoft's FY2025 10-Ks (tests/fixtures/rag)."""

from pathlib import Path

import pytest

from retrieval.search import BM25, load_chunks, tokenize

FIXTURE = Path(__file__).parent / "fixtures" / "rag"


@pytest.fixture(scope="module")
def index() -> BM25:
    return BM25(load_chunks(FIXTURE))


def test_tokenize_lowercases_and_joins_thousands() -> None:
    assert tokenize("Revenue was $106,265 million (FY2025)") == [
        "revenue",
        "was",
        "106265",
        "million",
        "fy2025",
    ]
    assert tokenize("1,5 and 3.14") == ["1", "5", "and", "3", "14"]


def test_load_chunks_reads_every_file(index: BM25) -> None:
    assert len(index.chunks) == 4


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (
            "Microsoft Intelligent Cloud revenue fiscal 2025",
            "chunk:0000950170-25-100235:63",
        ),
        ("Apple Greater China net sales renminbi", "chunk:0000320193-23-000106:43"),
        ("How many people did Microsoft employ?", "chunk:0000950170-25-100235:10"),
    ],
)
def test_search_ranks_the_answering_chunk_first(
    index: BM25, query: str, expected: str
) -> None:
    assert index.search(query, k=4)[0].chunk_id == expected


def test_search_respects_k_and_skips_unmatched(index: BM25) -> None:
    assert len(index.search("Microsoft", k=1)) == 1
    assert index.search("zzzz qqqq") == []
