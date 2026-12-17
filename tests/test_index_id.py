"""Tests for index build IDs and the index manifest (ING-6), on the four real chunks
in tests/fixtures/rag. No network: embeddings come from a fake Voyage SDK."""

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from ingest import index as build_index
from llm import client
from llm.client import LLMClient
from retrieval import index_id
from retrieval.index_id import build_id, chunk_set_hash, index_spec, load_manifest
from retrieval.search import (
    BM25,
    RETRIEVAL_VERSION,
    Dense,
    document_text,
    load_chunks,
)
from tests.test_llm_client import FakeVoyage

FIXTURE = Path(__file__).parent / "fixtures" / "rag"


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    shutil.copytree(FIXTURE / "chunks", tmp_path / "chunks")
    return tmp_path


def ids(data_dir: Path, model: str = "voyage-finance-2") -> tuple[str, str]:
    chunks = chunk_set_hash(data_dir)
    assert chunks is not None
    return (
        build_id(index_spec(chunks, "bm25", None)),
        build_id(index_spec(chunks, "dense", model)),
    )


# Golden search output per RETRIEVAL_VERSION, on the fixture chunks. When search
# behavior changes, bump RETRIEVAL_VERSION and add an entry under the new version;
# never edit an existing entry, so new goldens without a bump fail with KeyError.
QUERY = "Apple Greater China net sales renminbi"
DOCS_SHA = {1: "6f2d55ac45c0"}
BM25_GOLDEN = {
    1: [
        ("chunk:0000320193-23-000106:43", 9.631956),
        ("chunk:0000320193-23-000106:0", 1.42557),
        ("chunk:0000950170-25-100235:63", 0.677356),
        ("chunk:0000950170-25-100235:10", 0.622362),
    ]
}
DENSE_GOLDEN = {
    1: [
        ("chunk:0000320193-23-000106:43", 0.964535),
        ("chunk:0000950170-25-100235:10", 0.950132),
        ("chunk:0000950170-25-100235:63", 0.94848),
        ("chunk:0000320193-23-000106:0", 0.94236),
    ]
}


def test_retrieval_version_pins_search_output() -> None:
    chunks = load_chunks(FIXTURE)
    docs = "\n".join(document_text(c) for c in chunks)
    assert hashlib.sha256(docs.encode()).hexdigest()[:12] == DOCS_SHA[RETRIEVAL_VERSION]
    hits = BM25(chunks).search(QUERY, 4)
    assert [(h.chunk_id, round(h.score, 6)) for h in hits] == BM25_GOLDEN[
        RETRIEVAL_VERSION
    ]


def test_retrieval_version_pins_dense_output() -> None:
    """Pins Dense's normalization, input types and ranking with a deterministic
    fake embedder."""

    def embed(texts: list[str], kind: str) -> list[list[float]]:
        return [
            [t.lower().count(c) + (kind == "query") for c in "aeiost$0"] for t in texts
        ]

    hits = Dense(load_chunks(FIXTURE), embed).search(QUERY, 4)
    assert [(h.chunk_id, round(h.score, 6)) for h in hits] == DENSE_GOLDEN[
        RETRIEVAL_VERSION
    ]


def test_id_is_stable_on_unchanged_inputs(data_dir: Path) -> None:
    bm25, dense = ids(data_dir)
    assert ids(data_dir) == (bm25, dense)
    assert bm25.startswith("bm25-") and len(bm25) == len("bm25-") + 12
    assert dense.startswith("dense-") and bm25 != dense


def test_id_changes_with_chunk_text(data_dir: Path) -> None:
    bm25, dense = ids(data_dir)
    f = data_dir / "chunks" / "AAPL" / "0000320193-23-000106.jsonl"
    text = f.read_text(encoding="utf-8")
    edited = text.replace("net sales", "revenue", 1)
    assert edited != text
    f.write_text(edited, encoding="utf-8", newline="")
    new_bm25, new_dense = ids(data_dir)
    assert new_bm25 != bm25 and new_dense != dense


