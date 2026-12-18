import json
import logging
from collections import Counter
from pathlib import Path

import pytest

from ingest.fetch import Filing
from ingest.parse import (
    Heading,
    Line,
    Section,
    Style,
    _own_ranges,
    cited_page_ranges,
    contents_entries,
    find_headings,
    fiscal_year,
    html_to_lines,
    index_entries,
    missing_items,
    page_numbers,
    parse_all,
    split_sections,
    subheadings,
)

FIXTURES = Path(__file__).parent / "fixtures"
PAGE_BREAK = '<hr style="page-break-after:always"/>'


def sections(fixture: str) -> dict[str, Section]:
    html = (FIXTURES / fixture).read_text(encoding="utf-8")
    return {s.item: s for s in split_sections(html_to_lines(html))}


def lines_of(*texts: str) -> list[Line]:
    return [Line(t, 0) for t in texts]


# --- text extraction -------------------------------------------------------------


def test_html_to_lines_drops_hidden_xbrl_and_splits_pages() -> None:
    html = (
        "<html><body><div style='display:none'><ix:header>dei:Context</ix:header></div>"
        "<div><span>Item&#160;1.</span> <span>Business</span></div><p>Text</p>"
        f"{PAGE_BREAK}<table><tr><td>Net sales</td><td>$ 391,035</td></tr></table>"
        "</body></html>"
    )
    assert html_to_lines(html) == [
        Line("Item 1. Business", 0),
        Line("Text", 0),
        Line("Net sales $ 391,035", 1),
    ]


def test_html_to_lines_marks_emphasized_lines_outside_tables() -> None:
    html = (
        "<div><span style='font-weight:700;font-size:9pt'>Liquidity</span></div>"
        "<div><span style='font-weight:normal'>Body text</span></div>"
        "<div style='font-weight:bold'><span style='font-weight:400'>Reset</span></div>"
        "<p><b>Bold</b> then plain</p>"
        "<p><i>Italic</i><br/><u>After a break</u></p>"
        "<table><tr><td><b>2024</b></td></tr></table>"
        "<p style='font-size:16px'><strong>Sized</strong></p>"
    )
    bold9 = Style(bold=True, size=9.0)
    assert [(line.text, line.style) for line in html_to_lines(html)] == [
        ("Liquidity", bold9),
        ("Body text", None),  # font-weight:normal is not bold
        ("Reset", None),  # a child's weight overrides its parent's
        ("Bold then plain", None),  # mixed styles
        ("Italic", Style(italic=True)),
        ("After a break", Style(underline=True)),  # <br/> closes nothing
        ("2024", None),  # table cells are never headings
        ("Sized", Style(bold=True, size=12.0)),  # 16px = 12pt
    ]


def styled(text: str, style: Style | None = None) -> Line:
    return Line(text, 0, style)


def test_subheadings_rank_by_size_then_first_appearance() -> None:
    bold, italic = Style(bold=True, size=10), Style(italic=True, size=10)
    big = Style(bold=True, size=12)
    lines = [
        styled("Overview", bold),
        styled("Body."),
        styled("Free Cash Flow", italic),
        styled("Body."),
        styled("Results of Operations", big),  # larger font outranks earlier styles
        styled("Liquidity", bold),
    ]
    assert subheadings(lines, Counter()) == [
        Heading(0, 1),
        Heading(2, 2),
        Heading(4, 0),
        Heading(5, 1),
    ]


def test_subheadings_skip_notes_captions_and_running_headers() -> None:
    bold, italic = Style(bold=True), Style(italic=True)
    lines = [
        styled("PART II", bold),  # running header
        styled("Comparisons below are for 2024 versus 2023.", italic),  # a note
        styled("We face intense competition across all markets.", bold),  # risk factor
        styled("(In millions, except per share amounts)", bold),
        styled("2024", bold),
        styled("Long emphasized paragraph. " * 20, bold),
    ]
    assert subheadings(lines, Counter({"part ii": 15})) == [Heading(2, 0)]


def test_fiscal_year_reads_the_dei_tag() -> None:
    html = (
        '<ix:nonNumeric name="dei:DocumentFiscalYearFocus" contextRef="c-1">'
        '<span style="font-weight:bold">2023</span></ix:nonNumeric>'
    )
    assert fiscal_year(html, "2023-06-30") == 2023
    # Walmart's year ending January 2024 is its fiscal 2024; Target's ending
    # February 2024 is fiscal 2023. Without the tag, fall back to the report date.
    assert fiscal_year("<html></html>", "2024-01-31") == 2024


