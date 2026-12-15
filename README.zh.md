# CiteLoop v0.1

**面向 AI 辅助科研的「本地优先」文献闭环。**
检索 → 下载（本人机构订阅，合法路径）→ 切片 → 向量化 → 检索 → 引用。
一个 SQLite 文件、一个 MCP server，不要向量数据库，不要常驻服务。

[English](README.md) · **中文** · [架构](docs/ARCHITECTURE.md) · [合规](docs/COMPLIANCE.md) · [Skill](skills/literature-loop/SKILL.zh.md) · [Skill English](skills/literature-loop/SKILL.md)

```
citeloop search "graph neural networks for molecular property prediction" --limit 5
citeloop abstract 10.1038/s41586-020-2649-2
citeloop fulltext 10.1038/s41586-020-2649-2 --chars 4000
citeloop fetch 10.1234/your-subscribed-doi        # 走机构代理；下载后自动入库
citeloop query "how are GNNs trained on molecules?" --top-k 5
```

Python 即可运行，原生 MCP，双语 agent skill。底层是公开学术 API（OpenAlex、
Europe PMC、Crossref、Unpaywall、arXiv、bioRxiv）和 PyMuPDF。

---

## 为什么还要做一套

问题「后半段」已经有很多成熟方案：paper-search-mcp 覆盖大量检索源并兜底 OA，
zotero-mcp 把已有的 Zotero 库变成 MCP server，paper-qa 做带引用的问答，
Docling / Marker / MinerU 把 PDF 转成 Markdown。

难找的是**一个持有机构订阅的研究者能在自己机器上跑通的端到端闭环**：

| 需求 | CiteLoop | paper-search-mcp | zotero-mcp | paper-qa |
|---|---|---|---|---|
| 多源检索 | ✅ | ✅（更广） | — | 部分 |
| 合法 OA 全文 | ✅ | ✅ | 部分 | ✅ |
| 机构代理下载订阅 PDF | ✅（可配置） | — | — | — |
| 下载→切片→向量化一条命令 | ✅ | — | — | ✅（自有管线） |
| 本地单文件库 | ✅ SQLite | — | Chroma | ✅ |
| MCP server | ✅ | ✅ | ✅ | 非主功能 |
| 答案综合 | —（交给 agent） | — | — | ✅ |

这个仓库真正想强调的三点（也是相对少见的地方）：

1. **订阅优先的采集**：通过**你自己的**图书馆代理（EZproxy 类）拿出版社 PDF，
   靠主机名 dash-host 改写 + 复用一个已经登录的 Chrome profile。不碰密码、
   不用影子库、不假设 VPN。
2. **幂等增量入库**：一条命令从「下载好的 PDF」到「可检索知识」：按 DOI/标题去重、
   只嵌入新 chunk、增量建索引，重复跑安全、便宜。
3. **单文件知识库**：个人文献库约 10³ 篇、10⁵ chunks，SQLite + FTS5 + float32 BLOB
   完全够用；没有要运维、备份、解释的向量服务。

MCP 封装、混合检索、段落感知切片属于**对已知最佳实践的整合**，不算发明；
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) 写清楚了哪些是整合、哪些有待补课。

---

## 实际长什么样

下面是一次真实本地运行的输出（节选，用开放获取论文，无需订阅）：

```
$ citeloop search "research data citation rate" --limit 3
1. Sharing Detailed Research Data Is Associated with Increased Citation Rate (2007) - PLoS ONE
   DOI: 10.1371/journal.pone.0000308 | OA: yes

$ citeloop abstract 10.1371/journal.pone.0000308
title: Sharing Detailed Research Data Is Associated with Increased Citation Rate
authors: Heather A. Piwowar, Roger S. Day, Douglas B. Fridsma
sources: openalex, europepmc, crossref
abstract: Sharing research data is a practice that can increase citation rates ...

$ citeloop ingest ./Piwowar-2007.pdf --doi 10.1371/journal.pone.0000308
{"ok": true, "chunks": 13, "vectors": 13, "bytes": 91408}

$ citeloop query "research data citation rate" --top-k 2
[0.0320] M85801C3_Piwowar et al. - 2007 - ...
  [Sharing Detailed Research Data ... | 2007 | PLoS ONE] ... findings ...
```

