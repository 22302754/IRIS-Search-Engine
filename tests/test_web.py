import pytest

from web.app import SearchBackendUnavailable, app


def make_results(count=25):
    return [
        {
            "id": index,
            "title": f"Result {index}",
            "url": f"https://example.com/page-{index}",
            "snippet": f"Snippet for result {index}.",
            "score": round(1 - index * 0.03, 4),
        }
        for index in range(1, count + 1)
    ]


def get_page(url):
    return app.test_client().get(url)


@pytest.fixture
def search_results(monkeypatch):
    records = make_results()
    monkeypatch.setitem(app.config, "SEARCH_PROVIDER", lambda query: records)
    return records


def test_landing_page_links_to_search(search_results):
    response = get_page("/")
    assert response.status_code == 200
    page = response.data
    intro_start = page.index(b'<div class="landing-intro">')
    diagram_start = page.index(b'<section class="landing-diagram"')
    intro = page[intro_start:diagram_start]

    index_start = intro.index(b'<div class="landing-index">')
    index_end = intro.index(b"</div>", index_start)
    index_section = intro[index_start:index_end]
    index_link = b'<a class="landing-cta" href="/how-it-works#index">Index</a>'
    assert index_section.index(b"<h2>Index with <span>IRIS</span></h2>") < index_section.index(b"<p>")
    assert index_section.index(b"</p>") < index_section.index(index_link)

    search_start = intro.index(b'<div class="landing-search">', index_end)
    search_end = intro.index(b"</div>", search_start)
    search_section = intro[search_start:search_end]
    search_link = b'<a class="landing-cta" href="/search-engine">Start searching</a>'
    assert search_section.index(b"<h1>Search with <span>IRIS</span></h1>") < search_section.index(b"<p>")
    assert search_section.index(b"</p>") < search_section.index(search_link)

    explanation = get_page("/how-it-works")
    assert explanation.status_code == 200
    demo = explanation.data.split(b'id="index"', 1)[1].split(b"</section>", 1)[0]
    assert b'action="/index/lookup"' in demo
    assert b'name="url"' in demo
    assert b"data-index-stop" in demo


@pytest.mark.parametrize("url", [None, "", "inverted index", "file:///some/path", "https://example.org/" + "p" * 2048])
def test_index_lookup_rejects_invalid_addresses(url):
    response = app.test_client().post("/index/lookup", json={"url": url})
    assert response.status_code == 400
    assert "valid web address" in response.get_json()["error"]


def test_index_lookup_uses_address_search(monkeypatch):
    connection = object()

    def search_address(db, address, per_page):
        assert db is connection
        assert address == "example.org/page"
        assert per_page == 10
        return 2, [
            {"title": "Exact", "url": "https://example.org/page", "score": 1.0},
            {"title": "Related", "url": "https://example.org/page/related", "score": 0.0},
        ]

    monkeypatch.setattr("web.app._with_connection", lambda work: work(connection))
    monkeypatch.setattr("ranker.search.search_address", search_address)
    response = app.test_client().post("/index/lookup", json={"url": "https://www.Example.org/page/#details"})

    assert response.status_code == 200
    assert response.get_json() == {
        "address": "example.org/page",
        "source": "web",
        "total": 2,
        "results": [
            {"title": "Exact", "url": "https://example.org/page", "exact": True},
            {"title": "Related", "url": "https://example.org/page/related", "exact": False},
        ],
    }


