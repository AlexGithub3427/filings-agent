"""Chunk search, chosen by ``retrieval.method`` in a config: ``bm25`` (D-RET-4) or
``dense`` (RET-1). Fusion and reranking are added later behind config flags.

Each chunk is indexed as its context header plus its text, so "AAPL 10-K FY2024"
in the header makes company and year searchable. Tokens are lowercased runs of
letters and digits; thousands separators are dropped so "391,035" matches
"391035".

Dense search embeds the same header plus text as a document and the question as
a query, and ranks chunks by cosine similarity.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

_TOKEN = re.compile(r"[a-z0-9]+")

# Bump when tokenize, document_text, BM25 or Dense scoring, or the embedding
# request in llm/client.py (input types, truncation, dimensions) changes what
# search returns; it is part of every index build ID (ING-6). tests/test_index_id.py
# pins BM25 and Dense output on fixtures and fails until this is bumped and the
# golden values are updated. The embedding request itself is not pinned there.
RETRIEVAL_VERSION = 1
BM25_K1 = 1.5
BM25_B = 0.75


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(re.sub(r"(?<=\d),(?=\d{3})", "", text.lower()))


@dataclass(frozen=True)
class Hit:
    chunk_id: str
    score: float
    chunk: dict[str, Any]


def load_chunks(data_dir: Path) -> list[dict[str, Any]]:
    chunks = []
    for path in sorted((data_dir / "chunks").rglob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                chunks.append(json.loads(line))
    return chunks


def document_text(chunk: dict[str, Any]) -> str:
    return f"{chunk['header']}\n{chunk['text']}"


class BM25:
    def __init__(
        self, chunks: list[dict[str, Any]], k1: float = BM25_K1, b: float = BM25_B
    ) -> None:
        self.chunks = chunks
        self.k1, self.b = k1, b
        self.tf = [Counter(tokenize(document_text(c))) for c in chunks]
        self.lengths = [sum(tf.values()) for tf in self.tf]
        self.avg_len = sum(self.lengths) / len(chunks) if chunks else 0.0
        self.postings: dict[str, list[int]] = {}
        for i, tf in enumerate(self.tf):
            for term in tf:
                self.postings.setdefault(term, []).append(i)
        n = len(chunks)
        self.idf = {
            t: math.log(1 + (n - len(ds) + 0.5) / (len(ds) + 0.5))
            for t, ds in self.postings.items()
        }

    def search(self, query: str, k: int = 10) -> list[Hit]:
        scores: dict[int, float] = {}
        for term in set(tokenize(query)):
            for i in self.postings.get(term, []):
                f = self.tf[i][term]
                norm = self.k1 * (1 - self.b + self.b * self.lengths[i] / self.avg_len)
                scores[i] = scores.get(i, 0.0) + self.idf[term] * f * (self.k1 + 1) / (
                    f + norm
                )
        top = sorted(scores.items(), key=lambda x: (-x[1], x[0]))[:k]
        return [Hit(self.chunks[i]["chunk_id"], s, self.chunks[i]) for i, s in top]


# (texts, input_type "document" or "query") -> one vector per text
Embed = Callable[[list[str], str], list[list[float]]]


class Dense:
    def __init__(self, chunks: list[dict[str, Any]], embed: Embed) -> None:
        self.chunks = chunks
        self.embed = embed
        vectors = embed([document_text(c) for c in chunks], "document")
        m = np.array(vectors, dtype=np.float32).reshape(len(chunks), -1)
        self.matrix = m / np.linalg.norm(m, axis=1, keepdims=True)

    def search(self, query: str, k: int = 10) -> list[Hit]:
        q = np.array(self.embed([query], "query")[0], dtype=np.float32)
        scores = self.matrix @ (q / np.linalg.norm(q))
        top = np.argsort(-scores, kind="stable")[:k]
        return [
            Hit(self.chunks[i]["chunk_id"], float(scores[i]), self.chunks[i])
            for i in top
        ]
