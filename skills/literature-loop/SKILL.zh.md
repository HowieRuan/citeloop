---
name: literature-loop
description: 面向 AI agent 的本地优先文献闭环——多源检索、摘要、合法 OA 全文、本人机构订阅的代理下载，以及本地混合检索知识库。触发词：找论文、找 DOI、查摘要、读论文正文、下载订阅 PDF、检索本地文献库、给文献出处。
whenToUse: 用户要找论文/找 DOI/查某篇摘要；要读某篇论文的方法与数据细节；需要下载本人机构订阅的论文 PDF；或要跨本地文献库提问并给出处。不要用网页抓取代替这些工具——出版社页面会跳登录或反爬，Google Scholar 会限流，手搓 Semantic Scholar 会 429。
---

# literature-loop（CiteLoop MCP 工具）

本 skill 是 `citeloop` MCP server 的薄封装。优先用 MCP 工具，不要手搓网页抓取：
重试、缓存、多源回退、限流都已经在里面。

## 工具怎么选

| 意图 | 工具 |
|---|---|
| 找一个方向有哪些论文 / 找 DOI | `scholar_search`（英文关键词最好） |
| 看某篇的摘要/作者/年份/期刊 | `paper_abstract` |
| 读正文（方法/数据/公式细节） | `paper_fulltext`（用 `offset` 翻页；不要自己截断结论） |
| 只要合法 OA PDF 直链 | `paper_oa_pdf` |
| 下载本人订阅的论文 PDF（自动入库） | `paper_fetch` |
| 本地已有 PDF 入库 | `paper_ingest` |
| 在本地知识库里找依据 / 提问 | `kb_search`（回答时引用返回的出处） |
| 库是否健康 | `kb_stats` |

## 这个 skill 防的坑

- **抓 Google Scholar / 出版社页面** → 限流、跳登录、reCAPTCHA，最后只拿到几百字
  「被截断」的内容。用 `scholar_search` / `paper_fulltext` 替代。
- **手搓 Semantic Scholar** → 无 key 时 HTTP 429。用内置工具的重试/多源回退。
- **用 `web_fetch` 抓出版社 landing page** → 跨域 IdP 跳转或几乎空白页；
  改走这些工具背后的 API。
- **只下载不入库** → `paper_fetch` 会自动入库；重复下载按 DOI/标题去重。

## 注意

- `paper_fetch` 可能返回 `needs_login`：浏览器 profile 的机构登录态过期了。
  告诉用户去配置好的 Chrome profile 里登录一次，**不要循环重试**。
- 引用工具返回的 DOI 或 doc_name，不要编造元数据；来源没有摘要就如实说明，
  并建议 `paper_fetch` 或 `paper_fulltext`。
- 订阅内容仅限本人阅读、不得转发。
