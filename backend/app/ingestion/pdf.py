"""Shared PyMuPDF access.

PyMuPDF is not thread-safe and sync endpoints run in a threadpool, so every pymupdf call
(open, checks, close) must hold PYMUPDF_LOCK. The parsing step reuses this lock.
"""

import threading

import pymupdf

PYMUPDF_LOCK = threading.Lock()


def inspect_pdf(data: bytes) -> tuple[int, bool]:
    """Return ``(page_count, encrypted)``. Raises whatever pymupdf raises on corrupt input."""
    with PYMUPDF_LOCK:
        doc = pymupdf.open(stream=data, filetype="pdf")
        try:
            encrypted = bool(doc.needs_pass or doc.is_encrypted)
            return (0 if encrypted else doc.page_count), encrypted
        finally:
            doc.close()
