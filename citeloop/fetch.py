"""Subscription PDF fetch: local Chrome + institutional proxy + cookie reuse.

The distinctive part of CiteLoop. Many open-source tools only download
open-access PDFs; researchers with institutional subscriptions need the
publisher PDF, legally, through the library proxy. The trick that works with
EZproxy-style proxies is *dash-host* rewriting:

    https://www.nature.com/articles/x  ->  https://www-nature-com.<proxy-suffix>/articles/x

(hostname dots become dashes, the proxy domain is appended). The login state is
a browser cookie, so a normal Chrome profile is reused instead of re-implementing
SAML/2FA. Configure CITELOOP_PROXY_SUFFIX / CITELOOP_PROXY_LOGIN_URL /
CITELOOP_BROWSER_PROFILE for your library. Always respect your subscription
terms: personal use, rate-limited, never redistribute.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional

from .config import CONFIG
from .scholar import normalize_doi, oa_pdf_url

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"
PDFISH = re.compile(r"\.pdf(\?|#|$)|/pdf/|/epdf/|pdfft|pdfdirect|type=printable", re.I)
SUPPLEMENT = re.compile(r"suppl|supplement|_sm\.pdf|sm\.pdf|supporting[_-]?info|appendix", re.I)
LOGIN_HINTS = re.compile(r"(^|\.)login\.|/login|authenticate|shibboleth|/idp|signin", re.I)
LOGIN_TITLE = re.compile(r"^(sign in|log in|login|authentication|shibboleth)", re.I)


class FetchError(RuntimeError):
    pass


def _agent_browser(args: List[str]) -> str:
    """Run one agent-browser command; returns combined output."""
    executable = CONFIG.agent_browser
    resolved = shutil.which(executable) or (executable if Path(executable).is_file() else None)
    if not resolved:
        raise FetchError(
            "agent-browser not found. Install it (e.g. `npm i -g agent-browser`) or set "
            "CITELOOP_AGENT_BROWSER to its executable path.")
    command = [resolved, "--profile", CONFIG.browser_profile, *args]
    if resolved.lower().endswith((".cmd", ".bat", ".ps1")):
        command = ["cmd", "/c", *command]
    process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    output = (process.stdout or "") + (process.stderr or "")
    if process.returncode != 0:
        raise FetchError(f"agent-browser failed ({process.returncode}): {output[-500:]}")
    return output


def dash_host(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    if not parsed.hostname:
        raise FetchError(f"not an absolute URL: {url}")
    suffix = CONFIG.proxy_suffix
    if parsed.hostname.endswith(suffix):
        return url
    host = parsed.hostname.replace(".", "-") + suffix
    return urllib.parse.urlunsplit(("https", host, parsed.path or "/", parsed.query, parsed.fragment))


def _looks_like_login(url: str, title: str = "") -> bool:
    return bool(LOGIN_HINTS.search(url) or LOGIN_TITLE.search((title or "").strip().lower()))


def _cookies_for(host: str) -> Dict[str, str]:
    raw = _agent_browser(["cookies", "get", "--json"])
    start, end = raw.find("["), raw.rfind("]")
    if start < 0 or end < 0:
        return {}
    try:
        cookies = json.loads(raw[start : end + 1])
    except ValueError:
        return {}
    jar: Dict[str, str] = {}
    for cookie in cookies:
        domain = str(cookie.get("domain") or "").lstrip(".")
        if host == domain or host.endswith("." + domain):
            jar[str(cookie.get("name"))] = str(cookie.get("value"))
    return jar


def _fetch_bytes(url: str, cookies: Dict[str, str], referer: str) -> bytes:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/pdf,*/*;q=0.8",
               "Referer": referer, "Accept-Language": "en-US,en;q=0.9"}
    if cookies:
        headers["Cookie"] = "; ".join(f"{key}={value}" for key, value in cookies.items())
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=90) as response:
            body = response.read()
    except urllib.error.HTTPError as error:
        raise FetchError(f"HTTP {error.code} for {url}") from error
    if body[:4] != b"%PDF":
        raise FetchError(f"not a PDF response ({len(body)} bytes) from {url}")
    return body


def _page_diagnostics() -> Dict[str, object]:
    title = _agent_browser(["get", "title"]).strip().splitlines()[-1].strip()
    script = r"""
