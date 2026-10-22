import json

from scrapy import Request
from scrapy.http import HtmlResponse

from crawler.cleaner import extract_page
from crawler.dedupe import Deduplicator
from crawler.iris_spider import IrisSpider
from crawler.run_pipeline import build_commands


WORDS = " ".join(["retrieval"] * 40)


def write_rules(tmp_path):
    seeds = tmp_path / "seeds.txt"
    seeds.write_text("https://docs.example.test/docs/\n", encoding="utf-8")
    sites = tmp_path / "sites.json"
    sites.write_text(json.dumps({
        "defaults": {"max_pages": 10, "max_depth": 1, "deny": []},
        "sites": [{
            "name": "docs",
            "host": "docs.example.test",
            "max_pages": 10,
            "max_depth": 1,
            "default_language": "en",
            "allow": ["^/docs/"],
        }],
    }), encoding="utf-8")
    return seeds, sites


def html_response(url, status=200, body=None, headers=None):
    request = Request(url, meta={"site": "docs"})
    return HtmlResponse(
        url=url,
        request=request,
        status=status,
        body=(body or "").encode("utf-8"),
        encoding="utf-8",
        headers=headers or {},
    )


def test_default_language_and_ir_book_navigation_are_cleaned():
    html = (
        f"<html><body><main><a>Previous</a><a>Up</a><a>Next</a>"
        f"<p>{WORDS}</p></main></body></html>"
    )
    page = extract_page(html, "https://example.test/chapter", default_language="en",
                        site="ir-book")
    assert page["language"] == "en"
    assert all(label not in page["text"] for label in ("Previous", "Up", "Next"))


def test_main_content_inside_documentation_nav_wrapper_is_kept():
    html = (
        '<html><body><div class="wy-nav-content"><div role="main">'
        f'<p>{WORDS}</p></div></div></body></html>'
    )
    page = extract_page(html, "https://whoosh.readthedocs.io/en/latest/")
    assert page is not None
    assert page["word_count"] == 40


def test_persisted_page_has_conditional_headers():
    dedup = Deduplicator()
    dedup.load_pages([{
        "url": "https://docs.example.test/docs/a",
        "content_hash": "old-hash",
        "etag": '"version-1"',
        "last_modified": "Wed, 21 Oct 2015 07:28:00 GMT",
    }])
    assert dedup.conditional_headers("https://docs.example.test/docs/a") == {
        "If-None-Match": '"version-1"',
        "If-Modified-Since": "Wed, 21 Oct 2015 07:28:00 GMT",
    }
    assert dedup.conditional_headers("https://docs.example.test/docs/new") == {}


def test_changed_page_is_emitted_as_update_and_not_modified_is_skipped(tmp_path):
    seeds, sites = write_rules(tmp_path)
    spider = IrisSpider(seeds=seeds, sites=sites)
    url = "https://docs.example.test/docs/a"
    spider.dedup.load_pages([{
        "url": url,
        "content_hash": "old-hash",
        "etag": '"version-1"',
        "last_modified": "Wed, 21 Oct 2015 07:28:00 GMT",
    }])

    conditional_request = spider.request_for(url, "docs")
    assert conditional_request.headers.getlist(b"If-None-Match") == [b'"version-1"']
    assert conditional_request.headers.getlist(b"If-Modified-Since") == [
        b"Wed, 21 Oct 2015 07:28:00 GMT"
    ]

    page = (
        f"<html><body><main><p>{WORDS}</p></main></body></html>"
    )
    changed = html_response(
        url,
        body=page,
        headers={"Content-Type": "text/html", "ETag": '"version-2"'},
    )
    items = [item for item in spider.parse(changed) if isinstance(item, dict)]
    assert len(items) == 1
    assert items[0]["_operation"] == "update"
    assert items[0]["etag"] == '"version-2"'
    assert items[0]["language"] == "en"

    unchanged = html_response(url, status=304)
    assert list(spider.parse(unchanged)) == []
    assert spider.skipped["not_modified"] == 1


def test_pipeline_command_order_and_options():
    commands = build_commands(
        "python",
        fresh=True,
        only="whoosh,lucene",
        max_pages=20,
    )
    assert commands == [
        ["python", "-m", "crawler.run_crawl", "--fresh", "--only", "whoosh,lucene",
         "--max-pages", "20"],
        ["python", "-m", "crawler.crawl_report"],
        ["python", "-m", "indexer.build"],
    ]
    assert build_commands("python", skip_crawl=True, skip_index=True) == [
        ["python", "-m", "crawler.crawl_report"],
    ]
