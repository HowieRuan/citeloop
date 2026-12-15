# Compliance and responsible use

CiteLoop is a personal research tool. Its subscription-download path exists because
researchers legitimately need the published version of papers their institution pays
for, and doing that by hand — open proxy, find article, click PDF, rename file — is a
soul-crushing tax. Automating it for your own reading is the goal. Keep it that way.

## Rules baked into the design

1. **Open access first.** `scholar` tries Europe PMC / Unpaywall / OpenAlex / arXiv
   before any proxy download. `paper_fulltext` never touches the proxy.
2. **No credentials.** CiteLoop does not ask for, store, or transmit library passwords
   or 2FA codes. You sign in once in a real Chrome window; the tool reuses that
   browser profile's cookies for requests to *your* configured proxy only.
3. **No shadow libraries.** Sci-Hub and similar are not used, supported or tolerated.
4. **Local-only storage.** PDFs, extracted text, embeddings and caches stay in your
   `CITELOOP_HOME`. Nothing is uploaded except the API calls you configure
   (OpenAlex/Crossref/Europe PMC/Unpaywall/arXiv/bioRxiv are public; embeddings go to
   your embedding provider of choice).
5. **Rate limiting.** Per-host throttles and retry/backoff are defaults in
   `scholar.py`; the proxy downloader handles one paper per invocation. Do not add
   concurrency to the proxy path.

## What you must check yourself

- Your library's subscription agreement, including whether automated retrieval is
  permitted and whether text/data mining needs a separate agreement (many publishers
  have a TDM clause or an API for this — use it for large-scale work).
- Publisher terms of use; the published PDF is for personal reading, not
  redistribution. Never upload such PDFs to public repositories or share them.
- Copyright exceptions in your jurisdiction (private study / research).

## Data protection

- Deleting `CITELOOP_HOME` removes all locally stored content.
- API caches are plain JSON files under `CITELOOP_HOME/cache`; delete them freely.
- Do not commit `.env`, `knowledge.db`, `pdfs/`, `markdown/` or downloaded PDFs to git.
  The bundled `.gitignore` already excludes them.

## Reporting

If you think a feature encourages misuse, please open an issue rather than silently
routing around it. The maintainers will err on the side of stricter defaults.
