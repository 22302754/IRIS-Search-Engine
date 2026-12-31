import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import date
from functools import lru_cache
from pathlib import Path
from time import perf_counter
from urllib.parse import quote_plus

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, render_template, request, url_for
from markupsafe import Markup, escape

from crawler.cleaner import favicon_url

load_dotenv()

try:  # loading NLTK takes about a second: do it when the server starts, not on the first search
    import ranker.rank  # noqa: F401
except ImportError:
    pass

try:  # the start page explains both bonuses
    from ranker.explain import FORMAT_BONUS, NAVIGATION_FACTOR, TITLE_BONUS, URL_BONUS
except ImportError:
    TITLE_BONUS, FORMAT_BONUS, NAVIGATION_FACTOR, URL_BONUS = 0.1, 0.05, 0.5, 0.05

app = Flask(__name__)


@app.context_processor
def static_version():
    """Bust the browser cache when any of the versioned assets changes."""
    folder = os.path.join(app.root_path, "static")
    stamps = [os.path.getmtime(os.path.join(folder, name)) for name in ("style.css", "iris.js", "chat.js", "chat.css", "indexing.js", "landing.css", "index-demo.css", "index-demo.js")
              if os.path.exists(os.path.join(folder, name))]
    return {"asset_version": int(max(stamps)) if stamps else 0, "chat_greeting": _LazyText(chat_greeting)}


class _LazyText:
    """Text worked out only when a template prints it (the chat greeting reads this browser's websites)."""

    def __init__(self, make):
        self.make = make

    def __str__(self):
        return self.make()

    def __html__(self):
        return str(escape(self.make()))
app.jinja_env.filters["highlight"] = lambda value, query: highlight(value, query)

PER_PAGE = 10
SNIPPET_WORDS = 30          # words shown around the first query word
SNIPPET_BEFORE = 10         # words kept before it

class SearchBackendUnavailable(RuntimeError):
    pass


def _query_terms(query):
    """The query's terms exactly as the ranker searches for them (same preprocess)."""
    try:
        from preprocessing.preprocess import preprocess
    except ImportError:
        return {word.lower() for word in re.findall(r"[A-Za-z]+", query or "")}
    return set(preprocess(query or ""))


def _is_query_word(word, terms):
    """True when a word of the page is one of the query terms after stemming."""
    letters = re.sub(r"[^a-z]", "", word.lower())
    if not letters or not terms:
        return False
    # quick test first: a Porter stem almost always starts like the word itself
    if not any(letters.startswith(term[:3]) for term in terms):
        return False
    try:
        from preprocessing.preprocess import preprocess
        return any(token in terms for token in preprocess(letters))
    except ImportError:
        return letters in terms


def _snippet(description, text, query=""):
    """About 30 words of the page around the first query word; the description or the start of the text
    when the page does not contain a query word."""
    words = (text or "").split()
    terms = _query_terms(query)
    for i, word in enumerate(words):
        if _is_query_word(word, terms):
            start = max(0, i - SNIPPET_BEFORE)
            part = words[start:start + SNIPPET_WORDS]
            prefix = "… " if start > 0 else ""
            suffix = " …" if start + SNIPPET_WORDS < len(words) else ""
            return prefix + " ".join(part) + suffix
    fallback = (description or "").split() or words
    return " ".join(fallback[:SNIPPET_WORDS]) + (" …" if len(fallback) > SNIPPET_WORDS else "")


def highlight(value, query):
    """HTML-escaped text with the query words in <strong> (used by the results page)."""
    terms = _query_terms(query)
    pieces = re.split(r"(\s+)", value or "")
    return Markup("".join(
        f"<strong>{escape(piece)}</strong>" if piece.strip() and _is_query_word(piece, terms) else str(escape(piece))
        for piece in pieces
    ))


_POOL = None
_POOL_URL = None


def _connection_pool(database_url):
    """One small pool per worker process: opening a new TLS connection to the cloud database
    for every search took most of the response time, so connections are reused."""
    global _POOL, _POOL_URL
    if _POOL is None or _POOL_URL != database_url:
        from psycopg2.pool import ThreadedConnectionPool

        _POOL = ThreadedConnectionPool(1, 4, database_url, connect_timeout=10)
        _POOL_URL = database_url
    return _POOL


