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


def test_search_page_loads():
    response = get_page("/")
    assert response.status_code == 200
    assert b"IRIS" in response.data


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
def test_start_page_is_simple_like_a_web_search_engine():
    page = get_page("/").get_data(as_text=True)
    assert 'action="/results"' in page and "data-history" in page
    assert "IRIS Search" in page and "Feeling Lucky" in page
    assert "<select" not in page and "All sites" not in page          # no site menu
    assert "/how-it-works" in page and "/database" in page and "/history" in page
    assert "Cyprus International University" not in page and "ENGI402" not in page


def test_feeling_lucky_opens_the_first_result(search_results):
    response = get_page("/lucky?q=anything")
    assert response.status_code == 302 and response.headers["Location"] == "https://example.com/page-1"


def test_feeling_lucky_without_results_shows_the_results_page(monkeypatch):
    monkeypatch.setitem(app.config, "SEARCH_PROVIDER", lambda query: [])
    response = get_page("/lucky?q=nothing")
    assert response.status_code == 302 and "/results?q=nothing" in response.headers["Location"]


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
