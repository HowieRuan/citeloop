#!/usr/bin/env python3
"""scholar_lib.py — 多源学术检索 / 摘要 / 开放获取全文解析（免 key 优先，带缓存与限流）。

为什么需要这一层
----------------
In practice an AI agent that hand-rolls HTTP calls to Semantic Scholar gets HTTP
429s, and scraping publisher landing pages hits cross-origin IdP redirects or
PMC reCAPTCHA walls. The root cause is not the network: there was **no single
scholarly client layer** with retries/backoff, multi-source fallback, caching,
rate limiting, and knowledge of the proper DOI→open-access-fulltext APIs.

本模块把这些都封在 stdlib 里（requests 都不用），给 MCP / CLI / 脚本共用：

  search_papers(query, ...)   多源检索（OpenAlex → Crossref → Europe PMC → arXiv），
                              按 DOI/标题去重，带缓存
  metadata(ref)               DOI/标题 → 元数据 + 摘要（多源合并，字段互补）
  oa_pdf_url(doi)             开放获取 PDF 直链（Unpaywall → OpenAlex → Europe PMC）
  fulltext(ref, ...)          DOI → 开放获取正文纯文本（Europe PMC JATS XML → OA PDF 解析），
                              分页返回，**不截断**

约束与礼貌
----------
* 全部接口都是免费/无 key 可用的公开 API；优先用 OpenAlex / Crossref / Europe PMC。
* Semantic Scholar **只作最后回退**（无 key 时共享池极易 429），并读
  `SEMANTIC_SCHOLAR_API_KEY`（若配置）；429/5xx 一律指数退避后放弃，不抛异常。
* 每个 host 有最小请求间隔 + 磁盘缓存（默认 7 天），避免把对方打挂，也避免 agent
  反复请求同一篇。
* 只取开放获取内容；订阅内容请走机构代理下载（paper-fetch），并遵守订阅协议。
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .config import CONFIG

CACHE_DIR = CONFIG.cache_dir / "scholar"
USER_AGENT = "citeloop/0.1 (academic metadata client; mailto:{mailto})"
# OpenAlex/Unpaywall polite pools want a contact address; Unpaywall rejects
# example.com with HTTP 422. Configure CITELOOP_MAILTO; skip Unpaywall if unset.
DEFAULT_MAILTO = CONFIG.mailto


def _polite() -> Dict[str, str]:
    return {"mailto": DEFAULT_MAILTO} if DEFAULT_MAILTO else {}


def _ua() -> str:
    return USER_AGENT.format(mailto=DEFAULT_MAILTO).replace("; mailto:)", ")")
DEFAULT_TIMEOUT = 25.0
CACHE_TTL_SECONDS = 7 * 24 * 3600
SEARCH_CACHE_TTL = 3600  # 检索结果缓存 1 小时

# Per-host politeness: minimum seconds between two requests.
_MIN_INTERVAL = {
    "api.openalex.org": 0.2,
    "api.crossref.org": 0.2,
    "www.ebi.ac.uk": 0.3,
    "api.unpaywall.org": 0.3,
    "api.semanticscholar.org": 1.5,
    "export.arxiv.org": 3.0,
}
_last_request_at: Dict[str, float] = {}


# ---------------------------------------------------------------------------
# HTTP + cache
# ---------------------------------------------------------------------------
def _cache_path(key: str) -> Path:
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()
    path = CACHE_DIR / digest[:2] / f"{digest}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _cache_get(key: str, ttl: int) -> Optional[Any]:
    path = _cache_path(key)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if time.time() - float(payload.get("t", 0)) > ttl:
        return None
    return payload.get("v")


def _cache_put(key: str, value: Any) -> None:
    try:
        _cache_path(key).write_text(json.dumps({"t": time.time(), "v": value}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _throttle(host: str) -> None:
    interval = _MIN_INTERVAL.get(host, 0.5)
    last = _last_request_at.get(host, 0.0)
    wait = interval - (time.time() - last)
    if wait > 0:
        time.sleep(wait)
    _last_request_at[host] = time.time()


def _request(url: str, params: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None,
             timeout: float = DEFAULT_TIMEOUT, retries: int = 3) -> Optional[bytes]:
    """GET with throttle, retry/backoff on 429/5xx. Returns bytes or None (never raises)."""
    if params:
        url = f"{url}{'&' if '?' in url else '?'}{urllib.parse.urlencode(params)}"
    host = urllib.parse.urlsplit(url).hostname or ""
    merged = {"User-Agent": _ua(), "Accept": "*/*"}
    if headers:
        merged.update(headers)
    for attempt in range(retries):
        _throttle(host)
        try:
            request = urllib.request.Request(url, headers=merged)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            status = error.code
            if status == 404:
                return None
            retry_after = error.headers.get("Retry-After") if error.headers else None
            delay = float(retry_after) if retry_after and retry_after.isdigit() else (2 ** attempt) + random.random()
            if status in (429, 500, 502, 503, 504) and attempt < retries - 1:
                print(f"[scholar] HTTP {status} from {host}; retry in {delay:.1f}s", file=sys.stderr)
                time.sleep(delay)
                continue
            print(f"[scholar] HTTP {status} from {host}: {error.reason}", file=sys.stderr)
            return None
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if attempt < retries - 1:
                delay = (2 ** attempt) + random.random()
                print(f"[scholar] network error from {host} ({error}); retry in {delay:.1f}s", file=sys.stderr)
                time.sleep(delay)
                continue
            print(f"[scholar] network error from {host}: {error}", file=sys.stderr)
            return None
    return None


def _get_json(url: str, params: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None,
              ttl: int = CACHE_TTL_SECONDS, retries: int = 3, timeout: float = DEFAULT_TIMEOUT) -> Optional[Any]:
    cache_key = url + "?" + json.dumps(params or {}, sort_keys=True)
    cached = _cache_get(cache_key, ttl)
    if cached is not None:
        return cached
    raw = _request(url, params=params, headers=headers, retries=retries, timeout=timeout)
    if raw is None:
        return None
    try:
        value = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    _cache_put(cache_key, value)
    return value


def _get_text(url: str, params: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None,
              ttl: int = CACHE_TTL_SECONDS, retries: int = 3, timeout: float = DEFAULT_TIMEOUT) -> Optional[str]:
    cache_key = "text:" + url + "?" + json.dumps(params or {}, sort_keys=True)
    cached = _cache_get(cache_key, ttl)
    if cached is not None:
        return cached
    raw = _request(url, params=params, headers=headers, retries=retries, timeout=timeout)
    if raw is None:
        return None
    text = raw.decode("utf-8", "replace")
    _cache_put(cache_key, text)
    return text


# ---------------------------------------------------------------------------
# reference normalization
# ---------------------------------------------------------------------------
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"'<>]+", re.IGNORECASE)
_ARXIV_RE = re.compile(r"(?:arxiv[:\s]+|arxiv\.org/(?:abs|pdf)/)?(\d{4}\.\d{4,5})(v\d+)?", re.IGNORECASE)


def normalize_doi(value: str) -> Optional[str]:
    """Extract a DOI from a DOI string, doi.org URL, or free text."""
    if not value:
        return None
    text = value.strip()
    text = re.sub(r"^https?://(dx\.)?doi\.org/", "", text, flags=re.IGNORECASE)
    match = _DOI_RE.search(text)
    if not match:
        return None
    doi = match.group(0).rstrip(".,;)]}")
    return doi.lower()


def normalize_arxiv(value: str) -> Optional[str]:
    if not value:
        return None
    text = value.strip()
    if "arxiv.org" in text.lower():
        match = re.search(r"arxiv\.org/(?:abs|pdf)/([^\s?#]+)", text, re.IGNORECASE)
        if match:
            return match.group(1).rstrip(".pdf")
    match = _ARXIV_RE.search(text)
    return match.group(1) if match else None


def _clean(text: Optional[str]) -> str:
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)          # strip JATS/HTML tags
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _reconstruct_abstract(inverted: Optional[Dict[str, List[int]]]) -> str:
    """Rebuild plain text from OpenAlex's abstract_inverted_index."""
    if not inverted:
        return ""
    positions: List[tuple] = []
    for word, indexes in inverted.items():
        for index in indexes:
            positions.append((index, word))
    positions.sort()
    return " ".join(word for _, word in positions)


