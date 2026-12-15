# CiteLoop

**A local-first literature loop for AI-assisted research.**
Search → fetch (institutional subscription, legally) → chunk → embed → retrieve → cite.
One SQLite file, one MCP server, no vector database, no daemon.

```
search (OpenAlex / Europe PMC / Crossref / arXiv)
   → paper_abstract / paper_fulltext          # legal OA full text first
   → fetch through your library proxy         # subscription PDFs, browser login reuse
   → chunk + embed into a single SQLite file  # FTS5 + float32 vectors + RRF
   → agent calls kb_search / paper_* over MCP # any MCP-capable harness
```

CiteLoop is extracted from a working personal research setup and released as a
small, hackable toolkit. It is deliberately boring software: a few Python files,
standard-library HTTP, SQLite, and PyMuPDF.

> **Compliance first.** The subscription-download path is for *your own* library
> entitlement, personal reading, rate-limited, never redistribution. See
> [docs/COMPLIANCE.md](docs/COMPLIANCE.md). No shadow libraries are used or supported.

---

## Why another literature tool?

Open-source tooling for the *second half* of the problem is already excellent:
[paper-search-mcp](https://github.com/openags/paper-search-mcp) covers many search
sources with OA fallbacks, [zotero-mcp](https://github.com/54yyyu/zotero-mcp) turns a
Zotero library into an MCP server, and [paper-qa](https://github.com/Future-House/paper-qa)
does citation-grounded question answering. PDF-to-Markdown has
[PyMuPDF4LLM](https://github.com/pymupdf/RAG), [Marker](https://github.com/datalab-to/marker),
[Docling](https://github.com/docling-project/docling) and [MinerU](https://github.com/opendatalab/MinerU).

What is hard to find is an end-to-end loop that a researcher with an institutional
subscription can actually run on their own machine:

1. **Subscription acquisition is the gap.** Most tools download open-access PDFs only.
   Researchers need the published version through their library proxy (EZproxy-style).
   The working trick is hostname rewriting — `www.nature.com/...` becomes
   `www-nature-com.<proxy-domain>/...` — plus reuse of a real Chrome login session.
2. **Idempotent incremental ingestion.** One command should take a downloaded PDF to
   searchable knowledge: deduplicate by DOI/title, embed only new chunks, index
   incrementally, and be safe to re-run.
3. **A single-file knowledge store.** A personal library is ~10³ papers / ~10⁵ chunks.
   SQLite + FTS5 + float32 BLOBs is enough; no Qdrant/Chroma/faiss to operate, back up,
   or explain.

Packaging over MCP, hybrid retrieval, and paragraph-aware chunking are *integration*
of known best practices — see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for an
honest comparison and roadmap.

---

## Quick start

Requirements: Python 3.11+, `pip install -e ".[embed]"` (DashScope embeddings by
default; any embedding function can be swapped — see config), and optionally
Node.js + [`agent-browser`](https://github.com/vercel-labs/agent-browser) + Google
Chrome for the subscription-download path.

```bash
git clone <this repo> && cd citeloop
python -m venv .venv && . .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -e ".[embed]"
cp .env.example .env                                # fill in what you need
```

### Search, read, fetch, ingest

```bash
citeloop search "graph neural networks for molecular property prediction" --limit 5
citeloop abstract 10.1038/s41586-020-2649-2
citeloop fulltext 10.1038/s41586-020-2649-2 --chars 4000
citeloop oa 10.1371/journal.pone.0000308
citeloop fetch 10.1371/journal.pone.0000308            # OA path
citeloop fetch 10.1234/your-subscribed-doi             # proxy path (needs login once)
citeloop ingest ./paper.pdf --doi 10.1234/example
citeloop query "how are GNNs trained on molecules?" --top-k 5
citeloop stats
```

### Give it to an agent (MCP)

```json
{
  "mcpServers": {
    "citeloop": { "command": "citeloop-mcp" }
  }
}
```

Tools: `scholar_search`, `paper_abstract`, `paper_fulltext`, `paper_oa_pdf`,
`paper_fetch`, `paper_ingest`, `kb_search`, `kb_stats`.
Copy [skills/literature-loop/SKILL.md](skills/literature-loop/SKILL.md) into your
agent's skills directory if your harness supports skill files.

### Configure the institutional proxy (once)

```bash
# .env
CITELOOP_PROXY_SUFFIX=".ezproxy.your-university.edu"
CITELOOP_PROXY_LOGIN_URL="https://ezproxy.your-university.edu/login"
CITELOOP_BROWSER_PROFILE="/path/to/a/chrome-profile"   # a profile you are signed in with
# CITELOOP_AGENT_BROWSER="/path/to/agent-browser"       # if not on PATH
```

First-time login (the only manual step, because 2FA must stay with the human):

```bash
agent-browser --profile "$CITELOOP_BROWSER_PROFILE" --headed \
  open "$CITELOOP_PROXY_LOGIN_URL"
# sign in in the opened window, close it, then `citeloop fetch <doi>` works headlessly
```

CiteLoop never sees or stores your credentials; it reuses the browser profile's
cookies only for requests to the configured proxy suffix.

---

## MCP tools

| Tool | What it returns |
|---|---|
| `scholar_search` | Multi-source search with retries, caching, DOI/title de-dup, OA links |
| `paper_abstract` | Merged metadata + abstract (OpenAlex → Europe PMC → Crossref → S2/PubMed fallback) |
| `paper_fulltext` | Legal OA full text (Europe PMC JATS XML → OA PDF → arXiv/bioRxiv), paginated |
| `paper_oa_pdf` | A legal OA PDF URL for a DOI, or an explicit negative |
| `paper_fetch` | Download through the configured proxy (or OA), followed by ingestion |
| `paper_ingest` | Chunk + embed a local PDF into the SQLite store |
| `kb_search` | Hybrid vector + FTS5 search over the local store |
| `kb_stats` | Document / chunk / vector counts |

The tool descriptions steer models away from the common failure modes:
scraping Google Scholar, hitting rate-limited APIs directly, or `web_fetch`ing
publisher landing pages (cross-origin IdP redirects / reCAPTCHA return almost no text).

## Knowledge store

```
$CITELOOP_HOME/knowledge.db      chunks, embeddings (float32 BLOB), documents, FTS5(trigram)
$CITELOOP_HOME/pdfs/             original PDFs, named  <key>_<Author> et al. - <year> - <title>.pdf
$CITELOOP_HOME/markdown/         extracted plain text (no figures/OCR)
$CITELOOP_HOME/cache/scholar/    on-disk API cache (7-day TTL)
```

Chunking defaults: paragraph → sentence → hard cut at ~2,500 chars with ~400 chars
overlap, reference list stripped, metadata header prepended to each chunk. Retrieval
is cosine over an in-memory normalised matrix plus FTS5/BM25, fused with Reciprocal
Rank Fusion (k=60).

All paths and model names are environment variables — see [.env.example](.env.example).

## Honest limitations

- Plain-text extraction only: no figure/table reconstruction, no formulas to LaTeX,
  scanned PDFs need your own OCR step. Roadmap: optional Docling/Marker/LiteParse backends.
- Paragraph-level chunking, not section-classified. The store is ready for a
  `section` column; a section-aware chunker is a known upgrade.
- Embeddings default to DashScope (`text-embedding-v4`); the interface is one function
  (`Store._embed`), easy to point at a local model.
- Single-writer SQLite: fine for a personal library, not multi-user.
- Importing an existing Zotero library is out of scope for v0.1 (the extraction this
  came from had a Zotero bridge; a Zotero-API importer is on the roadmap).
- Institutional proxy patterns differ; the dash-host rewrite covers EZproxy-style
  deployments, not VPN/IP-only access.

## Roadmap

- [ ] Section-aware chunking and section filters (Docling `HybridChunker` / Marker chunks)
- [ ] Optional reranker (Qwen3-Reranker-0.6B / bge-reranker-v2-m3) behind a flag
- [ ] Contextual retrieval (LLM-generated chunk context) as an opt-in ingestion mode
- [ ] Zotero API importer + write-back of ingested DOIs
- [ ] PDF page/bbox provenance for every chunk (LiteParse)
- [ ] `sqlite-vec` backend for larger libraries
- [ ] Supplementary-material and figure-caption extraction

## Prior art and acknowledgements

CiteLoop stands on many shoulders: Europe PMC, OpenAlex, Crossref, Unpaywall, arXiv
and bioRxiv APIs for legal metadata/full text; PyMuPDF for extraction; the MCP
protocol; and the ideas in paper-search-mcp, zotero-mcp, paper-qa, Docling, Marker,
MinerU and Anthropic's contextual-retrieval study. See
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for specific links.

## 中文简介

CiteLoop 是一个「本地优先」的文献循环工具：多源检索 → 合法性优先（先找开放获取
全文）→ 本人机构订阅的论文用本地 Chrome 登录态经图书馆代理下载 PDF → 切片、向量化、
写入单个 SQLite 知识库 → 以 MCP 工具的形式交给 AI agent 检索与阅读。

它**不保存你的账号密码**，只复用浏览器登录态；也**不包含任何机构、个人或未发表
材料的信息**，所有配置都在 `.env`。使用订阅内容请遵守图书馆协议：仅限本人阅读、
限速、不得转发。快速开始见上方的 Quick start；架构与取舍见 `docs/ARCHITECTURE.md`。

## License

MIT — see [LICENSE](LICENSE). Not affiliated with any publisher, library, or
institution. Provided as-is, no warranty; you are responsible for complying with
the terms of the sources you access.
