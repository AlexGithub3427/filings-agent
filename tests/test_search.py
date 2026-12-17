"""Tests for BM25 chunk search, on four real chunks from Apple's FY2023 and
Microsoft's FY2025 10-Ks (tests/fixtures/rag)."""

from pathlib import Path

import pytest

from retrieval.search import BM25, Dense, load_chunks, tokenize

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


def fake_embed(texts: list[str], input_type: str) -> list[list[float]]:
    """Counts of a few marker words: a stand-in embedding with known geometry."""
    words = ["cloud", "china", "employ", "apple", "microsoft"]
    return [[t.lower().count(w) + 0.01 for w in words] for t in texts]


def test_dense_ranks_by_cosine_and_respects_k() -> None:
    chunks = load_chunks(FIXTURE)
    calls: list[str] = []

    def embed(texts: list[str], input_type: str) -> list[list[float]]:
        calls.append(input_type)
        return fake_embed(texts, input_type)

    dense = Dense(chunks, embed)
    hits = dense.search("Apple sales in Greater China", k=2)
    assert hits[0].chunk_id == "chunk:0000320193-23-000106:43"
    assert len(hits) == 2 and hits[0].score >= hits[1].score
    assert calls == ["document", "query"]
    assert len(dense.search("anything", k=10)) == 4  # every chunk scores
