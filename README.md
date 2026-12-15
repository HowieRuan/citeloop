# CiteLoop v0.1

**A local-first literature loop for AI-assisted research.**
Search → fetch (institutional subscription, legally) → chunk → embed → retrieve → cite.
One SQLite file, one MCP server, no vector database, no daemon.

**English** · [中文](README.zh.md) · [Architecture](docs/ARCHITECTURE.md) · [Compliance](docs/COMPLIANCE.md) · [Skill](skills/literature-loop/SKILL.md) · [Skill 中文](skills/literature-loop/SKILL.zh.md)

```
citeloop search "graph neural networks for molecular property prediction" --limit 5
citeloop abstract 10.1038/s41586-020-2649-2
citeloop fulltext 10.1038/s41586-020-2649-2 --chars 4000
citeloop fetch 10.1234/your-subscribed-doi        # proxy path; ingest happens automatically
citeloop query "how are GNNs trained on molecules?" --top-k 5
```

Python-ready, MCP-native, bilingual agent skill. Built on public scholarly APIs
(OpenAlex, Europe PMC, Crossref, Unpaywall, arXiv, bioRxiv) and PyMuPDF.

---

## Why another literature tool

The *second half* of the problem is already well served: paper-search-mcp covers
many search sources with OA fallbacks, zotero-mcp turns an existing Zotero library
into an MCP server, paper-qa does citation-grounded QA, and Docling/Marker/MinerU
turn PDFs into Markdown.

What is hard to find is an **end-to-end loop a subscription-holding researcher can
run on their own machine**:

