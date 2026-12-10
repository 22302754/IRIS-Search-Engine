import re
from urllib.parse import urlsplit

import pytest

from web import app as web_app


@pytest.mark.parametrize("route", ["/ciu", "/results"])
@pytest.mark.parametrize(("query", "expected"), [
    ("sis", "sis"),
    ("  CIU SIS  ", "sis"),
    ("نظام الطلاب", "sis"),
    ("öğrenci bilgi sistemi", "sis"),
    ("moodle", "moodle"),
    ("modle", "moodle"),
    ("ders materyalleri", "moodle"),
    ("وين ألاقي المحاضرات", "moodle"),
    ("student webmail", "student-webmail"),
    ("البريد الجامعي", "student-webmail"),
    ("campus inbox", "student-webmail"),
    ("academic calendar", "academic-calendar"),
    ("التقويم الأكاديمي", "academic-calendar"),
    ("akademik takvim", "academic-calendar"),
    ("registration dates", "spring-registration"),
    ("موعد التسجيل", "spring-registration"),
    ("kayıt tarihleri", "spring-registration"),
    ("When can I enrol?", "spring-registration"),
    ("final exams", "fall-finals"),
    ("متى الفاينل", "fall-finals"),
    ("final sınavları ne zaman", "fall-finals"),
    ("When do marks come out?", "fall-grades"),
    ("متى بتنزل العلامات", "fall-grades"),
    ("add drop deadline", "spring-add-drop"),
    ("ders ekleme bırakma son gün", "spring-add-drop"),
    ("كيف بدي أضيف مادة؟", "course-registration"),
    ("add subjects to my schedule", "course-registration"),
    ("dersleri nasıl seçerim", "course-registration"),
    ("الرسوم والمنح", "fees-scholarships"),
    ("bilgisayar mühendisliği", "computer-engineering"),
])
def test_ciu_reference_queries_put_expected_card_first(route, query, expected, monkeypatch):
    monkeypatch.setitem(web_app.app.config, "SEARCH_PROVIDER", lambda query: [])
    response = web_app.app.test_client().get(route, query_string={"q": query})
    assert response.status_code == 200
    result_ids = re.findall(r'data-result-id="([^"]+)"', response.get_data(as_text=True))
    assert result_ids and result_ids[0] == expected


@pytest.mark.parametrize(("query", "link"), [
    ("sis.ciu.edu.tr", "https://sis.ciu.edu.tr/"),
    ("https://moodle.ciu.edu.tr/", "https://moodle.ciu.edu.tr/"),
    ("student.ciu.edu.tr", "https://student.ciu.edu.tr/"),
])
def test_web_search_matches_official_portal_addresses(query, link, monkeypatch):
    monkeypatch.setitem(web_app.app.config, "SEARCH_PROVIDER", lambda query: [])
    response = web_app.app.test_client().get("/results", query_string={"q": query})
    assert response.status_code == 200
    assert f'href="{link}"' in response.get_data(as_text=True)


@pytest.mark.parametrize(
    ("query", "expected_id", "official_url"),
    [
        ("moodle", "moodle", "https://moodle.ciu.edu.tr/"),
        ("modle", "moodle", "https://moodle.ciu.edu.tr/"),
        ("campus inbox", "student-webmail", "https://student.ciu.edu.tr/"),
        ("When can I enrol?", "spring-registration", "https://ciu.edu.tr/en/study/academic-calendar"),
        ("متى الفاينل", "fall-finals", "https://ciu.edu.tr/en/study/academic-calendar"),
        ("akademik takvim", "academic-calendar", "https://ciu.edu.tr/en/study/academic-calendar"),
    ],
)
def test_ordinary_search_shows_the_same_official_ciu_cards(monkeypatch, query, expected_id, official_url):
    monkeypatch.setitem(web_app.app.config, "SEARCH_PROVIDER", lambda query: [])
    response = web_app.app.test_client().get("/results", query_string={"q": query})

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'aria-label="Official CIU results"' in html
    result_ids = re.findall(r'data-result-id="([^"]+)"', html)
    assert result_ids and result_ids[0] == expected_id
    assert f'href="{official_url}"' in html