def test_page_numbers_come_from_the_footer() -> None:
    lines = [
        Line("body", 0),
        Line("52", 0),
        Line("JPMorgan Chase & Co./2024 Form 10-K", 0),
        Line("body", 1),
        Line("Apple Inc. | 2024 Form 10-K | 26", 1),  # not a bare number: unnumbered
    ]
    assert page_numbers(lines) == {0: 52}


def test_page_numbers_read_running_footers_when_bare_numbers_are_rare() -> None:
    # Bank of America prints "29 Bank of America" or "Bank of America 74".
    footers = ["29 Bank of America", "Bank of America 30", "31 Bank of America"]
    lines = [Line(t, page) for page, f in enumerate(footers) for t in ("body", f)]
    lines += [Line("Total revenue 412", 3)]  # a one-off table line, not a footer
    assert page_numbers(lines) == {0: 29, 1: 30, 2: 31}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("appears on pages 52–167.", [(52, 167)]),
        ("on pages 131-138 for a discussion", [(131, 138)]),
        ("see page 41, and pages 10 through 12", [(41, 41), (10, 12)]),
        ("Refer to Item 10.", []),
    ],
)
def test_cited_page_ranges(text: str, expected: list[tuple[int, int]]) -> None:
    assert cited_page_ranges(text) == expected


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        # "read in conjunction with the financial statements on pages 172-321":
        # overlaps Item 8's first range, so it is Item 8's, not Item 7's.
        ("7", [(52, 167)]),
        # The glossary range overlaps no other Item's first range: kept.
        ("8", [(169, 321), (327, 333)]),
        # A first range is always kept, even inside another Item's (7A in 7).
        ("7A", [(141, 149)]),
        ("9", []),
    ],
)
def test_own_ranges_drop_ranges_another_item_claims(
    item: str, expected: list[tuple[int, int]]
) -> None:
    cited = {
        "7": [(52, 167), (172, 321)],
        "7A": [(141, 149)],
        "8": [(169, 321), (327, 333)],
        "9": [],
    }
    assert _own_ranges(item, cited) == expected


def test_contents_entries_group_headings_have_no_page() -> None:
    entries = contents_entries(
        [
            "Management's Discussion and Analysis of",
            "Financial Condition and Results of Operations",
            "Key Financial Results",
            "35",
            "Consolidated Financial Statements",
            "Reports of Management",
            "61",
        ]
    )
    assert [(e.title, e.page) for e in entries] == [
        (
            "Management's Discussion and Analysis of Financial Condition and Results of Operations",
            None,
        ),
        ("Key Financial Results", 35),
        ("Consolidated Financial Statements", None),
        ("Reports of Management", 61),
    ]


# --- heading selection -----------------------------------------------------------


def test_find_headings_skips_toc_entries_and_running_headers() -> None:
    lines = lines_of(
        "Item 1.",  # table of contents
        "Item 7.",
        "Item 1",  # running page header, repeated below
        "ITEM 1. BUSINESS",
        "We make things. " * 20,
        "Item 1",
        "More business. " * 20,
        "Item 1",
        "ITEM 7. MANAGEMENT'S DISCUSSION AND ANALYSIS",
        "Revenue grew. " * 20,
    )
    assert find_headings(lines) == {"1": 3, "7": 8}


def test_find_headings_reads_combined_items() -> None:
    # COP, OXY, PSX, VLO head Items 1 and 2 together; the heading is Item 1's.
    for heading in (
        "Items 1 and 2. Business and Properties",
        "ITEMS 1. and 2. BUSINESS",
    ):
        lines = lines_of(
            heading, "We explore. " * 30, "Item 1A. Risk Factors", "x" * 99
        )
        assert find_headings(lines) == {"1": 0, "1A": 2}


def test_find_headings_keeps_standard_item_order() -> None:
    # A stray "Item 1A" line after Item 7 cannot become Item 1A's heading.
    lines = lines_of(
        "Item 1A. Risk Factors",
        "Risks. " * 50,
        "Item 7. MD&A",
        "Results. " * 10,
        "Item 1A. Risk Factors discussed above",
        "Discussion. " * 100,
    )
    assert find_headings(lines)["1A"] == 0


