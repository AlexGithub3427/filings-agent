"""Index build IDs (ING-6).

A build ID names one retrieval index: ``{method}-{12 hex}``, the hex being a
SHA-256 over the index spec, which holds the chunk-set hash, ``RETRIEVAL_VERSION``
and what the method depends on (BM25's k1 and b, or the embedding model). It
changes exactly when something that changes what retrieval returns changes.

``make index`` records each build in ``$DATA_DIR/index/manifest.json``, keyed by
build ID. The eval runner recomputes the ID from the current chunks and config
and checks it against the manifest; it never trusts the manifest alone.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from retrieval.search import BM25_B, BM25_K1, RETRIEVAL_VERSION


def chunk_set_hash(data_dir: Path) -> str | None:
    """Hash of the path and bytes of every chunk file ``load_chunks`` reads
    (``*.jsonl``), or None. Other files, such as OneDrive's ``desktop.ini``, are
    ignored. Equals the D-EVL-13 ID when the folder holds only chunk files."""
    chunks = data_dir / "chunks"
    if not chunks.is_dir():
        return None
    h = hashlib.sha256()
    for f in sorted(chunks.rglob("*.jsonl")):
        h.update(f.relative_to(chunks).as_posix().encode() + b"\0")
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


def index_spec(chunks: str, method: str, embed_model: str | None) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "chunks": chunks,
        "retrieval_version": RETRIEVAL_VERSION,
        "method": method,
    }
    if method == "bm25":
        spec["params"] = {"k1": BM25_K1, "b": BM25_B}
    elif method == "dense":
        if not embed_model:
            raise ValueError("dense retrieval needs models.embed")
        spec["embed_model"] = embed_model
    else:
        raise ValueError(f"unknown retrieval method {method!r}")
    return spec


def build_id(spec: dict[str, Any]) -> str:
    canonical = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    return f"{spec['method']}-{hashlib.sha256(canonical.encode()).hexdigest()[:12]}"


def manifest_path(data_dir: Path) -> Path:
    return data_dir / "index" / "manifest.json"


def load_manifest(data_dir: Path) -> dict[str, Any]:
    """``{build_id: entry}``; empty if ``make index`` has never run, or, with a
    warning, if the file is unreadable (a manifest problem only warns, D-ING-15)."""
    path = manifest_path(data_dir)
    if not path.is_file():
        return {}
    try:
        builds: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        print(f"warning: unreadable index manifest {path} ({e}); treating it as empty")
        return {}
    return builds
