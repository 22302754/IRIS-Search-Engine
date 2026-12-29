"""The Indexing page: give a web address, IRIS crawls and indexes it, the crawl queue is shown live, Stop works.

The database tests run in a separate schema `iris_indexing`, dropped afterwards (IRIS_TEST_DATABASE_URL).
The full-run tests crawl a small website served on 127.0.0.1 by this test.
"""
import functools
import http.server
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from crawler import jobs
from crawler.iris_spider import rules_for_url
from crawler.queue_view import QueueTracker
from web import app as web_app

ROOT = Path(__file__).resolve().parent.parent
app = web_app.app


# ------------------------------------------------------------------ addresses, limits, queue (no database)
def test_site_names():
    assert jobs.site_name("https://www.Flask.palletsprojects.com/en/") == "flask.palletsprojects.com"
    assert jobs.site_name("https://ciu.edu.tr/") == "ciu.edu.tr"
    assert jobs.site_name("http://127.0.0.1:8123/") == "127.0.0.1:8123"


@pytest.mark.parametrize("address", ["http://localhost/", "http://127.0.0.1/", "http://10.0.0.5/",
                                     "http://192.168.1.1/admin", "http://[::1]/"])
def test_private_addresses_are_refused(address):
    with pytest.raises(jobs.JobError, match="private network|not a website"):
        jobs.normalize_url(address)


@pytest.mark.parametrize("address, message", [
    ("", "Type the address"), ("ftp://files.example.com/", "not a website"), ("just words", "not a website"),
    ("https://user:secret@example.com/", "user name"), ("https://example.com:8080/", "port 80 or 443"),
    ("https://" + "a" * 600 + ".com", "too long"),
])
def test_bad_addresses_are_refused(address, message):
    with pytest.raises(jobs.JobError, match=message):
        jobs.normalize_url(address)


def test_an_address_without_https_gets_it_and_loses_its_fragment():
    assert jobs.normalize_url("127.0.0.1:8000/docs#top", allow_private=True) == "https://127.0.0.1:8000/docs"


def test_there_is_no_page_limit_any_more():
    assert jobs.page_limit(None) == jobs.NO_LIMIT == 0          # supervisor: crawl until the end or Stop
    assert jobs.page_limit("") == 0
    assert jobs.page_limit("120") == 120                         # re-index keeps what was collected