def test_ciu_site_filter_keeps_official_results(monkeypatch):
    monkeypatch.setitem(web_app.app.config, "SEARCH_PROVIDER", lambda query: [])
    response = web_app.app.test_client().get("/results", query_string={"q": "moodle", "site": "ciu"})

    assert response.status_code == 200
    assert b'data-result-id="moodle"' in response.data


def test_ciu_cards_are_available_without_a_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setitem(web_app.app.config, "CIU_USE_PGVECTOR", True)

    client = web_app.app.test_client()
    home = client.get("/ciu")
    assert home.status_code == 200
    assert b'href="https://sis.ciu.edu.tr/"' in home.data
    registration = client.get("/ciu", query_string={"q": "when can I enrol"})
    assert registration.status_code == 200
    assert b'Meaning match' in registration.data
    assert "1–5 February 2027" in registration.get_data(as_text=True)
    assert b'href="https://ciu.edu.tr/en/study/academic-calendar"' in registration.data


def test_ciu_filters_and_spelling_feedback():
    client = web_app.app.test_client()
    corrected = client.get("/ciu", query_string={"q": "modle"}).get_data(as_text=True)
    assert "Showing results for <strong><bdi>moodle</bdi>" in corrected
    filtered = client.get("/ciu", query_string={"q": "sis", "kind": "date"})
    assert b'data-result-id="sis"' not in filtered.data
    assert b'aria-current="true">Dates' in filtered.data


@pytest.mark.parametrize(
    ("typed", "expected_title"),
    [
        ("  Mo  ", "CIU Moodle"),
        ("Si", "Student Information System (SIS)"),
        ("öğr", "Student Information System (SIS)"),
        ("نظ", "Student Information System (SIS)"),
    ],
)
def test_search_suggest_finds_ciu_aliases_during_database_outage(monkeypatch, typed, expected_title):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setitem(web_app.app.config, "SEARCH_PROVIDER", None)
    monkeypatch.setattr(web_app, "_SUGGEST_CACHE", {})

    response = web_app.app.test_client().get("/suggest", query_string={"q": typed})

    assert response.status_code == 200
    data = response.get_json()
    assert data["q"] == typed.strip()
    assert expected_title in data["suggestions"]


def test_search_suggest_preserves_outage_status_for_unrelated_prefix(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setitem(web_app.app.config, "SEARCH_PROVIDER", None)
    monkeypatch.setattr(web_app, "_SUGGEST_CACHE", {})

    response = web_app.app.test_client().get("/suggest", query_string={"q": "quasar"})

    assert response.status_code == 503
    assert response.get_json() == {"q": "quasar", "suggestions": []}


def test_search_suggest_merges_ciu_and_ranked_page_titles_without_duplicates(monkeypatch):
    titles = [
        "Learn Moodle",
        "Moodle Announcements - Example Docs",
        "CIU Moodle - Example Docs",
        "ciu moodle",
        "Model",
        "Algebra",
        *(f"Demo archived title {index}" for index in range(10)),
    ]
    monkeypatch.setitem(web_app.app.config, "SEARCH_PROVIDER", lambda query: [{"title": title} for title in titles])
    response = web_app.app.test_client().get("/suggest", query_string={"q": "mo"})

    assert response.status_code == 200
    suggestions = response.get_json()["suggestions"]
    assert suggestions[0] == "CIU Moodle"
    assert len(suggestions) == 8
    assert [title.casefold() for title in suggestions].count("ciu moodle") == 1
    assert "Algebra" not in suggestions
    assert suggestions[1:4] == ["Model", "Moodle Announcements", "Learn Moodle"]


def test_catalog_links_stay_on_official_ciu_hosts():
    catalog, _ = web_app._campus_catalog()
    for document in catalog["documents"]:
        for field in ("url", "source_url"):
            target = urlsplit(document[field])
            assert target.scheme == "https"
            assert target.hostname == "ciu.edu.tr" or target.hostname.endswith(".ciu.edu.tr")
