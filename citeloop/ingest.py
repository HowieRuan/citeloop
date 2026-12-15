"""PDF → plain text → chunk → embed into the local SQLite knowledge store."""
from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path
from typing import Dict, Optional

from .chunker import strip_references
from .config import CONFIG
from .scholar import metadata as scholar_metadata, normalize_doi
from .store import Store

WINDOWS_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def pdf_to_text(pdf_path: Path) -> str:
    """Extract text with PyMuPDF (fast, CPU-only, no model downloads)."""
    import fitz  # PyMuPDF

    document = fitz.open(str(pdf_path))
    try:
        return "\n\n".join(page.get_text() for page in document)
    finally:
        document.close()


def manual_key(seed: str) -> str:
    return "M" + hashlib.sha1(seed.strip().lower().encode()).hexdigest().upper()[:7]


def doc_stem(meta: Dict[str, object], key: str, fallback_title: str = "") -> str:
    title = str(meta.get("title") or fallback_title or "Untitled").strip()
    title = WINDOWS_BAD.sub(" ", title)
    title = re.sub(r"\s+", " ", title).strip()
    authors = meta.get("authors") or []
    first = ""
    if authors:
        first = str(authors[0]).split()[-1]  # family name from "Given Family"
    first = first or "Unknown"
    year = str(meta.get("year") or "")
    stem = f"{key}_{first} et al. - {year} - {title}" if year else f"{key}_{first} et al. - {title}"
    return stem[:150].rstrip(" .")


def ingest_pdf(pdf_path: str | Path, doi: str = "", title: str = "",
               store: Optional[Store] = None, force: bool = False) -> Dict[str, object]:
    """Ingest one PDF. Idempotent: a paper already in the store is skipped."""
    source = Path(pdf_path)
    if not source.is_file():
        return {"ok": False, "error": f"PDF not found: {source}"}
    doi = normalize_doi(doi) or doi
    meta: Dict[str, object] = dict(scholar_metadata(doi)) if doi else {}
    if title and not meta.get("title"):
        meta["title"] = title
    key = manual_key(doi or str(source.resolve()))
    stem = doc_stem(meta, key, title or source.stem)
    own_store = store is None
    store = store or Store()
    try:
        duplicate = store.find_duplicate(doi, stem)
        if duplicate and not force:
            return {"ok": True, "skipped": True, "duplicate_of": duplicate,
                    "reason": "already present in the knowledge store"}
        destination = CONFIG.pdf_dir / f"{stem}.pdf"
        if destination.resolve() != source.resolve():
            shutil.copy2(source, destination)
        text = strip_references(pdf_to_text(destination))
        if len(text.strip()) < 50:
            return {"ok": False, "error": "no extractable text (scanned PDF); run an OCR step first"}
        markdown = CONFIG.markdown_dir / f"{stem}.md"
        markdown.write_text(text, encoding="utf-8")
        result = store.add_document(stem, text, meta={
            "doi": doi, "title": str(meta.get("title", "")), "year": str(meta.get("year", "")),
            "venue": str(meta.get("venue", "")), "source": str(meta.get("source", "")),
        }, force=force)
        result["pdf"] = str(destination)
        result["markdown"] = str(markdown)
        result["bytes"] = destination.stat().st_size
        return result
    finally:
        if own_store:
            store.close()


def ingest_directory(directory: str | Path) -> Dict[str, object]:
    """Batch-ingest every PDF in a directory."""
    files = sorted(Path(directory).glob("*.pdf"))
    results = [ingest_pdf(path) for path in files]
    return {"count": len(results), "results": results}
