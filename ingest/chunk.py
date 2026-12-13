"""Structure-aware chunker: splits each parsed Item into 400-800-token chunks.

Chunks never cross an Item. Within an Item, a chunk ends at the next sub-heading
once it holds ``min_tokens``, so small subsections are merged and large ones are
packed up to ``max_tokens`` at line (paragraph) boundaries. A line too long to fit
is split at sentences, then at words. Each chunk carries its section path (the Item
title, then the sub-headings above it) and a context header built from it.

Output: ``{out_root}/{ticker}/{accession}.jsonl``, one chunk per line.
"""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from ingest.parse import ParsedFiling, Section

log = logging.getLogger(__name__)

# No embedding model is chosen yet (RET-1); swap in its tokenizer then.
CHARS_PER_TOKEN = 4
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def count_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


@dataclass(frozen=True)
class ChunkConfig:
    min_tokens: int = 400
    max_tokens: int = 800


@dataclass(frozen=True)
class Chunk:
    chunk_id: str  # chunk:{accession}:{n}, n counting from 0 through the filing
    ticker: str
    cik: int
    accession: str
    fiscal_year: int
    filing_date: str
    report_date: str
    item: str
    section_path: tuple[str, ...]  # Item title, then sub-headings, outermost first
    header: str  # context header to prepend to ``text`` when embedding
    text: str
    tokens: int  # of ``text``


@dataclass(frozen=True)
class _Piece:
    path: tuple[str, ...]
    text: str
    heading: bool  # starts a sub-heading


def _split(text: str, cap: int) -> list[str]:
    """``text`` in pieces of at most ``cap`` tokens: whole if it fits, else at
    sentence ends, else at spaces."""
    if count_tokens(text) <= cap:
        return [text]
    sentences = _SENTENCE_END.split(text)
    parts = sentences if len(sentences) > 1 else text.split(" ")
    pieces: list[str] = []
    for part in parts:
        if count_tokens(part) > cap and len(sentences) > 1:
            pieces.extend(_split(part, cap))
        elif pieces and count_tokens(f"{pieces[-1]} {part}") <= cap:
            pieces[-1] = f"{pieces[-1]} {part}"
        else:
            pieces.append(part)
    return pieces


def _pieces(section: Section, cap: int) -> list[_Piece]:
    """The section's lines, each tagged with the section path it falls under."""
    rank_of = {h.line: h.rank for h in section.headings}
    stack: list[tuple[int, str]] = []  # (rank, heading text)
    pieces = []
    for i, line in enumerate(section.text.split("\n") if section.text else []):
        if i in rank_of:
            while stack and stack[-1][0] >= rank_of[i]:
                stack.pop()
            stack.append((rank_of[i], line))
        path = (section.title, *(text for _, text in stack))
        for k, text in enumerate(_split(line, cap)):
            pieces.append(_Piece(path, text, heading=i in rank_of and k == 0))
    return pieces


def _tokens(pieces: list[_Piece]) -> int:
    return count_tokens("\n".join(p.text for p in pieces))


def pack(section: Section, config: ChunkConfig) -> list[list[_Piece]]:
    """Group the section's pieces into chunks of at most ``max_tokens``.

    Every piece is under ``max_tokens - min_tokens``, so a chunk short of
    ``min_tokens`` can always take the next one. So only an Item's last chunk can
    fall short, when it can't be merged into the one before.
    """
    cap = config.max_tokens - config.min_tokens - 1  # -1: the joining newline
    chunks: list[list[_Piece]] = []
    current: list[_Piece] = []
    for piece in _pieces(section, cap):
        at_heading = piece.heading and _tokens(current) >= config.min_tokens
        if current and (at_heading or _tokens([*current, piece]) > config.max_tokens):
            chunks.append(current)
            current = []
        current.append(piece)
    if current:
        if (
            chunks
            and _tokens(current) < config.min_tokens
            and _tokens(chunks[-1] + current) <= config.max_tokens
        ):
            chunks[-1].extend(current)
        else:
            chunks.append(current)
    return chunks


def _common_path(pieces: list[_Piece]) -> tuple[str, ...]:
    path = pieces[0].path
    for piece in pieces[1:]:
        n = 0
        while n < min(len(path), len(piece.path)) and path[n] == piece.path[n]:
            n += 1
        path = path[:n]
    return path


def context_header(filing: ParsedFiling, path: tuple[str, ...]) -> str:
    return f"{filing.ticker} 10-K FY{filing.fiscal_year} | {' > '.join(path)}"


def chunk_filing(filing: ParsedFiling, config: ChunkConfig) -> list[Chunk]:
    chunks: list[Chunk] = []
    for section in filing.sections:
        for pieces in pack(section, config):
            path = _common_path(pieces)
            text = "\n".join(p.text for p in pieces)
            chunks.append(
                Chunk(
                    chunk_id=f"chunk:{filing.accession}:{len(chunks)}",
                    ticker=filing.ticker,
                    cik=filing.cik,
                    accession=filing.accession,
                    fiscal_year=filing.fiscal_year,
                    filing_date=filing.filing_date,
                    report_date=filing.report_date,
                    item=section.item,
                    section_path=path,
                    header=context_header(filing, path),
                    text=text,
                    tokens=count_tokens(text),
                )
            )
    return chunks


def chunk_all(
    filings: list[ParsedFiling], out_root: Path, config: ChunkConfig
) -> list[Chunk]:
    """Chunk every filing to ``out_root/{ticker}/{accession}.jsonl``."""
    everything: list[Chunk] = []
    for filing in filings:
        chunks = chunk_filing(filing, config)
        out = out_root / filing.ticker / f"{filing.accession}.jsonl"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            "".join(json.dumps(asdict(c)) + "\n" for c in chunks), encoding="utf-8"
        )
        everything.extend(chunks)
    in_range = sum(
        config.min_tokens <= c.tokens <= config.max_tokens for c in everything
    )
    log.info(
        "%d chunks from %d filings; %d (%.0f%%) within %d-%d tokens",
        len(everything),
        len(filings),
        in_range,
        100 * in_range / len(everything) if everything else 0,
        config.min_tokens,
        config.max_tokens,
    )
    return everything
