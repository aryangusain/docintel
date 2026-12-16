"""Check the golden dataset against the corpus without editing it.

For every expected source: the file exists in ``--corpus``, and the evidence text is on the
stated PDF page (or inside the stated DOCX section) after collapsing whitespace. Parses with
the app's own parser, so pages match what indexing stores. Prints failures only.

    python -m scripts.check_golden --corpus ../eval/sample_corpus
"""

import argparse
import json
import sys
import unicodedata
from pathlib import Path

import pymupdf

from app.core.documents import MIME_TYPES
from app.ingestion.parse import ParsedDocument, parse_document

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MIME_BY_SUFFIX = {f".{kind}": mime for kind, mime in MIME_TYPES.items()}


def normalize(text: str) -> str:
    return " ".join(text.split())


def section_texts(parsed: ParsedDocument) -> list[tuple[int | None, str | None, str]]:
    """``(page, heading, normalized text)`` per parsed section."""
    return [
        (s.page_number, s.heading, normalize(parsed.text[s.start : s.end])) for s in parsed.sections
    ]


def raw_pdf_pages(data: bytes) -> list[str]:
    """Pages in visual reading order with ligatures expanded: a second opinion on the parser."""
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        return [normalize(unicodedata.normalize("NFKC", page.get_text(sort=True))) for page in doc]


def check_source(source: dict, sections: list[tuple[int | None, str | None, str]]) -> str | None:
    """None if the evidence is where the source says, else the reason."""
    evidence = normalize(source.get("evidence", ""))
    if not evidence:
        return "empty evidence"
    page, heading = source.get("page"), source.get("section")
    if page is None and heading is None:
        return "neither page nor section given"
    stated = [
        text
        for p, h, text in sections
        if (page is None or p == page) and (heading is None or h == heading)
    ]
    if not stated:
        return f"no parsed {'page' if page is not None else 'section'} {page or heading!r}"
    if any(evidence in text for text in stated):
        return None
    elsewhere = [p if p is not None else h for p, h, text in sections if evidence in text]
    if elsewhere:
        return f"evidence found at {elsewhere}, not at {page or heading!r}"
    # Evidence crossing a page or section boundary.
    if evidence in normalize(" ".join(text for _, _, text in sections)):
        return "evidence spans a page/section boundary"
    return "evidence not found in the document"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--golden", type=Path, default=_REPO_ROOT / "eval/golden_dataset.jsonl")
    args = parser.parse_args()

    with args.golden.open(encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]
    parsed: dict[str, list | str] = {}
    raw: dict[str, list[str]] = {}
    failures = checked = 0
    used: set[str] = set()
    for row in rows:
        for source in row["expected_sources"]:
            name = source["file"]
            used.add(name)
            if name not in parsed:
                path = args.corpus / name
                mime = _MIME_BY_SUFFIX.get(path.suffix.lower())
                if not path.is_file():
                    parsed[name] = "file missing from corpus"
                elif mime is None:
                    parsed[name] = "unsupported file type"
                else:
                    data = path.read_bytes()
                    parsed[name] = section_texts(parse_document(data, mime))
                    if mime == MIME_TYPES["pdf"]:
                        raw[name] = raw_pdf_pages(data)
            checked += 1
            entry = parsed[name]
            reason = entry if isinstance(entry, str) else check_source(source, entry)
            page = source.get("page")
            evidence = normalize(unicodedata.normalize("NFKC", source.get("evidence", "")))
            pages = raw.get(name, [])
            if reason and isinstance(page, int) and 0 < page <= len(pages) and evidence:
                if evidence in pages[page - 1]:
                    reason = "PARSER: on the stated PDF page, but missing from the app's text"
            if reason:
                failures += 1
                where = source.get("page") or source.get("section")
                print(f"FAIL {row['id']} {name} @ {where!r}: {reason}")

    files = sorted(p.name for p in args.corpus.iterdir() if p.suffix.lower() in _MIME_BY_SUFFIX)
    print(f"\n{checked} sources checked in {len(rows)} rows, {failures} failures.")
    print(f"Corpus files not used by the golden file: {sorted(set(files) - used) or 'none'}")
    print(f"Golden files not in the corpus: {sorted(used - set(files)) or 'none'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
