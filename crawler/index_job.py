"""
IRIS - run one indexing job from the Indexing page: crawl one website, then update the index.

    python -m crawler.index_job 12          # job 12 of the crawl_jobs table (the web app starts this)
    python -m crawler.index_job --build     # only update the index (after a website was deleted)

While the crawl runs, the job row is updated every PROGRESS_SECONDS with the pages saved, the counts and a copy of
the crawl queue (crawler.queue_view), and the row's stop_requested flag is checked: "Stop indexing" closes the
spider, and the pages saved until then are still indexed, so they can be searched.
"""
import os
import sys
import tempfile
import traceback
from contextlib import closing
from pathlib import Path

PROGRESS_SECONDS = 0.5          # also how quickly "Stop indexing" is noticed


def _connect():
    import psycopg2

    from crawler.pipelines import database_url

    url = database_url()
    if not url:
        raise RuntimeError("DATABASE_URL is not configured")
    connection = psycopg2.connect(url, connect_timeout=15)
    connection.autocommit = True
    return connection


class JobReporter:
    """Scrapy extension: writes the job's progress to the database and stops the crawl when asked."""

    def __init__(self, crawler, job_id, tracker):
        self.crawler = crawler
        self.job_id = job_id
        self.tracker = tracker
        self.connection = None
        self.loop = None
        self.stopping = False
        self.writer = None              # one background thread for the progress writes
        self.pending = None

    def progress(self, spider):
        stats = self.crawler.stats.get_stats() if self.crawler.stats else {}
        site = spider.rules[0].name
        result = spider.result[site]
        return {
            "queue": self.tracker.snapshot(),
            "saved": result["new"] + result["updated"],
            "unchanged": result["unchanged"],
            "skipped": sum(spider.skipped.values()),
            "skipped_reasons": dict(spider.skipped),
            "errors": spider.errors[site],
            "robots_forbidden": stats.get("robotstxt/forbidden", 0),
            "downloaded": stats.get("downloader/response_count", 0),
            "collection": spider.collection_size(site),
        }

    def _write(self, progress, extra):
        """Runs on the background thread: save the progress, return the row's stop_requested flag."""
        from crawler.jobs import update_job

        if self.connection is None or self.connection.closed:
            self.connection = _connect()
        with self.connection.cursor() as cursor:
            return update_job(cursor, self.job_id, pages_saved=progress["saved"], progress=progress, **extra)

    def report(self, spider, wait=False, **extra):
        """Every PROGRESS_SECONDS. The progress is collected here, on the crawler's event loop, and written by a
        one-thread pool, so the parallel downloads never wait for the cloud database."""
        if self.pending is not None and not self.pending.done():
            if not wait:
                return                    # the previous write is still on its way: skip this tick
            self.pending.result()
        progress = self.progress(spider)
        if wait:                          # the last write, when the spider closes
            self._finish(spider, self._safe_write(spider, progress, extra))
            return
        if self.writer is None:
            from concurrent.futures import ThreadPoolExecutor

            self.writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="iris-progress")
        self.pending = self.writer.submit(self._safe_write, spider, progress, extra)

        def done(future):
            from twisted.internet import reactor

            reactor.callFromThread(self._finish, spider, future.result())
        self.pending.add_done_callback(done)

    def _safe_write(self, spider, progress, extra):
        try:
            return self._write(progress, extra)
        except Exception as exc:          # a lost connection must not end the crawl
            spider.logger.warning("Could not save the job progress: %s", exc)
            self.connection = None
            return False

    def _finish(self, spider, stop):
        """Back on the event loop: close the crawl if Stop indexing was pressed."""
        if stop and not self.stopping and self.crawler.engine is not None:
            self.stopping = True
            spider.logger.info("Stop indexing was pressed: closing the crawl.")
            try:                         # "fast": drop the downloads in progress instead of waiting for them
                self.crawler.engine.close_spider(spider, "stopped", mode="fast")
            except TypeError:            # Scrapy older than 2.14 has no mode
                self.crawler.engine.close_spider(spider, "stopped")

    def spider_opened(self, spider):
        from twisted.internet import task

        self.report(spider, wait=True, status="crawling", started_at=_now())
        self.loop = task.LoopingCall(self.report, spider)
        self.loop.start(PROGRESS_SECONDS, now=False)

    def spider_closed(self, spider, reason):
        if self.loop is not None and self.loop.running:
            self.loop.stop()
        self.stopping = True
        self.tracker.cancel_active("stopped" if reason == "stopped" else "not finished")
        self.report(spider, wait=True)
        if self.writer is not None:
            self.writer.shutdown(wait=True)
        if self.connection is not None:
            self.connection.close()


def _now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