# --------------------------------------------------------------------------- one browser, its own websites
OWNER_COOKIE = "iris_owner"
_OWNER_PATTERN = re.compile(r"^[0-9a-f]{32}$")


def _owner():
    """This browser's anonymous id (a random cookie, no personal data). Each browser sees and searches only the
    websites it indexed, like its search history."""
    from flask import g

    if "iris_owner" not in g:
        value = request.cookies.get(OWNER_COOKIE, "")
        g.iris_owner_new = not _OWNER_PATTERN.match(value)
        g.iris_owner = os.urandom(16).hex() if g.iris_owner_new else value
    return g.iris_owner


@app.after_request
def _keep_owner_cookie(response):
    from flask import g

    if g.get("iris_owner_new"):
        response.set_cookie(OWNER_COOKIE, g.iris_owner, max_age=365 * 24 * 3600, httponly=True, samesite="Lax",
                            secure=request.is_secure)
    return response


def visible_sites():
    """The websites this browser may search (None when there is no database: tests with a fake search)."""
    from flask import g

    if app.config.get("SEARCH_PROVIDER") is not None or not os.environ.get("DATABASE_URL"):
        return None
    if "iris_sites" not in g:
        from crawler.jobs import visible_sites as read_sites

        def work(connection):
            with connection.cursor() as cursor:
                return read_sites(cursor, _owner())
        try:
            g.iris_sites = _with_connection(work)
        except Exception:
            g.iris_sites = None
    return g.iris_sites


class SiteLabels(dict):
    """Display names of websites. Websites added on the Indexing page are shown by their name (the host)."""

    def __missing__(self, site):
        return site


# names of the websites crawled before the Indexing page existed (older saved searches still use them)
SITE_LABELS = SITE_LABELS_FIXED = SiteLabels({
    "books": "Books to Scrape", "quotes": "Quotes to Scrape", "python-docs": "Python docs", "mdn": "MDN Web Docs",
    "ir-book": "IR textbook (Stanford)", "wikipedia": "Wikipedia", "postgresql-docs": "PostgreSQL docs",
    "scrapy-docs": "Scrapy docs", "flask-docs": "Flask docs",
})
_SITE_NAME = re.compile(r"^[a-z0-9][a-z0-9.\-]*(:\d+)?$")


def _site_param():
    site = request.args.get("site", "").strip().lower()
    return site if len(site) <= 100 and _SITE_NAME.match(site) else ""


def _run_search(connection, query, page, site=""):
    """One page of results in two database round trips (ranker/search.py)."""
    from ranker.search import search_page

    page = max(page, 1)
    sites = visible_sites()
    total, found = search_page(connection, query, page, PER_PAGE, site or None, sites)
    total_pages = max(1, math.ceil(total / PER_PAGE))
    if page > total_pages:                        # asked for a page past the end: show the last one
        page = total_pages
        total, found = search_page(connection, query, page, PER_PAGE, site or None, sites)

    page_results, pages = [], {}
    for r in found:
        text = r["text_part"]
        if r["part_is_cut"]:                      # the part starts inside the page: drop the cut first word
            text = text.split(" ", 1)[1] if " " in text else text
        snippet = _snippet(r["description"], text, query)
        if r["part_is_cut"] and not snippet.startswith("… ") and text and snippet.startswith(text.split()[0]):
            snippet = "… " + snippet
        page_results.append((r["id"], r["score"]))
        pages[r["id"]] = {"id": r["id"], "title": r["title"], "url": r["url"], "snippet": snippet,
                          "site": r["site"], "matched_terms": r["matched_terms"],
                          # pictures come from IRIS's own address (web/image_proxy.py), never from the website
                          "image": url_for("page_image", page_id=r["id"]) if r.get("image_url") else None,
                          "icon": None if r.get("image_url") else url_for("page_icon", page_id=r["id"]),
                          "match": r.get("match", "words")}
    return total, page, total_pages, page_results, pages


_ICONS = {"at": 0.0, "icons": {}}


