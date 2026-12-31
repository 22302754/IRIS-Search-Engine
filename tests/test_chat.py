"""The IRIS assistant (/chat): sentence cutting, the answer on PostgreSQL, and the page and JSON API."""

import os

import pytest

from ranker.answer import MAX_PER_PAGE, MAX_SENTENCES, is_greeting, sentences_of
from web.app import app


# ------------------------------------------------------------------ sentences and greetings
def test_lines_broken_inside_a_sentence_are_joined():
    text = (
        "Boolean retrieval\nThe meaning of the term\ninformation retrieval\ncan be very broad. "
        "Just getting a card out of your wallet is a form of\ninformation retrieval."
    )
    found = sentences_of(text)
    assert found[0] == "The meaning of the term information retrieval can be very broad."
    assert found[1] == "Just getting a card out of your wallet is a form of information retrieval."
    assert "Boolean retrieval" not in " ".join(found)  # a short heading is not a sentence


def test_too_short_and_too_long_pieces_are_dropped():
    long_one = "word " * 120 + "end."
    found = sentences_of("Home\nAbout us\n" + long_one + "\nAn index maps every term to the pages that contain it.")
    assert found == ["An index maps every term to the pages that contain it."]


@pytest.mark.parametrize("text", ["hi", "Hello!", "thanks", "Thank you", "مرحبا", "السلام عليكم"])
def test_greetings(text):
    assert is_greeting(text)


@pytest.mark.parametrize("text", ["hi there what is flask", "what is an index", ""])
def test_not_greetings(text):
    assert not is_greeting(text)


# ------------------------------------------------------------------ the answer on PostgreSQL
PAGES = [  # (id, url, title, text)
    (
        1,
        "https://nlp.stanford.edu/IR-book/html/htmledition/an-example-information-retrieval-problem-1.html",
        "An example information retrieval problem",
        "Inverted index\nThe inverted index is the key data structure of information retrieval:\n"
        "for every term it keeps a list of the documents that contain the term. "
        "We keep a dictionary of terms and, for each term, a postings list. "
        "Building an inverted index takes four major steps.",
    ),
    (
        2,
        "https://nlp.stanford.edu/IR-book/html/htmledition/index-construction-1.html",
        "Index construction",
        "Index construction is the process of building an inverted index from a document collection. "
        "Large collections need a distributed index built on many machines. "
        "An inverted index can be compressed to save disk space and memory.",
    ),
    (
        3,
        "https://flask.palletsprojects.com/en/stable/installation/",
        "Installation — Flask",
        "Install Flask with pip inside a virtual environment. "
        "Flask supports Python 3.9 and newer versions of the language.",
    ),
]


