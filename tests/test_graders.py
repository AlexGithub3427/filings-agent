"""Tests for the numeric grader (EVL-3).

Figures are from the dev set's filings: Apple FY2024 net sales $391,035 million,
JPMorgan 2024 operating cash flow $(42,012) million, Microsoft FY2025 diluted EPS
$13.64, Walmart's operating margin change of 1.625%.
"""

from pathlib import Path

import pytest

from evals.dataset import Evidence, load
from evals.graders import (
    bears,
    extract_quantities,
    grade_numeric,
    recall_at_k,
    reciprocal_rank,
    writes_value,
)

DEV = Path(__file__).parent.parent / "evals" / "datasets" / "dev.jsonl"
APPLE_SALES = 391_035_000_000
JPM_CFO = -42_012_000_000


@pytest.mark.parametrize(
    "answer",
    [
        "$391,035 million",
        "$391.0 billion",
        "Apple's net sales were $391 billion.",
        "$391,035,000,000",
        "$391.035B",
        "USD 391,035 million",
        "In fiscal 2024 (ended September 28, 2024), net sales were $391.0 billion.",
    ],
)
def test_scales_and_formats_normalize(answer: str) -> None:
    assert grade_numeric(answer, APPLE_SALES, "USD").correct


@pytest.mark.parametrize(
    "answer",
    [
        "$391,035",  # missing scale
        "$391,035 thousand",  # wrong scale
        "$383.3 billion",  # fiscal 2023's figure
        "391,035 million",  # no currency marker: not a USD candidate
    ],
)
def test_wrong_scale_or_value_fails(answer: str) -> None:
    assert not grade_numeric(answer, APPLE_SALES, "USD").correct


def test_tolerance_is_one_percent() -> None:
    assert grade_numeric("$394.9 billion", APPLE_SALES, "USD").correct  # +0.99%
    assert not grade_numeric("$395.0 billion", APPLE_SALES, "USD").correct  # +1.01%


@pytest.mark.parametrize(
    "answer",
    [
        "Net cash used of $42,012 million",
        "-$42,012 million",
        "$-42.0 billion",
        "$(42,012) million",
        "(42,012) million, i.e. $(42,012) million",
        "negative $42.0 billion",
        "an outflow of approximately $42 billion",
    ],
)
def test_negative_forms(answer: str) -> None:
    assert grade_numeric(answer, JPM_CFO, "USD").correct


def test_sign_must_match() -> None:
    grade = grade_numeric("$42,012 million", JPM_CFO, "USD")
    assert not grade.correct
    assert grade.predicted == 42_012_000_000


def test_parenthetical_restatement_is_not_negative() -> None:
    assert grade_numeric("$391 billion ($391,035 million)", APPLE_SALES, "USD").correct
    q = extract_quantities("$391 billion ($391,035 million)")
    assert [x.value for x in q] == [391e9, 391_035e6]


def test_direction_word_only_applies_to_the_change() -> None:
    q = extract_quantities(
        "It fell by about 2.1 percentage points, from 12.8% to 10.7%"
    )
    assert [x.value for x in q] == [-2.1, 12.8, 10.7]
    assert [x.value for x in extract_quantities("Margin fell to 10.7%")] == [10.7]


def test_first_number_of_the_gold_kind_is_graded() -> None:
    answer = "Apple, by $1,860 million ($31,370 million vs $29,510 million)"
    assert grade_numeric(answer, 1_860_000_000, "USD").correct
    assert not grade_numeric(answer, 31_370_000_000, "USD").correct


def test_kinds_are_kept_apart() -> None:
    answer = "$89.3 billion (402 million shares), about 79.7% of net income"
    assert grade_numeric(answer, 79.72, "%").correct
    assert grade_numeric(answer, 402_000_000, "shares").correct
    assert grade_numeric(answer, 89.3e9, "USD").correct


def test_years_and_dates_are_not_counts() -> None:
    q = extract_quantities("As of September 28, 2024, in fiscal 2024, about 164,000")
    assert [(x.value, x.kind) for x in q] == [(164_000, "number")]


