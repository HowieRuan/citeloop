"""CiteLoop MCP server: expose the literature loop to any MCP-capable agent.

Tools are deliberately named after *research actions* rather than data sources
(search, abstract, fulltext, fetch, ingest, kb_search) so a model can pick them
without understanding the backend. Read-only tools never need the browser; only
`paper_fetch` touches the institutional proxy.

Run:  citeloop-mcp          (stdio transport)
      python -m citeloop.server
"""
from __future__ import annotations

import json
from typing import Annotated

from pydantic import Field

from . import scholar
from .config import CONFIG
from .fetch import fetch_oa, fetch_paper
from .ingest import ingest_pdf
from .store import Store

try:  # MCP SDK v2 renamed FastMCP to MCPServer
    from mcp.server.mcpserver import MCPServer
except ImportError:  # pragma: no cover - older SDKs
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore

server = MCPServer(
    name="citeloop",
    instructions=(
        "Local-first literature loop: multi-source search, abstracts, legal "
        "open-access fulltext, institutional PDF fetch, and a local hybrid "
        "knowledge base. Prefer scholar_search over scraping Google Scholar, "
        "paper_fulltext over fetching publisher pages, and paper_fetch over "
        "hand-rolled subscription downloads."
    ),
)


def _fmt_waitlist(results, limit: int) -> str:
    if not results:
        return "No matching papers found; try more specific English keywords."
    lines = [f"{len(results)} papers (OpenAlex/Europe PMC/arXiv/Crossref, de-duplicated):"]
    for index, record in enumerate(results[:limit], 1):
        lines.append(f"{index}. {record.get('title') or '(no title)'} - "
                     f"{record.get('year') or 'n.d.'}, {record.get('venue') or '?'}")
        authors = record.get("authors") or []
        lines.append(f"   DOI: {record.get('doi') or '-'} | first author: "
                     f"{authors[0] if authors else '?'} | OA: "
                     f"{record.get('oa_pdf_url') or ('yes' if record.get('is_oa') else 'unknown/closed')}")
        abstract = (record.get("abstract") or "").strip()
        if abstract:
            lines.append(f"   abstract: {abstract[:200]}{'...' if len(abstract) > 200 else ''}")
    lines.append("Next: paper_abstract(DOI), paper_fulltext(DOI), paper_fetch(DOI).")
    return "\n".join(lines)


@server.tool(description=(
    "Multi-source scholarly search (OpenAlex/Europe PMC/arXiv/Crossref) with retries, "
    "backoff, disk cache and de-duplication. Use this to find papers or DOIs; do not "
    "scrape Google Scholar or hand-roll rate-limited APIs."
))
def scholar_search(
    query: Annotated[str, Field(description="English keywords, title, or natural-language query")],
    limit: Annotated[int, Field(description="Results, default 8, max 20")] = 8,
    year_from: Annotated[int, Field(description="Optional start year")] = 0,
    year_to: Annotated[int, Field(description="Optional end year")] = 0,
    oa_only: Annotated[bool, Field(description="Only open-access records")] = False,
) -> str:
    payload = scholar.search_papers(query, limit=max(1, min(int(limit), 20)),
                                    year_from=int(year_from) or None,
                                    year_to=int(year_to) or None, oa_only=bool(oa_only))
    return _fmt_waitlist(payload.get("results") or [], int(limit))


@server.tool(description=(
    "Merged metadata + abstract for a DOI/title/arXiv id. Sources fall back "
    "automatically (OpenAlex -> Europe PMC -> Crossref -> Semantic Scholar/PubMed "
    "only when the abstract is still missing)."
))
def paper_abstract(ref: Annotated[str, Field(description="DOI, paper title, or arXiv id")]) -> str:
    meta = scholar.metadata(ref)
    if meta.get("error"):
        return f"Not found: {meta['error']}"
    lines = [f"title: {meta.get('title') or '(unknown)'}"]
    if meta.get("authors"):
        lines.append("authors: " + ", ".join(meta["authors"][:8]))
    lines.append(f"year: {meta.get('year') or '?'} | venue: {meta.get('venue') or '?'} | "
                 f"cited by: {meta.get('cited_by', '?')}")
    lines.append(f"DOI: {meta.get('doi') or '-'}" + (f" | arXiv: {meta['arxiv_id']}" if meta.get("arxiv_id") else ""))
    if meta.get("oa_pdf_url"):
        lines.append(f"OA PDF: {meta['oa_pdf_url']}")
    lines.append(f"sources: {', '.join(meta.get('sources') or ['?'])}")
    abstract = (meta.get("abstract") or "").strip()
    lines.append("abstract: " + (abstract or "(no open source carried an abstract; use paper_fetch for closed papers)"))
    return "\n".join(lines)


