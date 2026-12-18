"""Section parser: splits a 10-K primary document into its Items.

Steps:

1. HTML -> pages of text lines. Pages split at CSS page breaks, and each page's
   printed number is read from its footer.
2. Item headings ("Item 7. Management's Discussion ...") are located. Table-of-contents
   entries and running page headers that also start with "Item N" are skipped.
3. Cross-referenced Items are resolved. Some filers (JPM, CVX) put MD&A and the
   financial statements in a back section and leave Items 7, 7A and 8 as one-line
   pointers. A pointer that cites pages ("appears on pages 52-167") takes its first
   range, plus any later range that no other Item's first range overlaps: in "read in
   conjunction with the financial statements on pages 172-321", those pages belong to
   Item 8, whose pointer cites them first. A pointer that cites no pages is looked up
   for Items 7, 7A and 8 in a contents page that follows them (CVX's "Financial Table
   of Contents"). Resolved pages are removed from whichever
   Item physically contains them, so no text is assigned to an Item by position
   when the filing says it belongs elsewhere.
4. Sub-headings inside each Item are marked from their HTML styling (a whole line in
   bold, italic or underline, outside a table), with a rank for nesting. The
   chunker builds each chunk's section path from them.

A parse that finds no Items raises ``ParseError``; ``parse_all`` logs it and moves on.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from ingest.fetch import Filing

log = logging.getLogger(__name__)

ITEM_ORDER = [
    "1",
    "1A",
    "1B",
    "1C",
    "2",
    "3",
    "4",
    "5",
    "6",
    "7",
    "7A",
    "8",
    "9",
    "9A",
    "9B",
    "9C",
    "10",
    "11",
    "12",
    "13",
    "14",
    "15",
    "16",
]
REQUIRED_ITEMS = ("1", "1A", "7", "7A", "8")
# A required Item with less body text than this counts as not found (e.g. an
# unresolved cross-reference stub).
MIN_BODY_CHARS = 200
# A body this short may be a cross-reference stub worth resolving.
MAX_STUB_CHARS = 1500
MAX_HEADING_CHARS = 200
# Risk-factor sub-headings are whole sentences; emphasized lines longer than this
# are paragraphs (e.g. an italic introduction), not headings.
MAX_SUBHEADING_CHARS = 300
# A heading-like line repeated this often is a running page header, not a heading.
RUNNING_HEADER_MIN_REPEATS = 3

_BLOCK_TAGS = frozenset(
    [
        "p",
        "div",
        "br",
        "tr",
        "li",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "table",
        "section",
    ]
)
_HIDDEN_TAGS = frozenset({"ix:header", "script", "style", "head"})
_VOID_TAGS = frozenset(
    ["br", "hr", "img", "meta", "link", "input", "col", "wbr", "area", "base"]
)
_PAGE_BREAK = re.compile(r"page-break-(?:before|after)\s*:\s*always", re.IGNORECASE)
_CSS_WEIGHT = re.compile(
    r"font-weight\s*:\s*(bold|bolder|normal|lighter|\d{3})", re.IGNORECASE
)
_CSS_ITALIC = re.compile(r"font-style\s*:\s*(\w+)", re.IGNORECASE)
_CSS_UNDERLINE = re.compile(r"text-decoration[\w-]*\s*:[^;]*underline", re.IGNORECASE)
_CSS_SIZE = re.compile(r"font-size\s*:\s*(\d+(?:\.\d+)?)\s*(pt|px)", re.IGNORECASE)
# "Items 1 and 2. Business and Properties" (COP, OXY, PSX, VLO) heads the first Item.
_HEADING = re.compile(
    r"^items?\s*(\d{1,2}[a-c]?)(?:\.?\s*(?:and|&)\s*\d{1,2}[a-c]?)?"
    r"\s*(?:[.:\-\u2013\u2014]\s*|\s+|$)(.*)$",
    re.IGNORECASE,
)
_PAGE_NUMBER = re.compile(r"^\d{1,3}$")
# A number before or after a footer's text: "29 Bank of America", "Bank of America 74".
_FOOTER_NUMBER = re.compile(r"^(?:(\d{1,3})\s+(\D.*)|(.*\D)\s+(\d{1,3}))$")
_LETTER = re.compile(r"[A-Za-z]")
_FISCAL_YEAR_TAG = re.compile(
    r'name="dei:DocumentFiscalYearFocus"[^>]*>\s*(?:<[^>]+>\s*)*(\d{4})'
)
# Filer tagging errors: DocumentFiscalYearFocus contradicts the filing's own text.
FISCAL_YEAR_OVERRIDES = {
    # Kroger names years by their start; these tag the year they end in.
    "0001558370-24-004603": 2023,  # KR, 53 weeks ended Feb 3, 2024: "fiscal year 2023"
    "0001558370-25-004267": 2024,  # KR, 52 weeks ended Feb 1, 2025: "2024"
}
_DASH = r"\s*(?:-|\u2013|\u2014|through|to)\s*"
_CITED_PAGES = re.compile(
    rf"\bpages?\s+(\d{{1,3}})(?:{_DASH}(\d{{1,3}}))?", re.IGNORECASE
)

# Contents-page lookup for pointers that cite no pages: (match a group heading or a
# numbered entry, phrase it must contain).
_CONTENTS_KEYS = {
    "7": ("group", "discussion and analysis"),
    "7A": ("entry", "market risk"),
    "8": ("group", "financial statements"),
}
_MIN_CONTENTS_ENTRIES = 10

# Item 8 stubs that point to statements printed in Part IV or on F-pages (ORCL, NVDA,
# TJX, EOG): the statements start on the first page topped by the auditor's report and
# end before the next Item heading, an exhibits or signatures page, or the document end.
_AUDITOR_REPORT = re.compile(
    r"^reports? of independent registered public accounting firm", re.IGNORECASE
)
_BACK_SECTION_END = re.compile(
    r"^(?:exhibit index|exhibits|signatures?)$", re.IGNORECASE
)
_RUNNING_LINK = "table of contents"  # a link at the top of every page, skipped
_PAGE_TOP_LINES = 3

# Filers with no Item headings in the body (C, MS) map Items to pages in an index on
# the front pages: "7. Management's Discussion ... 8-36, 64-120" (a cross-reference
# index), or a contents table of title / Item / page lines.
_INDEX_PAGES = 5
_INDEX_ENTRY = re.compile(
    r"^(\d{1,2}[A-C]?)\.\s+(.*?)\s*((?:\d{1,3}(?:\s*[-\u2013\u2014]\s*\d{1,3})?\s*,\s*)*"
    r"\d{1,3}(?:\s*[-\u2013\u2014]\s*\d{1,3})?)\s*(,?)\s*\**$"
)
_INDEX_MORE_PAGES = re.compile(r"^[\d\s,\-\u2013\u2014]+$")
_INDEX_RANGE = re.compile(r"(\d{1,3})(?:\s*[-\u2013\u2014]\s*(\d{1,3}))?")
_CONTENTS_ITEM = re.compile(r"^(?:(?:I|II|III|IV)\s+)?(\d{1,2}[A-C]?)$")


class ParseError(Exception):
    pass


@dataclass(frozen=True)
class Style:
    bold: bool = False
    italic: bool = False
    underline: bool = False
    size: float = 0.0  # font size in pt; 0 when not stated

    @property
    def emphasized(self) -> bool:
        return self.bold or self.italic or self.underline


@dataclass(frozen=True)
class Line:
    text: str
    page: int  # index of the physical page (0-based), not the printed number
    # Set when the whole line is in one emphasized style outside a table: a
    # candidate sub-heading.
    style: Style | None = None


@dataclass(frozen=True)
class Section:
    item: str
    title: str  # the heading line as printed
    text: str
    # The Item's own text when it only points elsewhere, e.g. "appears on pages 52-167".
    cross_reference: str | None = None
    headings: list[Heading] = field(default_factory=list)


@dataclass(frozen=True)
class Heading:
    line: int  # index into Section.text.split("\n")
    rank: int  # 0 = most prominent style; ranks compare only within one Section


@dataclass
class ParsedFiling:
    ticker: str
    cik: int
    accession: str
    filing_date: str
    report_date: str
    source_path: str
    # From the filing's dei:DocumentFiscalYearFocus tag, else the report date's year.
    fiscal_year: int
    sections: list[Section] = field(default_factory=list)
    missing_items: list[str] = field(default_factory=list)


def _inherit(parent: Style, tag: str, css: str) -> Style:
    bold, italic = parent.bold, parent.italic
    underline, size = parent.underline, parent.size
    if tag in ("b", "strong"):
        bold = True
    elif tag in ("i", "em"):
        italic = True
    elif tag == "u":
        underline = True
    if match := _CSS_WEIGHT.search(css):
        weight = match[1].lower()
        bold = weight in ("bold", "bolder") or (weight.isdigit() and int(weight) >= 600)
    if match := _CSS_ITALIC.search(css):
        italic = match[1].lower() in ("italic", "oblique")
    if _CSS_UNDERLINE.search(css):
        underline = True
    if match := _CSS_SIZE.search(css):
        size = float(match[1]) * (0.75 if match[2].lower() == "px" else 1.0)
    return Style(bold, italic, underline, size)


class _TextExtractor(HTMLParser):
    """Visible text with a newline at each block boundary and '\\f' at page breaks.

    ``parts`` holds (text, style) runs; style is None for separators and for text
    inside a table, which is never a heading.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[tuple[str, Style | None]] = []
        self._hidden = 0
        self._tables = 0
        self._stack: list[tuple[str, Style]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _HIDDEN_TAGS:
            self._hidden += 1
        style = dict(attrs).get("style") or ""
        if tag not in _VOID_TAGS:
            parent = self._stack[-1][1] if self._stack else Style()
            self._stack.append((tag, _inherit(parent, tag, style)))
        if tag == "table":
            self._tables += 1
        if _PAGE_BREAK.search(style):
            self.parts.append(("\f", None))
        if tag in _BLOCK_TAGS:
            self.parts.append(("\n", None))
        elif tag in ("td", "th"):
            self.parts.append((" ", None))

    def handle_endtag(self, tag: str) -> None:
        if tag in _HIDDEN_TAGS:
            self._hidden = max(0, self._hidden - 1)
        if tag == "table":
            self._tables = max(0, self._tables - 1)
        if any(open_tag == tag for open_tag, _ in self._stack):
            while self._stack.pop()[0] != tag:
                pass
        if tag in _BLOCK_TAGS:
            self.parts.append(("\n", None))

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            style = None if self._tables else self._current_style()
            for k, piece in enumerate(data.split("\n")):
                if k:
                    self.parts.append(("\n", None))
                self.parts.append((piece, style))

    def _current_style(self) -> Style:
        return self._stack[-1][1] if self._stack else Style()


def _line_style(runs: list[tuple[str, Style | None]]) -> Style | None:
    """The line's style if all of its text shares one emphasized style, else None."""
    styles = {style for text, style in runs if text.strip()}
    if len(styles) != 1:
        return None
    style = styles.pop()
    return style if style is not None and style.emphasized else None


def html_to_lines(html: str) -> list[Line]:
    extractor = _TextExtractor()
    extractor.feed(html)
    extractor.close()
    lines: list[Line] = []
    page = 0
    runs: list[tuple[str, Style | None]] = []

    def flush() -> None:
        raw = "".join(text for text, _ in runs).replace("\xa0", " ")
        clean = " ".join(raw.replace("\u200b", "").split())
        if clean:
            lines.append(Line(clean, page, _line_style(runs)))
        runs.clear()

    for text, style in extractor.parts:
        if text == "\n" and style is None:
            flush()
        elif "\f" in text:  # a page break, or (rarely) a form feed in the data
            *before, after = text.split("\f")
            for piece in before:
                runs.append((piece, style))
                flush()
                page += 1
            runs.append((after, style))
        else:
            runs.append((text, style))
    flush()
    return lines


def page_numbers(lines: list[Line]) -> dict[int, int]:
    """Physical page index -> printed page number, read from each page's last 3 lines.

    A bare number is the page number. When fewer than half the pages have one, a
    number inside a running footer ("29 Bank of America") counts too: the footer's
    text, without its number, must end at least 3 pages.
    """
    by_page: dict[int, list[str]] = {}
    for line in lines:
        by_page.setdefault(line.page, []).append(line.text)
    numbers = {}
    for page, texts in by_page.items():
        for text in reversed(texts[-3:]):
            if _PAGE_NUMBER.match(text):
                numbers[page] = int(text)
                break
    if 2 * len(numbers) >= len(by_page):
        return numbers
    footers: dict[int, list[tuple[int, str]]] = {}
    for page, texts in by_page.items():
        for text in reversed(texts[-3:]):
            if match := _FOOTER_NUMBER.match(text):
                label = (match[2] or match[3]).strip().lower()
                footers.setdefault(page, []).append((int(match[1] or match[4]), label))
    pages_per_label = Counter(
        label for found in footers.values() for label in {lb for _, lb in found}
    )
    for page, found in footers.items():
        if page in numbers:
            continue
        for number, label in found:
            if pages_per_label[label] >= RUNNING_HEADER_MIN_REPEATS:
                numbers[page] = number
                break
    return numbers


def find_headings(lines: list[Line]) -> dict[str, int]:
    """Item -> index of its heading line.

    Every short line starting "Item N" is a candidate, except running page headers
    (the same text 3+ times). The headings are the chain of candidates in standard
    Item order that has the most titled headings ("Item 7. Management's ...", where
    table-of-contents entries and page headers are usually a bare "Item 7"), then the
    most text under them, so table-of-contents entries, whose bodies are a few
    characters, lose to the real headings.
    """
    candidates: list[tuple[int, int, bool]] = []  # (line index, Item rank, titled)
    for i, line in enumerate(lines):
        if len(line.text) > MAX_HEADING_CHARS:
            continue
        match = _HEADING.match(line.text)
        if match and match[1].upper() in ITEM_ORDER:
            rank = ITEM_ORDER.index(match[1].upper())
            candidates.append((i, rank, bool(match[2].strip())))
    repeats = Counter(lines[i].text.lower() for i, _, _ in candidates)
    candidates = [
        c
        for c in candidates
        if repeats[lines[c[0]].text.lower()] < RUNNING_HEADER_MIN_REPEATS
    ]
    if not candidates:
        return {}

    # Longest-path DP over candidates in document order: best[n] is the best score
    # of a chain ending at candidate n, as (titled headings, body chars).
    ends = [c[0] for c in candidates[1:]] + [len(lines)]
    scores = [
        (int(titled), sum(len(line.text) for line in lines[i + 1 : end]))
        for (i, _, titled), end in zip(candidates, ends, strict=True)
    ]
    best: list[tuple[int, int]] = []
    prev: list[int | None] = []
    for n, (_, rank, _) in enumerate(candidates):
        chain, link = (0, 0), None
        for m in range(n):
            if candidates[m][1] < rank and best[m] > chain:
                chain, link = best[m], m
        best.append((chain[0] + scores[n][0], chain[1] + scores[n][1]))
        prev.append(link)

    headings: dict[str, int] = {}
    node: int | None = max(range(len(candidates)), key=best.__getitem__)
    while node is not None:
        index, rank, _ = candidates[node]
        headings[ITEM_ORDER[rank]] = index
        node = prev[node]
    return headings


def cited_page_ranges(text: str) -> list[tuple[int, int]]:
    ranges = []
    for match in _CITED_PAGES.finditer(text):
        first = int(match[1])
        last = int(match[2]) if match[2] else first
        if first <= last:
            ranges.append((first, last))
    return ranges


def _own_ranges(
    item: str, cited: dict[str, list[tuple[int, int]]]
) -> list[tuple[int, int]]:
    """The ranges ``item``'s pointer cites, minus those another Item claims.

    Each pointer's first range is its own content. A later range that overlaps
    another Item's first range is context ("read in conjunction with ...") and
    is dropped.
    """
    if not cited[item]:
        return []
    claimed = [ranges[0] for other, ranges in cited.items() if other != item and ranges]
    first, *rest = cited[item]
    return [first] + [
        (lo, hi)
        for lo, hi in rest
        if not any(lo <= c_hi and c_lo <= hi for c_lo, c_hi in claimed)
    ]


def _pages_in_ranges(
    numbers: dict[int, int], ranges: list[tuple[int, int]]
) -> set[int]:
    """Physical pages between the first and last page printed within each range.

    Unnumbered pages (charts, full-page tables) inside a range are included.
    """
    pages: set[int] = set()
    for first, last in ranges:
        inside = [p for p, n in numbers.items() if first <= n <= last]
        if inside:
            pages.update(range(min(inside), max(inside) + 1))
    return pages


@dataclass(frozen=True)
class _ContentsEntry:
    title: str
    page: int | None  # printed page number; None for a group heading


def contents_entries(texts: list[str]) -> list[_ContentsEntry]:
    """Parse a contents page laid out as title lines, each followed by a page number.

    Consecutive title lines with no number between them form one group heading,
    except the last of the run, which is the entry the number belongs to.
    """
    entries: list[_ContentsEntry] = []
    run: list[str] = []
    for text in texts:
        if _PAGE_NUMBER.match(text):
            if run:
                if len(run) > 1:
                    entries.append(_ContentsEntry(" ".join(run[:-1]), None))
                entries.append(_ContentsEntry(run[-1], int(text)))
            run = []
        else:
            run.append(text)
    return entries


def _resolve_from_contents(
    lines: list[Line],
    numbers: dict[int, int],
    after_page: int,
    items: list[str],
) -> dict[str, tuple[int, int | None]]:
    """Printed page ranges for ``items`` from the first contents page after ``after_page``.

    The last group listed has no known end page: its range ends with ``None``.
    """
    by_page: dict[int, list[str]] = {}
    for line in lines:
        if line.page > after_page:
            by_page.setdefault(line.page, []).append(line.text)
    entries: list[_ContentsEntry] = []
    for page in sorted(by_page):
        entries = contents_entries(by_page[page])
        if sum(e.page is not None for e in entries) >= _MIN_CONTENTS_ENTRIES:
            break
    else:
        return {}

    def next_page(start: int) -> int | None:
        return next((e.page for e in entries[start:] if e.page is not None), None)

    group_starts: list[tuple[str, int]] = []
    ranges: dict[str, tuple[int, int | None]] = {}
    for item in items:
        if item not in _CONTENTS_KEYS:
            continue
        kind, phrase = _CONTENTS_KEYS[item]
        for n, entry in enumerate(entries):
            if phrase not in entry.title.lower():
                continue
            if kind == "group" and entry.page is None:
                first = next_page(n + 1)
                if first is not None:
                    group_starts.append((item, first))
                break
            if kind == "entry" and entry.page is not None:
                after = next_page(n + 1)
                last = max(entry.page, after - 1) if after else entry.page
                ranges[item] = (entry.page, last)
                break
    group_starts.sort(key=lambda g: g[1])
    for k, (item, first) in enumerate(group_starts):
        end = group_starts[k + 1][1] - 1 if k + 1 < len(group_starts) else None
        ranges[item] = (first, end)
    return ranges


def back_statement_pages(lines: list[Line], after_page: int) -> set[int]:
    """Physical pages of financial statements printed after ``after_page``, or none.

    They start on the first page whose top lines hold the auditor's report heading
    and end before the next page that starts an Item or an exhibits or signatures
    section.
    """
    tops: dict[int, list[str]] = {}
    for line in lines:
        top = tops.setdefault(line.page, [])
        if len(top) < _PAGE_TOP_LINES and line.text.lower() != _RUNNING_LINK:
            top.append(line.text)
    start = next(
        (
            p
            for p in sorted(tops)
            if p > after_page and any(_AUDITOR_REPORT.match(t) for t in tops[p])
        ),
        None,
    )
    if start is None:
        return set()
    stop = next(
        (
            p
            for p in sorted(tops)
            if p > start
            and (
                _BACK_SECTION_END.match(tops[p][0])
                or any(_HEADING.match(t) for t in tops[p])
            )
        ),
        lines[-1].page + 1,
    )
    return set(range(start, stop))


def index_entries(lines: list[Line]) -> dict[str, tuple[str, list[tuple[int, int]]]]:
    """Item -> (title, printed page ranges) from an index on the front pages.

    Reads a cross-reference index ("1A. Risk Factors 49-62", ranges may continue on
    the next lines after a trailing comma) or, failing that, a contents table where
    an Item number line sits between its title and its first page; there an Item
    runs until the next Item listed starts. The first entry for an Item wins.
    """
    front = [line.text for line in lines if line.page < _INDEX_PAGES]
    found: dict[str, tuple[str, list[tuple[int, int]]]] = {}
    for n, text in enumerate(front):
        match = _INDEX_ENTRY.match(text)
        if not match or match[1].upper() not in ITEM_ORDER or match[1] in found:
            continue
        pages = match[3]
        more = bool(match[4]) or pages.rstrip().endswith(",")
        k = n + 1
        while more and k < len(front) and _INDEX_MORE_PAGES.match(front[k]):
            pages += ", " + front[k]
            more = front[k].rstrip().endswith(",")
            k += 1
        ranges = [(int(a), int(b or a)) for a, b in _INDEX_RANGE.findall(pages)]
        found[match[1].upper()] = (match[2], [r for r in ranges if r[0] <= r[1]])
    if found:
        return found

    starts: list[tuple[int, str, str]] = []  # (first page, Item, title)
    for n in range(1, len(front) - 1):
        match = _CONTENTS_ITEM.match(front[n])
        title, page = front[n - 1], front[n + 1]
        if (
            match
            and match[1] in ITEM_ORDER
            and _PAGE_NUMBER.match(page)
            and not _PAGE_NUMBER.match(title)
            and match[1] not in {item for _, item, _ in starts}
        ):
            starts.append((int(page), match[1], title))
    starts.sort()
    for k, (first, item, title) in enumerate(starts):
        last = starts[k + 1][0] - 1 if k + 1 < len(starts) else 999
        found[item] = (title, [(first, max(first, last))])
    return found


def index_sections(lines: list[Line]) -> list[Section]:
    """Sections for a filing whose Items are only named in a front index.

    Each page goes to the Item whose listed range holding it is narrowest, ties to
    the earlier Item: Citi lists pages 8-36 under both Item 1 (4-36) and Item 7
    (8-36), and they are MD&A pages. A page no Item lists is left out.
    """
    entries = index_entries(lines)
    # Every page is assigned by number here, so drop a stray number that breaks the
    # order (Citi's FY2022 front page reads "321" before page 1).
    found = page_numbers(lines)
    ordered = sorted(found)
    numbers = {
        p: found[p]
        for p, nxt in zip(ordered, [*ordered[1:], None], strict=True)
        if nxt is None or found[nxt] > found[p]
    }
    owner: dict[int, tuple[int, int, str]] = {}  # page -> (width, Item rank, Item)
    for item, (_, ranges) in entries.items():
        for first, last in ranges:
            for page in _pages_in_ranges(numbers, [(first, last)]):
                claim = (last - first, ITEM_ORDER.index(item), item)
                if page not in owner or claim < owner[page]:
                    owner[page] = claim
    repeats = Counter(line.text.lower() for line in lines if line.style)
    sections = []
    for item in sorted(entries, key=ITEM_ORDER.index):
        text_lines = [
            line for line in lines if owner.get(line.page, (0, 0, ""))[2] == item
        ]
        sections.append(
            Section(
                item,
                f"Item {item}. {entries[item][0]}",
                _join(text_lines),
                headings=subheadings(text_lines, repeats),
            )
        )
    return sections


def split_sections(lines: list[Line]) -> list[Section]:
    headings = find_headings(lines)
    if not headings and index_entries(lines):
        return index_sections(lines)
    if not headings:
        raise ParseError("no Item headings found")
    order = sorted(headings, key=headings.__getitem__)
    spans = {
        item: (
            headings[item],
            headings[order[k + 1]] if k + 1 < len(order) else len(lines),
        )
        for k, item in enumerate(order)
    }
    numbers = page_numbers(lines)

    def body(item: str) -> list[Line]:
        start, end = spans[item]
        return lines[start + 1 : end]

    # Resolve cross-references: Item -> physical pages its text actually lives on.
    stubs = {
        item: " ".join(line.text for line in body(item))
        for item in order
        if sum(len(line.text) for line in body(item)) <= MAX_STUB_CHARS
    }
    cited = {item: cited_page_ranges(stub) for item, stub in stubs.items()}
    resolved: dict[str, set[int]] = {}
    uncited = []
    for item in stubs:
        stub_page = lines[headings[item]].page
        pages = _pages_in_ranges(numbers, _own_ranges(item, cited)) - {stub_page}
        if pages:
            resolved[item] = pages
        elif item in _CONTENTS_KEYS:
            uncited.append(item)
    if uncited:
        after = max(lines[headings[item]].page for item in uncited)
        heading_pages = sorted(lines[headings[i]].page for i in order)
        for item, (first, last) in _resolve_from_contents(
            lines, numbers, after, uncited
        ).items():
            if last is not None:
                pages = _pages_in_ranges(numbers, [(first, last)])
            else:  # runs until the next Item heading, or the end of the document
                starts = [p for p, n in numbers.items() if n >= first and p > after]
                if not starts:
                    continue
                start = min(starts)
                stop = next((p for p in heading_pages if p > start), lines[-1].page + 1)
                pages = set(range(start, stop))
            if pages:
                resolved[item] = pages
    if "8" in stubs and "8" not in resolved:
        pages = back_statement_pages(lines, lines[headings["8"]].page)
        if pages:
            resolved["8"] = pages
    claimed = set().union(*resolved.values()) if resolved else set()

    repeats = Counter(line.text.lower() for line in lines if line.style)
    sections = []
    for item in order:
        heading = lines[headings[item]].text
        if item in resolved:
            text_lines = [line for line in lines if line.page in resolved[item]]
            sections.append(
                Section(
                    item,
                    heading,
                    _join(text_lines),
                    cross_reference=stubs[item],
                    headings=subheadings(text_lines, repeats),
                )
            )
            log.debug("Item %s resolved to %d pages", item, len(resolved[item]))
        else:
            text_lines = [line for line in body(item) if line.page not in claimed]
            sections.append(
                Section(
                    item,
                    heading,
                    _join(text_lines),
                    headings=subheadings(text_lines, repeats),
                )
            )
    return sections


def subheadings(lines: list[Line], repeats: Counter[str]) -> list[Heading]:
    """The sub-headings among an Item's lines: lines wholly in one emphasized style.

    Running page headers (3+ repeats in the filing), long emphasized paragraphs,
    italic sentences (notes such as "Comparisons noted below are for ... ."; bold
    sentences are kept, as risk-factor headings), "(in millions ...)" captions and
    lines with no letters are skipped. Styles are
    ranked by font size, then by first appearance in the Item: filers rank
    same-size styles differently (bold over italic at Apple, underlined capitals
    over bold at Microsoft), and so can two Items of one filing.
    """
    firsts: dict[Style, int] = {}  # style -> order of first appearance
    found: list[tuple[int, Style]] = []
    for i, line in enumerate(lines):
        if (
            line.style is None
            or len(line.text) > MAX_SUBHEADING_CHARS
            or line.text.startswith("(")
            or (line.style.italic and not line.style.bold and line.text.endswith("."))
            or not _LETTER.search(line.text)
            or repeats[line.text.lower()] >= RUNNING_HEADER_MIN_REPEATS
        ):
            continue
        firsts.setdefault(line.style, len(firsts))
        found.append((i, line.style))
    order = sorted(firsts, key=lambda s: (-s.size, firsts[s]))
    return [Heading(i, order.index(style)) for i, style in found]


def _join(lines: list[Line]) -> str:
    return "\n".join(line.text for line in lines)


def missing_items(sections: list[Section]) -> list[str]:
    found = {s.item for s in sections if len(s.text) >= MIN_BODY_CHARS}
    return [item for item in REQUIRED_ITEMS if item not in found]


def fiscal_year(html: str, report_date: str) -> int:
    """The filing's own fiscal year (dei:DocumentFiscalYearFocus), else the report date's.

    Fiscal-year naming isn't derivable from the period end: Walmart calls the year
    ending January 2024 fiscal 2024, Target calls the one ending February 2024 fiscal 2023.
    """
    if match := _FISCAL_YEAR_TAG.search(html):
        return int(match[1])
    log.warning("no DocumentFiscalYearFocus; using report date %s", report_date)
    return int(report_date[:4])


def parse_filing(html: str, filing: Filing) -> ParsedFiling:
    sections = split_sections(html_to_lines(html))
    return ParsedFiling(
        ticker=filing.ticker,
        cik=filing.cik,
        accession=filing.accession,
        filing_date=filing.filing_date,
        report_date=filing.report_date,
        source_path=filing.path,
        fiscal_year=FISCAL_YEAR_OVERRIDES.get(filing.accession)
        or fiscal_year(html, filing.report_date),
        sections=sections,
        missing_items=missing_items(sections),
    )


def parse_all(
    raw_root: Path, out_root: Path, filings: list[Filing]
) -> list[ParsedFiling]:
    """Parse every filing to ``out_root/{ticker}/{accession}.json``.

    A filing that fails to parse is logged and skipped. Missing required Items are
    logged per filing, and the share of filings with all of them is logged at the end.
    """
    parsed = []
    for filing in filings:
        source = raw_root / filing.path
        try:
            result = parse_filing(source.read_text(encoding="utf-8"), filing)
        except (ParseError, OSError, UnicodeDecodeError) as err:
            log.error("%s %s: parse failed: %s", filing.ticker, filing.accession, err)
            continue
        if result.missing_items:
            log.warning(
                "%s %s: missing Items %s",
                filing.ticker,
                filing.accession,
                ", ".join(result.missing_items),
            )
        out = out_root / filing.ticker / f"{filing.accession}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(asdict(result), indent=1), encoding="utf-8")
        parsed.append(result)
    years = Counter((p.ticker, p.fiscal_year) for p in parsed)
    for (ticker, year), n in sorted(years.items()):
        if n > 1:
            log.warning("%s: %d filings tagged fiscal %d", ticker, n, year)
    complete = sum(not p.missing_items for p in parsed)
    log.info(
        "Items %s found in %d/%d filings (%.0f%%)",
        ", ".join(REQUIRED_ITEMS),
        complete,
        len(filings),
        100 * complete / len(filings) if filings else 0,
    )
    return parsed
