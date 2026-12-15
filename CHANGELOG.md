# Changelog

All notable changes to this project are documented here.
Format loosely follows [Keep a Changelog](https://keepachangelog.com/) and
[Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-15

Initial public extract of a working local-first literature loop.

### Added
- Multi-source scholarly client (`citeloop/scholar.py`): OpenAlex, Crossref,
  Europe PMC, Unpaywall, Semantic Scholar (last resort), PubMed, arXiv, bioRxiv;
  retries/backoff, per-host throttling, 7-day disk cache, DOI/arXiv/title
  normalisation, JATS XML → plain text.
- Open-access full-text resolver with pagination and honest abstract fallback.
- Subscription PDF fetcher (`citeloop/fetch.py`): EZproxy-style dash-host hostname
  rewriting, Chrome profile cookie reuse via `agent-browser`, PDF candidate ranking
  (supplementary files demoted), OA fallback.
- Idempotent PDF ingestion (`citeloop/ingest.py`): DOI/title deduplication,
  deterministic document keys, hash-keyed embedding cache, plain-text extraction.
- Single-file SQLite store (`citeloop/store.py`): chunks, float32 embeddings,
  documents, FTS5(trigram), hybrid cosine + BM25 retrieval fused with RRF (k=60).
- MCP server (`citeloop/server.py`): `scholar_search`, `paper_abstract`,
  `paper_fulltext`, `paper_oa_pdf`, `paper_fetch`, `paper_ingest`, `kb_search`,
  `kb_stats`.
- CLI (`citeloop/cli.py`): search / abstract / fulltext / oa / fetch / ingest /
  query / stats.
- Bilingual documentation: `README.md` + `README.zh.md`,
  `skills/literature-loop/SKILL.md` + `SKILL.zh.md`.
- Compliance notes and architecture/design docs.
- Offline smoke tests and GitHub Actions CI (Python 3.11–3.13).

### Known limitations
- Plain-text extraction only; no figure/table/formula reconstruction.
- Paragraph-level chunking, not section-classified.
- Single embedding provider path (DashScope) in the default configuration.
- Single-writer SQLite; no multi-user mode.