(() => {
  const meta = n => (document.querySelector(`meta[name="${n}"]`) || {}).content || '';
  const links = [...document.querySelectorAll('a[href]')]
    .map(a => a.href).filter(h => /pdf|download|full.?text/i.test(h)).slice(0, 40);
  return JSON.stringify({ citationPdfUrl: meta('citation_pdf_url'), ogPdf: meta('og:pdf'),
                          pdfUrl: meta('pdf_url'), links });
})()"""
    raw = _agent_browser(["eval", script]).strip()
    data: Dict[str, object] = {"title": title, "links": []}
    try:
        value = json.loads(raw)
        if isinstance(value, str):
            value = json.loads(value)
        if isinstance(value, dict):
            data.update(value)
    except (ValueError, TypeError):
        pass
    data["title"] = title
    return data


def _rank_candidates(page_url: str, page: Dict[str, object], doi: str) -> List[str]:
    raw: List[str] = []
    for key in ("citationPdfUrl", "ogPdf", "pdfUrl"):
        value = str(page.get(key) or "").strip()
        if value:
            raw.append(urllib.parse.urljoin(page_url, value))
    raw.extend(str(link) for link in (page.get("links") or []))
    parsed = urllib.parse.urlsplit(page_url)
    if "/doi/" in parsed.path and "/doi/pdf/" not in parsed.path:
        raw.append(urllib.parse.urlunsplit(("https", parsed.netloc,
                                            parsed.path.replace("/doi/", "/doi/pdf/", 1), "", "")))
    seen, ranked = set(), []
    for url in raw:
        if not url.lower().startswith("http") or url in seen or not PDFISH.search(url):
            continue
        seen.add(url)
        score = 0
        if SUPPLEMENT.search(url):
            score -= 100
        if doi and doi.lower() in url.lower():
            score += 20
        if "/doi/pdf/" in url.lower() or "/pdf/" in url.lower():
            score += 15
        if "download=true" in url.lower():
            score += 3
        ranked.append((score, url))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [url for _, url in ranked]


def fetch_paper(target: str, ingest: bool = True, direct: bool = False) -> Dict[str, object]:
    """Resolve a DOI/URL, download the best PDF, and optionally ingest it."""
    doi = normalize_doi(target) or ""
    landing = f"https://doi.org/{doi}" if doi else target.strip()
    result: Dict[str, object] = {"target": target, "ok": False}
    try:
        _agent_browser(["open", landing])
        final_url = _agent_browser(["get", "url"]).strip().splitlines()[-1].strip()
        title = _agent_browser(["get", "title"]).strip().splitlines()[-1].strip()
        result["landing_url"] = final_url
        if direct or not CONFIG.proxy_suffix:
            page_url = final_url
        else:
            page_url = dash_host(final_url)
        _agent_browser(["open", page_url])
        final_url = _agent_browser(["get", "url"]).strip().splitlines()[-1].strip()
        title = _agent_browser(["get", "title"]).strip().splitlines()[-1].strip()
        result["page_url"] = final_url
        if _looks_like_login(final_url, title):
            result.update(needs_login=True, login_url=final_url)
            return result
        page = _page_diagnostics()
        candidates = _rank_candidates(final_url, page, doi)
        if not candidates and doi:
            fallback = oa_pdf_url(doi)
            if fallback:
                candidates = [fallback]
        if not candidates:
            result["error"] = "no PDF link found on the article page"
            return result
        cookies = _cookies_for(urllib.parse.urlsplit(final_url).hostname or "")
        errors = []
        for candidate in candidates:
            try:
                body = _fetch_bytes(candidate, cookies, referer=final_url)
                filename = (doi.replace("/", "_") if doi else Path(urllib.parse.urlsplit(candidate).path).stem) + ".pdf"
                destination = CONFIG.download_dir / filename
                destination.write_bytes(body)
                result.update(ok=True, pdf_url=candidate, path=str(destination), bytes=len(body),
                              title=str(page.get("title") or title))
                if ingest:
                    from .ingest import ingest_pdf

                    result["ingest"] = ingest_pdf(destination, doi=doi, title=str(page.get("title") or ""))
                return result
            except Exception as error:  # try next candidate
                errors.append(f"{candidate}: {error}")
        result.update(error="all PDF candidates failed", attempts=errors)
        return result
    except FetchError as error:
        result["error"] = str(error)
        return result


def fetch_oa(doi: str, ingest: bool = True) -> Dict[str, object]:
    """Open-access-only path: resolve an OA PDF with Unpaywall/OpenAlex/Europe PMC."""
    url = oa_pdf_url(doi)
    if not url:
        return {"ok": False, "error": "no legal open-access PDF found; use the subscription fetcher"}
    result: Dict[str, object] = {"target": doi, "ok": True, "pdf_url": url}
    body = _fetch_bytes(url, {}, referer="")
    destination = CONFIG.download_dir / (doi.replace("/", "_") + ".pdf")
    destination.write_bytes(body)
    result.update(path=str(destination), bytes=len(body))
    if ingest:
        from .ingest import ingest_pdf

        result["ingest"] = ingest_pdf(destination, doi=doi)
    return result