def test_the_indexing_page_has_no_page_limit_no_depth_and_explains_indexing(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    html = app.test_client().get("/indexing").get_data(as_text=True)
    assert "Up to" not in html and 'name="max_pages"' not in html and "depth " not in html
    assert "How indexing works" in html and "Build the inverted index" in html
    assert f"{jobs.CRAWL_WORKERS} downloads at the same time" in html


def test_the_crawl_stays_under_the_folder_of_the_start_address():
    rules = rules_for_url("https://www.example.com/docs/intro.html", 50)
    assert rules.name == "example.com" and rules.max_pages == 50
    assert rules.accepts("https://www.example.com/docs/api/x.html")
    assert not rules.accepts("https://www.example.com/blog/")
    assert not rules.accepts("https://other.example.com/docs/")
    assert not rules.accepts("https://www.example.com/docs/file.pdf")


def test_the_queue_copy_is_in_breadth_first_then_arrival_order():
    queue = QueueTracker()
    queue.added(1, "https://s/a", 1)
    queue.added(2, "https://s/b", 2)
    queue.added(3, "https://s/c", 1)
    queue.refused()
    shown = queue.snapshot()
    assert [item["url"] for item in shown["next"]] == ["https://s/a", "https://s/c", "https://s/b"]
    assert shown["next"][0]["position"] == 1
    queue.taken(1, "https://s/a", 1)
    shown = queue.snapshot()
    assert shown["size"] == 2 and shown["enqueued"] == 3 and shown["dequeued"] == 1 and shown["duplicates"] == 1
    assert shown["recent"][0]["url"] == "https://s/a"


def test_the_one_queue_list_shows_each_link_with_its_number_and_status():
    queue = QueueTracker()
    for key, page in enumerate(["a", "b", "c", "d", "e"], 1):
        queue.added(key, f"https://s/{page}", 1)
    for key, page in [(1, "a"), (2, "b"), (3, "c")]:
        queue.taken(key, f"https://s/{page}", 1)
    queue.finish("https://s/a", "saved")
    queue.finish("https://s/b", "skipped", "robots.txt")
    rows = [(item["number"], item["url"][-1], item["status"], item["note"]) for item in queue.snapshot()["items"]]
    assert rows == [(1, "a", "saved", ""), (2, "b", "skipped", "robots.txt"), (3, "c", "downloading", ""),
                    (4, "d", "waiting", ""), (5, "e", "waiting", "")]
    assert queue.snapshot()["counts"] == {"saved": 1, "skipped": 1, "error": 0, "downloading": 1, "waiting": 2}
    queue.cancel_active()                    # Stop indexing: the download in progress and the waiting links end
    shown = queue.snapshot()
    assert [(item["status"], item["note"]) for item in shown["items"][2:]] == [
        ("skipped", "stopped while downloading"), ("skipped", "stopped before download"), ("skipped", "stopped before download")]
    assert shown["size"] == 0 and shown["counts"]["skipped"] == 4 and shown["counts"]["waiting"] == 0


def test_a_redirect_closes_the_old_address_in_the_queue_list():
    queue = QueueTracker()
    queue.added(1, "https://s/old", 0)
    queue.taken(1, "https://s/old", 0)
    queue.added(2, "https://s/new", 0)
    queue.taken(2, "https://s/new", 0, redirected_from="https://s/old")
    first, second = queue.snapshot()["items"]
    assert (first["url"], first["status"], first["note"]) == ("https://s/old", "skipped", "redirected")
    assert (second["url"], second["status"]) == ("https://s/new", "downloading")


# ------------------------------------------------------------------ pages (no database)
def test_the_welcome_page_has_index_with_iris_above_search_with_iris():
    html = app.test_client().get("/").get_data(as_text=True)
    assert html.index("Index with <span>IRIS.</span>") < html.index("Search with <span>IRIS.</span>")
    assert 'href="/indexing">Start indexing</a>' in html


def test_the_indexing_page_without_a_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    html = app.test_client().get("/indexing").get_data(as_text=True)
    assert "The database is not available right now" in html
    assert "Start indexing" in html and "Stop indexing" in html and "Crawl queue" in html


def test_every_page_links_to_indexing(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for url in ("/search-engine", "/history", "/database"):
        assert 'href="/indexing"' in app.test_client().get(url).get_data(as_text=True), url


def test_a_button_pressed_on_another_website_is_refused():
    response = app.test_client().post("/indexing/start", json={"url": "https://x.org"},
                                      headers={"Origin": "https://evil.example"})
    assert response.status_code == 403


# ------------------------------------------------------------------ with PostgreSQL
@pytest.fixture
def database(monkeypatch):
    base = os.environ.get("IRIS_TEST_DATABASE_URL")
    if not base:
        pytest.skip("set IRIS_TEST_DATABASE_URL to run the indexing tests on PostgreSQL")
    import psycopg2

    from tests.test_end_to_end import with_schema

    admin = psycopg2.connect(base)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute("DROP SCHEMA IF EXISTS iris_indexing CASCADE")
        cur.execute("CREATE SCHEMA iris_indexing")
    url = with_schema(base, "iris_indexing")
    with psycopg2.connect(url) as conn, conn.cursor() as cur:
        cur.execute((ROOT / "docs" / "schema.sql").read_text(encoding="utf-8"))
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setattr(web_app, "_POOL", None)
    monkeypatch.setitem(app.config, "SEARCH_PROVIDER", None)
    monkeypatch.setitem(app.config, "INDEXING_ALLOW_PRIVATE", True)
    launched = []
    monkeypatch.setitem(app.config, "INDEXING_LAUNCHER", launched.append)
    connection = psycopg2.connect(url)
    connection.autocommit = True
    yield {"url": url, "cursor": connection.cursor(), "launched": launched}
    connection.close()
    if web_app._POOL is not None:
        web_app._POOL.closeall()
    with admin.cursor() as cur:
        cur.execute("DROP SCHEMA IF EXISTS iris_indexing CASCADE")
    admin.close()


def test_only_one_job_at_a_time_and_stop(database):
    cursor = database["cursor"]
    first = jobs.create_job(cursor, "https://a.example/", 20)
    with pytest.raises(jobs.JobError, match="already indexing"):
        jobs.create_job(cursor, "https://b.example/", 20)
    assert jobs.request_stop(cursor) is True
    assert jobs.get_job(cursor, first)["stop_requested"] is True
    cursor.execute("UPDATE crawl_jobs SET updated_at = now() - interval '10 minutes'")
    second = jobs.create_job(cursor, "https://b.example/", 20)      # the silent first job was 'interrupted'
    assert jobs.get_job(cursor, first)["status"] == "interrupted" and second > first


def test_start_status_stop_routes(database):
    client = app.test_client()
    answer = client.post("/indexing/start", json={"url": "127.0.0.1:9/docs/", "max_pages": "20"})
    assert answer.status_code == 202
    job_id = answer.get_json()["job_id"]
    assert database["launched"] == [[str(job_id)]]
    assert client.post("/indexing/start", json={"url": "127.0.0.1:9/"}).status_code == 409
    state = client.get("/indexing/status").get_json()
    assert state["job"]["id"] == job_id and state["job"]["status"] == "queued" and state["job"]["active"]
    assert state["job"]["url"] == "https://127.0.0.1:9/docs/" and state["job"]["max_pages"] == 20
    assert client.post("/indexing/stop", json={}).get_json() == {"stopping": True}
    html = client.get("/indexing").get_data(as_text=True)
    assert "127.0.0.1:9" in html and "Starting" in html


def test_a_plain_form_without_javascript_goes_back_to_the_page(database):
    answer = app.test_client().post("/indexing/start", data={"url": "", "max_pages": "20"})
    assert answer.status_code == 303 and "/indexing?error=" in answer.headers["Location"]


def test_delete_a_website(database):
    cursor = database["cursor"]
    cursor.execute("INSERT INTO pages (url, site, title, text, word_count) VALUES "
                   "('https://a.example/1', 'a.example', 'A', 'alpha text', 2)")
    jobs.finish_site(cursor, "a.example", "https://a.example/", 20)
    assert [s["pages"] for s in jobs.status(cursor)["sites"]] == [1]
    answer = app.test_client().post("/indexing/sites/a.example/delete", json={})
    assert answer.get_json() == {"deleted_pages": 1}
    assert database["launched"] == [["--build"]]                         # the index is updated afterwards
    assert jobs.status(cursor)["sites"] == []


# ------------------------------------------------------------------ a real crawl of a small local website
SITE = {
    "index.html": ("IRIS test library", ["guide.html", "queue.html", "robots-free.html"]),
    "guide.html": ("Guide to inverted indexes", ["index.html", "queue.html", "deep/one.html"]),
    "queue.html": ("The crawl frontier", ["index.html", "deep/one.html"]),
    "robots-free.html": ("Polite crawling", ["guide.html"]),
    "deep/one.html": ("A deeper page about postings", ["../index.html"]),
}


def _page(title, links):
    body = " ".join(f"{title.lower()} explains how a search engine keeps an inverted index of every term "
                    f"and its postings, why the crawler obeys robots.txt and waits between requests, "
                    f"and how a frontier queue of links is visited breadth first. Paragraph {n}."
                    for n in range(4))
    anchors = "".join(f'<li><a href="{link}">{link}</a></li>' for link in links)
    return (f"<!doctype html><html lang='en'><head><title>{title}</title></head><body><main><h1>{title}</h1>"
            f"<p>{body}</p><ul>{anchors}</ul></main></body></html>")


@pytest.fixture
def local_site(tmp_path):
    for name, (title, links) in SITE.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_page(title, links), encoding="utf-8")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *args: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/index.html"
    server.shutdown()


def _run_job(database, job_id):
    env = dict(os.environ, DATABASE_URL=database["url"], IRIS_JOB_DELAY="0", IRIS_JOB_LOG_LEVEL="WARNING")
    done = subprocess.run([sys.executable, "-m", "crawler.index_job", str(job_id)], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=180)
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-4000:]
    return jobs.get_job(database["cursor"], job_id)


