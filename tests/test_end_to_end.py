"""End to end: pages in PostgreSQL -> indexer.build -> /search and /results return the expected first result.

Runs only when IRIS_TEST_DATABASE_URL points to a throw-away PostgreSQL database (it does in GitHub Actions).
Everything happens in a separate schema `iris_e2e`, which is dropped afterwards, so no real table is touched.
"""

import os
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import pytest

from web import app as web_app

PAGES = [  # (url, site, title, text)
    (
        "https://e2e.test/inverted-index",
        "wikipedia",
        "Inverted index",
        "An inverted index maps every term to the pages that contain it. Search engines build an inverted index "
        "so a query only reads the postings of its own terms.",
    ),
    (
        "https://e2e.test/crawler",
        "wikipedia",
        "Web crawler",
        "A web crawler downloads pages, follows links and obeys robots.txt. The crawler feeds the index.",
    ),
    (
        "https://e2e.test/flask",
        "flask-docs",
        "Flask blueprints",
        "Blueprints organise a Flask application into parts. Each blueprint registers its own routes.",
    ),
    (
        "https://e2e.test/staff",
        "ciu",
        "Assoc. Prof. Dr. Tolga YIRTICI | CIU",
        "Tolga Yırtıcı teaches in the computer engineering department. Research on sign language recognition.",
    ),
]


def with_schema(url, schema):
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    query["options"] = f"-csearch_path={schema}"
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


@pytest.fixture
def e2e_database(monkeypatch):
    base = os.environ.get("IRIS_TEST_DATABASE_URL")
    if not base:
        pytest.skip("set IRIS_TEST_DATABASE_URL to run the end-to-end test on PostgreSQL")
    import psycopg2

    admin = psycopg2.connect(base)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute("DROP SCHEMA IF EXISTS iris_e2e CASCADE")
        cur.execute("CREATE SCHEMA iris_e2e")
    url = with_schema(base, "iris_e2e")
    schema_sql = open(os.path.join(os.path.dirname(__file__), "..", "docs", "schema.sql"), encoding="utf-8").read()
    with psycopg2.connect(url) as conn, conn.cursor() as cur:
        cur.execute(schema_sql)
        for page_url, site, title, text in PAGES:
            cur.execute(
                "INSERT INTO pages (url, site, title, text, word_count, content_hash) "
                "VALUES (%s, %s, %s, %s, %s, md5(%s))",
                (page_url, site, title, text, len(text.split()), text),
            )

    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setattr(web_app, "_POOL", None)  # the web app opens a fresh pool on this database
    monkeypatch.setitem(web_app.app.config, "SEARCH_PROVIDER", None)
    yield url
    if web_app._POOL is not None:
        web_app._POOL.closeall()
    with admin.cursor() as cur:
        cur.execute("DROP SCHEMA IF EXISTS iris_e2e CASCADE")
    admin.close()


def test_index_then_search_returns_the_expected_first_result(e2e_database):
    from indexer.build import build_index

    result = build_index(e2e_database, force_full=True)
    assert result["documents"] == len(PAGES) and result["mode"] == "full"

    client = web_app.app.test_client()
    payload = client.get("/search?q=inverted+index").get_json()
    assert payload["total"] == 1
    assert payload["results"][0]["url"] == "https://e2e.test/inverted-index"
    assert payload["results"][0]["matched_terms"] == {"index": 2, "invert": 2}
    assert "<strong>" not in payload["results"][0]["snippet"]  # JSON stays plain text

    # Turkish name typed without Turkish letters; the title bonus puts the staff page first
    assert client.get("/search?q=tolga+yirtici").get_json()["results"][0]["url"] == "https://e2e.test/staff"

    # a word that is in no page: nothing is shown
    assert client.get("/search?q=inverted+football").get_json()["total"] == 0

    # suggestions while typing come from the page titles (site names removed)
    assert client.get("/suggest?q=inve").get_json()["suggestions"] == ["Inverted index"]
    assert "Web crawler" in client.get("/suggest?q=craw").get_json()["suggestions"]

    # site filter
    assert client.get("/search?q=blueprints&site=wikipedia").get_json()["total"] == 0
    assert client.get("/search?q=blueprints&site=flask-docs").get_json()["total"] == 1

    # the HTML page and the ranking-details page work on the same index
    html = client.get("/results?q=web+crawler").get_data(as_text=True)
    assert "https://e2e.test/crawler" in html and "<strong>crawler</strong>" in html
    first_id = client.get("/search?q=web+crawler").get_json()["results"][0]["id"]
    assert client.get(f"/explain?q=web+crawler&id={first_id}").status_code == 200