def _site_icons(connection):
    """site -> icon of the indexed websites (read at most once a minute)."""
    if time.time() - _ICONS["at"] > 60:
        try:
            from crawler.jobs import site_icons

            with connection.cursor() as cursor:
                _ICONS.update(at=time.time(), icons=site_icons(cursor))
        except Exception:                       # an icon is never worth a failed search
            connection.rollback()
            _ICONS.update(at=time.time(), icons={})
    return _ICONS["icons"]


def _with_connection(work):
    """Run work(connection) on a pooled connection; one retry if the server closed an idle connection."""
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise SearchBackendUnavailable("Search database is not configured")

    try:
        import psycopg2
        import ranker.rank  # noqa: F401  (fail early if the backend is missing)
    except ImportError as exc:
        raise SearchBackendUnavailable("Search backend is not installed") from exc

    for attempt in (1, 2):
        connection = None
        broken = False
        try:
            pool = _connection_pool(database_url)
            connection = pool.getconn()
            connection.autocommit = True
            return work(connection)
        except psycopg2.Error as exc:
            broken = True
            if attempt == 2:
                raise SearchBackendUnavailable("Search database is unavailable") from exc
        finally:
            if connection is not None:
                _POOL.putconn(connection, close=broken or bool(connection.closed))


SPELLING_BELOW = 3          # fewer results than this: also look for a spelling correction


def _spelling(connection, query):
    from ranker.spelling import did_you_mean

    with connection.cursor() as cursor:
        return did_you_mean(cursor, query)


def _search_database(query, page=1, site=""):
    total, page, total_pages, page_results, pages = _with_connection(
        lambda connection: _run_search(connection, query, page, site))
    suggestion = None
    if total < SPELLING_BELOW and '"' not in query:
        try:
            suggestion = _with_connection(lambda connection: _spelling(connection, query))
        except SearchBackendUnavailable:
            suggestion = None
    return {
        "did_you_mean": suggestion,
        "query": query,
        "site": site or None,
        "total": total,
        "page": page,
        "per_page": PER_PAGE,
        "time_ms": 0,
        "results": [
            {**pages[page_id], "score": float(score)}
            for page_id, score in page_results
            if page_id in pages
        ],
        "total_pages": total_pages,
    }


def execute_search(query, page=1, site=""):
    started = perf_counter()
    provider = app.config.get("SEARCH_PROVIDER")
    if provider is None:
        payload = _search_database(query, page, site)
        payload["time_ms"] = round((perf_counter() - started) * 1000)
        return payload

    ranked_results = provider(query)
    if site:
        ranked_results = [r for r in ranked_results if r.get("site") == site]
    total = len(ranked_results)
    total_pages = max(1, math.ceil(total / PER_PAGE))
    page = min(max(page, 1), total_pages)
    start = (page - 1) * PER_PAGE

    return {
        "query": query,
        "site": site or None,
        "total": total,
        "page": page,
        "per_page": PER_PAGE,
        "time_ms": round((perf_counter() - started) * 1000),
        "results": ranked_results[start:start + PER_PAGE],
        "total_pages": total_pages,
    }


_NUMBERS_CACHE = {"at": None, "value": None}
NUMBERS_SECONDS = 60             # a website can be indexed from the Indexing page at any time
NUMBERS_RETRY_SECONDS = 60       # after a failure, the start page does not wait for the database again at once


def collection_numbers():
    """Live size of the collection for the start page, cached; None when the database is not reachable."""
    if app.config.get("SEARCH_PROVIDER") is not None:          # tests without a database
        return None
    if _NUMBERS_CACHE["at"] is not None:
        age = perf_counter() - _NUMBERS_CACHE["at"]
        if age < (NUMBERS_SECONDS if _NUMBERS_CACHE["value"] is not None else NUMBERS_RETRY_SECONDS):
            return _NUMBERS_CACHE["value"]
    from web.database_view import collection_numbers as read_numbers

    def work(connection):
        with connection.cursor() as cursor:
            return read_numbers(cursor)
    try:
        value = _with_connection(work)
    except SearchBackendUnavailable:
        value = None
    _NUMBERS_CACHE.update(at=perf_counter(), value=value)
    return value


def indexed_site_count():
    """How many websites this browser can search. "Search all indexed websites" only makes sense with two or more."""
    sites = visible_sites()
    return len(sites) if sites is not None else 0