# ---------------------------------------------------------------------------
# OpenAlex
# ---------------------------------------------------------------------------
def _openalex_to_record(work: Dict[str, Any]) -> Dict[str, Any]:
    doi = (work.get("doi") or "").replace("https://doi.org/", "")
    source = ((work.get("primary_location") or {}).get("source") or {})
    best = work.get("best_oa_location") or {}
    authors = []
    for authorship in work.get("authorships") or []:
        name = ((authorship or {}).get("author") or {}).get("display_name")
        if name:
            authors.append(name)
    return {
        "doi": doi.lower() if doi else "",
        "title": _clean(work.get("title") or work.get("display_name")),
        "year": work.get("publication_year"),
        "venue": _clean(source.get("display_name")),
        "authors": authors[:12],
        "abstract": _reconstruct_abstract(work.get("abstract_inverted_index")),
        "cited_by": work.get("cited_by_count"),
        "is_oa": bool((work.get("open_access") or {}).get("is_oa")),
        "oa_pdf_url": best.get("pdf_url") or "",
        "oa_landing_url": best.get("landing_page_url") or (work.get("open_access") or {}).get("oa_url") or "",
        "landing_url": (work.get("primary_location") or {}).get("landing_page_url") or work.get("id", ""),
        "type": work.get("type", ""),
        "source": "openalex",
    }


