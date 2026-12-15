---
name: literature-loop
description: Local-first literature loop for AI agents — multi-source paper search, abstracts, legal open-access full text, institutional (proxy) PDF download, and a local hybrid knowledge base. Use when the user needs to find papers, read a paper's full text, download a subscription PDF they are entitled to, or ask questions across their local paper library.
whenToUse: 找论文/找 DOI/查摘要；要读某篇论文正文；需要下载本人机构订阅的论文 PDF；要检索本地文献库并给出来源。不要用网页抓取替代这些工具——出版社页面会跳登录/反爬，Google Scholar 会限流。
---

# literature-loop（CiteLoop MCP 工具）

English · [中文](SKILL.zh.md)

This skill is a thin wrapper around the `citeloop` MCP server. Prefer the MCP
tools over ad-hoc scraping; they already handle retries, caching, multi-source
fallback and rate limits.

## Tool choice

| Intent | Tool |
|---|---|
| 找论文 / 找 DOI / 了解一个方向有哪些工作 | `scholar_search` (English keywords are best) |
| 看某篇的摘要/作者/年份/期刊 | `paper_abstract` |
| 读正文（方法/数据/公式细节） | `paper_fulltext` (paginated with `offset`; do not truncate answers yourself) |
| 只想拿合法 OA PDF 链接 | `paper_oa_pdf` |
| 下载本人订阅的论文 PDF（并自动入库） | `paper_fetch` |
| 本地已有 PDF 入库 | `paper_ingest` |
| 在本地知识库里问问题 / 找依据 | `kb_search` (then quote the returned 出处) |
| 库是否健康 | `kb_stats` |

## Failure modes this skill prevents

- **Google Scholar / publisher scraping** → rate limits, login redirects,
  reCAPTCHA pages that look like "content truncated". Use `scholar_search` /
  `paper_fulltext` instead.
- **Hand-rolled Semantic Scholar calls** → HTTP 429 without an API key.
- **`web_fetch` on a publisher landing page** → cross-origin IdP redirect or
  almost-empty page; use the APIs behind these tools.
- **Downloading without ingesting** → `paper_fetch` ingests automatically;
  re-downloads are deduplicated.

## Notes

- `paper_fetch` may return `needs_login`: the browser profile's institutional
  session expired. Tell the user to sign in once in the configured Chrome
  profile; do not loop retries.
- Cite what the tools return (DOI or doc name). Never invent metadata; if a
  source has no abstract, say so and offer `paper_fetch` or `paper_fulltext`.
- Respect subscription terms: personal reading only, no redistribution.