@app.context_processor
def _site_count_for_templates():
    return {"indexed_sites": indexed_site_count}


@app.route("/")
def landing():
    return render_template("landing.html")


@app.route("/search-engine")
def home():
    """Start page, simple like a web search engine: the logo and one search box (with your recent searches and
    suggestions while typing). A search goes straight to /results."""
    site = _site_param()
    return render_template("start.html", site=site, site_labels=SITE_LABELS)


_SUGGEST_CACHE = {}


def _web_suggestions(typed):
    from ranker.suggest import rank_suggestions, suggest

    provider = app.config.get("SEARCH_PROVIDER")
    if provider is not None:
        titles = [r.get("title", "") for r in provider(typed)]
        return rank_suggestions(titles, typed)

    sites = visible_sites()
    key = (typed.lower(), tuple(sites) if sites is not None else None)
    cached = _SUGGEST_CACHE.get(key)
    if cached is not None:
        return cached

    def work(connection):
        with connection.cursor() as cursor:
            return suggest(cursor, typed, sites=sites)

    found = _with_connection(work)
    if len(_SUGGEST_CACHE) > 2000:
        _SUGGEST_CACHE.clear()
    _SUGGEST_CACHE[key] = found
    return found


def _send_picture(url, box=None):
    from web import image_proxy

    picture = image_proxy.fetch(url, allow_private=bool(app.config.get("INDEXING_ALLOW_PRIVATE")),
                                box=box or image_proxy.PICTURE_BOX)
    if picture is None:
        return Response(status=404, headers={"Cache-Control": "public, max-age=3600"})
    kind, data = picture
    response = Response(data, mimetype=kind)
    response.headers["Cache-Control"] = "public, max-age=604800"     # a week, also in Cloudflare's cache
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    return response


def _page_row(page_id):
    try:
        def read(connection):
            with connection.cursor() as cursor:
                cursor.execute("SELECT url, site, image_url FROM pages WHERE id = %s", (page_id,))
                return cursor.fetchone()
        return _with_connection(read)
    except Exception:
        return None


@app.route("/img/<int:page_id>")
@app.route("/img/<int:page_id>.webp")
def page_image(page_id):
    """The page's picture, fetched by IRIS (no request from the visitor's browser to the website)."""
    row = _page_row(page_id)
    return _send_picture(row[2] if row else None)


@app.route("/icon/<int:page_id>")
@app.route("/icon/<int:page_id>.webp")
def page_icon(page_id):
    """The website's icon for a result without a picture: the one read while crawling, else /favicon.ico."""
    row = _page_row(page_id)
    if not row:
        return _send_picture(None)
    icon = None
    try:
        icon = _with_connection(lambda connection: _site_icons(connection)).get(row[1])
    except Exception:
        pass
    from web.image_proxy import ICON_BOX

    return _send_picture(icon or favicon_url(row[0]), box=ICON_BOX)


@app.route("/suggest")
def suggest_api():
    """Suggest page titles from the indexed websites that match the typed letters."""
    from ranker.suggest import MAX_SUGGESTIONS

    typed = request.args.get("q", "").strip()[:80]
    if len(typed) < 2:
        return jsonify({"q": typed, "suggestions": []})

    try:
        web_titles = _web_suggestions(typed)
    except SearchBackendUnavailable:
        return jsonify({"q": typed, "suggestions": []}), 503
    return jsonify({"q": typed, "suggestions": web_titles[:MAX_SUGGESTIONS]})


@app.route("/history")
def history_page():
    """Every search made in this browser, newest first; clicking one shows its results again.
    The list lives in the visitor's browser (localStorage), so the page itself is filled by iris.js."""
    return render_template("history.html")


@app.route("/how-it-works")
def how_it_works():
    """How results are sorted: crawl -> index -> rank, the score formula and the size of the collection."""
    numbers = collection_numbers()
    return render_template("how_it_works.html", numbers=numbers, site_count=(numbers or {}).get("sites", 0),
                           title_bonus=TITLE_BONUS, format_bonus=FORMAT_BONUS, navigation_factor=NAVIGATION_FACTOR,
                           url_bonus=URL_BONUS)