def openalex_work(doi: str) -> Optional[Dict[str, Any]]:
    doi = normalize_doi(doi) or doi
    data = _get_json(f"https://api.openalex.org/works/doi:{urllib.parse.quote(doi, safe='')}",
                     params=_polite())
    if not isinstance(data, dict) or data.get("error"):
        return None
    return _openalex_to_record(data)


def openalex_search(query: str, limit: int = 10, year_from: Optional[int] = None,
                    year_to: Optional[int] = None) -> List[Dict[str, Any]]:
    filters = []
    if year_from:
        filters.append(f"from_publication_date:{year_from}-01-01")
    if year_to:
        filters.append(f"to_publication_date:{year_to}-12-31")
    params: Dict[str, Any] = {"search": query, "per-page": max(1, min(limit, 25)), **_polite(),
                              "select": "id,doi,title,publication_year,primary_location,best_oa_location,"
                                        "open_access,authorships,abstract_inverted_index,cited_by_count,type"}
    if filters:
        params["filter"] = ",".join(filters)
    data = _get_json("https://api.openalex.org/works", params=params, ttl=SEARCH_CACHE_TTL)
    if not isinstance(data, dict):
        return []
    return [_openalex_to_record(work) for work in data.get("results") or []]


# ---------------------------------------------------------------------------
# Crossref
# ---------------------------------------------------------------------------
def _crossref_to_record(item: Dict[str, Any]) -> Dict[str, Any]:
    issued = (item.get("issued") or {}).get("date-parts") or [[None]]
    authors = []
    for author in item.get("author") or []:
        name = " ".join(part for part in (author.get("given"), author.get("family")) if part) or author.get("name")
        if name:
            authors.append(name)
    return {
        "doi": (item.get("DOI") or "").lower(),
        "title": _clean((item.get("title") or [""])[0]),
        "year": issued[0][0] if issued and issued[0] else None,
        "venue": _clean((item.get("container-title") or [""])[0]),
        "authors": authors[:12],
        "abstract": _clean(item.get("abstract")),
        "cited_by": item.get("is-referenced-by-count"),
        "is_oa": None,
        "oa_pdf_url": "",
        "oa_landing_url": "",
        "landing_url": item.get("URL", ""),
        "type": item.get("type", ""),
        "source": "crossref",
    }


def crossref_work(doi: str) -> Optional[Dict[str, Any]]:
    doi = normalize_doi(doi) or doi
    data = _get_json(f"https://api.crossref.org/works/{urllib.parse.quote(doi, safe='')}",
                     params=_polite())
    if not isinstance(data, dict) or not isinstance(data.get("message"), dict):
        return None
    return _crossref_to_record(data["message"])


def crossref_search(query: str, limit: int = 10) -> List[Dict[str, Any]]:
    data = _get_json("https://api.crossref.org/works",
                     params={"query": query, "rows": max(1, min(limit, 20)), **_polite()},
                     ttl=SEARCH_CACHE_TTL)
    if not isinstance(data, dict):
        return []
    return [_crossref_to_record(item) for item in (data.get("message") or {}).get("items") or []]


# ---------------------------------------------------------------------------
# Europe PMC
# ---------------------------------------------------------------------------
def _europepmc_search(query: str, limit: int = 10, result_type: str = "core",
                      timeout: float = 45) -> List[Dict[str, Any]]:
    data = _get_json("https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                     params={"query": query, "format": "json", "resultType": result_type,
                             "pageSize": max(1, min(limit, 25))},
                     ttl=SEARCH_CACHE_TTL, timeout=timeout)
    if not isinstance(data, dict):
        return []
    return ((data.get("resultList") or {}).get("result") or [])


