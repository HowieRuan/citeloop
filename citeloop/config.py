"""Configuration for CiteLoop (everything overridable by environment variables).

No personal paths, credentials or institution names are hard-coded: copy
`.env.example` to `.env` (or export the variables) and fill in your own values.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _home() -> Path:
    return Path(_env("CITELOOP_HOME", str(Path.home() / ".citeloop"))).expanduser()


@dataclass
class Config:
    """Resolved runtime configuration (read once at import)."""

    home: Path = field(default_factory=_home)
    # knowledge base + papers
    db_path: Path | None = None
    pdf_dir: Path | None = None
    markdown_dir: Path | None = None
    cache_dir: Path | None = None
    log_path: Path | None = None
    # embedding
    embed_model: str = field(default_factory=lambda: _env("CITELOOP_EMBED_MODEL", "text-embedding-v4"))
    embed_dim: int = field(default_factory=lambda: int(_env("CITELOOP_EMBED_DIM", "1024") or 1024))
    embed_batch: int = field(default_factory=lambda: int(_env("CITELOOP_EMBED_BATCH", "10") or 10))
    dashscope_api_key_env: str = "DASHSCOPE_API_KEY"
    # scholarly metadata clients
    mailto: str = field(default_factory=lambda: _env("CITELOOP_MAILTO") or _env("SCHOLAR_MAILTO"))
    semantic_scholar_key_env: str = "SEMANTIC_SCHOLAR_API_KEY"
    # institutional proxy (configurable: this is *your* library's proxy, not a fixed vendor)
    proxy_suffix: str = field(default_factory=lambda: _env("CITELOOP_PROXY_SUFFIX", ".ezproxy.example.edu"))
    proxy_login_url: str = field(default_factory=lambda: _env("CITELOOP_PROXY_LOGIN_URL", ""))
    proxy_cookie_host: str = field(default_factory=lambda: _env("CITELOOP_PROXY_COOKIE_HOST", ""))
    # browser automation used for the subscription download
    agent_browser: str = field(default_factory=lambda: _env("CITELOOP_AGENT_BROWSER", "agent-browser"))
    browser_profile: str = field(default_factory=lambda: _env(
        "CITELOOP_BROWSER_PROFILE", str(_home() / "browser-profile")))
    download_dir: Path | None = None
    # chunking
    target_chars: int = field(default_factory=lambda: int(_env("CITELOOP_CHUNK_CHARS", "2500") or 2500))
    overlap_chars: int = field(default_factory=lambda: int(_env("CITELOOP_CHUNK_OVERLAP", "400") or 400))

    def __post_init__(self) -> None:
        self.home = Path(self.home).expanduser()
        self.db_path = Path(_env("CITELOOP_DB", str(self.home / "knowledge.db"))).expanduser()
        self.pdf_dir = Path(_env("CITELOOP_PDF_DIR", str(self.home / "pdfs"))).expanduser()
        self.markdown_dir = Path(_env("CITELOOP_MARKDOWN_DIR", str(self.home / "markdown"))).expanduser()
        self.cache_dir = Path(_env("CITELOOP_CACHE_DIR", str(self.home / "cache"))).expanduser()
        self.log_path = Path(_env("CITELOOP_LOG", str(self.home / "citeloop.log"))).expanduser()
        self.download_dir = Path(_env("CITELOOP_DOWNLOAD_DIR", str(self.home / "downloads"))).expanduser()
        for path in (self.home, self.pdf_dir, self.markdown_dir, self.cache_dir, self.download_dir,
                     self.db_path.parent, self.log_path.parent):
            path.mkdir(parents=True, exist_ok=True)

    def dashscope_key(self) -> str:
        return os.environ.get(self.dashscope_api_key_env, "").strip()

    def semantic_scholar_key(self) -> str:
        return os.environ.get(self.semantic_scholar_key_env, "").strip()


CONFIG = Config()
