# IRIS Crawler

Owner: Mohammed (Computer Engineering). All commands run from the **repository root**.

## Files

| File | What it does |
| --- | --- |
| `seeds.txt` | Start URLs, one per line |
| `sites.json` | Rules per site: allowed paths, page limit, depth limit |
| `iris_spider.py` | The crawler (Scrapy spider) |
| `cleaner.py` | Turns HTML into clean text: title, main text, description, language |
| `dedupe.py` | Blocks the same URL and the same text from being saved twice |
| `pipelines.py` | Saves pages to PostgreSQL and to `output/pages.jsonl` |
| `pages_table.sql` | The `pages` table the crawler fills (copy into `docs/schema.sql`) |
| `run_crawl.py` | Starts the crawl |
| `run_pipeline.py` | Runs crawl → report → index build in one command |
| `crawl_report.py` | Writes `docs/crawl-report.md` from the crawl output |
| `load_jsonl.py` | Loads `pages.jsonl` into a teammate's own database |
| `check_robots.py` | Checks every seed against its robots.txt |
| `test_spider.py` | Week 1 test spider (kept for reference) |

## Run

```bash
pip install scrapy psycopg2-binary pytest

python -m crawler.run_crawl --max-pages 5 --fresh   # quick test: 5 pages per site
python -m crawler.run_crawl --fresh                 # full crawl (up to about 4,000 pages)
python -m crawler.crawl_report                      # writes docs/crawl-report.md
python -m crawler.run_pipeline --fresh --skip-index # one command until indexer.build is merged
python -m pytest tests                              # unit tests
```

Other options: `--only books,mdn` (some sites only), `--delay 2` (slower), `--log-level WARNING` (quieter).
Running again **without** `--fresh` is an incremental re-crawl: the crawler
sends `If-None-Match` / `If-Modified-Since` when the prior ETag or Last-Modified
value is available. A `304 Not Modified` response is skipped; changed pages
replace their previous JSONL and PostgreSQL records and receive a new `updated_at`.

Once Software Engineer #1 merges `indexer.build`, omit `--skip-index` to run
the complete `crawl → report → index` pipeline.

## Database

Put the connection in a `.env` file in the repository root (never commit it):

```
DATABASE_URL=postgresql://postgres:YOUR_PASSWORD@localhost:5432/iris
```

With `DATABASE_URL` set, pages are also saved to the `pages` table. The crawler creates its
table when needed and safely adds its fingerprint and incremental-crawl columns (`content_hash`,
`etag`, `last_modified`, `updated_at`) to an existing table. Do not put a cloud database URL in
Git; share it privately with the team.

Teammates load the shared crawl into their own database with:

```bash
python -m crawler.load_jsonl path/to/pages.jsonl
```

## Output

`crawler/output/` is not committed to Git (it is large and can be regenerated).
Share `pages.jsonl` with the team through the group chat or a shared drive.