def test_incremental_build_picks_up_a_new_page(e2e_database):
    import psycopg2

    from indexer.build import build_index

    build_index(e2e_database, force_full=True)
    with psycopg2.connect(e2e_database) as conn, conn.cursor() as cur:
        text = "PostgreSQL stores the postings of the inverted index in a table."
        cur.execute(
            "INSERT INTO pages (url, site, title, text, word_count, content_hash) "
            "VALUES ('https://e2e.test/postgres', 'postgresql-docs', 'Postings table', %s, 11, md5(%s))",
            (text, text),
        )
    result = build_index(e2e_database)
    assert result["mode"] == "incremental" and result["changed_pages"] == 1
    payload = web_app.app.test_client().get("/search?q=postings+table").get_json()
    assert payload["results"][0]["url"] == "https://e2e.test/postgres"


def test_emphasized_words_reach_the_index_the_ranking_and_the_database_page(e2e_database):
    import psycopg2

    from indexer.build import build_index

    with psycopg2.connect(e2e_database) as conn, conn.cursor() as cur:
        cur.execute("UPDATE pages SET emphasis = 'Web crawler' WHERE url = 'https://e2e.test/crawler'")
    build_index(e2e_database, force_full=True)
    with psycopg2.connect(e2e_database) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT t.term, p.emph FROM postings AS p JOIN terms AS t ON t.id = p.term_id "
            "JOIN pages AS pg ON pg.id = p.page_id WHERE pg.url = 'https://e2e.test/crawler' AND p.emph > 0"
        )
        assert dict(cur.fetchall()) == {"web": 1, "crawler": 1}
        cur.execute("SELECT id FROM pages WHERE url = 'https://e2e.test/crawler'")
        page_id = cur.fetchone()[0]

    client = web_app.app.test_client()
    details = client.get(f"/explain?q=web+crawler&id={page_id}").get_data(as_text=True)
    assert "Formatting bonus" in details and "crawler ×1" in details

    page = client.get(f"/database?id={page_id}").get_data(as_text=True)
    assert "https://e2e.test/crawler" in page and "<b>crawler</b>" in page and "postings" in page
    assert client.get("/database").status_code == 200  # default example page
    assert client.get("/database?id=99999").status_code == 404
    how = client.get("/how-it-works").get_data(as_text=True)
    assert "Index terms" in how  # live numbers of the collection


def test_result_pictures_skip_logos_shared_by_many_pages(e2e_database):
    import psycopg2

    from indexer.build import build_index

    with psycopg2.connect(e2e_database) as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE pages SET image_url = 'https://e2e.test/crawler.jpg' WHERE url = 'https://e2e.test/crawler'"
        )
        for i in range(6):  # a logo used by six pages
            text = f"Logo page {i} about the inverted football index."
            cur.execute(
                "INSERT INTO pages (url, site, title, text, word_count, content_hash, image_url) "
                "VALUES (%s, 'wikipedia', %s, %s, 7, md5(%s), 'https://e2e.test/logo.png')",
                (f"https://e2e.test/logo-{i}", f"Logo page {i}", text, text),
            )
    build_index(e2e_database, force_full=True)
    client = web_app.app.test_client()
    first = client.get("/search?q=web+crawler").get_json()["results"][0]
    assert first["image"] == f"/img/{first['id']}.webp"  # served by IRIS, see test_pictures_come_from_iris
    assert all(r["image"] is None for r in client.get("/search?q=football").get_json()["results"])
    page = client.get(f"/database?id=1").get_data(as_text=True)
    assert "image_url" in page


def test_searching_a_web_address_finds_the_page_at_it(e2e_database):
    from indexer.build import build_index

    build_index(e2e_database, force_full=True)
    client = web_app.app.test_client()
    exact = client.get("/search?q=https://e2e.test/crawler/").get_json()
    assert exact["total"] == 1 and exact["results"][0]["url"] == "https://e2e.test/crawler"
    assert exact["results"][0]["score"] == 1.0
    everything = client.get("/search?q=https://e2e.test").get_json()
    assert everything["total"] == len(PAGES)  # every page at that address
    html = client.get("/results?q=https://e2e.test/crawler").get_data(as_text=True)
    assert "Exact address" in html and "This is a web address" in html
    # an address with no crawled page falls back to an ordinary search of its words
    assert client.get("/search?q=https://nowhere.test/crawler").get_json()["total"] == 0


