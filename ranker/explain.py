"""
Ranking details for the web page: which pages really contain the query, and why a page got its score.

    from ranker.explain import query_terms, keep_matching_pages, matched_terms, explain

rank() scores every page that contains at least one query word. The search page is stricter:
  * a page is shown only when it contains EVERY query word (after pre-processing);
  * a query word that is not in the index at all means the collection has nothing on it -> no results;
  * results can be limited to one site.

Title bonus: a page whose TITLE contains the query words is usually about them (a person's own profile page,
the manual page of a function), while a long page may mention them once in a list of references. So the search
page adds TITLE_BONUS x (share of the query words found in the title) to the cosine score and sorts again.

Formatting bonus (supervisor's request, December 2026): a page that writes a query word in bold, italic,
underline or a sub-heading marks it as important. The crawler keeps that text (pages.emphasis), the indexer counts
each term in it (postings.emph), and the search page adds FORMAT_BONUS x (share of the query words that the page
emphasizes). It is smaller than the title bonus, so formatting alone cannot beat a clearly better text match.

Week 5 tuning (from the Precision@10 judgments of 24 November, see docs/report/evaluation-section.md):
  * Navigation pages: tables of contents, release notes / "What's New" / changelogs and documentation front pages
    mention every topic but explain none; all 15 results this rule catches were judged not relevant. Their score is
    multiplied by NAVIGATION_FACTOR, so they still appear when nothing else matches but no longer push content
    pages out of the top 10. Replayed on the judged results: mean P@5 0.570 -> 0.600.
  * Tested and NOT adopted: leaving the site name ("— Python 3.15 documentation", "- Wikipedia") out of the title
    bonus. Replayed on the same judgments it lowered P@5 (0.570 -> 0.560), so the title bonus is unchanged.

Search everywhere (supervisor's request, December 2026): a query word counts when it is anywhere on the page we
keep - its text, its title, its description or its web address.
  * "flask installation" finds flask.palletsprojects.com/.../installation/ even if the page itself never writes
    "installation"; a word only in a page's title or description finds it too. At least one query word must be
    in the text (the index), so a page is never found by its address alone.
  * URL_BONUS x (share of the query words in the address) is added, like the title bonus but smaller.
  The address words are the host name and path cut at every non-letter (www, http, html, en, latest ... ignored);
  title, description and address words get the same pre-processing as the text.

explain() repeats the TF-IDF / cosine calculation of rank() for one page, word by word, so the numbers
can be shown and checked:  cosine = sum(w_q * w_d) / (|q| * |d|),  w = tf * ln(1 + N / df),
score = (cosine + title bonus + formatting bonus + address bonus) x NAVIGATION_FACTOR for a navigation page.
"""

import math
import re
from collections import Counter
from functools import lru_cache
from urllib.parse import unquote

from preprocessing.preprocess import preprocess

TITLE_BONUS = 0.1
FORMAT_BONUS = 0.05
URL_BONUS = 0.05

# parts of an address that say nothing about the page
_URL_NOISE = {
    "http",
    "https",
    "www",
    "html",
    "htm",
    "php",
    "asp",
    "aspx",
    "index",
    "en",
    "tr",
    "latest",
    "stable",
    "current",
    "dev",
    "docs",
    "doc",
    "com",
    "org",
    "net",
    "edu",
    "io",
    "uk",
    "wiki",
    "htmledition",
    "html5",
}
NAVIGATION_FACTOR = 0.5

# Pages that list or announce topics instead of explaining them.
_NAVIGATION_URL = re.compile(
    r"/news(/[\d.]+x)?\.html$"  # Scrapy release notes
    r"|/whatsnew/"  # Python "What's New"
    r"|/changes/?$"  # Flask changelog
    r"|/contents(-\d+)?\.html$"  # tables of contents (Python, IR book)
    r"|/irbook\.html$"  # IR book front page
    r"|/genindex"
    r"|^https?://[^/]+/(docs/)?(en/)?(latest|stable|current)/?$"  # documentation front pages
    r"|^https?://docs\.python\.org/3/?$",
    re.IGNORECASE,
)
_NAVIGATION_TITLE = re.compile(r"\brelease notes\b|\bwhat.s new\b|\bchangelog\b|^(table of )?contents$", re.IGNORECASE)


def is_navigation_page(url, title):
    """True for a table of contents, release notes / changelog / "What's New", or a documentation front page."""
    return bool(_NAVIGATION_URL.search(url or "") or _NAVIGATION_TITLE.search(title or ""))


