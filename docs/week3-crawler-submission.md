# Week 3 — Crawler submission

Owner: Mohammed (Computer Engineering / Crawler)

## Implemented

- Expanded the configured crawl collection from six to nine robots-checked sites, with a combined per-run cap of 4,060 pages.
- Added Whoosh, Apache Lucene, and OpenSearch documentation as information-retrieval-related sources.
- Added incremental re-crawling with stored `ETag`, `Last-Modified`, content fingerprints, `updated_at`, and HTTP 304 handling.
- Made the JSONL file a current collection snapshot: changed URLs replace their older records instead of producing duplicate lines.
- Added PostgreSQL insert/update persistence and an incremental JSONL loader for teammates.
- Defaulted IR-book pages without a language marker to English and removed its `Previous`, `Up`, and `Next` navigation links before text extraction.
- Added `python -m crawler.run_pipeline` for the ordered crawl → report → index workflow. Until Software Engineer #1 merges `indexer.build`, use `--skip-index`.
- Extended the generated crawl report with incremental re-crawl results.

## Preflight and verification

- `robots.txt` preflight allowed the three new sources (Whoosh, Lucene, OpenSearch).
- `python -m pytest -q --basetemp tmp/pytest-week3`: 21 passed.
- `python -m compileall -q crawler tests`: passed.
- Live Whoosh smoke crawl: 1 saved page / 463 words in 2 requests; its incremental re-crawl received HTTP 304 and preserved the one-line JSONL snapshot.

## Still requires team coordination

- The full 3,000–5,000 page crawl has not been run from this branch yet; its actual timing and page totals must be generated from that run, not estimated.
- A shared cloud PostgreSQL connection has not been configured. Put `DATABASE_URL` only in a local `.env` file and share cloud access privately.
- The index stage is intentionally waiting for the indexer module owned by Software Engineer #1.