def test_a_full_indexing_job_crawls_indexes_and_can_be_searched(database, local_site):
    cursor = database["cursor"]
    job_id = jobs.create_job(cursor, local_site, 20)
    job = _run_job(database, job_id)
    assert job["status"] == "done" and job["pages_saved"] == len(SITE)
    queue = job["progress"]["queue"]
    assert queue["size"] == 0 and queue["dequeued"] >= len(SITE) and queue["duplicates"] > 0
    assert queue["counts"]["saved"] == len(SITE) and queue["counts"]["downloading"] == 0      # every link ended
    assert {item["status"] for item in queue["items"]} <= {"saved", "skipped", "error"}
    assert job["progress"]["index"]["documents"] == len(SITE) or job["progress"]["index"]["changed_pages"] == len(SITE)
    site = jobs.site_name(local_site)
    assert jobs.status(cursor)["sites"] == [dict(jobs.status(cursor)["sites"][0], site=site, pages=len(SITE),
                                                 start_url=local_site, max_pages=20)]
    found = app.test_client().get("/search?q=crawl+frontier").get_json()     # "crawl" is on 2 of the 5 pages
    assert found["total"] == 2 and found["results"][0]["title"] == "The crawl frontier"


def test_stop_indexing_ends_the_crawl_and_keeps_what_was_saved(database, local_site):
    cursor = database["cursor"]
    job_id = jobs.create_job(cursor, local_site, 20)
    jobs.request_stop(cursor)                     # pressed before the first page: the crawl closes at once
    job = _run_job(database, job_id)
    assert job["status"] == "stopped"
    assert job["pages_saved"] < len(SITE)
    assert jobs.status(cursor)["sites"][0]["site"] == jobs.site_name(local_site)