def final_score(cosine, title_part, format_part, navigation=False, url_part=0.0):
    """The score the search page sorts by: cosine + title bonus + formatting bonus + address bonus (shares are 0..1),
    multiplied by NAVIGATION_FACTOR for a navigation page."""
    score = cosine + TITLE_BONUS * title_part + FORMAT_BONUS * format_part + URL_BONUS * url_part
    return score * NAVIGATION_FACTOR if navigation else score


@lru_cache(maxsize=20000)
def url_words(url):
    """The terms of a web address: host and path cut at every non-letter, noise removed, pre-processed like text.
    "https://flask.palletsprojects.com/en/stable/installation/" -> {"flask", "palletsproject", "instal"}"""
    address = re.sub(r"^https?://", "", unquote(url or "").lower()).split("?")[0].split("#")[0]
    pieces = [piece for piece in re.split(r"[^a-z0-9]+", address) if len(piece) > 1 and piece not in _URL_NOISE]
    return frozenset(preprocess(" ".join(pieces)))


def url_share(terms, url):
    """Share (0..1) of the distinct query terms that appear in the page's address."""
    wanted = set(terms)
    if not wanted:
        return 0.0
    return len(wanted & url_words(url)) / len(wanted)


@lru_cache(maxsize=20000)
def _words(text):
    return frozenset(preprocess(text or ""))


def where_found(terms, found_in_text, url, title=None, description=None):
    """{term: place} for every query term: "text", "title", "description", "address" or None (nowhere)."""
    text_terms = set(found_in_text)
    places = {}
    for term in terms:
        if term in text_terms:
            places[term] = "text"
        elif term in _words(title):
            places[term] = "title"
        elif term in _words(description):
            places[term] = "description"
        elif term in url_words(url):
            places[term] = "address"
        else:
            places[term] = None
    return places


def matches_query(terms, found_in_text, url, title=None, description=None):
    """True when every query term is somewhere on the page (text, title, description or web address) and at least
    one of them is in the text."""
    if not found_in_text:
        return False
    return all(where_found(terms, found_in_text, url, title, description).values())


def title_share(terms, title):
    """Share (0..1) of the distinct query terms that appear in the title, after the same pre-processing."""
    wanted = set(terms)
    if not wanted:
        return 0.0
    return len(wanted & set(preprocess(title or ""))) / len(wanted)


def boost_titles(cursor, ranked, query):
    """Add the title bonus to each (page_id, cosine) pair and sort again, best first."""
    if not ranked:
        return []
    terms = query_terms(query)
    cursor.execute("SELECT id, title, url FROM pages WHERE id = ANY(%s)", ([page_id for page_id, _ in ranked],))
    pages = {page_id: (title, url) for page_id, title, url in cursor.fetchall()}
    boosted = []
    for page_id, score in ranked:
        title, url = pages.get(page_id, (None, None))
        boosted.append((page_id, final_score(score, title_share(terms, title), 0, is_navigation_page(url, title))))
    return sorted(boosted, key=lambda pair: (-pair[1], pair[0]))


def query_terms(query):
    """Query words as the index stores them, with how often each occurs in the query."""
    return Counter(preprocess(query or ""))


def term_stats(cursor, terms):
    """{term: (term_id, doc_freq)} for the query words found in the index, and N (number of pages)."""
    if not terms:
        return {}, 0
    cursor.execute("SELECT term, id, doc_freq FROM terms WHERE term = ANY(%s)", (list(terms),))
    stats = {term: (term_id, df) for term, term_id, df in cursor.fetchall()}
    cursor.execute("SELECT COUNT(*) FROM pages")
    return stats, cursor.fetchone()[0]


def keep_matching_pages(cursor, ranked, query, site=None):
    """The ranked (page_id, score) pairs whose page contains every query word (and is on `site`)."""
    terms = query_terms(query)
    stats, _ = term_stats(cursor, terms)
    if not terms or len(stats) < len(terms) or not ranked:
        return []  # a query word is not in the collection at all
    page_ids = [page_id for page_id, _ in ranked]
    sql = (
        "SELECT p.page_id FROM postings AS p JOIN pages AS pg ON pg.id = p.page_id "
        "WHERE p.term_id = ANY(%s) AND p.page_id = ANY(%s)"
    )
    params = [[term_id for term_id, _ in stats.values()], page_ids]
    if site:
        sql += " AND pg.site = %s"
        params.append(site)
    sql += " GROUP BY p.page_id HAVING COUNT(*) = %s"
    params.append(len(stats))
    cursor.execute(sql, params)
    keep = {row[0] for row in cursor.fetchall()}
    return [(page_id, score) for page_id, score in ranked if page_id in keep]