@pytest.mark.parametrize(
    ("answer", "gold", "correct"),
    [
        ("Occidental, by 201.8 Mboe/d.", 201_800, True),  # dev-066
        ("Occidental, by 201.8 MBoed.", 201_800, True),
        ("Occidental, by 202 thousand boe/d.", 201_800, True),
        ("Occidental, by 201,800 boe/d.", 201_800, True),
        ("EOG produced 449.8 MMBoe.", 449_800_000, True),
        ("Occidental, by 201.8 MMboe/d.", 201_800, False),  # MM is million
        ("EOG produced 201.8 M barrels.", 201_800, False),  # plain M stays million
        ("Occidental, by about 202 kboe/d.", 201_800, True),
        ("Occidental, by 201.8 mboe/d.", 201_800, True),  # any case
        ("XOM produced 4,333 koebd.", 4_333_000, True),
        ("Gas output was 2,533 mmcfd.", 2_533_000_000, True),
        ("Reserves rose by 1.2 Bcf.", 1_200_000_000, True),
        ("Proved reserves are 12.5 Tcf.", 12_500_000_000_000, True),
        ("Occidental, by 201.8 M boe/d.", 201_800, False),  # spaced M is million
        ("Occidental, by 201.8 M boe/d.", 201_800_000, True),
        ("EOG produced 201.8 boe/d.", 201.8, True),  # no prefix, no scale
        ("Production was 2010 Mboe/d.", 2_010_000, True),  # not a year
        ("Gas output was 1990 MMcf/d.", 1_990_000_000, True),
        ("Throughput was up 2,000 Kbpd.", 2_000_000, True),
        ("Throughput was up 2,000 kb/d.", 2_000_000, True),
        ("Crude runs were 1,850 MB/D.", 1_850_000, True),  # Phillips 66's unit
        ("Crude runs were 1,850 MBD.", 1_850_000, True),
        ("Oil output was 522 Mbod.", 522_000, True),
        ("Reserves were 1.2 BBOE.", 1_200_000_000, True),
        ("Reserves were 1.2 Bboe.", 1_200_000_000, True),
    ],
)
def test_oil_and_gas_volume_prefixes(answer: str, gold: float, correct: bool) -> None:
    assert grade_numeric(answer, gold, "count").correct is correct


def test_dollar_amounts_are_not_volume_scaled() -> None:
    assert grade_numeric("Gas sold for $3.50 Mcf.", 3.50, "USD/share").correct
    assert grade_numeric("Gas sold for $3.50 per Mcf.", 3.50, "USD/share").correct


@pytest.mark.parametrize(
    ("answer", "first"),
    [
        ("In 2021 TCF Financial merged with Huntington; 8,000 jobs.", 8_000),
        ("A 2023 MBO took it private; 8,000 jobs.", 8_000),
        ("5 Koenig plants employ 8,000 people.", 5),
        ("5 McFarland sites employ 8,000 people.", 5),
        ("Moe's has 5 Moe's stores and 8,000 jobs.", 5),
        ("5 MOE staff and 8,000 jobs.", 5),
    ],
)
def test_words_after_a_number_are_not_volume_units(answer: str, first: float) -> None:
    counts = [q for q in extract_quantities(answer) if q.kind == "number"]
    assert counts[0].value == first


@pytest.mark.parametrize(
    ("answer", "correct"),
    [
        ("Google Cloud, by about 15.8 percentage points.", True),  # dev-067, MD&A 20%
        ("Google Cloud, by about 16.1 percentage points.", True),
        ("Google Cloud, by 16.2 points.", True),
        ("Google Cloud, by 15.7 percentage points.", False),
        ("Google Cloud, by 16.3 percentage points.", False),
        ("AWS, by 16.1 percentage points lower.", True),  # sign follows the number
        ("Google Cloud fell by 16.1 percentage points.", False),
    ],
)
def test_accept_range_replaces_tolerance(answer: str, correct: bool) -> None:
    assert grade_numeric(answer, 16.12, "%", (15.8, 16.2)).correct is correct


