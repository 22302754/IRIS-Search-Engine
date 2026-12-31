"""Week 5 tuning: navigation pages (tables of contents, release notes, front pages) are ranked lower.

The URLs below are real results from the judging sheet of 24 November 2026; every navigation page in it was
judged not relevant (docs/report/evaluation-section.md).
"""

import os

import pytest

from ranker.explain import FORMAT_BONUS, NAVIGATION_FACTOR, TITLE_BONUS, final_score, is_navigation_page

NAVIGATION = [
    ("https://docs.scrapy.org/en/latest/news.html", "Release notes — Scrapy 2.20.0 documentation"),
    ("https://docs.scrapy.org/en/latest/news/1.x.html", "Scrapy 1.x release notes — Scrapy 2.20.0 documentation"),
    ("https://docs.scrapy.org/en/latest/", "Scrapy 2.20 documentation — Scrapy 2.20.0 documentation"),
    ("https://docs.python.org/3/whatsnew/index.html", "What’s New in Python — Python 3.15.2 documentation"),
    ("https://docs.python.org/3/whatsnew/3.0.html", "What’s New In Python 3.0 — Python 3.15.0 documentation"),
    ("https://docs.python.org/3/contents.html", "Python Documentation contents — Python 3.15.2 documentation"),
    ("https://flask.palletsprojects.com/en/stable/changes/", "Changes — Flask Documentation (3.1.x)"),
    ("https://nlp.stanford.edu/IR-book/html/htmledition/contents-1.html", "Contents"),
    ("https://nlp.stanford.edu/IR-book/html/htmledition/irbook.html", "Introduction to Information Retrieval"),
    ("https://www.postgresql.org/docs/current/", "PostgreSQL: Documentation: 18: PostgreSQL 18.1 Documentation"),
    ("https://docs.python.org/3/", "3.15.2 Documentation"),
]

CONTENT = [  # judged relevant, or ordinary content pages that must keep their full score
    ("https://docs.scrapy.org/en/latest/topics/item-pipeline.html", "Item Pipeline — Scrapy 2.20.0 documentation"),
    ("https://docs.python.org/3/tutorial/index.html", "The Python Tutorial — Python 3.15.0 documentation"),
    ("https://docs.python.org/3/tutorial/datastructures.html", "5. Data Structures — Python 3.15.0 documentation"),
    (
        "https://flask.palletsprojects.com/en/stable/blueprints/",
        "Modular Applications with Blueprints — Flask Documentation (3.1.x)",
    ),
    (
        "https://nlp.stanford.edu/IR-book/html/htmledition/references-and-further-reading-6.html",
        "References and further reading",
    ),
    (
        "https://nlp.stanford.edu/IR-book/html/htmledition/stemming-and-lemmatization-1.html",
        "Stemming and lemmatization",
    ),
    ("https://en.wikipedia.org/wiki/PageRank", "PageRank - Wikipedia"),
    (
        "https://developer.mozilla.org/en-US/docs/Web/CSS/Guides/Flexible_box_layout/Basic_concepts",
        "Basic concepts of flexbox - CSS | MDN",
    ),
    (
        "https://ciu.edu.tr/en/news/ciu-students-win-robotics-award",
        "CIU students win robotics award | CIU",
    ),  # a news ARTICLE
    (
        "https://books.toscrape.com/catalogue/sapiens-a-brief-history-of-humankind_996/index.html",
        "Sapiens: A Brief History of Humankind | Books to Scrape - Sandbox",
    ),
    ("https://site.test/3", "Page 3"),  # a path of "/3" on another site is not the Python docs
    ("https://quotes.toscrape.com/page/6/", "Quotes to Scrape"),
]


@pytest.mark.parametrize("url,title", NAVIGATION)
def test_navigation_pages_are_recognised(url, title):
    assert is_navigation_page(url, title)


@pytest.mark.parametrize("url,title", CONTENT)
def test_content_pages_are_not_navigation_pages(url, title):
    assert not is_navigation_page(url, title)


def test_missing_url_or_title_is_not_navigation():
    assert not is_navigation_page(None, None)
    assert not is_navigation_page("", "")