def _europepmc_to_record(item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "doi": (item.get("doi") or "").lower(),
        "title": _clean(item.get("title")),
        "year": item.get("pubYear"),
        "venue": _clean(item.get("journalInfo", {}).get("journal", {}).get("title") or item.get("journalTitle")),
        "authors": [name.strip() for name in (item.get("authorString") or "").split(",") if name.strip()][:12],
        "abstract": _clean(item.get("abstractText")),
        "cited_by": item.get("citedByCount"),
        "is_oa": (item.get("isOpenAccess") or "").upper() == "Y",
        "oa_pdf_url": "",
        "oa_landing_url": "",
        "landing_url": f"https://europepmc.org/article/{item.get('source', 'MED')}/{item.get('id', '')}",
        "pmcid": item.get("pmcid") or "",
        "pmid": item.get("pmid") or "",
        "in_epmc": (item.get("inEPMC") or "").upper() == "Y",
        "type": item.get("pubType", ""),
        "source": "europepmc",
    }


def europepmc_by_doi(doi: str) -> Optional[Dict[str, Any]]:
    record = normalize_doi(doi) or doi
    results = _europepmc_search(f'DOI:"{record}"', limit=3, timeout=45)
    if not results:
        return None
    return _europepmc_to_record(results[0])


def europepmc_search(query: str, limit: int = 10, timeout: float = 45) -> List[Dict[str, Any]]:
    return [_europepmc_to_record(item) for item in _europepmc_search(query, limit=limit, timeout=timeout)]