@app.post("/index/lookup")
def index_lookup():
    """Look up an address in the stored index for the interactive walkthrough."""
    from ranker.search import address_of, search_address

    data = request.get_json(silent=True)
    url = data.get("url") if isinstance(data, dict) else None
    address = address_of(url.split("#", 1)[0]) if isinstance(url, str) and len(url) <= 2048 else None
    if not address:
        return jsonify(error="Enter a valid web address, such as https://example.com."), 400

    try:
        sites = visible_sites()
        total, pages = _with_connection(lambda connection: search_address(connection, address, per_page=PER_PAGE,
                                                                          sites=sites))
    except SearchBackendUnavailable:
        return jsonify(error="The index is not available right now. Try again in a minute."), 503

    results = [{"title": page["title"], "url": page["url"], "exact": page["score"] == 1.0} for page in pages]
    return jsonify(address=address, source="web", total=total, results=results)


@app.route("/database")
def database_page():
    """How IRIS stores its information: the tables, and every row that belongs to one real page."""
    from web.database_view import default_example_id, page_example, table_overview

    page_id = request.args.get("id", type=int)

    def work(connection):
        with connection.cursor() as cursor:
            chosen = page_id if page_id is not None else default_example_id(cursor)
            example = page_example(cursor, chosen) if chosen is not None else None
            return table_overview(cursor), example

    if app.config.get("SEARCH_PROVIDER") is not None:
        return render_template("database.html", tables=None, example=None, error="offline",
                               site_labels=SITE_LABELS), 503
    try:
        tables, example = _with_connection(work)
    except SearchBackendUnavailable:
        return render_template("database.html", tables=None, example=None, error="offline",
                               site_labels=SITE_LABELS), 503
    if page_id is not None and example is None:
        return render_template("database.html", tables=tables, example=None, error="notfound",
                               site_labels=SITE_LABELS), 404
    return render_template("database.html", tables=tables, example=example, error=None, site_labels=SITE_LABELS)


@app.route("/results")
def results():
    query = request.args.get("q", "").strip()
    page = request.args.get("page", 1, type=int) or 1
    site = _site_param()
    search_error = False
    if not query:                                 # nothing typed (e.g. "Search" next to a website): ask for words
        from flask import redirect, url_for

        return redirect(url_for("home", site=site or None))
    if query:
        try:
            payload = execute_search(query, page, site)
        except SearchBackendUnavailable:
            payload = {
                "query": query,
                "total": 0,
                "page": 1,
                "time_ms": 0,
                "results": [],
                "total_pages": 1,
            }
            search_error = True
    else:
        payload = {
            "query": query,
            "total": 0,
            "page": 1,
            "time_ms": 0,
            "results": [],
            "total_pages": 1,
        }

    payload.setdefault("site", site or None)
    response = render_template("results.html", **payload, search_error=search_error,
                               sites=SITE_LABELS, site_labels=SITE_LABELS)
    return response, 503 if search_error else 200


@app.route("/search")
def search_api():
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify({"error": "empty query"}), 400

    page = request.args.get("page", 1, type=int) or 1
    try:
        payload = execute_search(query, page, _site_param())
    except SearchBackendUnavailable:
        return jsonify({"error": "search backend unavailable"}), 503

    payload.pop("total_pages")
    return jsonify(payload)


@app.route("/explain")
def explain_page():
    """Every number behind one result's score: TF, DF, IDF, weights and the cosine formula."""
    query = request.args.get("q", "").strip()
    page_id = request.args.get("id", type=int)
    if not query or page_id is None:
        return render_template("explain.html", query=query, data=None, error="missing"), 400
    try:
        from ranker.explain import explain

        def work(connection):
            with connection.cursor() as cursor:
                return explain(cursor, query, page_id)

        data = _with_connection(work)
    except SearchBackendUnavailable:
        return render_template("explain.html", query=query, data=None, error="offline"), 503
    if data is None:
        return render_template("explain.html", query=query, data=None, error="notfound"), 404
    return render_template("explain.html", query=query, data=data, error=None, site_labels=SITE_LABELS)