def test_navigation_factor_halves_the_whole_score():
    plain = final_score(0.6, 1.0, 1.0)
    assert plain == pytest.approx(0.6 + TITLE_BONUS + FORMAT_BONUS)
    assert final_score(0.6, 1.0, 1.0, navigation=True) == pytest.approx(plain * NAVIGATION_FACTOR)
    assert final_score(0.6, 1.0, 1.0, navigation=False) == plain  # default unchanged for old callers


def test_a_content_page_now_beats_a_stronger_release_notes_page():
    # Q17 "scrapy item pipeline" on 24 November: release notes 0.6121 vs the media-pipeline page 0.5391
    assert final_score(0.5391, 0, 0) > final_score(0.6121, 0, 0, navigation=True)


def test_a_navigation_page_still_appears_when_it_is_the_only_match():
    assert final_score(0.3, 0, 0, navigation=True) > 0


# ------------------------------------------------------------------ the search page and /explain on PostgreSQL
PAGES = [  # (id, url, title, text)
    (
        1,
        "https://docs.scrapy.org/en/latest/news.html",
        "Release notes — Scrapy",
        "item pipeline item pipeline item pipeline changes",
    ),
    (
        2,
        "https://docs.scrapy.org/en/latest/topics/item-pipeline.html",
        "Item Pipeline — Scrapy",
        "an item pipeline processes every item after it is scraped",
    ),
    (3, "https://docs.scrapy.org/en/latest/topics/settings.html", "Settings — Scrapy", "settings for downloads"),
]


@pytest.fixture
def db():
    url = os.environ.get("IRIS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("set IRIS_TEST_DATABASE_URL to run the search-page tests on PostgreSQL")
    import psycopg2

    from indexer.build import _prepare_index

    conn = psycopg2.connect(url)
    tfs, dfs, norms = _prepare_index([(i, text) for i, _, _, text in PAGES])
    with conn.cursor() as cur:  # TEMP tables hide any real tables and disappear with the connection
        cur.execute(
            "CREATE TEMP TABLE pages (id INTEGER PRIMARY KEY, url TEXT, title TEXT, site TEXT, "
            "word_count INTEGER, text TEXT, description TEXT, image_url TEXT)"
        )
        cur.execute("CREATE TEMP TABLE terms (id SERIAL PRIMARY KEY, term TEXT UNIQUE, doc_freq INTEGER)")
        cur.execute(
            "CREATE TEMP TABLE postings (term_id INTEGER, page_id INTEGER, tf INTEGER, "
            "emph SMALLINT NOT NULL DEFAULT 0, PRIMARY KEY (term_id, page_id))"
        )
        cur.execute("CREATE TEMP TABLE page_norms (page_id INTEGER PRIMARY KEY, norm DOUBLE PRECISION)")
        for i, page_url, title, text in PAGES:
            cur.execute(
                "INSERT INTO pages VALUES (%s, %s, %s, 'scrapy-docs', %s, %s, '', NULL)",
                (i, page_url, title, len(text.split()), text),
            )
        for term, df in sorted(dfs.items()):
            cur.execute("INSERT INTO terms (term, doc_freq) VALUES (%s, %s) RETURNING id", (term, df))
            term_id = cur.fetchone()[0]
            for page_id, counts in tfs.items():
                if term in counts:
                    cur.execute("INSERT INTO postings VALUES (%s, %s, %s)", (term_id, page_id, counts[term]))
        cur.executemany("INSERT INTO page_norms VALUES (%s, %s)", list(norms.items()))
    yield conn
    conn.close()


def test_search_page_puts_the_content_page_above_the_release_notes(db):
    from ranker.explain import explain
    from ranker.search import search_page

    total, results = search_page(db, "item pipeline")
    assert total == 2 and [r["id"] for r in results] == [2, 1]
    with db.cursor() as cur:
        notes = explain(cur, "item pipeline", 1)
    assert notes["navigation"] is True
    assert results[1]["score"] == pytest.approx(notes["score"])  # page and /explain agree
    assert notes["score"] == pytest.approx(
        (notes["cosine"] + notes["title_bonus"] + notes["format_bonus"]) * NAVIGATION_FACTOR
    )