@server.tool(description=(
    "Legal open-access full text as plain text (Europe PMC JATS XML first, then OA "
    "PDF / arXiv / bioRxiv-medRxiv JATS), paginated by offset without truncation. "
    "Falls back to the abstract and says so when no OA full text exists."
))
def paper_fulltext(
    ref: Annotated[str, Field(description="DOI, title, arXiv id or PMC id")],
    max_chars: Annotated[int, Field(description="Characters per page, default 6000, max 30000")] = 6000,
    offset: Annotated[int, Field(description="Start offset; page with next_offset")] = 0,
) -> str:
    result = scholar.fulltext(ref, max_chars=max(500, min(int(max_chars), 30000)), offset=max(0, int(offset)))
    header = [f"title: {result.get('title') or '(unknown)'}",
              f"DOI: {result.get('doi') or '-'} | source: {result.get('source')}",
              f"total chars: {result.get('total_chars', 0)} | offset: {result.get('offset', 0)}"]
    if result.get("next_offset") is not None:
        header.append(f"more available; next offset={result['next_offset']}")
    if not result.get("ok"):
        header.append(f"warning: {result.get('error') or 'no OA full text'}")
    return "\n".join(header) + "\n\n---\n\n" + (result.get("text") or "")


@server.tool(description="Legal open-access PDF URL for a DOI (Unpaywall/OpenAlex/Europe PMC), or an explicit negative.")
def paper_oa_pdf(doi: Annotated[str, Field(description="DOI")]) -> str:
    url = scholar.oa_pdf_url(doi)
    return f"OA PDF: {url}" if url else f"{doi}: no legal OA PDF found (closed access or no OA record)."


@server.tool(description=(
    "Download a subscription paper PDF through the configured institutional proxy "
    "using a local Chrome login profile, then ingest it into the local knowledge base. "
    "Returns the PDF path and ingest status; a needs_login result means the browser "
    "session expired and a human must sign in once."
))
def paper_fetch(target: Annotated[str, Field(description="DOI or publisher article URL")],
                ingest: Annotated[bool, Field(description="Ingest after download")] = True) -> str:
    if CONFIG.proxy_suffix:
        result = fetch_paper(target, ingest=ingest)
    else:
        result = fetch_oa(target, ingest=ingest)
    if result.get("ok"):
        lines = [f"downloaded: {result.get('title') or ''}", f"path: {result.get('path')}",
                 f"source: {result.get('pdf_url')}"]
        if result.get("ingest"):
            lines.append("ingest: " + json.dumps(result["ingest"], ensure_ascii=False))
        return "\n".join(lines)
    if result.get("needs_login"):
        return ("Institutional login required (browser session expired). Open the configured "
                f"Chrome profile, sign in once at {CONFIG.proxy_login_url or 'your library proxy'}, then retry.")
    return f"download failed: {result.get('error') or result.get('attempts')}"


@server.tool(description=(
    "Chunk + embed an existing local PDF into the knowledge base. Idempotent: a paper "
    "already present (same DOI or near-identical title) is skipped unless force=True."
))
def paper_ingest(pdf_path: Annotated[str, Field(description="Absolute path to a local PDF")],
                 doi: Annotated[str, Field(description="Optional DOI for metadata and de-duplication")] = "",
                 force: Annotated[bool, Field(description="Re-ingest even if present")] = False) -> str:
    return json.dumps(ingest_pdf(pdf_path, doi=doi, force=force), ensure_ascii=False)


@server.tool(description="Hybrid (vector + full-text) search over the local knowledge base.")
def kb_search(query: Annotated[str, Field(description="Research question or keywords")],
              top_k: Annotated[int, Field(description="Result chunks, default 8")] = 8) -> str:
    store = Store()
    try:
        results = store.search(query, top_k=max(1, min(int(top_k), 20)))
    finally:
        store.close()
    if not results:
        return "No chunks matched. Ingest papers first (paper_fetch / paper_ingest)."
    return "\n\n---\n\n".join(f"【{doc_name}】\n{text[:1200]}" for doc_name, text, _score in results)


@server.tool(description="Knowledge-base statistics: documents, chunks, vectors.")
def kb_stats() -> str:
    store = Store()
    try:
        return json.dumps(store.stats(), ensure_ascii=False)
    finally:
        store.close()


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
