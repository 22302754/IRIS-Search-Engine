"""
IRIS - load a pages.jsonl file into the PostgreSQL `pages` table.

Teammates use this to get Mohammed's crawl into their own local database
without crawling again. A changed URL updates the stored row; unchanged rows
are skipped.

Run from the repository root (DATABASE_URL must be set in the shell or in .env):
    python -m crawler.load_jsonl crawler/output/pages.jsonl
"""
import argparse
import json
import sys

from crawler.pipelines import (PAGE_COLUMNS, database_url, ensure_pages_table,
                               existing_page_columns)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Load pages.jsonl into the pages table.")
    ap.add_argument("file", help="path to pages.jsonl")
    args = ap.parse_args(argv)

    url = database_url()
    if not url:
        sys.exit("DATABASE_URL is not set. Add it to .env, e.g. "
                 "DATABASE_URL=postgresql://postgres:password@localhost:5432/iris")
    import psycopg2

    conn = psycopg2.connect(url)
    cur = conn.cursor()
    ensure_pages_table(cur)
    existing = existing_page_columns(cur)
    columns = [c for c in PAGE_COLUMNS if c in existing]
    update_columns = [c for c in columns if c != "url"]
    insert_sql = (f"INSERT INTO pages ({', '.join(columns)}) "
                  f"VALUES ({', '.join(['%s'] * len(columns))})")
    update_sql = (f"UPDATE pages SET "
                  + ", ".join(f"{column} = %s" for column in update_columns)
                  + " WHERE url = %s")
    added = updated = skipped = 0
    with open(args.file, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            cur.execute("SELECT content_hash FROM pages WHERE url = %s", [row["url"]])
            current = cur.fetchone()
            if current and current[0] == row.get("content_hash"):
                skipped += 1
                continue
            if current:
                cur.execute(update_sql,
                            [row.get(c) for c in update_columns] + [row["url"]])
                updated += 1
            else:
                cur.execute(insert_sql, [row.get(c) for c in columns])
                added += 1
    conn.commit()
    cur.execute("SELECT count(*) FROM pages")
    total = cur.fetchone()[0]
    conn.close()
    print(f"Added {added} pages, updated {updated}, skipped {skipped} unchanged. "
          f"The table now has {total} pages.")


if __name__ == "__main__":
    main()
