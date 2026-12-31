"""
IRIS - fill pages.emphasis and pages.image_url for the pages already in the collection (one-time, December 2026).

The crawler now keeps the words a page writes in bold, italic, underline or sub-headings (pages.emphasis; the
ranker gives a small bonus to a query word found there) and the picture shown next to a result (pages.image_url).
New and changed pages get both during the normal crawl, but an unchanged page is never written again.
This tool downloads those pages once more, politely, and stores only these two fields:

    python -m crawler.refresh_emphasis               # pages with no emphasis yet or whose picture was never checked
    python -m crawler.refresh_emphasis --only ciu    # one site
    python -m crawler.refresh_emphasis --limit 20    # quick test
    python -m indexer.build                          # then: the changed pages are re-indexed

Same politeness as the crawler: robots.txt obeyed, one request per second per site, the IRIS user agent.
A page that now fails or has become too thin is left as it is; the normal crawl decides about it.
"""

import argparse
import sys

import scrapy
from scrapy.crawler import CrawlerProcess

from crawler.cleaner import extract_page
from crawler.iris_spider import USER_AGENT
from crawler.pipelines import database_url, ensure_pages_table

BATCH = 50
# The pages are downloaded for about half an hour. One database connection kept open all that time was silently
# dropped by the network and the next write waited forever (6 Dec 2026), so every batch now uses its own short
# connection with TCP keep-alives and timeouts, and is retried.
CONNECT_OPTIONS = {
    "connect_timeout": 15,
    "keepalives": 1,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 5,
    "options": "-c statement_timeout=60000",
}
WRITE_ATTEMPTS = 4


def connect(url):
    import psycopg2

    return psycopg2.connect(url, **CONNECT_OPTIONS)


def pages_to_refresh(conn, only=None, limit=None, everything=False):
    """[(id, url)] of the pages to download again."""
    sql = "SELECT id, url FROM pages"
    where, params = [], []
    if not everything:
        where.append("(emphasis = '' OR image_url IS NULL)")
    if only:
        where.append("site = ANY(%s)")
        params.append(list(only))
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id"
    if limit:
        sql += " LIMIT %s"
        params.append(limit)
    with conn.cursor() as cur:
        ensure_pages_table(cur)
        cur.execute(sql, params)
        rows = cur.fetchall()
    conn.commit()
    return rows


class EmphasisSpider(scrapy.Spider):
    name = "iris-emphasis"
    custom_settings = {
        "ROBOTSTXT_OBEY": True,
        "USER_AGENT": USER_AGENT,
        "DOWNLOAD_DELAY": 1.0,
        "CONCURRENT_REQUESTS": 16,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "DOWNLOAD_TIMEOUT": 20,
        "DOWNLOAD_MAXSIZE": 5 * 1024 * 1024,
        "RETRY_TIMES": 2,
        "LOG_LEVEL": "INFO",
    }

    def __init__(self, rows=None, db_url=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.rows, self.db_url = rows or [], db_url
        self.pending, self.updated, self.empty, self.failed = [], 0, 0, 0

    async def start(self):  # Scrapy >= 2.13
        for request in self.start_requests():
            yield request

    def start_requests(self):  # older Scrapy
        for page_id, url in self.rows:
            yield scrapy.Request(
                url, callback=self.parse, errback=self.on_error, cb_kwargs={"page_id": page_id}, dont_filter=True
            )

    def parse(self, response, page_id):
        if response.status != 200 or not hasattr(response, "text"):
            self.failed += 1
            return
        page = extract_page(response.text, response.url)
        if page is None:
            self.failed += 1
            return
        if not page["emphasis"] and not page["image_url"]:
            self.empty += 1
        self.pending.append((page["emphasis"], page["image_url"] or "", page_id))
        if len(self.pending) >= BATCH:
            self.flush()

    def on_error(self, failure):
        self.failed += 1

    def flush(self):
        if not self.pending:
            return
        import time

        import psycopg2

        rows = [(e, e, e, e, img, pid) for e, img, pid in self.pending]
        for attempt in range(1, WRITE_ATTEMPTS + 1):
            try:
                with connect(self.db_url) as conn, conn.cursor() as cur:
                    # updated_at moves forward only when the emphasized words changed, so the next incremental
                    # index build re-indexes exactly those pages; image_url '' means "checked, no picture"
                    cur.executemany(
                        "UPDATE pages SET updated_at = CASE WHEN emphasis IS DISTINCT FROM %s AND %s <> '' "
                        "THEN now() ELSE updated_at END, "
                        "emphasis = CASE WHEN %s <> '' THEN %s ELSE emphasis END, image_url = %s "
                        "WHERE id = %s",
                        rows,
                    )
                conn.close()
                break
            except psycopg2.OperationalError as exc:
                if attempt == WRITE_ATTEMPTS:
                    self.logger.error("could not save %d pages: %s", len(rows), exc)
                    self.pending = []
                    return
                self.logger.warning("database write failed (%s); retry %d", exc.__class__.__name__, attempt)
                time.sleep(3 * attempt)
        self.updated += len(self.pending)
        self.logger.info("emphasis and picture saved for %d pages", self.updated)
        self.pending = []

    def closed(self, reason):
        self.flush()
        self.logger.info(
            "Done: %d pages updated, %d without emphasized words or picture, %d failed or too thin.",
            self.updated,
            self.empty,
            self.failed,
        )


def main(argv=None):
    ap = argparse.ArgumentParser(description="Fill pages.emphasis and pages.image_url for pages already crawled.")
    ap.add_argument("--only", default="", help="comma-separated site names, e.g. ciu,mdn")
    ap.add_argument("--limit", type=int, default=None, help="at most this many pages (for a quick test)")
    ap.add_argument("--all", action="store_true", help="also pages that already have emphasis and a checked picture")
    args = ap.parse_args(argv)

    url = database_url()
    if not url:
        print("DATABASE_URL is not set (shell or .env).", file=sys.stderr)
        return 1
    conn = connect(url)
    only = [s for s in args.only.split(",") if s] or None
    rows = pages_to_refresh(conn, only, args.limit, args.all)
    conn.close()
    print(f"{len(rows):,} pages to download again.")
    if not rows:
        return 0
    process = CrawlerProcess()
    crawler = process.create_crawler(EmphasisSpider)
    process.crawl(crawler, rows=rows, db_url=url)
    process.start()
    print("Now run:  python -m indexer.build   (re-indexes the updated pages)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
