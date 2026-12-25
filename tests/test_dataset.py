"""Tests for the eval dataset schema and gold-evidence checker.

Fixtures are cut from Walmart's fiscal 2024 10-K (0000104169-24-000056), which
restated fiscal 2023 diluted EPS from $4.27 to $1.42 for a 3-for-1 stock split.
"""

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from evals.dataset import (
    Corpus,
    Evidence,
    evidence_problems,
    load,
    parse_question,
    remap_chunks,
    repeated_quotes,
    write_ids,
)

FIXTURES = Path(__file__).parent / "fixtures" / "dataset"
ACC = "0000104169-24-000056"
SPLIT = "On February 23, 2024, the Company effected a 3-for-1 forward split"


@pytest.fixture(scope="module")
def corpus() -> Corpus:
    return Corpus(FIXTURES)


def row(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "t-1",
        "question": "What was Walmart's fiscal 2024 diluted EPS?",
        "answer_type": "numeric",
        "answer": "$1.91",
        "value": 1.91,
        "unit": "USD/share",
        "evidence": [{"id": "xbrl:WMT:EarningsPerShareDiluted:2024", "value": 1.91}],
        "type": "lookup",
    }
    return {**base, **overrides}


# --- schema ---


def test_valid_row_parses() -> None:
    q = parse_question(row(hard=["fiscal-year"]))
    assert q.evidence == (
        Evidence(id="xbrl:WMT:EarningsPerShareDiluted:2024", value=1.91),
    )
    assert q.hard == ("fiscal-year",)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"type": "multi-hop"}, "type"),
        ({"hard": ["tricky"]}, "hard cases"),
        ({"unit": None}, "value and unit"),
        ({"unit": "millions"}, "unit"),
        ({"answer_type": "text"}, "value and unit"),
        ({"type": "unanswerable"}, "abstain answers"),
        ({"evidence": []}, "need gold evidence"),
        ({"evidence": [{"id": f"chunk:{ACC}:64"}]}, "needs a quote"),
        ({"evidence": [{"id": "table:x:1", "value": 1}]}, "evidence ID"),
        ({"surprise": 1}, "unexpected keyword"),
        ({"accept": [1.95, 2.0]}, "must contain value"),
        ({"accept": [1.9]}, "accept is"),
        (
            {
                "answer_type": "abstain",
                "type": "unanswerable",
                "value": None,
                "unit": None,
                "accept": [1, 2],
            },
            "only for numeric",
        ),
    ],
)
def test_schema_errors(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_question(row(**overrides))


def test_accept_parses_as_range() -> None:
    assert parse_question(row(accept=[1.89, 1.93])).accept == (1.89, 1.93)


def test_abstain_needs_no_evidence() -> None:
    q = parse_question(
        row(
            answer_type="abstain",
            value=None,
            unit=None,
            evidence=[],
            type="unanswerable",
        )
    )
    assert q.evidence == ()


def test_load_rejects_duplicate_ids(tmp_path: Path) -> None:
    path = tmp_path / "dev.jsonl"
    path.write_text(f"{json.dumps(row())}\n{json.dumps(row())}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        load(path)


# --- XBRL facts ---


def test_annual_value_is_as_first_reported(corpus: Corpus) -> None:
    assert corpus.annual_values("WMT", "EarningsPerShareDiluted", 2023) == {4.27}


def test_annual_value_from_later_filing_is_restated(corpus: Corpus) -> None:
    assert corpus.annual_values("WMT", "EarningsPerShareDiluted", 2023, ACC) == {1.42}


def test_comparative_years_are_not_the_current_year(corpus: Corpus) -> None:
    # The fiscal 2024 10-K also reports fiscal 2022 and 2023; only the 2024 period counts.
    assert corpus.annual_values("WMT", "EarningsPerShareDiluted", 2024) == {1.91}


def test_instant_facts_are_annual(corpus: Corpus) -> None:
    assert len(corpus.annual_values("WMT", "Assets", 2024)) == 1


def test_unknown_concept_or_year_is_empty(corpus: Corpus) -> None:
    assert corpus.annual_values("WMT", "NoSuchConcept", 2024) == set()
    assert corpus.annual_values("WMT", "EarningsPerShareDiluted", 2030) == set()


# --- evidence checks ---


def test_correct_evidence_has_no_problems(corpus: Corpus) -> None:
    q = parse_question(
        row(
            value=1.42,
            evidence=[
                {
                    "id": "xbrl:WMT:EarningsPerShareDiluted:2023",
                    "value": 1.42,
                    "accession": ACC,
                },
                {"id": f"chunk:{ACC}:64", "quote": SPLIT},
            ],
        )
    )
    assert evidence_problems(q, corpus) == []


def test_wrong_xbrl_value_is_flagged(corpus: Corpus) -> None:
    q = parse_question(
        row(evidence=[{"id": "xbrl:WMT:EarningsPerShareDiluted:2023", "value": 1.42}])
    )
    [problem] = evidence_problems(q, corpus)
    assert "not in XBRL [4.27]" in problem


def test_quote_must_be_in_its_chunk(corpus: Corpus) -> None:
    q = parse_question(
        row(evidence=[{"id": f"chunk:{ACC}:64", "quote": "a 2-for-1 split"}])
    )
    assert evidence_problems(q, corpus) == [f"t-1: chunk:{ACC}:64: quote not in chunk"]


def test_quote_matching_ignores_whitespace(corpus: Corpus) -> None:
    spaced = SPLIT.replace(" ", "\n  ")
    q = parse_question(row(evidence=[{"id": f"chunk:{ACC}:64", "quote": spaced}]))
    assert evidence_problems(q, corpus) == []


def test_missing_chunk_is_flagged(corpus: Corpus) -> None:
    q = parse_question(row(evidence=[{"id": f"chunk:{ACC}:9999", "quote": SPLIT}]))
    assert evidence_problems(q, corpus) == [f"t-1: chunk:{ACC}:9999: no such chunk"]


def test_calc_must_match_value(corpus: Corpus) -> None:
    evidence = [
        {"id": "xbrl:WMT:EarningsPerShareDiluted:2024", "value": 1.91},
        {
            "id": "xbrl:WMT:EarningsPerShareDiluted:2023",
            "value": 1.42,
            "accession": ACC,
        },
    ]
    good = parse_question(
        row(evidence=evidence, value=34.51, unit="%", calc="(e0 - e1) / e1 * 100")
    )
    assert evidence_problems(good, corpus) == []
    bad = replace(good, value=30.0)
    [problem] = evidence_problems(bad, corpus)
    assert "calc" in problem and "34.5" in problem


def test_repeated_quotes_are_reported(corpus: Corpus) -> None:
    # SPLIT appears in chunk 64 (Item 7) and chunk 98 (Item 8) of the same filing.
    q = parse_question(row(evidence=[{"id": f"chunk:{ACC}:64", "quote": SPLIT}]))
    assert repeated_quotes(q, corpus) == [
        f"t-1: chunk:{ACC}:64: quote also in chunk:{ACC}:98"
    ]
    assert evidence_problems(q, corpus) == []  # a warning, not a failure
    unique = "Common Stock Split On February 23, 2024"  # only in chunk 98
    q = parse_question(row(evidence=[{"id": f"chunk:{ACC}:98", "quote": unique}]))
    assert repeated_quotes(q, corpus) == []


# --- re-mapping after re-chunking ---


def test_remap_moves_id_to_chunk_holding_quote(corpus: Corpus) -> None:
    quote = (
        "Common Stock Split On February 23, 2024"  # only in the Item 8 note, chunk 98
    )
    q = parse_question(row(evidence=[{"id": f"chunk:{ACC}:64", "quote": quote}]))
    assert remap_chunks(q, corpus).evidence[0].id == f"chunk:{ACC}:98"


def test_remap_leaves_ambiguous_quotes_alone(corpus: Corpus) -> None:
    # SPLIT appears in both chunk 64 and chunk 98, so a stale ID can't be resolved.
    q = parse_question(row(evidence=[{"id": f"chunk:{ACC}:1", "quote": SPLIT}]))
    assert remap_chunks(q, corpus) == q


def test_write_ids_rewrites_only_remapped_lines(tmp_path: Path, corpus: Corpus) -> None:
    stale = row(
        id="t-1",
        evidence=[{"id": f"chunk:{ACC}:64", "quote": "Common Stock Split On"}],
        value=3,
        unit="count",
    )
    # Hand-edited style (compact separators, an abstain row with empty evidence)
    # must survive byte for byte.
    untouched = json.dumps(
        row(
            id="t-2",
            answer_type="abstain",
            value=None,
            unit=None,
            evidence=[],
            type="unanswerable",
        ),
        separators=(",", ":"),
    )
    path = tmp_path / "dev.jsonl"
    path.write_text(f"{json.dumps(stale)}\n{untouched}\n", encoding="utf-8")

    questions = [remap_chunks(q, corpus) for q in load(path)]
    assert write_ids(path, questions) == 1

    first, second = path.read_text(encoding="utf-8").splitlines()
    assert json.loads(first)["evidence"][0]["id"] == f"chunk:{ACC}:98"
    assert second == untouched
