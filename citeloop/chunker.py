"""Section-aware-ish text chunking for academic PDFs.

The local pipeline that CiteLoop was extracted from used a deliberately simple
three-level split — paragraph → sentence → hard cut — with a small overlap.
It is not a state-of-the-art semantic chunker, but it never breaks a sentence in
the middle, needs no tokenizer downloads, and has proven good enough for
hybrid (vector + FTS) retrieval. See docs/ARCHITECTURE.md for the comparison
with Docling's HybridChunker / Marker and the roadmap for upgrading.
"""
from __future__ import annotations

import re
from typing import List

_SENTENCE_RE = re.compile(r"(?<=[。.?!;！？；])\s+")
_PARAGRAPH_RE = re.compile(r"\n\s*\n")

REFERENCES_RE = re.compile(
    r"\n\s*(references|bibliography|参考文献)\s*\n", re.IGNORECASE)


def strip_references(text: str) -> str:
    """Drop the reference list: it pollutes retrieval and is not 'knowledge'.

    Citation management should index references separately (metadata table),
    not as embedding chunks.
    """
    match = REFERENCES_RE.search(text)
    if match and match.start() > len(text) * 0.5:
        return text[: match.start()]
    return text


def split_paragraphs(text: str) -> List[str]:
    return [p.strip() for p in _PARAGRAPH_RE.split(text) if p.strip()]


def split_sentences(text: str) -> List[str]:
    return [s.strip() for s in _SENTENCE_RE.split(text) if s.strip()]


def structured_chunk(text: str, target: int = 2500, overlap: int = 400) -> List[str]:
    """Split into chunks of roughly `target` characters without cutting sentences."""
    chunks: List[str] = []
    current = ""
    tolerance = int(target * 1.3)
    for paragraph in split_paragraphs(text):
        if len(current) + len(paragraph) + 2 <= tolerance:
            current = (current + "\n\n" + paragraph).strip()
            continue
        if current:
            chunks.append(current)
        if len(paragraph) <= tolerance:
            current = paragraph
            continue
        sub = ""
        for sentence in split_sentences(paragraph):
            if len(sub) + len(sentence) <= target:
                sub += sentence
            else:
                if sub:
                    chunks.append(sub)
                sub = sentence
        current = sub
    if current:
        chunks.append(current)
    if overlap > 0 and len(chunks) > 1:
        overlapped = [chunks[0]]
        for index in range(1, len(chunks)):
            overlapped.append(chunks[index - 1][-overlap:] + "\n\n" + chunks[index])
        chunks = overlapped
    return [chunk for chunk in chunks if len(chunk.strip()) >= 40]


def contextualize(chunk: str, title: str = "", year: str = "", venue: str = "") -> str:
    """Prepend a short provenance header (cheap contextual retrieval).

    Anthropic's contextual-retrieval experiments show a large reduction in
    retrieval failures from adding document context to each chunk; a metadata
    header is the zero-cost subset that needs no extra LLM call.
    """
    header = " | ".join(part for part in (title[:160], year, venue) if part)
    if not header:
        return chunk
    return f"[{header}]\n{chunk}"