def test_search_with_no_words_goes_back_to_the_search_box():
    empty = app.test_client().get("/results?site=flask.palletsprojects.com")    # no "Results for ''"
    assert empty.status_code == 302 and empty.headers["Location"].endswith("/search-engine?site=flask.palletsprojects.com")


def test_search_all_websites_appears_only_with_two_or_more_websites(database, monkeypatch, local_site):
    client = app.test_client()
    cursor = database["cursor"]

    def add(site):
        cursor.execute("INSERT INTO pages (url, site, title, text, word_count) VALUES (%s, %s, 'A', 'alpha text', 2)",
                       (f"https://{site}/1", site))

    add("a.example")                                   # one website: searching it is searching everything
    html = client.get("/search-engine?site=a.example").get_data(as_text=True)
    assert 'name="site"' not in html and "search all indexed websites" not in html
    assert "search all indexed websites" not in client.get("/results?q=alpha&site=a.example").get_data(as_text=True)

    add("b.example")                                   # two websites: one of them, or all of them
    html = client.get("/search-engine?site=a.example").get_data(as_text=True)
    assert '<input type="hidden" name="site" value="a.example">' in html
    assert "Searching only in <b>a.example</b>" in html and "search all indexed websites" in html
    assert "search all indexed websites" in client.get("/results?q=alpha&site=a.example").get_data(as_text=True)


