"""Eval dataset: schema, loader and a gold-evidence checker.

One question per line of ``evals/datasets/{split}.jsonl``::

    {"id": "dev-001",
     "question": "What was Apple's total net sales in fiscal 2024?",
     "answer_type": "numeric",            # numeric | text | abstain
     "answer": "$391.0 billion",          # gold answer as a person would write it
     "value": 391035000000, "unit": "USD",  # numeric only, in base units (not millions)
     "calc": "e0 / e1 * 100",             # optional: recomputes value from evidence values
     "accept": [lo, hi],                  # optional: graded range, replaces the 1% rule
     "evidence": [
       {"id": "xbrl:AAPL:RevenueFromContractWithCustomerExcludingAssessedTax:2024",
        "value": 391035000000},
       {"id": "chunk:0000320193-24-000123:31", "quote": "verbatim text from the chunk"}],
     "type": "lookup",
     "hard": ["fiscal-year"],
     "notes": "how the gold answer was derived"}

Gold evidence rules, enforced by ``python -m evals.dataset``:

- ``xbrl:{ticker}:{concept}:{fy}`` names the annual fact for the period that ends
  the company's fiscal year ``fy``, with the value as first reported in that year's
  own 10-K. Add ``"accession"`` to use a later 10-K's (possibly restated) value.
- ``chunk:{accession}:{n}`` must contain its ``quote`` (whitespace-insensitive).
  Chunk numbers shift when chunker settings change; ``--fix`` re-maps each one to
  the chunk of the same filing that now holds the quote.
- A quote that also appears in other chunks of its filing is allowed (10-Ks repeat
  standard disclosures) but printed as a warning, so each repeat is a choice
  (D-EVL-17). Answer-bearing recall (D-EVL-16) credits any copy in the filing.
- ``calc`` is a Python expression over ``e0``, ``e1``, ... (the evidence values, in
  order) and must land within 0.5% of ``value``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

ANSWER_TYPES = {"numeric", "text", "abstain"}
UNITS = {"USD", "USD/share", "%", "shares", "count"}
# Exactly one per question.
TYPES = {
    "lookup",  # one fact from one filing
    "cross-year",  # one company, several fiscal years
    "cross-company",  # several companies
    "text",  # qualitative answer from narrative text
    "mixed",  # needs both narrative text and figures
    "unanswerable",  # the filings don't say: abstain
    "false-premise",  # the question assumes something the filings contradict
}
# Zero or more per question.
HARD_CASES = {
    "confusable-metric",  # operating vs net, total vs segment, basic vs diluted ...
    "fiscal-year",  # non-calendar year-ends or fiscal-year naming
    "units-sign",  # scale, negative values, per-share vs total
    "restatement",  # a later 10-K reports a different value for the same period
    "calculation",  # the answer must be computed from several figures
}
CALC_TOLERANCE = 0.005

_XBRL_ID = re.compile(r"^xbrl:([A-Z.]+):(\w+):(\d{4})$")
_CHUNK_ID = re.compile(r"^chunk:(\d{10}-\d{2}-\d{6}):(\d+)$")


@dataclass(frozen=True)
class Evidence:
    id: str
    quote: str | None = None  # chunk evidence: verbatim text from the chunk
    value: float | None = None  # xbrl evidence, or a figure read from the quote
    accession: str | None = None  # xbrl evidence: take the value from this 10-K


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    answer_type: str
    answer: str
    evidence: tuple[Evidence, ...]
    type: str
    hard: tuple[str, ...] = ()
    value: float | None = None
    unit: str | None = None
    calc: str | None = None
    accept: tuple[float, float] | None = None  # graded range in base units (D-EVL-22)
    notes: str = ""


def parse_question(row: dict[str, Any]) -> Question:
    """A ``Question`` from one JSONL row; raises ``ValueError`` on a schema error."""
    try:
        evidence = tuple(Evidence(**e) for e in row.get("evidence", []))
        accept = row.get("accept")
        q = Question(
            **{
                **row,
                "evidence": evidence,
                "hard": tuple(row.get("hard", [])),
                "accept": tuple(accept) if accept is not None else None,
            }
        )
    except TypeError as err:  # missing or unknown field
        raise ValueError(f"{row.get('id', '?')}: {err}") from None
    problems = schema_problems(q)
    if problems:
        raise ValueError(f"{q.id}: " + "; ".join(problems))
    return q


def schema_problems(q: Question) -> list[str]:
    problems = []
    if q.answer_type not in ANSWER_TYPES:
        problems.append(f"answer_type {q.answer_type!r} not in {sorted(ANSWER_TYPES)}")
    if q.type not in TYPES:
        problems.append(f"type {q.type!r} not in {sorted(TYPES)}")
    if unknown := set(q.hard) - HARD_CASES:
        problems.append(f"hard cases {sorted(unknown)} not in {sorted(HARD_CASES)}")
    numeric = q.answer_type == "numeric"
    if numeric != (q.value is not None and q.unit is not None):
        problems.append(
            "value and unit are required for numeric answers, and only those"
        )
    if q.unit is not None and q.unit not in UNITS:
        problems.append(f"unit {q.unit!r} not in {sorted(UNITS)}")
    if q.calc is not None and not numeric:
        problems.append("calc is only for numeric answers")
    if q.accept is not None:
        if not numeric:
            problems.append("accept is only for numeric answers")
        elif len(q.accept) != 2 or not (
            q.value is not None and q.accept[0] <= q.value <= q.accept[-1]
        ):
            problems.append("accept is [lo, hi] and must contain value")
    if (q.answer_type == "abstain") != (q.type in {"unanswerable", "false-premise"}):
        problems.append("abstain answers go with unanswerable/false-premise types")
    if q.answer_type != "abstain" and not q.evidence:
        problems.append("answerable questions need gold evidence")
    for e in q.evidence:
        if _XBRL_ID.match(e.id):
            if e.value is None or e.quote is not None:
                problems.append(f"{e.id}: xbrl evidence takes a value, not a quote")
        elif _CHUNK_ID.match(e.id):
            if not e.quote or e.accession is not None:
                problems.append(f"{e.id}: chunk evidence needs a quote")
        else:
            problems.append(f"{e.id}: not an xbrl:... or chunk:... evidence ID")
    return problems


def load(path: Path) -> list[Question]:
    questions = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                questions.append(parse_question(json.loads(line)))
            except (ValueError, json.JSONDecodeError) as err:
                raise ValueError(f"{path}:{n}: {err}") from None
    dupes = [i for i, c in Counter(q.id for q in questions).items() if c > 1]
    if dupes:
        raise ValueError(f"{path}: duplicate ids {dupes}")
    return questions


def write_ids(path: Path, questions: list[Question]) -> int:
    """Write the evidence IDs of ``questions`` back into ``path``.

    Only lines whose IDs changed are re-serialized; every other line is kept
    byte for byte, so hand edits and field order survive. Returns lines rewritten.
    """
    by_id = {q.id: q for q in questions}
    lines, changed = [], 0
    with path.open(encoding="utf-8", newline="") as f:  # keep CRLF/LF as found
        original = f.read().splitlines(keepends=True)
    for line in original:
        if line.strip():
            raw = json.loads(line)
            ids = [e.id for e in by_id[raw["id"]].evidence]
            if ids != [e["id"] for e in raw.get("evidence", [])]:
                for e, new_id in zip(raw["evidence"], ids, strict=True):
                    e["id"] = new_id
                ending = line[len(line.rstrip("\r\n")) :]
                line = json.dumps(raw, ensure_ascii=False) + ending
                changed += 1
        lines.append(line)
    if changed:
        with path.open("w", encoding="utf-8", newline="") as f:
            f.write("".join(lines))
    return changed


def _squash(text: str) -> str:
    return " ".join(text.split())


class Corpus:
    """Read-only view of the ingested chunks and XBRL company facts."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self._chunks: dict[str, dict[str, str]] = {}  # accession -> chunk_id -> text
        self._facts: dict[str, Any] = {}  # ticker -> companyfacts JSON
        manifest = data_dir / "raw" / "edgar" / "manifest.jsonl"
        rows = [json.loads(line) for line in manifest.read_text().splitlines() if line]
        self._ciks = {r["ticker"]: int(r["cik"]) for r in rows}
        self._tickers = {r["accession"]: r["ticker"] for r in rows}

    def chunks(self, accession: str) -> dict[str, str]:
        if accession not in self._chunks:
            ticker = self._tickers.get(accession)
            path = self.data_dir / "chunks" / f"{ticker}" / f"{accession}.jsonl"
            lines = (
                path.read_text(encoding="utf-8").splitlines() if path.exists() else []
            )
            self._chunks[accession] = {
                c["chunk_id"]: _squash(c["text"]) for c in map(json.loads, lines)
            }
        return self._chunks[accession]

    def annual_values(
        self, ticker: str, concept: str, fy: int, accession: str | None = None
    ) -> set[float]:
        """Values of ``concept`` for the period ending fiscal year ``fy``, as reported
        in that year's 10-K, or in ``accession`` if given."""
        if ticker not in self._facts:
            cik = self._ciks.get(ticker)
            path = (
                self.data_dir / "raw" / "edgar" / "companyfacts" / f"CIK{cik:010d}.json"
            )
            self._facts[ticker] = json.loads(path.read_text()) if cik else {"facts": {}}
        facts = [
            f
            for taxonomy in self._facts[ticker]["facts"].values()
            for unit in taxonomy.get(concept, {}).get("units", {}).values()
            for f in unit
            if f.get("form") == "10-K" and f.get("fp") == "FY" and _is_annual(f)
        ]
        own = [f for f in facts if f.get("fy") == fy]
        if not own:
            return set()
        end = max(f["end"] for f in own)  # the year's current period, not comparatives
        source = [f for f in facts if f["accn"] == accession] if accession else own
        return {float(f["val"]) for f in source if f["end"] == end}