CHAT_MESSAGES = {
    "greeting": "Hello! I answer questions with sentences from the pages IRIS has crawled. Try "
                "“What is an inverted index?” or “How do I install Flask?”.",
    "answer": "Here is what the crawled pages say:",
    "none": "I could not find an answer in the crawled pages. Try other words, or look at all the search results.",
    "offline": "The search database is not available right now, so I cannot read the crawled pages.",
    "no_sites": "You have not indexed any website yet. Add one on the Indexing page, then ask me about it.",
}


def _site_list(sites):
    shown = ", ".join(sites[:3])
    return shown + (f" and {len(sites) - 3} more" if len(sites) > 3 else "")


def chat_greeting():
    """The assistant answers from the websites this browser indexed, so it says which ones."""
    sites = visible_sites()
    if sites is None:                                   # no database (tests)
        return CHAT_MESSAGES["greeting"]
    if not sites:
        return "Hello! I answer questions with sentences from the websites you index. " + CHAT_MESSAGES["no_sites"]
    return (f"Hello! I answer questions with sentences from the websites you indexed: {_site_list(sites)}. "
            "Ask me anything about them.")


def chat_reply(question, site=None):
    """The assistant's reply as JSON-ready data (used by /chat and /chat/ask).

    It reads only the websites this browser indexed (visible_sites); with ``site`` (the chat opened on that
    website's search page) only that website."""
    from ranker.answer import is_greeting

    started = perf_counter()
    question = question.strip()[:300]
    reply = {"question": question, "kind": "none", "sentences": [], "pages": [],
             "search_url": f"/results?q={quote_plus(question)}"}
    if is_greeting(question):
        reply.update(kind="greeting", message=chat_greeting(), time_ms=0)
        return reply

    provider = app.config.get("ANSWER_PROVIDER")
    try:
        if provider is not None:                                  # tests without a database
            found = provider(question)
        else:
            from ranker.answer import answer

            sites = visible_sites()
            if sites is not None and site in sites:
                sites = [site]                                # asked on one website's search page
                reply["search_url"] += f"&site={quote_plus(site)}"
            if sites == []:                                   # nothing indexed yet in this browser
                reply.update(kind="no_sites", message=CHAT_MESSAGES["no_sites"], time_ms=0)
                return reply
            found = _with_connection(lambda connection: answer(connection, question, sites=sites))
    except SearchBackendUnavailable:
        found = {"kind": "offline", "sentences": [], "pages": []}

    reply["sentences"] = [dict(sentence, html=str(highlight(sentence["text"], question)),
                               site_label=SITE_LABELS.get(sentence.get("site"), sentence.get("site")))
                          for sentence in found["sentences"]]
    reply["pages"] = found["pages"]
    if reply["sentences"]:
        reply["kind"] = "answer"
    elif found["kind"] == "offline":
        reply["kind"] = "offline"
    reply["message"] = CHAT_MESSAGES[reply["kind"]]
    reply["time_ms"] = int((perf_counter() - started) * 1000)
    return reply


@app.route("/chat")
def chat_page():
    """The IRIS assistant on a full page. Every other page has it as a floating chat window (_chat_widget.html);
    this page is where the window's button leads when JavaScript is off."""
    question = request.args.get("q", "").strip()[:300]
    reply = chat_reply(question, request.args.get("site") or None) if question else None
    return render_template("chat.html", question=question, reply=reply)


@app.route("/chat/ask")
def chat_api():
    question = request.args.get("q", "").strip()
    if not question:
        return jsonify({"error": "empty question"}), 400
    return jsonify(chat_reply(question, request.args.get("site") or None))


# --------------------------------------------------------------------------- Indexing page
ROOT = Path(__file__).resolve().parent.parent