def test_per_share() -> None:
    assert grade_numeric("Diluted EPS was $13.64.", 13.64, "USD/share").correct
    assert not grade_numeric("Diluted EPS was $13.50.", 13.64, "USD/share").correct
    # Known limit: basic EPS ($13.70) is 0.44% from diluted, inside the tolerance.
    assert grade_numeric("Basic EPS was $13.70.", 13.64, "USD/share").correct


def test_percent_stated_precision() -> None:
    assert grade_numeric("About 1.6%", 1.625, "%").correct  # 1.5% off, rounds to 1.6
    assert not grade_numeric("About 1.7%", 1.625, "%").correct
    assert grade_numeric("34%", 34.4, "%").correct
    assert not grade_numeric("34%", 34.6, "%").correct


def test_stated_precision_is_percent_only() -> None:
    assert not grade_numeric("$0.4 trillion", APPLE_SALES, "USD").correct


def test_percent_words_and_basis_points() -> None:
    assert grade_numeric("rose 150 basis points", 1.5, "%").correct
    assert grade_numeric("up 1.5 percentage points", 1.5, "%").correct
    assert grade_numeric("15.06 percent", 15.06, "%").correct


def test_no_number_of_the_gold_kind() -> None:
    grade = grade_numeric("The filings don't say.", APPLE_SALES, "USD")
    assert grade == grade_numeric("about 391,035 million", APPLE_SALES, "USD")
    assert not grade.correct and grade.predicted is None


def test_number_input() -> None:
    assert grade_numeric(391.5e9, APPLE_SALES, "USD").correct
    assert not grade_numeric(1.6, 1.625, "%").correct  # no stated precision


def test_every_dev_gold_answer_grades_correct() -> None:
    numeric = [q for q in load(DEV) if q.answer_type == "numeric"]
    assert numeric
    for q in numeric:
        assert q.value is not None and q.unit is not None
        grade = grade_numeric(q.answer, q.value, q.unit)
        assert grade.correct, (q.id, q.answer, grade)


@pytest.mark.parametrize(
    ("retrieved", "recall", "rr"),
    [
        (["a", "x", "b"], 1.0, 1.0),
        (["x", "y", "b"], 0.5, 1 / 3),
        (["x"] * 10 + ["a"], 0.0, 1 / 11),  # beyond the top 10: rank still counts
        ([], 0.0, 0.0),
    ],
)
def test_retrieval_metrics(retrieved: list[str], recall: float, rr: float) -> None:
    gold = {"a", "b"}
    assert recall_at_k(retrieved, gold, 10) == recall
    assert reciprocal_rank(retrieved, gold) == pytest.approx(rr)


# Apple FY2024 10-K income statement, in millions.
APPLE_TABLE = (
    "Net sales:\nProducts $ 294,866 $ 298,085\nTotal net sales 391,035 383,285"
)


@pytest.mark.parametrize(
    ("text", "value", "expected"),
    [
        (APPLE_TABLE, 391035e6, True),  # table in millions
        ("Net sales were $391.0 billion.", 391035e6, True),  # rounded, in billions
        ("Diluted earnings per share $ 13.64", 13.64, True),
        ("Net cash used in operating activities (42,012)", -42012e6, True),
        (APPLE_TABLE, 391036e6, False),
        ("Diluted earnings per share $ 13.70", 13.64, False),
        ("in fiscal 2024 ... 4 segments", 4.27, False),  # under 3 digits: skipped
    ],
)
def test_writes_value(text: str, value: float, expected: bool) -> None:
    assert writes_value(text, value) is expected


def test_bears_matches_quote_ignoring_whitespace_or_else_value() -> None:
    quote = Evidence("chunk:x:1", quote="Total net sales 391,035")
    assert bears("Total  net sales\n391,035 383,285", quote)
    assert not bears("Total net sales 383,285", quote)
    assert bears(APPLE_TABLE, Evidence("xbrl:AAPL:Revenues:2024", value=391035e6))