def test_missing_items_counts_stubs_as_missing() -> None:
    found = [Section(i, f"Item {i}.", "x" * 500) for i in ("1", "1A", "7", "8")]
    found.append(Section("7A", "Item 7A.", "See page 41."))
    assert missing_items(found) == ["7A"]


# --- real filings (trimmed to a few pages; see each fixture's header comment) ----


def test_standard_filing_aapl() -> None:
    s = sections("aapl-20240928-pages.htm")
    assert missing_items(list(s.values())) == []
    assert s["1"].title == "Item 1. Business"
    assert s["7"].text.startswith("The following discussion should be read")
    assert s["7A"].text.startswith("The Company is exposed to economic risk")
    assert "Item 8" not in s["7A"].text
    assert all(sec.cross_reference is None for sec in s.values())


def test_subheadings_nest_aapl() -> None:
    s = sections("aapl-20240928-pages.htm")["1"]
    lines = s.text.split("\n")
    found = [(h.rank, lines[h.line]) for h in s.headings]
    assert found[:4] == [
        (0, "Company Background"),
        (0, "Products"),
        (1, "iPhone"),
        (1, "Mac"),
    ]


def test_running_page_headers_are_not_headings_msft() -> None:
    s = sections("msft-20230630-pages.htm")
    assert s["1"].title == "ITEM 1. BUSINESS"
    assert s["1"].text.startswith("GENERAL")
    assert s["1A"].title == "ITEM 1A. RISK FACTORS"


def test_cross_references_to_cited_pages_jpm() -> None:
    s = sections("jpm-20241231-pages.htm")
    for item in ("7", "7A", "8"):
        assert s[item].cross_reference
    assert "appears on pages 52" in (s["7"].cross_reference or "")
    assert "The following is Management" in s["7"].text
    # Item 7 also cites the financial statements as context; they stay in Item 8.
    assert "Report of Independent Registered Public Accounting Firm" not in s["7"].text
    assert s["7A"].text.startswith("MARKET RISK MANAGEMENT")
    assert s["8"].text.startswith(
        "Report of Independent Registered Public Accounting Firm"
    )
    # Item 8's second range (the glossary) is claimed by no other Item, so it is kept.
    assert "Glossary of Terms and Acronyms" in s["8"].text
    # The back-section pages sit physically under Item 15 but are claimed elsewhere;
    # pages no pointer cites (supplementary data, printed page 322) stay there.
    assert "Glossary of Terms and Acronyms" not in s["15"].text
    assert "Supplementary Information" in s["15"].text
    assert "The following is Management" not in s["15"].text
    assert "MARKET RISK MANAGEMENT" not in s["15"].text
    assert s["15"].text.startswith("1 Financial statements")


def test_cross_references_via_contents_page_cvx() -> None:
    s = sections("cvx-20251231-pages.htm")
    assert "Financial Table of Contents" in (s["7"].cross_reference or "")
    assert "Key Financial Results" in s["7"].text
    assert "Financial and Derivative Instrument Market Risk" in s["7A"].text
    assert "Key Financial Results" not in s["7A"].text
    assert "Responsibility for Financial Statements" in s["8"].text
    assert "Responsibility for Financial Statements" not in s["7"].text
    # Item 8 runs until the next Item heading (Item 15), not into it.
    assert "The following documents are filed" not in s["8"].text
    assert s["15"].text.startswith("(a)The following documents are filed")


def test_index_only_filing_cross_reference_c() -> None:
    # Citi has no Item headings; its cross-reference index maps Items to pages.
    s = sections("c-20251231-pages.htm")
    assert missing_items(list(s.values())) == []
    assert s["1"].title == "Item 1. Business"
    assert s["1"].text.startswith("OVERVIEW")
    assert s["1A"].text.startswith("RISK FACTORS")
    # Pages 8-36 are listed under Item 1 (4-36) and Item 7 (8-36): the narrower wins.
    assert s["7"].text.startswith("MANAGEMENT")
    assert "MANAGEMENT" not in s["1"].text
    # Pages 64-120 tie between Items 7 and 7A: the earlier Item keeps them.
    assert "MANAGING GLOBAL RISK" in s["7"].text
    # Page 165 is in Item 8 (134-298) and Item 7A (165-169): 7A's range is narrower.
    assert s["7A"].text.startswith("4. INTEREST INCOME AND EXPENSE")
    assert s["8"].text.startswith("CONSOLIDATED FINANCIAL STATEMENTS")
    assert "INTEREST INCOME AND EXPENSE" not in s["8"].text