def test_id_changes_with_embedding_model_only_for_dense(data_dir: Path) -> None:
    bm25, dense = ids(data_dir)
    other_bm25, other_dense = ids(data_dir, model="voyage-3-large")
    assert other_bm25 == bm25 and other_dense != dense


def test_id_changes_with_retrieval_version_and_bm25_params(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bm25, dense = ids(data_dir)
    monkeypatch.setattr(index_id, "RETRIEVAL_VERSION", RETRIEVAL_VERSION + 1)
    assert all(a != b for a, b in zip(ids(data_dir), (bm25, dense), strict=True))
    monkeypatch.undo()
    monkeypatch.setattr(index_id, "BM25_K1", 1.2)
    new_bm25, same_dense = ids(data_dir)
    assert new_bm25 != bm25 and same_dense == dense


def test_spec_rejects_unknown_method_and_dense_without_model() -> None:
    with pytest.raises(ValueError, match="unknown"):
        index_spec("abc", "splade", None)
    with pytest.raises(ValueError, match="models.embed"):
        index_spec("abc", "dense", None)


def test_chunk_set_hash_tracks_chunk_content(tmp_path: Path) -> None:
    assert chunk_set_hash(tmp_path) is None
    (tmp_path / "chunks" / "AAPL").mkdir(parents=True)
    f = tmp_path / "chunks" / "AAPL" / "a.jsonl"
    f.write_text("one\n")
    first = chunk_set_hash(tmp_path)
    assert first == chunk_set_hash(tmp_path)
    f.write_text("two\n")
    second = chunk_set_hash(tmp_path)
    assert second != first
    (tmp_path / "chunks" / "AAPL" / "desktop.ini").write_text("[.ShellClassInfo]")
    assert chunk_set_hash(tmp_path) == second  # load_chunks reads only *.jsonl


def test_build_writes_manifest_and_rerun_makes_no_calls(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VOYAGE_API_KEY", "test")
    voyage = FakeVoyage()
    llm = LLMClient(cache_dir=tmp_path / "cache", embed_sdk=voyage)
    first = build_index.build(data_dir, "voyage-finance-2", llm)
    bm25, dense = ids(data_dir)
    assert set(first) == {bm25, dense} == set(load_manifest(data_dir))
    assert first[dense]["tokens"] == 40 and first[dense]["n_chunks"] == 4
    assert first[bm25]["params"] == {"k1": 1.5, "b": 0.75}
    calls = len(voyage.calls)

    again = build_index.build(data_dir, "voyage-finance-2", llm)
    assert len(voyage.calls) == calls  # every vector came from the cache
    assert again == first  # same IDs; the first build's entries are kept
    on_disk = json.loads((data_dir / "index" / "manifest.json").read_text())
    assert on_disk == first


def test_build_with_a_second_model_adds_an_entry(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VOYAGE_API_KEY", "test")
    monkeypatch.setitem(client.EMBED_PRICES, "voyage-3-large", 0.18)
    llm = LLMClient(cache_dir=tmp_path / "cache", embed_sdk=FakeVoyage())
    build_index.build(data_dir, "voyage-finance-2", llm)
    manifest = build_index.build(data_dir, "voyage-3-large", llm)
    assert len(manifest) == 3
    assert ids(data_dir, "voyage-3-large")[1] in manifest


def test_build_records_bm25_even_when_embedding_fails(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)
    llm = LLMClient(cache_dir=tmp_path / "cache")
    with pytest.raises(client.FatalLLMError, match="Voyage"):
        build_index.build(data_dir, "voyage-finance-2", llm)
    assert set(load_manifest(data_dir)) == {ids(data_dir)[0]}


def test_unreadable_manifest_warns_and_reads_as_empty(
    data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (data_dir / "index").mkdir()
    (data_dir / "index" / "manifest.json").write_text('{"bm25-4bafd3fad7eb": {')
    assert load_manifest(data_dir) == {}
    assert "unreadable index manifest" in capsys.readouterr().out