def _is_annual(fact: dict[str, Any]) -> bool:
    if "start" not in fact:  # instant (balance sheet) fact
        return True
    days = (date.fromisoformat(fact["end"]) - date.fromisoformat(fact["start"])).days
    return 330 <= days <= 380


def evidence_problems(q: Question, corpus: Corpus) -> list[str]:
    problems = []
    for e in q.evidence:
        if m := _XBRL_ID.match(e.id):
            ticker, concept, fy = m[1], m[2], int(m[3])
            values = corpus.annual_values(ticker, concept, fy, e.accession)
            if e.value not in values:
                problems.append(f"{e.id}: value {e.value} not in XBRL {sorted(values)}")
        elif m := _CHUNK_ID.match(e.id):
            text = corpus.chunks(m[1]).get(e.id)
            if text is None:
                problems.append(f"{e.id}: no such chunk")
            elif _squash(e.quote or "") not in text:
                problems.append(f"{e.id}: quote not in chunk")
    if q.calc is not None and q.value is not None:
        try:
            names = {f"e{i}": e.value for i, e in enumerate(q.evidence)}
            # eval is acceptable here: calc comes from a reviewed file in the repo.
            result = float(eval(q.calc, {"__builtins__": {}}, names))
        except (SyntaxError, NameError, TypeError, ZeroDivisionError) as err:
            problems.append(f"calc {q.calc!r} failed: {err}")
        else:
            if abs(result - q.value) > CALC_TOLERANCE * abs(q.value):
                problems.append(
                    f"calc {q.calc!r} = {result:.6g}, but value is {q.value}"
                )
    return [f"{q.id}: {p}" for p in problems]


