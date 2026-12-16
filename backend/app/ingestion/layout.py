"""Reading order of one PDF page, from PyMuPDF's text spans.

PyMuPDF's plain text follows the PDF's drawing order, so words drawn later (bold keywords such
as MUST NOT in RFCs) land at the end of the page. Here spans are grouped into visual rows and
each row is read left to right, which also keeps table rows together.

Plain row order would interleave two-column prose, so rows are grouped into regions first. A
region is a run of consecutive rows that
  * share a vertical gap (the gutter), at least ``MIN_GUTTER`` points wide, inside the middle
    40% of the page's text width, that no span of those rows crosses;
  * have no gap that wide inside either side of the gutter (table rows do: many cells);
  * follow each other without a blank line (a heading below the columns ends the region).
A region is two columns when each side has prose: at least 3 rows, half of them long (60% of
the side's width). It is then read left column first, then right. Anything else, such as
full-width titles, one-column text and tables, is read row by row.

Only horizontal lines take part. Other lines (margin stamps, diagonal watermarks) follow the
page text, one per line. A page with more non-horizontal than horizontal characters (a rotated
landscape page) has no usable reading order from positions: PyMuPDF's plain text is used.

Work is O(n log n) in the number of spans, whatever the page contains.
"""

import re
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

import pymupdf

MIN_GUTTER = 10.0  # points; wider than a word space, narrower than any real column gap
GUTTER_ZONE = (0.3, 0.7)  # where a gutter may lie, as fractions of the page's text width
MAX_ROW_GAP = 1.0  # blank space between rows of one region, in heights of the upper row
LONG_ROW = 0.6  # of the side's width
MIN_PROSE_ROWS = 3
HORIZONTAL = 0.99  # a line's dir[0] (cosine of its angle) above this is horizontal
TALL = 2.0  # spans taller than this many median span heights form rows of their own

_SPACES = re.compile(r"[ \t ]{2,}")

type Row = list["Span"]
type Gap = tuple[float, float]


@dataclass(frozen=True)
class Span:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    size: float  # font size, for the space-between-spans test


def read_page(page: pymupdf.Page) -> str:
    """The page's text in reading order. Call with PYMUPDF_LOCK held."""
    spans: list[Span] = []
    other: list[str] = []
    horizontal_chars = other_chars = 0
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]:
        for line in block.get("lines", ()):
            parts = [s for s in line["spans"] if s["text"].strip()]
            if not parts:
                continue
            if line["dir"][0] > HORIZONTAL:
                for s in parts:
                    x0, y0, x1, y1 = s["bbox"]
                    spans.append(Span(x0, y0, x1, y1, s["text"], s["size"] or 1.0))
                    horizontal_chars += len(s["text"])
            else:
                text = _SPACES.sub(" ", "".join(s["text"] for s in line["spans"])).strip()
                other.append(text)
                other_chars += len(text)
    if other_chars > horizontal_chars:
        return page.get_text()
    return "\n".join(t for t in (page_text(spans), *other) if t)


def page_text(spans: Sequence[Span]) -> str:
    rows = _rows(spans)
    if not rows:
        return ""
    left, right = min(s.x0 for s in spans), max(s.x1 for s in spans)
    zone = (left + GUTTER_ZONE[0] * (right - left), left + GUTTER_ZONE[1] * (right - left))
    parts: list[str] = []
    i = 0
    while i < len(rows):
        gap = _widest([g for g in _free(rows[i], zone) if _sides_solid(rows[i], g)])
        j = i + 1
        while gap is not None and j < len(rows) and _adjacent(rows[j - 1], rows[j]):
            shared = [_intersect(gap, f) for f in _free(rows[j], zone)]
            narrower = _widest([g for g in shared if g is not None])
            if narrower is None or not _sides_solid(rows[j], narrower):
                break
            gap, j = narrower, j + 1
        parts.append(_region_text(rows[i:j], gap))
        i = j
    return "\n".join(p for p in parts if p)