@pytest.fixture
def db():
    url = os.environ.get("IRIS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("set IRIS_TEST_DATABASE_URL to run the assistant tests on PostgreSQL")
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
            site = "flask-docs" if "flask" in page_url else "ir-book"
            cur.execute(
                "INSERT INTO pages VALUES (%s, %s, %s, %s, %s, %s, '', NULL)",
                (i, page_url, title, site, len(text.split()), text),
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


def test_a_what_is_question_gets_the_definition_first(db):
    from ranker.answer import answer

    reply = answer(db, "What is an inverted index?")
    assert reply["kind"] == "answer"
    first = reply["sentences"][0]
    assert first["text"].startswith("The inverted index is the key data structure")
    assert first["page_id"] == 1 and first["url"] == PAGES[0][1]
    assert len(reply["sentences"]) <= MAX_SENTENCES


def test_every_sentence_is_copied_from_its_page(db):
    from ranker.answer import answer

    reply = answer(db, "how is an inverted index built")
    texts = {i: " ".join(text.split()) for i, _, _, text in PAGES}
    assert reply["sentences"]
    for sentence in reply["sentences"]:
        assert sentence["text"] in texts[sentence["page_id"]]
    pages = [sentence["page_id"] for sentence in reply["sentences"]]
    assert max(pages.count(page) for page in pages) <= MAX_PER_PAGE


def test_a_page_needs_most_but_not_all_question_words(db):
    from ranker.answer import answer

    reply = answer(db, "install flask python quickly")  # "quickly" is on no page
    assert reply["kind"] == "answer"
    assert reply["sentences"][0]["page_id"] == 3


def test_unknown_words_give_no_answer(db):
    from ranker.answer import answer

    assert answer(db, "zebra giraffe")["kind"] == "none"
    assert answer(db, "what is it")["kind"] == "none"  # only stop words


# ------------------------------------------------------------------ the page and the JSON API
def fake_answer(question):
    return {
        "kind": "answer",
        "pages": [{"page_id": 1, "title": "Index", "url": "https://example.com/i", "site": "ir-book"}],
        "sentences": [
            {
                "text": "An inverted index maps terms to pages.",
                "title": "Index",
                "url": "https://example.com/i",
                "site": "ir-book",
                "page_id": 1,
                "score": 1.0,
            }
        ],
    }


@pytest.fixture
def answers(monkeypatch):
    monkeypatch.setitem(app.config, "ANSWER_PROVIDER", fake_answer)


def test_chat_page_loads_with_a_greeting_and_a_form(monkeypatch):
    import web.app as web_app

    # without this, a computer with DATABASE_URL in .env greets with its own websites instead
    monkeypatch.setattr(web_app, "visible_sites", lambda: None)
    response = app.test_client().get("/chat")
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "data-chat-form" in html and 'action="/chat"' in html
    assert "I answer questions with sentences from the pages IRIS has crawled" in html


def test_chat_api_rejects_an_empty_question():
    response = app.test_client().get("/chat/ask?q=")
    assert response.status_code == 400


def test_chat_api_answers_a_greeting_without_the_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    reply = app.test_client().get("/chat/ask?q=hello").get_json()
    assert reply["kind"] == "greeting" and reply["sentences"] == []


def test_chat_api_returns_sentences_with_the_question_words_in_bold(answers):
    reply = app.test_client().get("/chat/ask?q=inverted+index").get_json()
    assert reply["kind"] == "answer"
    assert reply["sentences"][0]["html"] == "An <strong>inverted</strong> <strong>index</strong> maps terms to pages."
    assert reply["sentences"][0]["site_label"] == "IR textbook (Stanford)"
    assert reply["search_url"] == "/results?q=inverted+index"


def test_chat_page_without_javascript_shows_the_answer_and_its_source(answers):
    html = app.test_client().get("/chat?q=inverted+index").get_data(as_text=True)
    assert '<div class="chat-bubble">inverted index</div>' in html
    assert '<a href="https://example.com/i">Index</a>' in html
    assert 'href="/results?q=inverted+index"' in html


def test_sentence_text_is_escaped(monkeypatch):
    def evil(question):
        reply = fake_answer(question)
        reply["sentences"][0]["text"] = "<script>alert(1)</script> index"
        return reply

    monkeypatch.setitem(app.config, "ANSWER_PROVIDER", evil)
    reply = app.test_client().get("/chat/ask?q=index").get_json()
    assert "<script>" not in reply["sentences"][0]["html"]


def test_no_university_cards_in_the_assistant(monkeypatch):
    monkeypatch.setitem(app.config, "ANSWER_PROVIDER", lambda q: {"kind": "none", "sentences": [], "pages": []})
    reply = app.test_client().get("/chat/ask?q=sis").get_json()
    assert reply["kind"] == "none" and "campus" not in reply


@pytest.mark.parametrize("url", ["/", "/search-engine", "/results?q=sis", "/history", "/database"])
def test_every_page_has_the_floating_assistant(url, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    html = app.test_client().get(url).get_data(as_text=True)
    assert html.count("data-chat-widget") == 1
    assert 'class="chat-launcher" href="/chat"' in html  # without JavaScript the button opens /chat
    assert "chat.js" in html and "chat.css" in html
    assert "I answer questions with sentences from the pages IRIS has crawled" in html


def test_the_chat_page_has_no_second_floating_window():
    html = app.test_client().get("/chat").get_data(as_text=True)
    assert "data-chat-widget" not in html


# ------------------------------------------------------------------ the websites this browser indexed
def test_the_assistant_greets_with_the_websites_this_browser_indexed(monkeypatch):
    import web.app as web_app

    monkeypatch.setattr(web_app, "visible_sites", lambda: ["docs.python.org", "flask.palletsprojects.com"])
    html = app.test_client().get("/chat").get_data(as_text=True)
    assert "the websites you indexed: docs.python.org, flask.palletsprojects.com" in html
    assert "docs.python.org" in app.test_client().get("/chat/ask?q=hello").get_json()["message"]


def test_with_nothing_indexed_the_assistant_points_to_the_indexing_page(monkeypatch):
    import web.app as web_app

    monkeypatch.setattr(web_app, "visible_sites", lambda: [])
    reply = app.test_client().get("/chat/ask?q=what+is+python").get_json()
    assert reply["kind"] == "no_sites" and "Indexing page" in reply["message"] and reply["sentences"] == []
    assert "You have not indexed any website yet" in app.test_client().get("/chat").get_data(as_text=True)


def test_on_one_websites_search_page_the_assistant_reads_only_that_website(monkeypatch):
    import ranker.answer
    import web.app as web_app

    asked = {}

    def fake_answer(connection, question, site=None, sites=None):
        asked["sites"] = sites
        return {"kind": "none", "sentences": [], "pages": []}

    monkeypatch.setattr(web_app, "visible_sites", lambda: ["a.example", "b.example"])
    monkeypatch.setattr(web_app, "_with_connection", lambda work: work(None))
    monkeypatch.setattr(ranker.answer, "answer", fake_answer)
    client = app.test_client()
    client.get("/chat/ask?q=python")
    assert asked["sites"] == ["a.example", "b.example"]  # every website of this browser
    reply = client.get("/chat/ask?q=python&site=b.example").get_json()
    assert asked["sites"] == ["b.example"] and reply["search_url"].endswith("&site=b.example")
    client.get("/chat/ask?q=python&site=someone-else.example")  # not this browser's: ignored
    assert asked["sites"] == ["a.example", "b.example"]