| Need | CiteLoop | paper-search-mcp | zotero-mcp | paper-qa |
|---|---|---|---|---|
| Multi-source search | ✅ | ✅ (broader) | — | partial |
| Legal OA full text | ✅ | ✅ | partial | ✅ |
| Institutional-proxy PDF download | ✅ (configurable) | — | — | — |
| Download → chunk → embed one command | ✅ | — | — | ✅ (own pipeline) |
| Local single-file store | ✅ SQLite | — | Chroma | ✅ |
| MCP server | ✅ | ✅ | ✅ | not primary |
| Answer synthesis | — (agent's job) | — | — | ✅ |

Three things here are genuinely less common, and they are the point of this repo:

1. **Subscription-first acquisition.** Publisher PDFs through *your* library proxy
   (EZproxy-style), using hostname rewriting plus a real Chrome profile that already
   holds your login. No passwords, no shadow libraries, no VPN assumptions.
2. **Idempotent incremental ingestion.** One command takes a downloaded PDF to
   searchable knowledge: deduplicate by DOI/title, embed only new chunks, index
   incrementally, safe to re-run and cheap to re-run.
3. **A single-file knowledge store.** A personal library is ~10³ papers / ~10⁵ chunks.
   SQLite + FTS5 + float32 BLOBs is enough; nothing to operate, back up, or explain.

MCP packaging, hybrid retrieval and paragraph-aware chunking are **integration of
known best practices**, not invention; [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
says so explicitly and lists the roadmap for the parts that are still basic.

---

## What it looks like

Real output from a local run (abridged; open-access example, no subscription needed):

```
$ citeloop search "research data citation rate" --limit 3
1. Sharing Detailed Research Data Is Associated with Increased Citation Rate (2007) - PLoS ONE
   DOI: 10.1371/journal.pone.0000308 | OA: yes
2. ...

$ citeloop abstract 10.1371/journal.pone.0000308
title: Sharing Detailed Research Data Is Associated with Increased Citation Rate
authors: Heather A. Piwowar, Roger S. Day, Douglas B. Fridsma
year: 2007 | venue: PLoS ONE | cited by: 1100
sources: openalex, europepmc, crossref
abstract: Sharing research data is a practice that can increase citation rates ...

$ citeloop ingest ./Piwowar-2007.pdf --doi 10.1371/journal.pone.0000308
{"ok": true, "doc_name": "M85801C3_Piwowar et al. - 2007 - Sharing Detailed Research Data ...",
 "chunks": 13, "vectors": 13, "new_chunks": 13, "bytes": 91408}

$ citeloop query "research data citation rate" --top-k 2
[0.0320] M85801C3_Piwowar et al. - 2007 - ...
  [Sharing Detailed Research Data ... | 2007 | PLoS ONE] ... findings ...
```

Agent side (MCP) exposes the same actions as tools: `scholar_search`,
`paper_abstract`, `paper_fulltext`, `paper_oa_pdf`, `paper_fetch`, `paper_ingest`,
`kb_search`, `kb_stats`. The tool descriptions steer models away from the usual
failure modes: Google Scholar scraping, rate-limited API calls by hand, and
`web_fetch` on publisher landing pages (cross-origin login redirects and reCAPTCHA
walls return almost nothing).

---

## Quick start

```bash
git clone https://github.com/HowieRuan/citeloop && cd citeloop
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[embed]"                            # DashScope embeddings (default)
cp .env.example .env                                 # fill in your values
```

`search` / `abstract` / `fulltext` work with no keys beyond `CITELOOP_MAILTO`
(polite API pool contact). Ingestion needs an embedding provider key.

```bash
citeloop search "graph neural networks for molecular property prediction"
citeloop fulltext 10.1038/s41586-020-2649-2 --chars 4000
citeloop fetch 10.1371/journal.pone.0000308           # OA path (no proxy configured)
citeloop query "how are GNNs trained on molecules?"
citeloop stats
```

### As an MCP server

```json
{
  "mcpServers": {
    "citeloop": { "command": "citeloop-mcp" }
  }
}
```

### As an agent skill

Copy `skills/literature-loop/` into your harness's skills directory. English
[`SKILL.md`](skills/literature-loop/SKILL.md) and Chinese
[`SKILL.zh.md`](skills/literature-loop/SKILL.zh.md) are provided.

### Subscription PDFs (optional)

```bash
# .env
CITELOOP_PROXY_SUFFIX=".ezproxy.your-university.edu"
CITELOOP_PROXY_LOGIN_URL="https://ezproxy.your-university.edu/login"
CITELOOP_BROWSER_PROFILE="/path/to/chrome-profile-already-signed-in"
```

Sign in once, in a real browser window (2FA stays with the human):

```bash
agent-browser --profile "$CITELOOP_BROWSER_PROFILE" --headed open "$CITELOOP_PROXY_LOGIN_URL"
```

CiteLoop never sees or stores credentials; it reuses the profile's cookies for
requests to the configured proxy suffix only. **Use only for your own entitlement;
personal reading, no redistribution.** See [docs/COMPLIANCE.md](docs/COMPLIANCE.md).

---

## Design in one screen

```
search (OpenAlex / Europe PMC / Crossref / arXiv)
   → abstract / OA fulltext          # legal open-access first: Europe PMC JATS XML, OA PDF, arXiv
   → fetch through your proxy        # dash-host rewrite + Chrome login cookies (subscription only)
   → chunk + embed                   # paragraph → sentence → hard cut, 2.5k chars, 400 overlap
   → SQLite single file              # chunks + float32 vectors + FTS5(trigram)
   → hybrid retrieval                # cosine top-50 + BM25 top-50, RRF k=60
   → MCP tools for the agent         # research actions, not data sources
```

- **Search space first** — multi-source with retries/backoff, per-host throttling,
  7-day disk cache, DOI/title de-duplication.
- **Legal-first reading** — `paper_fulltext` never touches the proxy; it resolves
  Europe PMC JATS XML → OA PDF → arXiv/bioRxiv JATS and says so honestly when only
  an abstract exists.
- **Subscription last, and explicit** — only `paper_fetch` uses the proxy; failures
  report `needs_login` instead of silently retrying forever.
- **Hash-keyed embeddings** — re-ingesting is free for seen text; one document in,
  a few new chunks embedded.
- **Nothing to operate** — one file to back up or delete; no daemon, no vector DB.

Details and upgrade path: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## Measured (small sample, 2026-12, one Windows laptop)

These are honest single-run observations, not a benchmark:

| Operation | Observation |
|---|---|
| `scholar_search` (3-source query) | 3 useful hits with abstracts/OA links in ~2–5 s (API-bound) |
| `paper_fulltext` (Nature paper, PMC) | 56,891 chars JATS-parsed plain text, ~2 API calls |
| PDF download (1.95 MB publisher PDF) | ~14 s including headless browser navigation (warm login profile) |
| Ingest one 7-page OA paper | 13 chunks / 13 vectors, 26 s cold (metadata fetch + 2 embedding batches) |
| Store size after that paper | 274 KB SQLite (13 × 1024-dim vectors + text + FTS) |
| `citeloop query` | 7.7 s cold end-to-end — dominated by the query-embedding API call |
| `tests/` smoke suite | 8 tests, <1 s, no network |

The slow parts are remote APIs, not the local store. Re-running ingest on an
already-present paper is a hash lookup: milliseconds.

---

## Known limitations

- Plain text only: no figure/table reconstruction, no formulas to LaTeX; scanned
  PDFs need your own OCR step.
- Paragraph-level chunking, not section-classified (the schema has a `section`
  column; a section-aware chunker is the first roadmap item).
- Default embeddings use DashScope `text-embedding-v4` (configurable). Changing the
  model requires re-embedding the store.
- Single-writer SQLite: fine for personal use, not multi-user.
- Institutional proxy support targets EZproxy-style hostname rewriting; VPN-only or
  IP-only access is out of scope.
- Zotero import/export is not in v0.1 (roadmap).
- No reranker yet; RRF + cosine + BM25 only.

## Roadmap

1. Section-aware chunking + section filters (Europe PMC `<sec>`, Docling/Marker for PDFs).
2. Optional reranker (Qwen3-Reranker-0.6B / bge-reranker-v2-m3).
3. Opt-in contextual retrieval (LLM context per chunk).
4. Page/bbox provenance per chunk (LiteParse).
5. Zotero API importer + write-back.
6. Supplementary-material and figure-caption extraction.

## Prior art and acknowledgements

- **APIs**: [OpenAlex](https://docs.openalex.org/), [Europe PMC](https://europepmc.org/restfulwebservice),
  [Crossref](https://api.crossref.org/), [Unpaywall](https://unpaywall.org/products/api),
  [arXiv](https://info.arxiv.org/help/api/), [bioRxiv](https://api.biorxiv.org/).
- **Adjacent tools**: [paper-search-mcp](https://github.com/openags/paper-search-mcp),
  [zotero-mcp](https://github.com/54yyyu/zotero-mcp),
  [paper-qa](https://github.com/Future-House/paper-qa).
- **Parsing**: [PyMuPDF](https://github.com/pymupdf/PyMuPDF),
  [Marker](https://github.com/datalab-to/marker),
  [Docling](https://github.com/docling-project/docling),
  [MinerU](https://github.com/opendatalab/MinerU),
  [LiteParse](https://github.com/run-llama/liteparse).
- **Retrieval ideas**: Anthropic's contextual-retrieval study; RRF (Cormack et al.).
- **Browser automation**: [agent-browser](https://github.com/vercel-labs/agent-browser).

## License

MIT — see [LICENSE](LICENSE). Not affiliated with any publisher, library, vendor or
institution. Provided as-is; you are responsible for complying with the terms of the
sources you access.