def repeated_quotes(q: Question, corpus: Corpus) -> list[str]:
    """Warnings for chunk quotes that other chunks of the same filing also hold."""
    warnings = []
    for e in q.evidence:
        m = _CHUNK_ID.match(e.id)
        if m and e.quote:
            copies = [
                cid
                for cid, text in corpus.chunks(m[1]).items()
                if cid != e.id and _squash(e.quote) in text
            ]
            if copies:
                warnings.append(f"{q.id}: {e.id}: quote also in {', '.join(copies)}")
    return warnings


def remap_chunks(q: Question, corpus: Corpus) -> Question:
    """Point each chunk evidence ID at the one chunk of its filing that holds the quote."""
    evidence = []
    for e in q.evidence:
        m = _CHUNK_ID.match(e.id)
        if m and e.quote:
            chunks = corpus.chunks(m[1])
            if _squash(e.quote) not in chunks.get(e.id, ""):
                hits = [cid for cid, text in chunks.items() if _squash(e.quote) in text]
                if len(hits) == 1:
                    e = replace(e, id=hits[0])
        evidence.append(e)
    return replace(q, evidence=tuple(evidence))


def summary(questions: list[Question]) -> str:
    types = Counter(q.type for q in questions)
    hard = Counter(h for q in questions for h in q.hard)
    lines = [f"{len(questions)} questions"]
    lines += [f"  type {t:<15} {n}" for t, n in sorted(types.items())]
    lines += [f"  hard {h:<15} {n}" for h, n in sorted(hard.items())]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check an eval dataset's gold evidence."
    )
    parser.add_argument(
        "path", type=Path, nargs="?", default=Path("evals/datasets/dev.jsonl")
    )
    parser.add_argument("--fix", action="store_true", help="re-map drifted chunk IDs")
    args = parser.parse_args(argv)

    questions = load(args.path)
    corpus = Corpus(Path(os.environ.get("DATA_DIR", "data")))
    if args.fix:
        questions = [remap_chunks(q, corpus) for q in questions]
        print(f"re-mapped chunk IDs on {write_ids(args.path, questions)} lines")
    problems = [p for q in questions for p in evidence_problems(q, corpus)]
    repeats = [w for q in questions for w in repeated_quotes(q, corpus)]
    print(summary(questions))
    if repeats:
        print(f"warning: {len(repeats)} gold quotes repeat within their filing")
        print("\n".join(f"  {w}" for w in repeats))
    print("\n".join(problems) if problems else "gold evidence OK")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