def test_suggestions_complete_the_last_word_from_the_page_text(e2e_database):
    import psycopg2

    from crawler.jobs import delete_site
    from ranker.suggest import refresh_site_words

    connection = psycopg2.connect(e2e_database)
    connection.autocommit = True
    with connection.cursor() as cursor:
        for site in ("wikipedia", "flask-docs"):
            refresh_site_words(cursor, site)
    client = web_app.app.test_client()
    # "postings" and "downloads" are only in the text of the pages, not in any title
    assert client.get("/suggest?q=post").get_json()["suggestions"] == ["postings"]
    assert client.get("/suggest?q=how+a+crawler+down").get_json()["suggestions"] == ["how a crawler downloads"]
    assert "registers" in client.get("/suggest?q=regi").get_json()["suggestions"]
    # small words (the, its) are not suggested, and a word in a title is not repeated
    assert client.get("/suggest?q=inve").get_json()["suggestions"] == ["Inverted index"]
    assert "its" not in client.get("/suggest?q=it").get_json()["suggestions"]
    # each browser sees the words of its own websites only
    web_app._SUGGEST_CACHE.clear()
    with connection.cursor() as cursor:
        from ranker.suggest import suggest

        assert suggest(cursor, "regi", sites=["wikipedia"]) == []
        cursor.execute("INSERT INTO site_owners (owner, site) VALUES ('me', 'flask-docs')")
        delete_site(cursor, "flask-docs", "me")  # a deleted website takes its words along
        cursor.execute("SELECT count(*) FROM site_words WHERE site = 'flask-docs'")
        assert cursor.fetchone()[0] == 0
    connection.close()


def test_suggestions_prefer_the_word_that_follows_on_the_pages(e2e_database):
    import psycopg2

    from ranker.suggest import suggest

    with psycopg2.connect(e2e_database) as connection, connection.cursor() as cursor:
        # "inverted index" is on the pages; "inverted in..." completes to "index", not to "in"-words elsewhere
        assert suggest(cursor, "an inverted in")[0] == "an inverted index"
        assert suggest(cursor, "follows li") == ["follows links"]


def test_a_result_without_a_picture_shows_its_websites_icon(e2e_database, monkeypatch):
    import psycopg2

    from crawler.jobs import ensure_tables, finish_site, set_site_icon
    from indexer.build import build_index
    from web import image_proxy

    build_index(e2e_database, force_full=True)
    with psycopg2.connect(e2e_database) as connection, connection.cursor() as cursor:
        ensure_tables(cursor)
        finish_site(cursor, "wikipedia", "https://e2e.test/", 0)
        set_site_icon(cursor, "wikipedia", "https://e2e.test/static/apple-touch/wikipedia.png")
    web_app._ICONS["at"] = 0
    fetched = []
    monkeypatch.setattr(
        image_proxy,
        "fetch",
        lambda url, allow_private=False, box=None: fetched.append(url) or ("image/png", b"\x89PNG fake"),
    )
    client = web_app.app.test_client()
    result = client.get("/search?q=inverted+index").get_json()["results"][0]
    assert result["image"] is None and result["icon"] == f"/icon/{result['id']}.webp"
    html = client.get("/results?q=inverted+index").get_data(as_text=True)
    assert 'class="result-image result-icon"' in html and f'src="/icon/{result["id"]}.webp"' in html
    picture = client.get(result["icon"])
    assert picture.status_code == 200 and picture.data == b"\x89PNG fake" and picture.mimetype == "image/png"
    assert fetched[-1] == "https://e2e.test/static/apple-touch/wikipedia.png"
    # a website without a recorded icon: the place every browser looks, /favicon.ico
    other = client.get("/search?q=blueprints").get_json()["results"][0]
    client.get(other["icon"])
    assert fetched[-1] == "https://e2e.test/favicon.ico"


def test_pictures_come_from_iris_and_never_from_a_private_address(e2e_database, monkeypatch):
    import psycopg2

    from indexer.build import build_index
    from web import image_proxy

    with psycopg2.connect(e2e_database) as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE pages SET image_url = 'http://127.0.0.1:5432/secret.png' WHERE url = 'https://e2e.test/crawler'"
        )
    build_index(e2e_database, force_full=True)
    image_proxy.clear()
    client = web_app.app.test_client()
    result = client.get("/search?q=web+crawler").get_json()["results"][0]
    assert result["image"].startswith("/img/")
    assert client.get(result["image"]).status_code == 404  # a local address is never fetched
    assert image_proxy.fetch("http://169.254.169.254/latest/meta-data") is None
    assert image_proxy.fetch("file:///etc/passwd") is None
    monkeypatch.setattr(image_proxy, "_download", lambda url, allow_private: ("image/svg+xml", b"<svg/>"))
    image_proxy.clear()
    answer = client.get(result["image"])
    assert answer.status_code == 200 and "sandbox" in answer.headers["Content-Security-Policy"]
    assert answer.headers["X-Content-Type-Options"] == "nosniff"
    assert client.get("/img/999999").status_code == 404