Agent 侧（MCP）把同样的能力暴露成工具：`scholar_search`、`paper_abstract`、
`paper_fulltext`、`paper_oa_pdf`、`paper_fetch`、`paper_ingest`、`kb_search`、
`kb_stats`。工具描述会主动把模型从常见坑里拉回来：别抓 Google Scholar、别手搓
限流 API、别用 `web_fetch` 抓出版社页面（跨域登录跳转 / reCAPTCHA 基本拿不到正文）。

---

## 快速开始

```bash
git clone https://github.com/HowieRuan/citeloop && cd citeloop
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[embed]"                            # 默认 DashScope embeddings
cp .env.example .env                                 # 按需填写
```

`search` / `abstract` / `fulltext` 只需要一个 `CITELOOP_MAILTO`（公开 API 的礼貌
联系邮箱）即可；入库需要配置 embedding provider 的 key。

```bash
citeloop search "graph neural networks for molecular property prediction"
citeloop fulltext 10.1038/s41586-020-2649-2 --chars 4000
citeloop fetch 10.1371/journal.pone.0000308
citeloop query "how are GNNs trained on molecules?"
citeloop stats
```

### 作为 MCP server

```json
{
  "mcpServers": {
    "citeloop": { "command": "citeloop-mcp" }
  }
}
```

### 作为 agent skill

把 `skills/literature-loop/` 复制进你的 agent skills 目录即可。提供英文
[`SKILL.md`](skills/literature-loop/SKILL.md) 和中文
[`SKILL.zh.md`](skills/literature-loop/SKILL.zh.md)。

### 订阅 PDF（可选）

```bash
# .env
CITELOOP_PROXY_SUFFIX=".ezproxy.your-university.edu"
CITELOOP_PROXY_LOGIN_URL="https://ezproxy.your-university.edu/login"
CITELOOP_BROWSER_PROFILE="/path/to/chrome-profile-already-signed-in"
```

首次登录只需要人在真实浏览器窗口里完成一次（2FA 不该交给程序）：

```bash
agent-browser --profile "$CITELOOP_BROWSER_PROFILE" --headed open "$CITELOOP_PROXY_LOGIN_URL"
```

CiteLoop 不接触也不保存账号密码，只复用该 profile 的 cookie，且只发往配置的代理
后缀。**仅用于本人订阅权限、个人阅读、不得转发。** 详见
[docs/COMPLIANCE.md](docs/COMPLIANCE.md)。

---

## 一屏看懂设计

```
search（OpenAlex / Europe PMC / Crossref / arXiv）
   → abstract / OA 全文        # 先走合法开放获取：Europe PMC JATS XML、OA PDF、arXiv
   → 经本人代理下载            # dash-host 改写 + Chrome 登录 cookie（仅订阅内容）
   → 切片 + 向量化             # 段落 → 句子 → 硬切，约 2500 字，重叠 400
   → 单个 SQLite 文件          # chunks + float32 向量 + FTS5(trigram)
   → 混合检索                  # cosine top-50 + BM25 top-50，RRF k=60
   → MCP 工具                  # 按「科研动作」而非数据源暴露
```

- **先想清楚检索空间**：多源 + 重试/退避 + 每主机限流 + 7 天磁盘缓存 + DOI/标题去重。
- **合法优先阅读**：`paper_fulltext` 永不经过代理；Europe PMC JATS XML → OA PDF →
  arXiv/bioRxiv JATS，确实只有摘要时会如实说明。
- **订阅下载最后且显式**：只有 `paper_fetch` 会用到代理；失败时返回 `needs_login`，
  而不是无限重试。