def _jats_localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def jats_to_text(xml_text: str) -> str:
    """Convert Europe PMC JATS full-text XML to readable plain text (body + abstract)."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return _clean(xml_text)
    blocks: List[str] = []

    def collect(element: ET.Element, stop_tags: Iterable[str] = ()) -> None:
        for child in element:
            name = _jats_localname(child.tag)
            if name in stop_tags:
                continue
            if name in ("title",):
                title = _clean("".join(child.itertext()))
                if title:
                    blocks.append(f"\n## {title}\n")
                continue
            if name == "p":
                text = _clean("".join(child.itertext()))
                if text:
                    blocks.append(text + "\n")
                # paragraphs can contain nested lists/tables; itertext already covers them
                continue
            if name in ("table-wrap", "fig"):
                caption = _clean("".join(child.itertext()))
                if caption:
                    blocks.append(f"[{name}] {caption[:1500]}\n")
                continue
            collect(child, stop_tags)

    for element in root:
        name = _jats_localname(element.tag)
        if name == "front":
            for abstract in element.iter():
                if _jats_localname(abstract.tag) == "abstract":
                    text = _clean("".join(abstract.itertext()))
                    if text:
                        blocks.append("## Abstract\n" + text + "\n")
                    break
        elif name == "body":
            collect(element)
        # intentionally skip <back> (reference list) to keep the KB/citation noise out
    return "\n".join(block for block in blocks if block.strip())


def europepmc_fulltext(pmcid: str) -> Optional[str]:
    """Fetch JATS XML for an in-EPMC article and convert it to plain text."""
    if not pmcid:
        return None
    cache_key = f"jats:{pmcid}"
    cached = _cache_get(cache_key, CACHE_TTL_SECONDS)
    if isinstance(cached, str) and cached:
        return cached
    xml_text = _get_text(f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML")
    if not xml_text:
        return None
    text = jats_to_text(xml_text)
    if text.strip():
        _cache_put(cache_key, text)
        return text
    return None


# ---------------------------------------------------------------------------
# Unpaywall / Semantic Scholar / arXiv
# ---------------------------------------------------------------------------
def unpaywall(doi: str) -> Optional[Dict[str, Any]]:
    doi = normalize_doi(doi) or doi
    if not DEFAULT_MAILTO:
        return None  # Unpaywall requires a real contact email (422 otherwise)
    data = _get_json(f"https://api.unpaywall.org/v2/{urllib.parse.quote(doi, safe='')}",
                     params={"email": DEFAULT_MAILTO})
    return data if isinstance(data, dict) else None


def oa_pdf_url(doi: str) -> Optional[str]:
    """Resolve a legal open-access PDF URL: Unpaywall → OpenAlex → Europe PMC."""
    doi = normalize_doi(doi) or doi
    payload = unpaywall(doi)
    if payload:
        for location in [payload.get("best_oa_location")] + (payload.get("oa_locations") or []):
            if not isinstance(location, dict):
                continue
            for key in ("url_for_pdf", "url"):
                url = location.get(key)
                if url and (key == "url_for_pdf" or str(url).lower().endswith(".pdf")):
                    return url
        best = payload.get("best_oa_location") or {}
        if best.get("url"):
            return best["url"]
    work = openalex_work(doi)
    if work and work.get("oa_pdf_url"):
        return work["oa_pdf_url"]
    record = europepmc_by_doi(doi)
    if record and record.get("in_epmc") and record.get("pmcid"):
        return f"https://europepmc.org/articles/{record['pmcid']}?pdf=render"
    return None


def _s2_api_key() -> str:
    return CONFIG.semantic_scholar_key()


def semantic_scholar_work(doi: str) -> Optional[Dict[str, Any]]:
    """Last-resort metadata source; honours an optional API key and tolerates 429."""
    doi = normalize_doi(doi) or doi
    headers = {}
    key = _s2_api_key()
    if key:
        headers["x-api-key"] = key
    data = _get_json(f"https://api.semanticscholar.org/graph/v1/paper/DOI:{urllib.parse.quote(doi, safe='')}",
                     params={"fields": "title,abstract,year,venue,authors,openAccessPdf,externalIds,citationCount"},
                     headers=headers, retries=1)
    if not isinstance(data, dict):
        return None
    return {
        "doi": doi.lower(),
        "title": _clean(data.get("title")),
        "year": data.get("year"),
        "venue": _clean(data.get("venue")),
        "authors": [author.get("name", "") for author in data.get("authors") or []][:12],
        "abstract": _clean(data.get("abstract")),
        "cited_by": data.get("citationCount"),
        "is_oa": bool((data.get("openAccessPdf") or {}).get("url")),
        "oa_pdf_url": (data.get("openAccessPdf") or {}).get("url") or "",
        "oa_landing_url": "",
        "landing_url": f"https://www.semanticscholar.org/paper/{data.get('paperId', '')}",
        "type": "",
        "source": "semanticscholar",
    }


def arxiv_search(query: str, limit: int = 10) -> List[Dict[str, Any]]:
    xml_text = _get_text("http://export.arxiv.org/api/query",
                         params={"search_query": f'all:"{query}"', "start": 0,
                                 "max_results": max(1, min(limit, 25))},
                         ttl=SEARCH_CACHE_TTL)
    if not xml_text:
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    namespace = {"atom": "http://www.w3.org/2005/Atom"}
    records: List[Dict[str, Any]] = []
    for entry in root.findall("atom:entry", namespace):
        arxiv_id = _clean((entry.findtext("atom:id", default="", namespaces=namespace) or "").rsplit("/", 1)[-1])
        title = _clean(entry.findtext("atom:title", default="", namespaces=namespace))
        summary = _clean(entry.findtext("atom:summary", default="", namespaces=namespace))
        published = entry.findtext("atom:published", default="", namespaces=namespace) or ""
        authors = [_clean(author.findtext("atom:name", default="", namespaces=namespace))
                   for author in entry.findall("atom:author", namespace)]
        records.append({
            "doi": "", "arxiv_id": arxiv_id, "title": title,
            "year": published[:4] if published else None, "venue": "arXiv",
            "authors": authors[:12], "abstract": summary, "cited_by": None,
            "is_oa": True, "oa_pdf_url": f"https://arxiv.org/pdf/{arxiv_id}" if arxiv_id else "",
            "oa_landing_url": f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else "",
            "landing_url": f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else "",
            "type": "preprint", "source": "arxiv",
        })
    return records


# ---------------------------------------------------------------------------
# PDF text extraction (lazy PyMuPDF; cached)
# ---------------------------------------------------------------------------
def _pdf_text_from_url(url: str) -> Optional[str]:
    cache_key = f"pdftext:{url}"
    cached = _cache_get(cache_key, CACHE_TTL_SECONDS)
    if isinstance(cached, str) and cached.strip():
        return cached
    raw = _request(url, timeout=60, retries=2)
    if not raw or raw[:4] != b"%PDF":
        return None
    try:
        import fitz  # PyMuPDF, already a dependency of this workspace
    except ImportError:
        print("[scholar] PyMuPDF unavailable; cannot extract PDF text", file=sys.stderr)
        return None
    try:
        document = fitz.open(stream=raw, filetype="pdf")
        text = "\n\n".join(page.get_text() for page in document)
        document.close()
    except Exception as error:  # corrupt PDF / unsupported compression
        print(f"[scholar] PDF parse failed: {error}", file=sys.stderr)
        return None
    if text.strip():
        _cache_put(cache_key, text)
        return text
    return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def _merge_records(records: Iterable[Optional[Dict[str, Any]]]) -> Dict[str, Any]:
    """Merge metadata records from several sources, first non-empty value wins."""
    merged: Dict[str, Any] = {"sources": []}
    for record in records:
        if not record:
            continue
        merged["sources"].append(record.get("source", "?"))
        for key, value in record.items():
            if key in ("source", "sources"):
                continue
            if key not in merged or not merged.get(key):
                if value not in (None, "", [], {}):
                    merged[key] = value
    if merged["sources"]:
        merged["source"] = merged["sources"][0]
    return merged


def pubmed_abstract(doi: str) -> Optional[Dict[str, Any]]:
    """PubMed esearch+efetch abstract fallback (biomedical journals; free, no key)."""
    doi = normalize_doi(doi) or doi
    search = _get_text("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
                       params={"db": "pubmed", "term": f"{doi}[DOI]", "retmode": "json", "retmax": 1},
                       ttl=SEARCH_CACHE_TTL, timeout=30)
    if not search:
        return None
    try:
        ids = json.loads(search).get("esearchresult", {}).get("idlist") or []
    except ValueError:
        return None
    if not ids:
        return None
    xml_text = _get_text("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
                         params={"db": "pubmed", "id": ids[0], "retmode": "xml"}, timeout=30)
    if not xml_text:
        return None
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    abstract_parts: List[str] = []
    title = ""
    year = ""
    journal = ""
    authors: List[str] = []
    for element in root.iter():
        name = _jats_localname(element.tag)
        if name == "articletitle":
            title = _clean("".join(element.itertext()))
        elif name == "abstracttext":
            label = element.attrib.get("Label", "")
            text = _clean("".join(element.itertext()))
            if text:
                abstract_parts.append(f"{label}: {text}" if label else text)
        elif name == "journal" and not journal:
            journal = _clean("".join(element.itertext()))
        elif name == "pubdate" and not year:
            year = _clean("".join(element.itertext()))[:4]
        elif name == "author" and len(authors) < 12:
            last = ""
            fore = ""
            for child in element:
                if _jats_localname(child.tag) == "lastname":
                    last = _clean("".join(child.itertext()))
                elif _jats_localname(child.tag) == "forename":
                    fore = _clean("".join(child.itertext()))
            if last:
                authors.append(f"{fore} {last}".strip())
    return {
        "doi": doi.lower(), "title": title, "year": year, "venue": journal, "authors": authors,
        "abstract": "\n".join(abstract_parts), "source": "pubmed",
    }


def metadata(ref: str) -> Dict[str, Any]:
    """DOI / title / arXiv id → merged metadata (incl. abstract when any source has it)."""
    doi = normalize_doi(ref)
    if doi:
        merged = _merge_records([openalex_work(doi), europepmc_by_doi(doi), crossref_work(doi)])
        if not merged.get("abstract"):
            # Semantic Scholar is 429-prone without a key; only ask when it would add an abstract.
            merged = _merge_records([merged, semantic_scholar_work(doi)])
        if not merged.get("abstract"):
            merged = _merge_records([merged, pubmed_abstract(doi)])
        merged["doi"] = merged.get("doi") or doi
        return merged
    arxiv_id = normalize_arxiv(ref)
    if arxiv_id:
        records = arxiv_search(f"id:{arxiv_id}", limit=1) or arxiv_search(ref, limit=3)
        merged = _merge_records(records)
        merged["arxiv_id"] = merged.get("arxiv_id") or arxiv_id
        return merged
    # free-text title: OpenAlex first, then Crossref / Europe PMC
    records = openalex_search(ref, limit=3)
    for record in records:
        if record.get("doi"):
            return metadata(record["doi"])
    merged = _merge_records([records[0] if records else None] + crossref_search(ref, limit=1)
                            + europepmc_search(ref, limit=1))
    return merged or {"error": f"no paper found for: {ref}"}


def _dedupe(records: Iterable[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    seen_dois: set = set()
    seen_titles: set = set()
    output: List[Dict[str, Any]] = []
    for record in records:
        doi = (record.get("doi") or "").lower()
        title_key = re.sub(r"[^a-z0-9]+", "", (record.get("title") or "").lower())[:80]
        if (doi and doi in seen_dois) or (title_key and title_key in seen_titles):
            continue
        if doi:
            seen_dois.add(doi)
        if title_key:
            seen_titles.add(title_key)
        output.append(record)
        if len(output) >= limit:
            break
    return output


def search_papers(query: str, limit: int = 10, year_from: Optional[int] = None,
                  year_to: Optional[int] = None, oa_only: bool = False) -> Dict[str, Any]:
    """Multi-source search. Returns {'query', 'count', 'results': [...]}"""
    collected: List[Dict[str, Any]] = []
    collected.extend(openalex_search(query, limit=limit, year_from=year_from, year_to=year_to))
    if len(collected) < limit:
        collected.extend(europepmc_search(query, limit=limit))
    if len(collected) < limit:
        collected.extend(arxiv_search(query, limit=limit))
    if len(collected) < 3:  # Crossref is broad but noisier; only as filler
        collected.extend(crossref_search(query, limit=limit))
    if year_from or year_to:
        collected = [r for r in collected
                     if not r.get("year") or (int(year_from or 0) <= int(r["year"]) <= int(year_to or 9999))]
    if oa_only:
        collected = [r for r in collected if r.get("is_oa") or r.get("oa_pdf_url")]
    results = _dedupe(collected, limit)
    return {"query": query, "count": len(results), "results": results}


def fulltext(ref: str, max_chars: int = 6000, offset: int = 0) -> Dict[str, Any]:
    """Resolve legal open-access full text: Europe PMC JATS → OA PDF → abstract fallback."""
    doi = normalize_doi(ref)
    arxiv_id = normalize_arxiv(ref) if not doi else None
    meta = metadata(ref)
    result: Dict[str, Any] = {
        "ok": False, "doi": meta.get("doi") or (doi or ""), "title": meta.get("title", ""),
        "source": "", "total_chars": 0, "offset": offset, "text": "",
        "next_offset": None, "truncated": False, "sources": meta.get("sources", []),
    }
    text = ""
    pmcid = meta.get("pmcid") or ""
    if not pmcid and result["doi"]:
        record = europepmc_by_doi(result["doi"])
        pmcid = (record or {}).get("pmcid", "")
        if record:
            meta.setdefault("abstract", record.get("abstract", ""))
    if pmcid:
        text = europepmc_fulltext(pmcid) or ""
        if text:
            result["source"] = f"europepmc:{pmcid}"
    if not text and arxiv_id:
        text = _pdf_text_from_url(f"https://arxiv.org/pdf/{arxiv_id}") or ""
        if text:
            result["source"] = "arxiv-pdf"
    if not text and result["doi"]:
        pdf_url = oa_pdf_url(result["doi"])
        if pdf_url:
            text = _pdf_text_from_url(pdf_url) or ""
            if text:
                result["source"] = f"oa-pdf:{pdf_url}"
    if not text and result["doi"].lower().startswith("10.1101/"):
        # bioRxiv / medRxiv expose a JATS XML field in their details API (free, no key).
        for server in ("biorxiv", "medrxiv"):
            data = _get_json(f"https://api.biorxiv.org/details/{server}/{result['doi']}/na/json", timeout=30)
            collection = (data or {}).get("collection") or []
            jats = collection[0].get("jatsxml") if collection else None
            if jats:
                text = jats_to_text(jats)
                if text.strip():
                    result["source"] = f"{server}-jatsxml"
                    break
    if not text:
        abstract = _clean(meta.get("abstract"))
        result.update(
            ok=False,
            source="abstract-only",
            total_chars=len(abstract),
            text=abstract[offset:offset + max_chars],
            error="no open-access full text found; returned abstract instead",
        )
        result["truncated"] = offset + max_chars < result["total_chars"]
        if result["truncated"]:
            result["next_offset"] = offset + max_chars
        return result
    total = len(text)
    chunk = text[offset:offset + max_chars]
    result.update(ok=True, total_chars=total, text=chunk,
                  truncated=offset + max_chars < total)
    if result["truncated"]:
        result["next_offset"] = offset + max_chars
    return result
