"""
IRIS - where crawled pages are saved.

PostgresPipeline  -> the `pages` table (only when DATABASE_URL is set, in the shell or in .env)
JsonLinesPipeline -> crawler/output/pages.jsonl (always; a backup and a file to share with the team)

Each item has action = "new" (insert) or "update" (the page changed since the last crawl).
Both pipelines give the spider the pages saved in earlier runs, so a new crawl only adds
new pages and rewrites changed ones.
"""

import json
import os
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent

# Columns the crawler can fill. Only the ones that exist in the table are written,
# so the pipeline also works with the minimal contract table pages(id, url, title, text, crawled_at).
PAGE_COLUMNS = [
    "url",
    "site",
    "title",
    "description",
    "language",
    "text",
    "word_count",
    "content_hash",
    "etag",
    "last_modified",
    "crawled_at",
    "updated_at",
    "emphasis",
    "image_url",
]
# Columns rewritten when a page changed (url, site and crawled_at stay as they were)
UPDATE_COLUMNS = [
    "title",
    "description",
    "language",
    "text",
    "word_count",
    "content_hash",
    "etag",
    "last_modified",
    "updated_at",
    "emphasis",
    "image_url",
]

CREATE_PAGES_SQL = (HERE / "pages_table.sql").read_text(encoding="utf-8")

# Week 3 columns, added to a table created before them (safe to run many times)
MIGRATE_SQL = """
ALTER TABLE pages ADD COLUMN IF NOT EXISTS etag          TEXT;
ALTER TABLE pages ADD COLUMN IF NOT EXISTS last_modified TEXT;
ALTER TABLE pages ADD COLUMN IF NOT EXISTS updated_at    TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS pages_updated_at_idx ON pages (updated_at);
ALTER TABLE pages ADD COLUMN IF NOT EXISTS emphasis      TEXT NOT NULL DEFAULT '';
ALTER TABLE pages ADD COLUMN IF NOT EXISTS image_url     TEXT;
CREATE INDEX IF NOT EXISTS pages_image_url_idx ON pages (image_url);
"""


WEEK3_COLUMNS = {"etag", "last_modified", "updated_at", "emphasis", "image_url"}


def ensure_pages_table(cur):
    """Create the pages table if needed, and add the later columns (week 3, emphasis) to an older table.

    The ALTER statements need an exclusive lock on `pages`, so they run only when a column is really
    missing, and they give up after 10 s instead of waiting behind another session's open transaction."""
    cur.execute("SELECT to_regclass('pages')")
    if cur.fetchone()[0] is None:
        cur.execute(CREATE_PAGES_SQL)
    elif WEEK3_COLUMNS - table_columns(cur):
        cur.execute("SET LOCAL lock_timeout = '10s'")
        cur.execute(MIGRATE_SQL)


def table_columns(cur):
    cur.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = 'pages'"
    )
    return {row[0] for row in cur.fetchall()}