def test_a_word_on_every_page_of_the_only_website_is_found(e2e_database):
    import psycopg2

    from indexer.build import build_index

    with psycopg2.connect(e2e_database) as connection, connection.cursor() as cursor:
        cursor.execute("DELETE FROM pages")
        for i in range(3):
            cursor.execute(
                "INSERT INTO pages (url, site, title, text, word_count, content_hash) VALUES "
                "(%s, 'python-docs', %s, %s, 5, md5(%s))",
                (
                    f"https://e2e.test/py{i}",
                    f"Part {i}",
                    f"python tutorial part {i} python",
                    f"python tutorial part {i} python",
                ),
            )
    build_index(e2e_database, force_full=True)
    assert web_app.app.test_client().get("/search?q=python").get_json()["total"] == 3


def test_a_page_committed_while_the_index_is_updated_is_not_missed(e2e_database):
    """After Stop a new job may write pages while the old job still updates the index: a page whose batch
    commits after the update read the pages must be picked up by the next update."""
    import psycopg2

    from indexer.build import build_index

    build_index(e2e_database, force_full=True)
    writer = psycopg2.connect(e2e_database)  # another job's crawler, in the middle of a batch
    with writer.cursor() as cursor:
        cursor.execute(
            "INSERT INTO pages (url, site, title, text, word_count, content_hash, updated_at) VALUES "
            "('https://e2e.test/late', 'late', 'Late page', 'zeppelin airship', 2, 'x', now())"
        )
    build_index(e2e_database)  # cannot see the page yet
    writer.commit()
    writer.close()
    result = build_index(e2e_database)
    assert result["changed_pages"] >= 1
    assert web_app.app.test_client().get("/search?q=zeppelin").get_json()["total"] == 1


def test_two_index_updates_at_once_wait_for_each_other(e2e_database):
    import threading

    import psycopg2

    from indexer.build import build_index

    build_index(e2e_database, force_full=True)
    with psycopg2.connect(e2e_database) as connection, connection.cursor() as cursor:
        for i in range(20):
            cursor.execute(
                "INSERT INTO pages (url, site, title, text, word_count, content_hash) VALUES "
                "(%s, 'many', %s, %s, 3, md5(%s))",
                (f"https://e2e.test/m{i}", f"M {i}", f"crawler page number{i}", str(i)),
            )
    errors = []
    threads = [
        threading.Thread(target=lambda: errors.append(None) if build_index(e2e_database) else None) for _ in range(3)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    with psycopg2.connect(e2e_database) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT count(*), sum(tf) FROM postings")
        together = cursor.fetchone()
    build_index(e2e_database, force_full=True)
    with psycopg2.connect(e2e_database) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT count(*), sum(tf) FROM postings")
        assert cursor.fetchone() == together  # same index as one build from scratch


def test_a_big_picture_is_sent_small(monkeypatch):
    """A Wikipedia original of several MB is shrunk to the size it is shown at, so it appears at once."""
    from io import BytesIO

    from PIL import Image

    from web import image_proxy

    big = BytesIO()
    Image.effect_noise((3000, 2000), 64).convert("RGB").save(big, "JPEG", quality=95)
    assert len(big.getvalue()) > 1_000_000
    monkeypatch.setattr(image_proxy, "_download", lambda url, allow_private: ("image/jpeg", big.getvalue()))
    image_proxy.clear()
    kind, data = image_proxy.fetch("https://upload.wikimedia.org/big.jpg", box=image_proxy.PICTURE_BOX)
    small = Image.open(BytesIO(data))
    assert kind == "image/webp" and small.size[0] <= 264 and small.size[1] <= 192 and len(data) < 60_000
    # an icon keeps its transparency
    icon = BytesIO()
    Image.new("RGBA", (180, 180), (200, 0, 0, 0)).save(icon, "PNG")
    monkeypatch.setattr(image_proxy, "_download", lambda url, allow_private: ("image/png", icon.getvalue()))
    kind, data = image_proxy.fetch("https://a.example/icon.png", box=image_proxy.ICON_BOX)
    assert kind == "image/webp" and Image.open(BytesIO(data)).mode == "RGBA"
