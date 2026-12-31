"""Search everywhere: a query word counts in a page's text, title, description or web address; the address gives a
small bonus."""

import os

import pytest

from ranker.explain import URL_BONUS, final_score, matches_query, url_share, url_words, where_found


@pytest.mark.parametrize(
    "url, words",
    [
        ("https://flask.palletsprojects.com/en/stable/installation/", {"flask", "palletsproject", "instal"}),
        ("https://www.ciu.edu.tr/en/faculties/engineering", {"ciu", "faculti", "engin"}),
        ("https://en.wikipedia.org/wiki/Tf%E2%80%93idf", {"tf", "idf", "wikipedia"}),
        ("https://docs.python.org/3/tutorial/index.html", {"python", "tutori"}),
        ("https://docs.scrapy.org/en/latest/topics/item-pipeline.html?x=1#top", {"scrapi", "topic", "item", "pipelin"}),
    ],
)
def test_address_words_are_preprocessed_like_text(url, words):
    assert url_words(url) == words


def test_address_bonus_is_added_to_the_score():
    assert final_score(0.5, 0, 0, url_part=1.0) == pytest.approx(0.5 + URL_BONUS)
    assert final_score(0.5, 0, 0) == 0.5  # old callers unchanged
    assert url_share(["flask", "instal"], "https://flask.palletsprojects.com/installation/") == 1.0
    assert url_share(["flask", "rout"], "https://flask.palletsprojects.com/installation/") == 0.5


def test_query_words_may_be_anywhere_on_the_page():
    url = "https://flask.palletsprojects.com/en/stable/installation/"
    assert matches_query(["flask", "instal"], ["flask", "instal"], url)  # both in the text
    assert matches_query(["flask", "instal"], ["flask"], url)  # "instal" only in the address
    assert matches_query(["python", "flask", "instal"], ["python"], url)  # two words from the address
    assert matches_query(["flask", "tutori"], ["flask"], "https://x.org/a", title="Flask Tutorial")
    assert matches_query(["flask", "deploy"], ["flask"], "https://x.org/a", description="How to deploy an app")
    assert not matches_query(["flask", "rout"], ["flask"], url)  # "rout" nowhere
    assert not matches_query(["flask", "instal"], [], url)  # nothing from the text


def test_where_each_word_was_found():
    places = where_found(
        ["flask", "tutori", "deploy", "instal", "zebra"],
        ["flask"],
        "https://x.org/installation",
        title="Flask tutorial",
        description="Deploy it",
    )
    assert places == {"flask": "text", "tutori": "title", "deploy": "description", "instal": "address", "zebra": None}


PAGES = [  # (id, url, title, text, description)
    (
        1,
        "https://flask.palletsprojects.com/en/stable/installation/",
        "Setting up Flask",
        "use a virtual environment and pip to add flask to your project",
        "",
    ),
    (
        2,
        "https://example.org/blog/flask-notes",
        "Notes",
        "flask projects need a virtual environment; installation of flask with pip is quick",
        "",
    ),
    (3, "https://example.org/blog/routing", "Routing", "flask routes map addresses to views", ""),
    (
        4,
        "https://example.org/blog/p4",
        "Shipping an app",
        "put your flask views on a server",
        "Deployment guide for small web apps",
    ),
    (5, "https://example.org/blog/lists", "Lists", "python lists keep values in order", ""),  # no "flask"
]


@pytest.fixture
def db():
    url = os.environ.get("IRIS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("set IRIS_TEST_DATABASE_URL to run the address-search tests on PostgreSQL")
    import psycopg2

    from indexer.build import _prepare_index

    conn = psycopg2.connect(url)
    tfs, dfs, norms = _prepare_index([(i, text) for i, _, _, text, _ in PAGES])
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
        for i, page_url, title, text, description in PAGES:
            cur.execute(
                "INSERT INTO pages VALUES (%s, %s, %s, 'flask-docs', %s, %s, %s, NULL)",
                (i, page_url, title, len(text.split()), text, description),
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


def test_a_word_in_the_address_finds_a_page_that_never_writes_it(db):
    from ranker.search import search_page

    total, results = search_page(db, "flask installation")
    assert total == 2
    assert {r["id"] for r in results} == {1, 2}  # page 1 says "installation" only in its address
    assert 3 not in {r["id"] for r in results}


def test_the_address_bonus_is_shown_on_the_explain_page_and_matches_the_search(db):
    from ranker.explain import explain
    from ranker.search import search_page

    _, results = search_page(db, "flask installation")
    with db.cursor() as cur:
        notes = explain(cur, "flask installation", 1)
    assert notes["url_terms"] == ["flask", "instal"] and notes["url_bonus"] == pytest.approx(URL_BONUS)
    assert notes["found_elsewhere"] == [("instal", "address")]
    assert notes["matches"] is True and notes["all_terms_present"] is False
    page_1 = next(r for r in results if r["id"] == 1)
    assert page_1["score"] == pytest.approx(notes["score"])


def test_words_in_the_title_or_description_find_a_page(db):
    from ranker.search import search_page

    total, results = search_page(db, "flask routing")  # "routing" is in page 3's title and address
    assert [r["id"] for r in results] == [3]
    total, results = search_page(db, "flask deployment")  # "deployment" only in page 4's description
    assert [r["id"] for r in results] == [4]


def test_a_word_that_is_nowhere_still_gives_no_results(db):
    from ranker.search import search_page

    assert search_page(db, "flask zebra") == (0, [])


def test_a_one_word_query_is_unchanged(db):
    from ranker.search import search_page

    total, _ = search_page(db, "routes")
    assert total == 1


def test_the_explain_page_shows_the_address_step(db, monkeypatch):
    import web.app as web

    monkeypatch.setattr(web, "_with_connection", lambda work: work(db))
    html = web.app.test_client().get("/explain?q=flask+installation&id=1").get_data(as_text=True)
    assert "The score has four parts" in html
    assert "6. Address bonus" in html
    assert "in its web address" in html and "So the page is shown." in html
