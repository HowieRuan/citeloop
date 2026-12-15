# Architecture and design notes

## Modules

| File | Role |
|---|---|
| `citeloop/scholar.py` | Multi-source metadata/abstract/fulltext client (OpenAlex, Crossref, Europe PMC, Unpaywall, Semantic Scholar, PubMed, arXiv, bioRxiv). Retries/backoff, per-host throttling, 7-day disk cache, DOI/title normalisation, JATS-XML → text. |
| `citeloop/fetch.py` | Subscription PDF acquisition: `agent-browser` + a real Chrome profile; EZproxy-style dash-host rewriting; PDF candidate ranking (supplementary demoted); cookie reuse; OA fallback. |
| `citeloop/chunker.py` | Paragraph → sentence → hard-cut chunking, reference-list stripping, per-chunk metadata header. |
| `citeloop/ingest.py` | PDF → text → dedupe → chunk → embed → store; deterministic manual keys; idempotent re-runs. |
| `citeloop/store.py` | Single-file SQLite store: `chunks`, `embeddings` (float32 BLOB), `documents`, FTS5 (trigram); hybrid search via RRF k=60. |
| `citeloop/server.py` | MCP server exposing research actions. |
| `citeloop/cli.py` | Human CLI: search / abstract / fulltext / oa / fetch / ingest / query / stats. |
| `citeloop/config.py` | Environment-driven configuration, no personal defaults. |

## Data flow

```mermaid
flowchart LR
  A[scholar_search<br/>OpenAlex / Europe PMC / Crossref / arXiv] --> B{PDF source}
  B -->|OA| C[paper_fulltext<br/>Europe PMC JATS / OA PDF / arXiv]
  B -->|subscription| D[fetch.py<br/>Chrome profile + dash-host proxy]
  D --> E[ingest.py<br/>PyMuPDF text → dedupe → chunk]
  C --> E
  E --> F[(SQLite<br/>chunks + float32 vectors + FTS5)]
  F --> G[kb_search<br/>cosine + BM25 → RRF]
  G --> H[agent answer + citations]
```

## Store schema

```sql
chunks(id, doc_name, chunk_index, section, text, text_hash UNIQUE)
embeddings(text_hash PRIMARY KEY, vector BLOB)      -- float32, provider dimension
documents(doc_name PRIMARY KEY, doi, title, year, venue, source, added_at)
chunks_fts USING fts5(text, content='chunks', content_rowid='id', tokenize='trigram')
```

Design notes:

- `text_hash` dedupes identical chunks across papers and doubles as the embedding
  cache key. Re-running ingest therefore costs zero embedding calls for seen text.
- FTS5 uses the `trigram` tokenizer so Chinese text and code-like fragments are
  searchable without a tokenizer dictionary. The cost is index size, acceptable at
  this scale. New documents are inserted into the FTS index incrementally; a full
  `rebuild` is only needed after document deletion or manual edits.
- Vectors are stored as `struct.pack('<Nf')` float32. At ~10⁵ chunks × 1024 dims the
  matrix is ~400 MB in RAM worst case; load once per process and reuse.
- Retrieval: FTS5 top-50 and vector top-50 are fused with RRF (k=60) without score
  normalisation. RRF was chosen for robustness across providers; the `k` can be tuned
  (lower = more top-heavy).

## Embeddings

`Store._embed(texts)` is the only embedding seam: batch 10 (provider limit), dimension
from `CITELOOP_EMBED_DIM`, model from `CITELOOP_EMBED_MODEL`. To use a local model,
replace that method with `sentence-transformers` (e.g. BGE-M3 / e5) and keep
`CITELOOP_EMBED_DIM` in sync. Changing the embedding model requires re-embedding the
whole store; plan for a migration script if you do.

## Why not a vector database?

A personal literature base is small enough that brute-force cosine in NumPy beats the
operational cost of a vector service. The store is one file: easy to back up, copy,
or delete. If the base grows past ~10⁶ chunks, swap in `sqlite-vec` or move the vectors
to a dedicated service — the `kb_search` seam stays the same.

## Comparison with adjacent tools (honest)

| Capability | CiteLoop | paper-search-mcp | zotero-mcp | paper-qa |
|---|---|---|---|---|
| Multi-source search | ✅ | ✅ (many sources) | — | partial |
| OA full text reading | ✅ | ✅ | partial/OA | ✅ |
| Institutional-proxy PDF download | ✅ (configurable) | — | — | — |
| Local chunk+embed store | ✅ single SQLite file | — | ✅ (Chroma) | ✅ |
| MCP server | ✅ | ✅ | ✅ | not primary |
| Answer synthesis | — (agent's job) | — | — | ✅ |

CiteLoop does not try to win on search breadth or on answer synthesis; it fills the
acquisition + incremental-local-knowledge gap and stays out of the agent's way.

## Upgrade path (priority order)

1. **Section-aware chunks** — Europe PMC JATS already carries `<sec>`; PDF path can use
   Docling/Marker. Low cost, better retrieval targets.
2. **Contextual retrieval** — prepend an LLM-generated one-liner per chunk (opt-in).
3. **Reranker** — Qwen3-Reranker-0.6B or bge-reranker-v2-m3 on top-50 after RRF.
4. **Provenance** — page/bbox per chunk via LiteParse so answers can cite pages.
5. **Zotero bridge** — import metadata/attachments and write back ingested DOIs.
6. **Supplementary materials** — Europe PMC `supplementaryFiles`, publisher ESM links.

## Security and privacy

- No credentials are stored by CiteLoop; the browser profile is managed by Chrome.
- Cookie export from `agent-browser` is used in memory only for the download request.
- API cache and PDFs are local; `.gitignore` excludes databases, PDFs and `.env`.
- The MCP server runs with the user's own permissions; review any agent driving it.