def test_index_entries_continue_page_ranges_across_lines() -> None:
    lines = lines_of(
        "1. Business 4\u201336, 121\u2013127,",
        "129, 160\u2013164,",
        "299\u2013300",
        "3. Legal Proceedings\u2014See Note 30 to the Statements 287\u2013293",
        "11. Executive Compensation **",
    )
    assert index_entries(lines) == {
        "1": ("Business", [(4, 36), (121, 127), (129, 129), (160, 164), (299, 300)]),
        # "Note 30" is in the title, not a page.
        "3": ("Legal Proceedings\u2014See Note 30 to the Statements", [(287, 293)]),
    }


def test_index_only_filing_contents_table_ms() -> None:
    # Morgan Stanley's contents table lists title, Item ("I 1", "1A") and first page.
    s = sections("ms-20251231-pages.htm")
    assert missing_items(list(s.values())) == []
    assert s["1"].title == "Item 1. Business"
    assert "Business\nOverview" in s["1"].text
    assert "Risk Factors" in s["1A"].text.split("\n")[1]
    # Each Item runs until the next listed Item starts.
    assert "Risk Factors\nFor a discussion" not in s["1"].text
    assert "REPORT OF INDEPENDENT REGISTERED" in s["8"].text
    assert "REPORT OF INDEPENDENT REGISTERED" not in s["7A"].text


def test_item_8_stub_resolves_to_back_statements_tjx() -> None:
    s = sections("tjx-20260131-pages.htm")
    assert "pages F-1 through F-38" in (s["8"].cross_reference or "")
    assert s["8"].text.startswith(
        "Report of Independent Registered Public Accounting Firm"
    )
    assert s["8"].text.endswith("F-38")
    # The statements sit after the signatures, physically under Item 16, which
    # keeps its own text and the F-1 index page that lists them.
    assert "To the Board of Directors" in s["8"].text
    assert "To the Board of Directors" not in s["16"].text
    assert "SIGNATURES" in s["16"].text


# --- parse_all -------------------------------------------------------------------


def filing(ticker: str, path: str) -> Filing:
    return Filing(
        ticker, 1, "10-K", f"{ticker}-acc", "2024-11-01", "2024-09-28", "x.htm", path
    )


def test_parse_all_logs_failures_and_continues(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "good.htm").write_text(
        (FIXTURES / "aapl-20240928-pages.htm").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (raw / "empty.htm").write_text("<html><body>No items here</body></html>")
    filings = [
        filing("AAPL", "good.htm"),
        filing("BAD", "empty.htm"),
        filing("GONE", "missing.htm"),
    ]

    with caplog.at_level(logging.INFO, logger="ingest.parse"):
        parsed = parse_all(raw, tmp_path / "parsed", filings)

    assert [p.ticker for p in parsed] == ["AAPL"]
    assert "BAD BAD-acc: parse failed" in caplog.text
    assert "GONE GONE-acc: parse failed" in caplog.text
    assert "found in 1/3 filings" in caplog.text
    out = json.loads((tmp_path / "parsed" / "AAPL" / "AAPL-acc.json").read_text())
    assert out["missing_items"] == []
    assert out["fiscal_year"] == 2024  # fixture has no dei tag: from the report date
    assert {"1", "1A", "7", "7A", "8"} <= {s["item"] for s in out["sections"]}


def test_parse_all_warns_on_repeated_fiscal_years(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # Two filings of one company tagged with the same year (Kroger's tagging errors).
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "a.htm").write_text(
        (FIXTURES / "aapl-20240928-pages.htm").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    filings = [filing("AAPL", "a.htm"), filing("AAPL", "a.htm")]
    with caplog.at_level(logging.WARNING, logger="ingest.parse"):
        parse_all(raw, tmp_path / "parsed", filings)
    assert "AAPL: 2 filings tagged fiscal 2024" in caplog.text