def matched_terms(cursor, query, page_ids):
    """{page_id: {term: tf}} for the query words in each of the given pages."""
    terms = query_terms(query)
    if not terms or not page_ids:
        return {}
    cursor.execute(
        "SELECT p.page_id, t.term, p.tf FROM postings AS p JOIN terms AS t ON t.id = p.term_id "
        "WHERE t.term = ANY(%s) AND p.page_id = ANY(%s)",
        (list(terms), list(page_ids)),
    )
    found = {}
    for page_id, term, tf in cursor.fetchall():
        found.setdefault(page_id, {})[term] = tf
    return found


def emphasized_terms(cursor, query, page_id):
    """{term: times in the page's bold / italic / underlined / sub-heading text} for the query words."""
    terms = query_terms(query)
    if not terms:
        return {}
    cursor.execute(
        "SELECT t.term, p.emph FROM postings AS p JOIN terms AS t ON t.id = p.term_id "
        "WHERE t.term = ANY(%s) AND p.page_id = %s AND p.emph > 0",
        (list(terms), page_id),
    )
    return dict(cursor.fetchall())


def explain(cursor, query, page_id):
    """Every number behind the score of one page for one query (None if the page does not exist)."""
    cursor.execute("SELECT id, title, url, site, word_count, description FROM pages WHERE id = %s", (page_id,))
    page = cursor.fetchone()
    if page is None:
        return None
    terms = query_terms(query)
    stats, n_pages = term_stats(cursor, terms)
    tf_in_page = matched_terms(cursor, query, [page_id]).get(page_id, {})
    emph_in_page = emphasized_terms(cursor, query, page_id)
    cursor.execute("SELECT norm FROM page_norms WHERE page_id = %s", (page_id,))
    row = cursor.fetchone()
    page_norm = row[0] if row else 0.0

    rows = []
    for term, query_tf in terms.items():
        if term not in stats:
            rows.append(
                {
                    "term": term,
                    "in_index": False,
                    "df": 0,
                    "idf": 0.0,
                    "query_tf": query_tf,
                    "query_weight": 0.0,
                    "page_tf": 0,
                    "page_weight": 0.0,
                    "product": 0.0,
                    "emph": 0,
                }
            )
            continue
        df = stats[term][1]
        idf = math.log(1 + n_pages / df) if df else 0.0
        page_tf = tf_in_page.get(term, 0)
        rows.append(
            {
                "term": term,
                "in_index": True,
                "df": df,
                "idf": idf,
                "query_tf": query_tf,
                "query_weight": query_tf * idf,
                "page_tf": page_tf,
                "page_weight": page_tf * idf,
                "product": query_tf * idf * page_tf * idf,
                "emph": emph_in_page.get(term, 0),
            }
        )

    dot = sum(r["product"] for r in rows)
    query_norm = math.sqrt(sum(r["query_weight"] ** 2 for r in rows))
    cosine = dot / (query_norm * page_norm) if query_norm and page_norm else 0.0
    title = page[1] or page[2]
    share = title_share(terms, page[1])
    title_terms = sorted(set(terms) & set(preprocess(page[1] or "")))
    emph_terms = sorted(r["term"] for r in rows if r["emph"] > 0)
    format_share = len(emph_terms) / len(terms) if terms else 0.0
    navigation = is_navigation_page(page[2], page[1])
    address_terms = sorted(set(terms) & url_words(page[2]))
    in_text = [r["term"] for r in rows if r["page_tf"] > 0]
    address_share = url_share(terms, page[2])
    return {
        "page": {"id": page[0], "title": title, "url": page[2], "site": page[3], "words": page[4]},
        "n_pages": n_pages,
        "terms": rows,
        "dot": dot,
        "query_norm": query_norm,
        "page_norm": page_norm,
        "cosine": cosine,
        "title_terms": title_terms,
        "title_share": share,
        "title_bonus_max": TITLE_BONUS,
        "title_bonus": TITLE_BONUS * share,
        "emph_terms": emph_terms,
        "format_share": format_share,
        "format_bonus_max": FORMAT_BONUS,
        "format_bonus": FORMAT_BONUS * format_share,
        "navigation": navigation,
        "navigation_factor": NAVIGATION_FACTOR,
        "url_terms": address_terms,
        "url_share": address_share,
        "url_bonus_max": URL_BONUS,
        "url_bonus": URL_BONUS * address_share,
        "score": final_score(cosine, share, format_share, navigation, address_share),
        "all_terms_present": all(r["page_tf"] > 0 for r in rows) and bool(rows),
        "matches": matches_query(terms, in_text, page[2], page[1], page[5]),
        "found_elsewhere": [
            (term, place)
            for term, place in sorted(where_found(terms, in_text, page[2], page[1], page[5]).items())
            if place not in ("text", None)
        ],
    }
