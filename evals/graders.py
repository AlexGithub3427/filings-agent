"""Graders: score a system answer against a dataset question.

Numeric grader (EVL-3)
----------------------
``grade_numeric(answer, gold_value, gold_unit)`` reads the number from a free-text
answer and compares it with the gold value, which the dataset stores in base units
(D-EVL-1). Rules (D-EVL-9):

- **Which number:** the first one whose kind matches the gold unit. ``$`` amounts
  for ``USD`` and ``USD/share``; ``%``, "percent", "percentage points" or basis
  points for ``%``; any other number for ``shares`` and ``count`` (years and the
  day in a date are skipped). Answers must lead with the figure they claim.
- **Units:** scale words and abbreviations (thousand, million, bn, M, ...) are
  applied, so "$391.0 billion" and "$391,035 million" are the same number. Oil and
  gas volume prefixes count only when written onto a whole unit that ends there:
  k or M for thousand and MM for million, in any case ("201.8 Mboe/d", "202 kboe/d",
  "449.8 MMBoe", "2,000 Kbpd", "1,850 MB/D"); B for billion before boe ("1.2 BBOE");
  B and T before a lowercase cf ("1.2 Bcf", "12.5 Tcf", so the name "TCF" is not a
  unit). A free-standing M ("201.8 M boe/d") stays million. Dollar amounts are never
  volume-scaled ("$3.50 Mcf" is $3.50).
- **Sign:** a minus sign, accounting parentheses ("$(42,012)") or a direction word
  just before the number ("fell by", "net cash used of", "a loss of") make it
  negative. The sign must match the gold value.
- **Tolerance:** within 1% of the gold value. A ``%`` answer also passes if the
  gold value rounds to it at the precision it was written ("1.6%" for 1.625).
- **Accept range:** a question with ``accept: [lo, hi]`` is correct when the number
  is in that range instead, so its notes can allow a second legitimate derivation
  (D-EVL-22).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from evals.dataset import Evidence

TOLERANCE = 0.01

# Oil and gas volume prefixes, written onto the unit (Mboe/d, MMcf, Bcf).
_VOLUME_PREFIXES = {"k": 1e3, "m": 1e3, "mm": 1e6, "b": 1e9, "t": 1e12}

_SCALES = {
    "thousand": 1e3,
    "k": 1e3,
    "million": 1e6,
    "mn": 1e6,
    "mm": 1e6,
    "m": 1e6,
    "billion": 1e9,
    "bn": 1e9,
    "b": 1e9,
    "trillion": 1e12,
    "tn": 1e12,
    "t": 1e12,
}

# Units a k/M/MM prefix may be written onto; each must end the word.
_SMALL_UNITS = (
    r"boe(?:/d|d|pd)?|bbls?(?:/d|d)?|bopd|bod|b/d|bpd|bd|oe(?:bd|/d|d)|cf(?:e|/d|d|ed)?"
)

_QUANTITY = re.compile(
    r"""
    (?<![\w.,$])
    (?P<minus>[-−])?
    (?P<open>\(\s*)?
    (?P<dollar>\$|USD\s)?\s*
    (?P<minus2>[-−])?
    (?P<open2>\()?
    (?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d*\.\d+|\d+)(?![\d,]*\d)
    (?P<close>\))?
    (?:\s*(?P<scale>(?i:thousand|million|billion|trillion)s?|bn|mn|mm|tn|[KMBT])\b
      |\s*(?P<vol>(?i:mm|m|k)(?=(?i:{_SMALL_UNITS})(?![A-Za-z]))
        |(?i:b)(?=(?i:boe(?:/d|d|pd)?)(?![A-Za-z]))
        |[bBtT](?=cf[ed]?(?![A-Za-z]))))?
    (?:\s*(?P<pct>%|(?i:percent(?:age\s+points?)?|per\s+cent|pp|pts?|points?)\b)
      |\s*(?P<bps>(?i:basis\s+points?|bps)\b))?
    """.replace("{_SMALL_UNITS}", _SMALL_UNITS),
    re.VERBOSE,
)
# A direction word, then only filler words, right before the number.
_NEGATIVE_CUE = re.compile(
    r"""(?i)\b(?:
        fell|falls?|falling|dropped|drops?|declined?|declines|declining|
        decreased?|decreases|decreasing|lower|down|reduced|reduction|shrank|
        used|loss|losses|negative|outflows?|minus
    )(?:\s+(?:by|of|about|approximately|roughly|around|nearly|almost|some|an?|net))*
    \s*$""",
    re.VERBOSE,
)
_MONTH_BEFORE = re.compile(
    r"(?i)\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s*$"
)


@dataclass(frozen=True)
class Quantity:
    value: float  # in base units: dollars, percent, or a plain count
    kind: str  # "USD", "%" or "number"
    decimals: int  # digits written after the decimal point
    span: str  # the text it was read from


@dataclass(frozen=True)
class NumericGrade:
    correct: bool
    predicted: float | None  # None when the answer has no number of the gold's kind
    span: str = ""


def extract_quantities(text: str) -> list[Quantity]:
    """Every number in ``text``, in order, with its kind, scale and sign applied."""
    found = []
    for m in _QUANTITY.finditer(text):
        num, scale = m["num"], m["scale"]
        before = text[: m.start()]
        if m["dollar"]:
            kind = "USD"
        elif m["pct"] or m["bps"]:
            kind = "%"
        else:
            kind = "number"
            is_year = re.fullmatch(r"(19|20)\d\d", num) and not (scale or m["vol"])
            if is_year or _MONTH_BEFORE.search(before):
                continue
        value = float(num.replace(",", ""))
        if scale:
            value *= _SCALES[scale.lower().rstrip("s")]
        elif m["vol"] and not m["dollar"]:  # "$3.50 Mcf" is a price per Mcf
            value *= _VOLUME_PREFIXES[m["vol"].lower()]
        if m["bps"]:
            value /= 100
        parens = (m["open"] or m["open2"]) and m["close"]
        if m["minus"] or m["minus2"] or parens or _NEGATIVE_CUE.search(before):
            value = -value
        decimals = len(num.partition(".")[2])
        found.append(Quantity(value, kind, decimals, m[0].strip()))
    return found


def _kind_for(unit: str) -> str:
    return {"USD": "USD", "USD/share": "USD", "%": "%"}.get(unit, "number")


def grade_numeric(
    answer: str | float,
    gold_value: float,
    gold_unit: str,
    accept: tuple[float, float] | None = None,
) -> NumericGrade:
    """Grade ``answer`` (free text, or a number in base units) against the gold."""
    kind = _kind_for(gold_unit)
    q: Quantity | None
    if isinstance(answer, int | float):
        q = Quantity(float(answer), kind, -1, str(answer))
    else:
        q = next((x for x in extract_quantities(answer) if x.kind == kind), None)
    if q is None:
        return NumericGrade(False, None)
    if accept is not None:
        return NumericGrade(accept[0] <= q.value <= accept[1], q.value, q.span)
    error = abs(q.value - gold_value)
    correct = error <= TOLERANCE * abs(gold_value)
    if not correct and q.kind == "%" and q.decimals >= 0:
        correct = error <= 0.5 * 10**-q.decimals + 1e-9
    return NumericGrade(correct, q.value, q.span)


# Retrieval metrics (EVL-4, D-EVL-15): a system's ranked retrieved evidence IDs
# against the question's unique gold IDs (D-EVL-8).


def recall_at_k(retrieved: list[str], gold: set[str], k: int = 10) -> float:
    """Share of gold IDs among the first ``k`` retrieved."""
    return len(gold & set(retrieved[:k])) / len(gold)


def reciprocal_rank(retrieved: list[str], gold: set[str]) -> float:
    """1 / rank of the first gold ID retrieved; 0 if none is."""
    return next((1 / r for r, i in enumerate(retrieved, 1) if i in gold), 0.0)


# Answer-bearing retrieval (D-EVL-16): a retrieved text holds a gold evidence item
# if it contains the item's quote (chunk gold) or writes its value (xbrl gold).
_WRITTEN_NUMBER = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
_TABLE_SCALES = (1.0, 1e3, 1e6, 1e9)


def writes_value(text: str, value: float) -> bool:
    """True if ``text`` writes ``value`` in units, thousands, millions or billions.

    A written number matches when the value, at that scale, rounds to it at the
    precision written ("391,035" or "391.0" for 391,035,000,000). Sign is ignored,
    since tables show negatives in parentheses. Numbers with fewer than three
    significant digits are skipped: they match too much by chance.
    """
    for m in _WRITTEN_NUMBER.finditer(text):
        num = m[0].replace(",", "")
        if len(num.replace(".", "").lstrip("0")) < 3:
            continue
        written, decimals = float(num), len(num.partition(".")[2])
        for scale in _TABLE_SCALES:
            if abs(round(abs(value) / scale, decimals) - written) < 1e-9 * written:
                return True
    return False


def bears(text: str, evidence: Evidence) -> bool:
    """True if ``text`` holds ``evidence``: its quote, or else its value."""
    if evidence.quote is not None:
        return " ".join(evidence.quote.split()) in " ".join(text.split())
    return evidence.value is not None and writes_value(text, evidence.value)