- **按内容哈希缓存向量**：重复入库零嵌入成本，只嵌新增 chunk。
- **没有要运维的东西**：一个文件，备份/删除都简单；没有常驻进程，没有向量库。

细节与升级路线：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

---

## 实测（小样本，2026-12，一台 Windows 笔记本）

诚实记录，单次观察，不是 benchmark：

| 操作 | 观察值 |
|---|---|
| `scholar_search`（3 源查询） | 2–5 秒返回带摘要/OA 链接的 3 条结果（受 API 影响） |
| `paper_fulltext`（Nature 论文，PMC） | 56,891 字符 JATS 解析纯文本，约 2 次 API 调用 |
| 出版社 PDF 下载（1.95 MB） | 约 14 秒，含无头浏览器导航（登录态已热） |
| 入库一篇 7 页 OA 论文 | 13 chunks / 13 vectors，冷启动 26 秒（元数据抓取 + 2 批嵌入） |
| 该论文入库后库体积 | 274 KB SQLite（13 × 1024 维向量 + 文本 + FTS） |
| `citeloop query` | 冷启动端到端 7.7 秒——主要耗在查询嵌入的 API 调用 |
| `tests/` 冒烟测试 | 8 个测试，<1 秒，不联网 |

慢的是远端 API，不是本地库。对已在库中的论文重复入库只是一次哈希查找：毫秒级。

---

## 已知限制

- 只处理纯文本：不做图/表重建，不把公式转 LaTeX；扫描版 PDF 需要自己先 OCR。
- 段落级切片，未做章节分类（schema 已留 `section` 列；章节感知切片是路线图第一项）。
- 默认嵌入为 DashScope `text-embedding-v4`（可配置）。换模型需要全量重嵌。
- SQLite 单写者：适合个人使用，不适合多用户并发。
- 机构代理支持面向 EZproxy 式主机名改写；纯 VPN / IP 段访问不在范围内。
- v0.1 不含 Zotero 导入/回写（在路线图里）。
- 暂无 reranker，只有 RRF + cosine + BM25。

## 路线图

1. 章节感知切片 + 章节过滤（Europe PMC `<sec>`，PDF 走 Docling/Marker）。
2. 可选 reranker（Qwen3-Reranker-0.6B / bge-reranker-v2-m3）。
3. 可选上下文检索（为每个 chunk 生成 LLM 上下文）。
4. 每个 chunk 的页码/坐标溯源（LiteParse）。
5. Zotero API 导入 + 入库结果回写。
6. 补充材料与图注提取。

## 借鉴与致谢

- **API**：[OpenAlex](https://docs.openalex.org/)、[Europe PMC](https://europepmc.org/restfulwebservice)、
  [Crossref](https://api.crossref.org/)、[Unpaywall](https://unpaywall.org/products/api)、
  [arXiv](https://info.arxiv.org/help/api/)、[bioRxiv](https://api.biorxiv.org/)。
- **相邻工具**：[paper-search-mcp](https://github.com/openags/paper-search-mcp)、
  [zotero-mcp](https://github.com/54yyyu/zotero-mcp)、
  [paper-qa](https://github.com/Future-House/paper-qa)。
- **解析**：[PyMuPDF](https://github.com/pymupdf/PyMuPDF)、
  [Marker](https://github.com/datalab-to/marker)、
  [Docling](https://github.com/docling-project/docling)、
  [MinerU](https://github.com/opendatalab/MinerU)、
  [LiteParse](https://github.com/run-llama/liteparse)。
- **检索思路**：Anthropic 的 contextual retrieval 研究；RRF（Cormack 等）。
- **浏览器自动化**：[agent-browser](https://github.com/vercel-labs/agent-browser)。

## License

MIT — 见 [LICENSE](LICENSE)。与任何出版社、图书馆、厂商或机构无隶属关系。
按现状提供；使用哪些来源、是否合规，由使用者自行负责。
