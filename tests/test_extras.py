"""Did you mean (spelling) and "exact phrase" search."""

import pytest

from ranker.search import _phrase_pattern, phrases_of
from ranker.spelling import edit_distance
from tests.test_end_to_end import e2e_database  # noqa: F401  (fixture)
from web import app as web_app


@pytest.mark.parametrize(
    "a, b, distance",
    [
        ("index", "index", 0),
        ("indx", "index", 1),
        ("invertd", "inverted", 1),
        ("teh", "the", 1),
        ("crawler", "crwaler", 1),
        ("flask", "flasks", 1),
        ("search", "seach", 1),
        ("cat", "dog", 3),
    ],
)
def test_edit_distance(a, b, distance):
    assert edit_distance(a, b) == distance


def test_quoted_phrases():
    assert phrases_of('"inverted index" crawler') == [["inverted", "index"]]
    assert phrases_of('"one" "TF-IDF weighting"') == [["tf", "idf", "weighting"]]  # one word is no phrase
    assert phrases_of("no quotes") == []
    assert _phrase_pattern(["inverted", "index"]) == r"\minverted[^[:alnum:]]+index\M"


def test_spelling_and_phrases_on_a_real_index(e2e_database):  # noqa: F811
    from indexer.build import build_index
    from ranker.spelling import did_you_mean

    build_index(e2e_database, force_full=True)
    client = web_app.app.test_client()

    # Did you mean: the corrected words come from the indexed pages
    with web_app._with_connection(lambda connection: connection.cursor()) as cursor:
        assert did_you_mean(cursor, "invertd indx") == "inverted index"
        assert did_you_mean(cursor, "inverted index") is None  # nothing to correct
        assert did_you_mean(cursor, "the crawlr") == "the crawler"  # stop words stay as typed
    payload = client.get("/search?q=invertd+indx").get_json()
    assert payload["total"] == 0 and payload["did_you_mean"] == "inverted index"
    html = client.get("/results?q=invertd+indx").get_data(as_text=True)
    assert 'Did you mean <a href="/results?q=inverted+index"><b><i>inverted index</i></b></a>?' in html

    # "exact phrase": the words in this order only
    assert client.get('/search?q="inverted index"').get_json()["total"] == 1
    assert client.get('/search?q="index inverted"').get_json()["total"] == 0
    assert client.get('/search?q="inverted index" postings').get_json()["total"] == 1