def test_index_lookup_offline_reports_only_catalog_matches(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    client = app.test_client()
    calendar = client.post("/index/lookup", json={"url": "https://ciu.edu.tr/en/study/academic-calendar"})
    missing = client.post("/index/lookup", json={"url": "https://example.org/"})

    assert calendar.status_code == missing.status_code == 200
    assert calendar.get_json() == {
        "address": "ciu.edu.tr/en/study/academic-calendar",
        "source": "campus",
        "total": 1,
        "results": [{"title": "Academic Calendar", "url": "https://ciu.edu.tr/en/study/academic-calendar", "exact": True}],
    }
    assert missing.get_json() == {"address": "example.org", "source": "campus", "total": 0, "results": []}


def test_search_page_loads():
    response = get_page("/search-engine")
    assert response.status_code == 200
    assert b'<form action="/results"' in response.data
    assert b'name="q"' in response.data


def test_search_api_returns_contract_fields(search_results):
    response = get_page("/search?q=crawler")
    payload = response.get_json()

    assert response.status_code == 200
    assert payload["query"] == "crawler"
    assert payload["total"] == 25
    assert payload["page"] == 1
    assert payload["per_page"] == 10
    assert isinstance(payload["time_ms"], int)
    assert payload["results"][0] == search_results[0]


def test_search_api_rejects_empty_query():
    response = get_page("/search?q=")
    assert response.status_code == 400
    assert response.get_json() == {"error": "empty query"}


def test_search_api_returns_empty_result_set(monkeypatch):
    monkeypatch.setitem(app.config, "SEARCH_PROVIDER", lambda query: [])
    response = get_page("/search?q=unmatched")
    payload = response.get_json()

    assert response.status_code == 200
    assert payload["total"] == 0
    assert payload["results"] == []


def test_search_api_reports_missing_backend(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    response = get_page("/search?q=crawler")
    assert response.status_code == 503
    assert response.get_json() == {"error": "search backend unavailable"}


def test_results_show_real_result_fields(search_results):
    response = get_page("/results?q=crawler")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "25 results" in html
    assert "ms" in html
    assert "Result 1" in html
    assert "https://example.com/page-1" in html
    assert "Snippet for result 1." in html
    assert "0.9700" in html
    assert 'aria-label="Official CIU results"' not in html


@pytest.mark.parametrize("query", ["sis", "%20SiS%20", "CIU+++SIS", "student+information+system", "sis+login"])
def test_sis_card_shows_above_ranked_results(query, search_results):
    response = get_page(f"/results?q={query}")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    campus_start = html.index('aria-label="Official CIU results"')
    organic_start = html.index('aria-label="Search results"')

    assert "25 results" in html
    assert campus_start < organic_start
    assert 'data-result-id="sis"' in html[campus_start:organic_start]
    assert 'href="https://sis.ciu.edu.tr/"' in html[campus_start:organic_start]
    assert html.count('class="result"') == 10
    assert html.index('href="https://example.com/page-1"') < html.index('href="https://example.com/page-2"')


@pytest.mark.parametrize("query", ["thesis", "course", "sis&site=wikipedia"])
def test_ciu_cards_stay_with_strong_campus_searches(query, search_results):
    response = get_page(f"/results?q={query}")
    assert response.status_code == 200
    assert b'aria-label="Official CIU results"' not in response.data


def test_sis_card_is_linked_when_search_index_is_unavailable(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    response = get_page("/results?q=sis")

    assert response.status_code == 200
    assert b'The general web index is offline' in response.data
    assert b'aria-label="Official CIU results"' in response.data
    assert b'href="https://sis.ciu.edu.tr/"' in response.data


def test_ciu_alias_keeps_the_json_search_contract(search_results):
    response = get_page("/search?q=sis")
    payload = response.get_json()

    assert response.status_code == 200
    assert set(payload) == {"query", "site", "total", "page", "per_page", "time_ms", "results"}
    assert payload["site"] is None
    assert payload["total"] == 25
    assert payload["results"] == search_results[:10]


def test_first_page_has_ten_results(search_results):
    response = get_page("/results?q=crawler")
    html = response.get_data(as_text=True)
    assert html.count('class="result"') == 10
    assert "Page 1 of 3" in html


def test_second_page_works(search_results):
    response = get_page("/results?q=crawler&page=2")
    html = response.get_data(as_text=True)
    assert "Page 2 of 3" in html
    assert "Result 11" in html


def test_last_page_has_five_results(search_results):
    response = get_page("/results?q=crawler&page=3")
    assert response.get_data(as_text=True).count('class="result"') == 5


def test_no_results_state(monkeypatch):
    monkeypatch.setitem(app.config, "SEARCH_PROVIDER", lambda query: [])
    response = get_page("/results?q=nothing")
    assert "No results found" in response.get_data(as_text=True)


def test_empty_query_shows_no_results():
    response = get_page("/results?q=")
    assert "No results found" in response.get_data(as_text=True)


def test_results_show_backend_unavailable_state(monkeypatch):
    def unavailable_provider(query):
        raise SearchBackendUnavailable("test backend unavailable")

    monkeypatch.setitem(app.config, "SEARCH_PROVIDER", unavailable_provider)
    response = get_page("/results?q=crawler")
    assert response.status_code == 503
    assert b"Search is unavailable" in response.data
    assert b'aria-label="Official CIU results"' not in response.data

def test_very_long_query_is_answered(search_results):
    query = " ".join(["crawler"] * 500)                     # about 4,000 characters
    response = get_page("/search?q=" + query.replace(" ", "+"))
    assert response.status_code == 200
    assert response.get_json()["total"] == 25
    assert get_page("/results?q=" + query.replace(" ", "+")).status_code == 200


def test_special_characters_in_the_query_are_escaped(search_results):
    page = get_page("/results?q=%3Cscript%3Ealert(1)%3C%2Fscript%3E+%22quoted%22+100%25").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


# ------------------------------------------------------------------ supervisor's changes (December 2026)
def test_search_page_is_simple_like_a_web_search_engine():
    page = get_page("/search-engine").get_data(as_text=True)
    assert 'action="/results"' in page and "data-history" in page
    assert "IRIS Search" in page and "Feeling Lucky" not in page
    assert "<select" not in page and "All sites" not in page          # no site menu
    assert "/how-it-works" in page and "/database" in page and "/history" in page
    assert "Cyprus International University" not in page and "ENGI402" not in page


def test_suggestions_while_typing_are_clean_page_titles(monkeypatch):
    records = [{"id": 1, "title": "Inverted index - Wikipedia", "url": "https://a", "snippet": "", "score": 1},
               {"id": 2, "title": "5. Data Structures — Python 3 documentation", "url": "https://b", "snippet": "", "score": 1},
               {"id": 3, "title": "Search engine indexing | Wikipedia", "url": "https://c", "snippet": "", "score": 1}]
    monkeypatch.setitem(app.config, "SEARCH_PROVIDER", lambda query: records)
    client = app.test_client()
    assert client.get("/suggest?q=ind").get_json()["suggestions"] == ["Inverted index", "Search engine indexing"]
    assert client.get("/suggest?q=inv").get_json()["suggestions"] == ["Inverted index"]
    assert client.get("/suggest?q=data").get_json()["suggestions"] == ["Data Structures"]
    assert client.get("/suggest?q=w").get_json()["suggestions"] == []           # fewer than 2 letters


def test_suggestions_rank_titles_that_start_with_the_letters_first():
    from ranker.suggest import clean_title, rank_suggestions

    assert clean_title("Assoc. Prof. Dr. Tolga YIRTICI | CIU") == "Assoc. Prof. Dr. Tolga YIRTICI"
    titles = ["Search engine indexing - Wikipedia", "Index - Wikipedia", "Reindexing | Docs", "Indexes on Expressions"]
    assert rank_suggestions(titles, "index") == ["Index", "Indexes on Expressions", "Search engine indexing", "Reindexing"]
    assert rank_suggestions(["Inverted index - Wikipedia", "Inverted Index — Wikipedia"], "inv") == ["Inverted index"]


def test_how_it_works_page_explains_the_score():
    page = get_page("/how-it-works").get_data(as_text=True)
    assert "score = cosine similarity" in page and "sorted by score, highest first" in page


def test_results_page_records_the_search_in_the_history(search_results):
    page = get_page("/results?q=inverted+index").get_data(as_text=True)
    assert 'data-record-query="inverted index"' in page and 'data-record-total="25"' in page
    assert "Recent searches" in page and "iris.js" in page and "<select" not in page
    assert "Sorted by score, highest first" in page


def test_failed_search_is_not_recorded(monkeypatch):
    def unavailable(query):
        raise SearchBackendUnavailable("offline")

    monkeypatch.setitem(app.config, "SEARCH_PROVIDER", unavailable)
    page = get_page("/results?q=web").get_data(as_text=True)
    assert "data-record-query" not in page


def test_database_page_without_a_database_says_so(search_results):
    response = get_page("/database")
    assert response.status_code == 503 and b"The database is not reachable" in response.data


def test_history_page_lists_the_searches_of_this_browser():
    page = get_page("/history").get_data(as_text=True)
    assert "Search history" in page and "data-history-page" in page and "Clear history" in page


def test_sort_note_is_inside_the_results_heading(search_results):
    page = get_page("/results?q=web").get_data(as_text=True)
    heading = page[page.index('<section class="results-intro">'):page.index("</section>")]
    assert "Sorted by score, highest first" in heading


def test_result_with_a_picture_shows_it_and_hides_it_if_it_fails(monkeypatch):
    records = [{"id": 1, "title": "A", "url": "https://a.test", "snippet": "a", "score": 0.9, "image": "https://a.test/p.jpg"},
               {"id": 2, "title": "B", "url": "https://b.test", "snippet": "b", "score": 0.5}]
    monkeypatch.setitem(app.config, "SEARCH_PROVIDER", lambda query: records)
    page = get_page("/results?q=x").get_data(as_text=True)
    assert page.count('class="result-image"') == 1 and 'src="https://a.test/p.jpg"' in page
    assert 'loading="lazy"' in page and "onerror=" in page