def crawl(job, workdir):
    """Run the crawl of one job in this process; returns the Scrapy finish reason."""
    from scrapy import signals
    from scrapy.crawler import CrawlerProcess
    from scrapy.settings import Settings

    from crawler.iris_spider import IrisSpider
    from crawler.jobs import CRAWL_WORKERS, MAX_DEPTH
    from crawler.queue_view import ObservedScheduler, QueueTracker

    tracker = QueueTracker()
    ObservedScheduler.tracker = tracker
    IrisSpider.tracker = tracker
    IrisSpider.icons = {}
    settings = Settings()
    settings.setdict({
        "SCHEDULER": "crawler.queue_view.ObservedScheduler",
        "IRIS_JSONL_FILE": str(Path(workdir) / "pages.jsonl"),
        "IRIS_STATS_FILE": str(Path(workdir) / "crawl_stats.json"),
        "LOG_LEVEL": os.environ.get("IRIS_JOB_LOG_LEVEL", "INFO"),
        "TELNETCONSOLE_ENABLED": False,
        # a pool of CRAWL_WORKERS parallel downloads (supervisor: "thread pooling" to make indexing faster):
        # the engine keeps up to 16 pages downloading at once and takes the next link from the queue as soon as
        # one finishes; robots.txt is still obeyed. DNS look-ups run in a pool of threads of the same size.
        "CONCURRENT_REQUESTS": CRAWL_WORKERS,
        "CONCURRENT_REQUESTS_PER_DOMAIN": CRAWL_WORKERS,
        "DOWNLOAD_DELAY": 0,
        "RANDOMIZE_DOWNLOAD_DELAY": False,
        "AUTOTHROTTLE_ENABLED": False,
        "REACTOR_THREADPOOL_MAXSIZE": CRAWL_WORKERS,
    }, priority="cmdline")
    if os.environ.get("IRIS_JOB_DELAY"):                       # tests crawl a local site faster
        settings.set("DOWNLOAD_DELAY", float(os.environ["IRIS_JOB_DELAY"]), priority="cmdline")
    process = CrawlerProcess(settings=settings, install_root_handler=True)
    crawler = process.create_crawler(IrisSpider)
    reporter = JobReporter(crawler, job["id"], tracker)
    crawler.signals.connect(reporter.spider_opened, signal=signals.spider_opened)
    crawler.signals.connect(reporter.spider_closed, signal=signals.spider_closed)
    limit = job["max_pages"] or 10 ** 9                         # 0 = no limit: until the website ends or Stop
    process.crawl(crawler, start_url=job["url"], max_pages=limit, max_depth=MAX_DEPTH)
    process.start()
    stats = crawler.stats.get_stats() if crawler.stats else {}
    return stats.get("finish_reason")


def run_job(job_id):
    from crawler.jobs import finish_site, get_job, update_job
    from indexer.build import build_index, vacuum_index

    with closing(_connect()) as connection, connection.cursor() as cursor:
        job = get_job(cursor, job_id)
    if job is None or job["status"] != "queued":
        print(f"Job {job_id} is not waiting to run.", file=sys.stderr)
        return 1

    connection = None
    try:
        with tempfile.TemporaryDirectory(prefix=f"iris-job-{job_id}-") as workdir:
            reason = crawl(job, workdir)
        # after the crawl everything uses ONE connection: on Render every new connection to the cloud database
        # costs about half a second, and these steps are what "Stop indexing" waits for
        connection = _connect()
        connection.autocommit = True
        with connection.cursor() as cursor:
            # Stop pressed (whatever reason the crawl ended with): the job already shows "stopped" and another
            # indexing may have started, so it must not become active again; its index update follows here
            stopped = reason == "stopped" or get_job(cursor, job_id)["stop_requested"]
            if not stopped:
                update_job(cursor, job_id, status="indexing")
        result = build_index(connection=connection, vacuum=False)
        connection.autocommit = True
        with connection.cursor() as cursor:
            current = get_job(cursor, job_id)
            final = "stopped" if stopped or current["stop_requested"] else "done"   # Stop while building
            progress = dict(current["progress"] or {})
            progress["index"] = {key: result.get(key) for key in ("mode", "changed_pages", "documents", "terms",
                                                                   "postings", "seconds")}
            if reason not in ("finished", "stopped"):
                progress["finish_reason"] = reason
            ended = {} if current["finished_at"] else {"finished_at": _now()}   # a stop already set the time
            update_job(cursor, job_id, status=final, progress=progress, **ended)
            # the weekly re-index refreshes this many pages: what the user collected before the site ended or Stop
            cursor.execute("SELECT count(*) FROM pages WHERE site = %s", (job["site"],))
            kept = job["max_pages"] or max(cursor.fetchone()[0], 1)
            finish_site(cursor, job["site"], job["url"], kept, job.get("owner"))
            from crawler.iris_spider import IrisSpider
            from crawler.jobs import set_site_icon

            set_site_icon(cursor, job["site"], IrisSpider.icons.get(job["site"]) or None)
        print(f"Job {job_id}: {final} ({reason}); index {result.get('mode')} in {result.get('seconds')} s.")
        try:                       # after "Done"/"Stopped" is shown: the words for suggestions while typing
            from ranker.suggest import refresh_site_words

            with connection.cursor() as cursor:
                refresh_site_words(cursor, job["site"])
        except Exception:
            traceback.print_exc()
        try:                       # and fresh planner statistics for fast searches
            vacuum_index(connection=connection)
        except Exception:
            traceback.print_exc()
        return 0
    except Exception as exc:
        traceback.print_exc()
        try:
            with closing(_connect()) as failed, failed.cursor() as cursor:
                update_job(cursor, job_id, status="failed", finished_at=_now(), error=str(exc)[:500])
        except Exception:
            traceback.print_exc()
        return 1
    finally:
        if connection is not None:
            connection.close()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["--build"]:
        from indexer.build import build_index

        print(build_index())
        return 0
    if len(argv) != 1 or not argv[0].isdigit():
        print(__doc__, file=sys.stderr)
        return 2
    return run_job(int(argv[0]))


if __name__ == "__main__":
    sys.exit(main())