def _region_text(rows: Sequence[Row], gap: Gap | None) -> str:
    if gap is not None and len(rows) >= MIN_PROSE_ROWS:
        middle = (gap[0] + gap[1]) / 2
        spans = [s for row in rows for s in row]
        left_side = [s for s in spans if s.x1 <= middle]
        right_side = [s for s in spans if s.x0 >= middle]
        if _is_prose(left_side) and _is_prose(right_side):
            return "\n".join(t for t in (_rows_text(left_side), _rows_text(right_side)) if t)
    return "\n".join(_row_text(row) for row in rows)


def _is_prose(spans: Sequence[Span]) -> bool:
    if not spans:
        return False
    rows = _rows(spans)
    width = max(s.x1 for s in spans) - min(s.x0 for s in spans)
    long = sum(1 for row in rows if row[-1].x1 - row[0].x0 >= LONG_ROW * width)
    return long >= MIN_PROSE_ROWS and 2 * long >= len(rows)


def _free(row: Row, zone: Gap) -> list[Gap]:
    """Parts of the zone, at least MIN_GUTTER wide, that no span of the row covers."""
    out, cursor = [], zone[0]
    for s in row:  # sorted by x0
        if s.x0 > cursor and cursor < zone[1]:
            out.append((cursor, min(s.x0, zone[1])))
        cursor = max(cursor, s.x1)
    if cursor < zone[1]:
        out.append((cursor, zone[1]))
    return [g for g in out if g[1] - g[0] >= MIN_GUTTER]


def _sides_solid(row: Row, gap: Gap) -> bool:
    """No column-sized gap inside the row on either side of the gutter (tables have them)."""
    left_side = [s for s in row if s.x1 <= gap[0]]
    right_side = [s for s in row if s.x0 >= gap[1]]
    return _max_gap(left_side) < MIN_GUTTER and _max_gap(right_side) < MIN_GUTTER


def _adjacent(upper: Row, lower: Row) -> bool:
    bottom = max(s.y1 for s in upper)
    height = bottom - min(s.y0 for s in upper)
    return min(s.y0 for s in lower) - bottom <= MAX_ROW_GAP * height


def _intersect(a: Gap, b: Gap) -> Gap | None:
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    return (lo, hi) if hi - lo >= MIN_GUTTER else None


def _widest(gaps: list[Gap]) -> Gap | None:
    return max(gaps, key=lambda g: g[1] - g[0], default=None)


def _rows(spans: Sequence[Span]) -> list[Row]:
    """Spans grouped into visual rows (top to bottom), each sorted left to right.

    Tall spans (a large first letter, a big title among body text) are grouped apart from
    normal ones: one tall span overlaps several normal lines and would merge them into one row.
    """
    if not spans:
        return []
    median = statistics.median(s.y1 - s.y0 for s in spans)
    tall = [s for s in spans if s.y1 - s.y0 > TALL * median]
    normal = [s for s in spans if s.y1 - s.y0 <= TALL * median]
    rows = _group(normal) + _group(tall)
    rows.sort(key=lambda row: min(s.y0 for s in row))
    return rows


def _group(spans: Sequence[Span]) -> list[Row]:
    """A span joins the current row when it overlaps the row's height by half of the smaller of
    the two, so a raised or smaller span stays on its line."""
    rows: list[Row] = []
    top = bottom = 0.0
    for s in sorted(spans, key=lambda s: ((s.y0 + s.y1) / 2, s.x0)):
        overlap = min(bottom, s.y1) - max(top, s.y0)
        if rows and overlap >= 0.5 * min(bottom - top, s.y1 - s.y0):
            rows[-1].append(s)
            top, bottom = min(top, s.y0), max(bottom, s.y1)
        else:
            rows.append([s])
            top, bottom = s.y0, s.y1
    for row in rows:
        row.sort(key=lambda s: s.x0)
    return rows


def _row_text(row: Sequence[Span]) -> str:
    out = row[0].text
    for prev, s in zip(row, row[1:], strict=False):
        # A visible gap is a word break; touching spans are one word split by a font change.
        out += (" " if s.x0 - prev.x1 > 0.15 * min(prev.size, s.size) else "") + s.text
    return _SPACES.sub(" ", out).strip()


def _rows_text(spans: Sequence[Span]) -> str:
    return "\n".join(_row_text(row) for row in _rows(spans))


def _max_gap(row: Sequence[Span]) -> float:
    return max((s.x0 - p.x1 for p, s in zip(row, row[1:], strict=False)), default=0.0)
