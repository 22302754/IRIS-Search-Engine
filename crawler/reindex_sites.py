"""
IRIS - re-index every website that was added on the Indexing page (the weekly GitHub Actions run).

    python -m crawler.reindex_sites

Each website in indexed_sites gets a normal indexing job (crawl_jobs), run one after the other with its saved start
address and page limit. The crawl is incremental: unchanged pages are only checked, changed pages are rewritten,
new pages are added up to the limit, and pages that disappeared are removed.
"""
import os
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    from crawler import jobs
    from crawler.index_job import _connect

    with closing(_connect()) as connection, connection.cursor() as cursor:
        jobs.ensure_tables(cursor)
        cursor.execute("SELECT site, start_url, max_pages FROM indexed_sites ORDER BY site")
        sites = cursor.fetchall()
    if not sites:
        print("No website has been added on the Indexing page yet: nothing to re-index.")
        return 0

    failures = 0
    for site, url, max_pages in sites:
        job_id = None
        for _ in range(30):                    # wait (up to 15 min) if a user is indexing from the website now
            try:
                with closing(_connect()) as connection, connection.cursor() as cursor:
                    job_id = jobs.create_job(cursor, url, max_pages)
                break
            except jobs.JobError:
                time.sleep(30)
        if job_id is None:
            print(f"{site}: skipped, another indexing job kept running.")
            failures += 1
            continue
        print(f"{site}: job {job_id} ({url}, up to {max_pages} pages) ...", flush=True)
        done = subprocess.run([sys.executable, "-m", "crawler.index_job", str(job_id)], cwd=ROOT, env=os.environ)
        failures += done.returncode != 0
    print(f"Re-indexed {len(sites) - failures} of {len(sites)} websites.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
