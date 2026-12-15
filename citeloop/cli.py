"""CiteLoop command line: search / abstract / fulltext / fetch / ingest / query / stats.

Examples:
    citeloop search "graph neural networks for molecular property prediction"
    citeloop abstract 10.1038/s41586-020-2649-2
    citeloop fulltext 10.1038/s41586-020-2649-2 --chars 4000 --offset 0
    citeloop oa 10.1371/journal.pone.0000308
    citeloop fetch 10.1371/journal.pone.0000308        # OA path if no proxy configured
    citeloop ingest ./paper.pdf --doi 10.1234/example
    citeloop query "how are GNNs trained on molecules?" --top-k 5
    citeloop stats
"""
from __future__ import annotations

import argparse
import json
import sys

from . import scholar
from .config import CONFIG
from .fetch import fetch_oa, fetch_paper
from .ingest import ingest_pdf
from .store import Store


def _print_json(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="citeloop", description="Local-first literature loop.")
    sub = parser.add_subparsers(dest="command", required=True)

    search = sub.add_parser("search", help="multi-source paper search")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=8)
    search.add_argument("--year-from", type=int, default=0)
    search.add_argument("--year-to", type=int, default=0)
    search.add_argument("--oa-only", action="store_true")
    search.add_argument("--json", action="store_true")

    abstract = sub.add_parser("abstract", help="metadata + abstract for one paper")
    abstract.add_argument("ref")

    fulltext = sub.add_parser("fulltext", help="open-access full text (paginated)")
    fulltext.add_argument("ref")
    fulltext.add_argument("--chars", type=int, default=6000)
    fulltext.add_argument("--offset", type=int, default=0)

    oa = sub.add_parser("oa", help="open-access PDF url")
    oa.add_argument("doi")

    fetch = sub.add_parser("fetch", help="download a PDF (proxy if configured) and ingest it")
    fetch.add_argument("target", help="DOI or publisher URL")
    fetch.add_argument("--no-ingest", action="store_true")
    fetch.add_argument("--oa", action="store_true", help="force the open-access path")

    ingest = sub.add_parser("ingest", help="ingest a local PDF")
    ingest.add_argument("pdf")
    ingest.add_argument("--doi", default="")
    ingest.add_argument("--force", action="store_true")

    query = sub.add_parser("query", help="hybrid search over the local knowledge base")
    query.add_argument("question")
    query.add_argument("--top-k", type=int, default=8)

    sub.add_parser("stats", help="knowledge-base statistics")

    args = parser.parse_args(argv)
    if args.command == "search":
        payload = scholar.search_papers(args.query, limit=max(1, min(args.limit, 20)),
                                        year_from=args.year_from or None, year_to=args.year_to or None,
                                        oa_only=args.oa_only)
        if args.json:
            _print_json(payload)
        else:
            for index, record in enumerate(payload["results"], 1):
                print(f"{index}. {record.get('title')} ({record.get('year')}) - {record.get('venue')}")
                print(f"   DOI: {record.get('doi') or '-'} | OA: {record.get('oa_pdf_url') or 'no'}")
        return 0
    if args.command == "abstract":
        _print_json(scholar.metadata(args.ref))
        return 0
    if args.command == "fulltext":
        _print_json(scholar.fulltext(args.ref, max_chars=max(500, min(args.chars, 30000)),
                                     offset=max(0, args.offset)))
        return 0
    if args.command == "oa":
        print(scholar.oa_pdf_url(args.doi) or "(no legal OA PDF found)")
        return 0
    if args.command == "fetch":
        if args.oa or not CONFIG.proxy_suffix:
            result = fetch_oa(args.target, ingest=not args.no_ingest)
        else:
            result = fetch_paper(args.target, ingest=not args.no_ingest)
        _print_json(result)
        return 0 if result.get("ok") else 1
    if args.command == "ingest":
        _print_json(ingest_pdf(args.pdf, doi=args.doi, force=args.force))
        return 0
    if args.command == "query":
        store = Store()
        try:
            results = store.search(args.question, top_k=max(1, min(args.top_k, 20)))
        finally:
            store.close()
        for doc_name, text, score in results:
            print(f"\n[{score:.4f}] {doc_name}\n  {text[:500]}...")
        return 0
    store = Store()
    try:
        _print_json(store.stats())
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