def known_pages(cur, existing):
    """Rows of url, content_hash, etag, last_modified for the pages already in the table."""
    cols = ["url"] + [c for c in ("content_hash", "etag", "last_modified") if c in existing]
    cur.execute(f"SELECT {', '.join(cols)} FROM pages")
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def database_url():
    """DATABASE_URL from the environment, or from a .env file in the repository root."""
    if os.environ.get("DATABASE_URL"):
        value = os.environ["DATABASE_URL"].strip()
        if value.startswith("DATABASE_URL="):
            value = value.split("=", 1)[1]
        return value.strip().strip('"').strip("'")
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("DATABASE_URL="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def read_jsonl(path, deleted=None):
    """Pages of a JSON Lines file, newest record per URL (later lines replace earlier ones).
    Records with action "delete" remove the page; pass a set as `deleted` to collect those URLs."""
    pages = {}
    path = Path(path)
    if not path.exists():
        return pages
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not row.get("url"):
                continue
            if row.get("action") == "delete":
                pages.pop(row["url"], None)
                if deleted is not None:
                    deleted.add(row["url"])
            else:
                pages[row["url"]] = row
                if deleted is not None:
                    deleted.discard(row["url"])
    return pages


# --------------------------------------------------------------------------- PostgreSQL
class PostgresPipeline:
    """Saves pages to PostgreSQL in batches, on a background thread.

    Each batch is written by a one-thread pool (ThreadPoolExecutor), so the crawler's event loop never waits for
    the database: on Render every query is a round trip to the cloud database, and while the loop waited, none of
    the parallel downloads could move on. One worker keeps the batches in order."""

    BATCH = 25

    def __init__(self):
        self.conn = None
        self.buffer = []
        self.writer = None
        self.pending = 0
        self.inserted = 0
        self.updated = 0
        self.deleted = 0

    @classmethod
    def from_crawler(cls, crawler):
        pipe = cls()
        pipe.crawler = crawler
        return pipe

    def open_spider(self, spider=None):
        spider = spider or self.crawler.spider
        if not self.crawler.settings.getbool("IRIS_USE_DB", True):
            spider.logger.info("--no-db: PostgreSQL is not used in this run.")
            return
        url = database_url()
        if not url:
            spider.logger.warning("DATABASE_URL not set -> pages are saved to JSON Lines only.")
            return
        try:
            import psycopg2
        except ImportError:
            spider.logger.warning("psycopg2 is not installed -> JSON Lines only. Run: pip install psycopg2-binary")
            return
        try:
            self.conn = psycopg2.connect(url)
        except Exception as exc:
            spider.logger.error("Cannot connect to PostgreSQL (%s) -> JSON Lines only.", exc)
            self.conn = None
            return

        with self.conn.cursor() as cur:
            ensure_pages_table(cur)
            existing = table_columns(cur)
            rows = known_pages(cur, existing)
        self.conn.commit()
        self.insert_cols = [c for c in PAGE_COLUMNS if c in existing]
        self.update_cols = [c for c in UPDATE_COLUMNS if c in existing]
        missing = [c for c in PAGE_COLUMNS if c not in existing]
        if missing:
            spider.logger.warning("pages table has no column(s) %s; they are not saved.", missing)
        spider.load_known(rows)
        spider.logger.info("PostgreSQL connected: %d pages already in the table.", len(rows))

        # updated_at is the database's own time of the write (now()), not the crawl time: the incremental index
        # reads the pages written since its last update, and a page crawled earlier but written later (waiting in
        # a batch) must not fall before that checkpoint
        def value(column):
            return "now()" if column == "updated_at" else "%s"

        self.insert_values = [c for c in self.insert_cols if c != "updated_at"]
        self.update_values = [c for c in self.update_cols if c != "updated_at"]
        self.insert_sql = (
            f"INSERT INTO pages ({', '.join(self.insert_cols)}) "
            f"VALUES ({', '.join(value(c) for c in self.insert_cols)})"
        )
        self.update_sql = f"UPDATE pages SET {', '.join(c + ' = ' + value(c) for c in self.update_cols)} WHERE url = %s"
        # a page that is already there (e.g. two addresses for one page) is left as it is, like before
        self.insert_values_sql = (
            f"INSERT INTO pages ({', '.join(self.insert_cols)}) VALUES %s ON CONFLICT (url) DO NOTHING"
        )
        self.insert_template = "(" + ", ".join(value(c) for c in self.insert_cols) + ")"

    def process_item(self, item, spider=None):
        """Pages are written in batches of BATCH (one round trip each) instead of two queries per page:
        with a database across the internet, those round trips were what limited the crawl speed."""
        if self.conn is None:
            return item
        self.buffer.append(dict(item))
        if len(self.buffer) >= self.BATCH:
            items, self.buffer = self.buffer, []
            if self.writer is None:
                from concurrent.futures import ThreadPoolExecutor

                self.writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="iris-db")
            self.writer.submit(self._write_logged, items, spider or self.crawler.spider)
        return item

    def _write_logged(self, items, spider):
        try:
            self._write(items)
        except Exception as exc:  # one lost batch must not stop the crawl
            spider.logger.error("Could not save %d pages to PostgreSQL: %s", len(items), exc)
            try:
                self.conn.rollback()
            except Exception:
                pass

    def flush(self):
        """Write what is buffered now (on the calling thread)."""
        if self.conn is None or not self.buffer:
            return
        items, self.buffer = self.buffer, []
        self._write(items)

    def _write(self, items):
        from psycopg2.extras import execute_batch, execute_values

        deletes = [i["url"] for i in items if i.get("action") == "delete"]
        updates = [i for i in items if i.get("action") == "update"]
        inserts = [i for i in items if i.get("action") not in ("delete", "update")]
        with self.conn.cursor() as cur:
            if deletes:
                cur.execute("DELETE FROM pages WHERE url = ANY(%s)", [deletes])
                self.deleted += cur.rowcount
            if updates:
                execute_batch(
                    cur,
                    self.update_sql,
                    [[i.get(c) for c in self.update_values] + [i["url"]] for i in updates],
                    page_size=100,
                )
                self.updated += len(updates)
            if inserts:
                execute_values(
                    cur,
                    self.insert_values_sql,
                    [[i.get(c) for c in self.insert_values] for i in inserts],
                    template=self.insert_template,
                    page_size=100,
                )
                self.inserted += cur.rowcount if cur.rowcount >= 0 else len(inserts)
        self.conn.commit()

    def close_spider(self, spider=None):
        spider = spider or self.crawler.spider
        if self.conn is None:
            return
        if self.writer is not None:  # the batches still being written finish first
            self.writer.shutdown(wait=True)
            self.writer = None
        self.flush()
        self.conn.commit()
        self.conn.close()
        spider.logger.info(
            "PostgreSQL: %d new rows inserted, %d changed rows updated, %d old rows removed.",
            self.inserted,
            self.updated,
            self.deleted,
        )


# --------------------------------------------------------------------------- JSON Lines
class JsonLinesPipeline:
    """Appends one JSON object per line (new and changed pages). Use --fresh to start over."""

    def __init__(self, path):
        self.path = Path(path)
        self.file = None
        self.written = 0

    @classmethod
    def from_crawler(cls, crawler):
        pipe = cls(crawler.settings.get("IRIS_JSONL_FILE", HERE / "output" / "pages.jsonl"))
        pipe.crawler = crawler
        return pipe

    def open_spider(self, spider=None):
        spider = spider or self.crawler.spider
        self.path.parent.mkdir(parents=True, exist_ok=True)
        old = read_jsonl(self.path)
        spider.load_known(old.values())
        if old:
            spider.logger.info(
                "JSON Lines: %d pages already in %s (new and changed pages are appended).", len(old), self.path
            )
        self.file = self.path.open("a", encoding="utf-8")

    def process_item(self, item, spider=None):
        self.file.write(json.dumps(dict(item), ensure_ascii=False) + "\n")
        self.written += 1
        return item

    def close_spider(self, spider=None):
        spider = spider or self.crawler.spider
        if self.file:
            self.file.close()
        spider.logger.info("JSON Lines: %d records written to %s", self.written, self.path)