def test_the_address_box_shows_a_neutral_example(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    html = app.test_client().get("/indexing").get_data(as_text=True)
    assert 'placeholder="https://example.com"' in html and "palletsprojects" not in html


def _start_page_test_site(tmp_path, start_html):
    (tmp_path / "Main_Page.html").write_text(start_html, encoding="utf-8")
    for name in ("a", "b"):
        (tmp_path / f"{name}.html").write_text(_page(f"Article {name}", []), encoding="utf-8")


def test_a_start_page_that_is_only_a_menu_still_leads_to_its_links(database, tmp_path):
    """Like https://en.wikipedia.org/wiki/Main_Page: the start page is not saved, its articles are."""
    _start_page_test_site(tmp_path, "<html><head><title>Main</title></head><body><a href='a.html'>a</a>"
                                    "<a href='b.html'>b</a></body></html>")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *args: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        job_id = jobs.create_job(database["cursor"], f"http://127.0.0.1:{server.server_address[1]}/Main_Page.html", 20)
        job = _run_job(database, job_id)
    finally:
        server.shutdown()
    assert job["status"] == "done" and job["pages_saved"] == 2


def test_wikipedia_main_page_is_not_saved_but_its_articles_are_followed():
    from scrapy.http import HtmlResponse, Request

    from crawler.iris_spider import IrisSpider

    spider = IrisSpider(start_url="https://en.wikipedia.org/wiki/Main_Page", max_pages=20)
    html = ("<html><body><a href='/wiki/Web_crawler'>c</a><a href='/wiki/Special:Random'>r</a>"
            "<a href='https://de.wikipedia.org/wiki/X'>de</a></body></html>")
    request = Request("https://en.wikipedia.org/wiki/Main_Page", meta={"site": "en.wikipedia.org", "depth": 0})
    response = HtmlResponse(request.url, body=html.encode(), request=request, headers={"Content-Type": "text/html"})
    followed = [item.url for item in spider.parse(response) if isinstance(item, Request)]
    assert followed == ["https://en.wikipedia.org/wiki/Web_crawler"]      # not Special: pages, not other languages
    assert spider.skipped["start_page_not_saved"] == 1


def test_a_start_address_that_redirects_to_www_is_crawled_where_it_moved():
    from scrapy.http import HtmlResponse, Request

    from crawler.iris_spider import IrisSpider

    spider = IrisSpider(start_url="https://example.com/", max_pages=20)
    request = Request("https://www.example.com/", meta={"site": "example.com", "depth": 0,
                                                       "redirect_urls": ["https://example.com/"]})
    response = HtmlResponse(request.url, body=b"<html><body><a href='/docs/a.html'>a</a></body></html>",
                            request=request, headers={"Content-Type": "text/html"})
    followed = [item.url for item in spider.parse(response) if isinstance(item, Request)]
    assert followed == ["https://www.example.com/docs/a.html"]


def test_deleting_a_website_also_removes_its_crawl_from_the_indexing_page(database):
    cursor = database["cursor"]
    job_id = jobs.create_job(cursor, "https://a.example/", 20)
    jobs.update_job(cursor, job_id, status="done", progress={"queue": {"size": 3, "next": []}})
    jobs.finish_site(cursor, "a.example", "https://a.example/", 20)
    assert jobs.status(cursor)["job"]["id"] == job_id
    app.test_client().post("/indexing/sites/a.example/delete", json={})
    state = jobs.status(cursor)
    assert state["job"] is None and state["sites"] == []          # no old crawl or queue left on the page
    assert "data-job hidden" in app.test_client().get("/indexing").get_data(as_text=True)


def test_start_page_has_the_indexing_button_and_a_way_back_to_the_welcome_page(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    html = app.test_client().get("/search-engine").get_data(as_text=True)
    assert 'class="history-link" href="/indexing">' in html                      # a button like Search history
    assert '<a class="home-back" href="/">&larr; Welcome page</a>' in html


def test_the_clock_stops_when_stop_is_pressed(database):
    import time

    cursor = database["cursor"]
    job_id = jobs.create_job(cursor, "https://a.example/", 20)
    jobs.update_job(cursor, job_id, status="crawling", started_at=jobs.get_job(cursor, job_id)["created_at"])
    jobs.request_stop(cursor)
    first = jobs.get_job(cursor, job_id)
    # stopped at once: the clock stops and a new indexing can start; the pages go into the index in the background
    assert first["finished_at"] is not None and first["status"] == "stopped" and not first["active"]
    jobs.create_job(cursor, "https://b.example/", 20)
    time.sleep(1.2)
    assert jobs.get_job(cursor, job_id)["seconds"] == first["seconds"]


def test_each_browser_sees_and_searches_only_its_own_websites(database):
    """Like the search history: what one computer indexes does not appear on another computer."""
    from indexer.build import build_index

    cursor = database["cursor"]
    me, friend = app.test_client(), app.test_client()
    me.get("/indexing")
    friend.get("/indexing")
    mine, theirs = me.get_cookie("iris_owner").value, friend.get_cookie("iris_owner").value
    assert mine != theirs and len(mine) == 32

    for owner, site, text in ((mine, "mine.example", "crawler frontier queue"),
                              (theirs, "theirs.example", "crawler robots politeness")):
        cursor.execute("INSERT INTO pages (url, site, title, text, word_count) VALUES (%s, %s, %s, %s, 3)",
                       (f"https://{site}/1", site, site, text))
        jobs.finish_site(cursor, site, f"https://{site}/", 20, owner)
    jobs.create_job(cursor, "https://theirs.example/", 20, owner=theirs)        # the friend's crawl is running
    build_index(database["url"], force_full=True)

    state = me.get("/indexing/status").get_json()
    assert [s["site"] for s in state["sites"]] == ["mine.example"] and state["job"] is None
    assert [s["site"] for s in friend.get("/indexing/status").get_json()["sites"]] == ["theirs.example"]

    assert [r["url"] for r in me.get("/search?q=frontier").get_json()["results"]] == ["https://mine.example/1"]
    assert [r["url"] for r in friend.get("/search?q=robots").get_json()["results"]] == ["https://theirs.example/1"]
    assert me.get("/search?q=robots").get_json()["total"] == 0                 # the friend's page stays hidden
    assert friend.get("/search?q=frontier").get_json()["total"] == 0

    # I cannot stop or delete the friend's work, and I am told someone else is indexing
    assert me.post("/indexing/stop", json={}).get_json() == {"stopping": False}
    assert me.post("/indexing/sites/theirs.example/delete", json={}).status_code == 409
    answer = me.post("/indexing/start", json={"url": "127.0.0.1:9/"})
    assert answer.status_code == 409 and "Someone else is indexing" in answer.get_json()["error"]


def test_every_part_of_the_indexing_panel_explains_itself(monkeypatch):
    """Supervisor: "What are these? Let me understand it." Each button, number and list says what it means."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    html = app.test_client().get("/indexing").get_data(as_text=True)
    assert html.count('class="index-hint"') == 6
    assert "<b>Stop indexing</b> ends the download" in html and "<b>Start indexing</b> sends IRIS" in html
    assert 'class="index-q" title="Status:' in html
    assert "One list for the whole journey of a link" in html and "Just taken from the queue" not in html


def test_cached_stemming_gives_the_same_terms_as_the_porter_stemmer():
    from nltk.stem import PorterStemmer

    from preprocessing.preprocess import _stem, preprocess

    words = "crawling crawled crawler indexes indexing ranked relational connections Yırtıcı".split()
    porter = PorterStemmer()
    assert preprocess(" ".join(words)) == [porter.stem(w) for w in "crawling crawled crawler indexes indexing ranked relational connections yirtici".split()]
    preprocess("crawling " * 1000)
    assert _stem.cache_info().hits >= 999                # each word is stemmed once, then remembered


def test_the_indexing_page_links_to_search_instead_of_to_itself(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    client = app.test_client()
    nav = client.get("/indexing").get_data(as_text=True).split('aria-label="IRIS pages"')[1].split("</nav>")[0]
    assert 'href="/search-engine"' in nav and ">Search</a>" in nav and ">Indexing</a>" not in nav
    other = client.get("/history").get_data(as_text=True).split('aria-label="IRIS pages"')[1].split("</nav>")[0]
    assert ">Indexing</a>" in other


def test_the_queue_remembers_how_the_start_address_ended():
    queue = QueueTracker()
    queue.added(1, "https://www.w3schools.com/", 0)
    queue.taken(1, "https://www.w3schools.com/", 0)
    assert queue.snapshot()["first"] is None
    queue.finish("https://www.w3schools.com/", "error", "403")
    assert queue.snapshot()["first"] == {"url": "https://www.w3schools.com/", "status": "error", "note": "403"}


def test_the_indexing_page_explains_a_refused_start_address():
    script = (ROOT / "web" / "static" / "indexing.js").read_text(encoding="utf-8")
    assert "The website refused the crawler (HTTP " in script and "nothingSaved(queue.first)" in script


def test_stop_while_building_the_index_also_stops_at_once(database):
    cursor = database["cursor"]
    job_id = jobs.create_job(cursor, "https://a.example/", 20)
    jobs.update_job(cursor, job_id, status="indexing")
    assert jobs.request_stop(cursor) is True
    job = jobs.get_job(cursor, job_id)
    assert job["status"] == "stopped" and not job["active"] and job["finished_at"] is not None
    jobs.create_job(cursor, "https://b.example/", 20)          # the next indexing can start straight away
