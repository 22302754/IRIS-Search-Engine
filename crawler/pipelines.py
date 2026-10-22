"""
IRIS - where crawled pages are saved.

PostgresPipeline  -> the `pages` table (only when DATABASE_URL is set, in the shell or in .env)
JsonLinesPipeline -> crawler/output/pages.jsonl (always; a complete backup file to share with the team)

Both load the pages saved in earlier runs into the spider's duplicate filter.
On a re-crawl, ETag / Last-Modified validators avoid downloading unchanged
content and changed pages replace their earlier version.
"""
import json
import os
from pathlib import Path

from crawler.cleaner import canonicalize

HERE = Path(__file__).parent
ROOT = HERE.parent

# Columns the crawler can fill. Only the ones that exist in the table are written,
# so the pipeline also works with the minimal contract table pages(id, url, title, text, crawled_at).
PAGE_COLUMNS = ["url", "site", "title", "description", "language", "text",
                "word_count", "content_hash", "etag", "last_modified",
                "crawled_at", "updated_at"]

CREATE_PAGES_SQL = (HERE / "pages_table.sql").read_text(encoding="utf-8") \
    if (HERE / "pages_table.sql").exists() else ""


def ensure_pages_table(cur):
    """Create or upgrade the crawler table with additive Week 3 fields only."""
    cur.execute(CREATE_PAGES_SQL)


def existing_page_columns(cur):
    cur.execute("SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'pages'")
    return {row[0] for row in cur.fetchall()}


def database_url():
    """DATABASE_URL from the environment, or from a .env file in the repository root."""
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("DATABASE_URL="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


# --------------------------------------------------------------------------- PostgreSQL
class PostgresPipeline:
    BATCH = 25

    def __init__(self):
        self.conn = None
        self.columns = []
        self.pending = 0
        self.inserted = 0
        self.updated = 0

    def open_spider(self, spider=None):
        spider = spider or self.spider
        url = database_url()
        if not url:
            spider.logger.warning("DATABASE_URL not set -> pages are saved to JSON Lines only.")
            return
        try:
            import psycopg2
        except ImportError:
            spider.logger.warning("psycopg2 is not installed -> pages are saved to JSON Lines only. "
                                  "Run: pip install psycopg2-binary")
            return
        try:
            self.conn = psycopg2.connect(url)
        except Exception as exc:
            spider.logger.error("Cannot connect to PostgreSQL (%s) -> JSON Lines only.", exc)
            self.conn = None
            return

        with self.conn.cursor() as cur:
            ensure_pages_table(cur)
            existing = existing_page_columns(cur)
            self.columns = [c for c in PAGE_COLUMNS if c in existing]
            missing = [c for c in PAGE_COLUMNS if c not in existing]
            if missing:
                spider.logger.warning("pages table has no column(s) %s; they are not saved.", missing)

            state_columns = [c for c in ("url", "content_hash", "etag", "last_modified")
                             if c in existing]
            cur.execute(f"SELECT {', '.join(state_columns)} FROM pages")
            rows = cur.fetchall()
        self.conn.commit()
        spider.dedup.load_pages(
            [dict(zip(state_columns, row)) for row in rows]
        )
        spider.logger.info("PostgreSQL connected: %d pages already in the table.", len(rows))

        cols = ", ".join(self.columns)
        marks = ", ".join(["%s"] * len(self.columns))
        self.insert_sql = f"INSERT INTO pages ({cols}) VALUES ({marks})"
        update_columns = [c for c in self.columns if c != "url"]
        assignments = ", ".join(f"{c} = %s" for c in update_columns)
        self.update_sql = f"UPDATE pages SET {assignments} WHERE url = %s"
        self.update_columns = update_columns

    def process_item(self, item, spider=None):
        if self.conn is None:
            return item
        with self.conn.cursor() as cur:
            if item.get("_operation") == "update":
                cur.execute(self.update_sql,
                            [item.get(c) for c in self.update_columns] + [item["url"]])
                if cur.rowcount:
                    self.updated += 1
                else:
                    cur.execute(self.insert_sql, [item.get(c) for c in self.columns])
                    self.inserted += 1
            else:
                cur.execute(self.insert_sql, [item.get(c) for c in self.columns])
                self.inserted += 1
        self.pending += 1
        if self.pending >= self.BATCH:
            self.conn.commit()
            self.pending = 0
        return item

    def close_spider(self, spider=None):
        spider = spider or self.spider
        if self.conn is None:
            return
        self.conn.commit()
        self.conn.close()
        spider.logger.info("PostgreSQL: %d new rows and %d changed rows saved to pages.",
                           self.inserted, self.updated)

    @classmethod
    def from_crawler(cls, crawler):
        pipe = cls()
        pipe.crawler = crawler
        return pipe

    @property
    def spider(self):
        return self.crawler.spider


# --------------------------------------------------------------------------- JSON Lines
class JsonLinesPipeline:
    """Maintain a complete JSONL snapshot, replacing records whose URL changed."""

    def __init__(self, path):
        self.path = Path(path)
        self.rows = {}
        self.written = 0
        self.updated = 0

    @classmethod
    def from_crawler(cls, crawler):
        pipe = cls(crawler.settings.get("IRIS_JSONL_FILE", HERE / "output" / "pages.jsonl"))
        pipe.crawler = crawler
        return pipe

    def _spider(self, spider):
        return spider or getattr(self.crawler, "spider", None)

    def open_spider(self, spider=None):
        spider = self._spider(spider)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            with self.path.open(encoding="utf-8") as fh:
                for line in fh:
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if row.get("url"):
                        self.rows[canonicalize(row["url"])] = row
        spider.dedup.load_pages(self.rows.values())
        if self.rows:
            spider.logger.info("JSON Lines: %d pages already in %s (changed records replace them).",
                               len(self.rows), self.path)

    def process_item(self, item, spider=None):
        row = {key: value for key, value in dict(item).items() if not key.startswith("_")}
        key = canonicalize(row["url"])
        if key in self.rows:
            self.updated += 1
        self.rows[key] = row
        self.written += 1
        return item

    def close_spider(self, spider=None):
        spider = self._spider(spider)
        tmp = self.path.with_name(self.path.name + ".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            for row in self.rows.values():
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        tmp.replace(self.path)
        spider.logger.info("JSON Lines: %d records changed (%d updates); %d total pages in %s",
                           self.written, self.updated, len(self.rows), self.path)