def _launch_job(arguments):
    """Start `python -m crawler.index_job <arguments>` as its own process, so this request returns at once.
    Tests replace it with app.config["INDEXING_LAUNCHER"]."""
    launcher = app.config.get("INDEXING_LAUNCHER")
    if launcher is not None:
        return launcher(arguments)
    log = open(os.path.join(tempfile.gettempdir(), "iris-index-jobs.log"), "ab")
    subprocess.Popen([sys.executable, "-m", "crawler.index_job", *arguments], cwd=ROOT, stdout=log,
                     stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    log.close()


def _same_origin():
    """Refuse buttons pressed on another website (a form there could otherwise start indexing here)."""
    from urllib.parse import urlsplit

    origin = request.headers.get("Origin")
    return not origin or urlsplit(origin).netloc == request.host


def _indexing_answer(payload, status=200):
    """JSON for the page's script; a plain form post (no JavaScript) goes back to the Indexing page."""
    if request.accept_mimetypes.best == "application/json" or request.is_json:
        return jsonify(payload), status
    from flask import redirect, url_for

    target = url_for("indexing_page", error=payload.get("error")) if payload.get("error") else url_for("indexing_page")
    return redirect(target, code=303)


def _jobs_call(work):
    from crawler import jobs

    def run(connection):
        with connection.cursor() as cursor:
            return work(jobs, cursor)
    return _with_connection(run)


def _start_job(url, max_pages):
    from crawler import jobs

    allow_private = bool(app.config.get("INDEXING_ALLOW_PRIVATE"))
    url = jobs.normalize_url(url, allow_private=allow_private)
    job_id = _jobs_call(lambda module, cursor: module.create_job(cursor, url, module.page_limit(max_pages), _owner()))
    _launch_job([str(job_id)])
    _NUMBERS_CACHE.update(at=None)
    return job_id


@app.route("/indexing")
def indexing_page():
    """Index with IRIS: give a web address, IRIS crawls and indexes that website; watch the crawl queue live."""
    from crawler.jobs import CRAWL_WORKERS

    try:
        state = _jobs_call(lambda module, cursor: module.status(cursor, _owner()))
        offline = False
    except SearchBackendUnavailable:
        state, offline = {"job": None, "sites": []}, True
    return render_template("indexing.html", state=state, offline=offline, workers=CRAWL_WORKERS,
                           error=request.args.get("error", "")[:300],
                           site_labels=SITE_LABELS)


@app.get("/indexing/status")
def indexing_status():
    try:
        return jsonify(_jobs_call(lambda module, cursor: module.status(cursor, _owner())))
    except SearchBackendUnavailable:
        return jsonify({"error": "The database is not available right now."}), 503


@app.post("/indexing/start")
def indexing_start():
    from crawler.jobs import JobError

    if not _same_origin():
        return jsonify({"error": "Not allowed."}), 403
    data = request.get_json(silent=True) or request.form
    try:
        job_id = _start_job(data.get("url", ""), data.get("max_pages"))
    except JobError as exc:
        from crawler.jobs import JobConflict

        return _indexing_answer({"error": str(exc)}, 409 if isinstance(exc, JobConflict) else 400)
    except SearchBackendUnavailable:
        return _indexing_answer({"error": "The database is not available right now."}, 503)
    return _indexing_answer({"job_id": job_id}, 202)


@app.post("/indexing/stop")
def indexing_stop():
    if not _same_origin():
        return jsonify({"error": "Not allowed."}), 403
    try:
        stopping = _jobs_call(lambda module, cursor: module.request_stop(cursor, _owner()))
    except SearchBackendUnavailable:
        return _indexing_answer({"error": "The database is not available right now."}, 503)
    return _indexing_answer({"stopping": stopping})


@app.post("/indexing/sites/<site>/<action>")
def indexing_site(site, action):
    """Re-index a website with its saved address and page limit, or delete it from the collection."""
    from crawler.jobs import JobError

    if not _same_origin():
        return jsonify({"error": "Not allowed."}), 403
    try:
        if action == "reindex":
            url, max_pages = _jobs_call(lambda module, cursor: module.site_settings(cursor, site, _owner()))
            return _indexing_answer({"job_id": _start_job(url, max_pages)}, 202)
        if action == "delete":
            removed = _jobs_call(lambda module, cursor: module.delete_site(cursor, site, _owner()))
            _launch_job(["--build"])                  # remove the deleted pages' words from the index
            _NUMBERS_CACHE.update(at=None)
            return _indexing_answer({"deleted_pages": removed})
    except JobError as exc:
        return _indexing_answer({"error": str(exc)}, 409)
    except SearchBackendUnavailable:
        return _indexing_answer({"error": "The database is not available right now."}, 503)
    return jsonify({"error": "Unknown action."}), 404


if __name__ == "__main__":
    app.run(debug=True)
