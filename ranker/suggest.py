"""
Suggestions while typing (supervisor's request, December 2026).

    from ranker.suggest import suggest, clean_title
    suggest(cursor, "inver")  ->  ["Inverted index", "Inverted index compression", ...]

The suggestions are the titles of crawled pages that contain the typed letters, without the site name
("Inverted index - Wikipedia" -> "Inverted index") and section numbers ("5. Data Structures" -> "Data Structures").
A title that starts with the letters comes first, then one where a word starts with them, then the others,
shorter titles first. Clicking a suggestion searches for it, so every suggestion has at least one result.

After the titles come words from the page TEXT (December 2026): the last typed word is completed with words that
appear on the indexed pages, the most common first ("how to cre" -> "how to create"). They come from the table
site_words (site, word, pages), which an indexing job fills for its website after the pages are indexed, so a new
website gets suggestions from its own words, and each browser only sees the words of its own websites.
"""
import re

MAX_SUGGESTIONS = 8
CANDIDATES = 300                       # matching titles read from the database before ranking them
_SEPARATORS = re.compile(r"\s+[|\-–—:·]\s+")
_NUMBERING = re.compile(r"^\d+(\.\d+)*\.?\s+")


def clean_title(title):
    """The readable part of a page title: no site name after | - – —, no leading section number."""
    title = re.sub(r"\s+", " ", title or "").strip()
    first = _SEPARATORS.split(title)[0].strip()
    first = _NUMBERING.sub("", first).strip()
    return first if len(first) >= 2 else title


def _rank(text, typed):
    lower = text.lower()
    if lower.startswith(typed):
        place = 0
    elif re.search(r"(^|[\s(/\-])" + re.escape(typed), lower):
        place = 1
    else:
        place = 2
    return place, len(text), lower


def rank_suggestions(titles, typed, limit=MAX_SUGGESTIONS):
    """Best `limit` cleaned titles that contain `typed`, without duplicates."""
    typed = (typed or "").strip().lower()
    if len(typed) < 2:
        return []
    found = {}
    for title in titles:
        text = clean_title(title)
        if typed in text.lower() and len(text) <= 90:
            found.setdefault(text.lower(), text)
    return sorted(found.values(), key=lambda text: _rank(text, typed))[:limit]


def _like(text):
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


WORDS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS site_words (
    site  TEXT NOT NULL,
    word  TEXT NOT NULL,
    pages INTEGER NOT NULL,
    PRIMARY KEY (site, word)
);
CREATE INDEX IF NOT EXISTS site_words_word_idx ON site_words (word text_pattern_ops);
ALTER TABLE site_words ENABLE ROW LEVEL SECURITY;
"""

# every word of 3 to 30 letters on the site's pages, with the number of pages it is on (one query, on the server)
_REFRESH_SQL = """
DELETE FROM site_words WHERE site = %(site)s;
INSERT INTO site_words (site, word, pages)
SELECT %(site)s, word, COUNT(DISTINCT id)
FROM (SELECT p.id, regexp_split_to_table(lower(coalesce(p.title, '') || ' ' || coalesce(p.text, '')), '[^[:alnum:]]+')
             AS word
      FROM pages AS p WHERE p.site = %(site)s) AS words
WHERE length(word) BETWEEN 3 AND 30 AND word !~ '^[0-9]+$'
GROUP BY word;
"""


def refresh_site_words(cursor, site):
    """Fill site_words for one website from its pages (after an indexing job)."""
    cursor.execute(WORDS_TABLE_SQL)
    cursor.execute(_REFRESH_SQL, {"site": site})


def _stop_words():
    try:
        from preprocessing.preprocess import _STOP_WORDS
        return _STOP_WORDS
    except Exception:                       # NLTK data missing: no filtering
        return frozenset()


PHRASE_TIMEOUT_MS = 400     # reading the page text for "french pr" is skipped on a very large index


def _regex(text):
    return "".join(ch if ch.isalnum() else "\\" + ch for ch in text)


def _following_words(cursor, before, last, sites, limit):
    """Words starting with `last` that follow the word `before` on the pages, the most frequent first."""
    import psycopg2

    try:
        cursor.execute("SET statement_timeout = %s", (PHRASE_TIMEOUT_MS,))
        cursor.execute("SELECT lower(m[1]) AS word, count(*) AS n FROM pages AS p, "
                       "regexp_matches(p.text, %s, 'gi') AS m "
                       "WHERE p.text ILIKE %s AND (%s::text[] IS NULL OR p.site = ANY(%s::text[])) "
                       "GROUP BY 1 ORDER BY n DESC, word LIMIT %s",
                       ("\\m" + _regex(before) + "\\s+(" + _regex(last) + "[[:alnum:]]*)",
                        "%" + _like(before + " " + last) + "%", sites, sites, limit))
        words = [word for word, _ in cursor.fetchall() if word != last]
    except psycopg2.errors.QueryCanceled:
        cursor.connection.rollback()
        words = []
    cursor.execute("SET statement_timeout TO DEFAULT")
    return words


def complete_last_word(cursor, typed, sites=None, limit=MAX_SUGGESTIONS):
    """The typed text with its last word completed by words from the indexed pages, most common first."""
    head, _, last = typed.rpartition(" ")
    last = last.lower()
    if len(last) < 2:
        return []
    stop = _stop_words()
    prefix = (head + " ") if head else ""
    phrase = []
    if head:      # "french pr": the words that really follow "french" on the pages first ("french press")
        before = head.split()[-1].lower()
        phrase = _following_words(cursor, before, last, sites, limit)
    cursor.execute("SELECT to_regclass('site_words') IS NOT NULL")
    if not cursor.fetchone()[0]:
        return [prefix + word for word in phrase][:limit]
    cursor.execute("SELECT word, SUM(pages) AS n FROM site_words WHERE word LIKE %s "
                   "AND (%s::text[] IS NULL OR site = ANY(%s::text[])) GROUP BY word ORDER BY n DESC, word LIMIT %s",
                   (_like(last) + "%", sites, sites, limit * 3))
    words = phrase + [word for word, _ in cursor.fetchall()
                      if word not in stop and word != last and word not in phrase]
    return [prefix + word for word in words][:limit]


def suggest(cursor, typed, limit=MAX_SUGGESTIONS, sites=None):
    """Suggestions for the typed letters: page titles first, then the last word completed from the page text."""
    typed = (typed or "").strip()
    if len(typed) < 2:
        return []
    pattern = "%" + _like(typed) + "%"
    cursor.execute("SELECT title FROM pages WHERE title ILIKE %s AND (%s::text[] IS NULL OR site = ANY(%s::text[])) "
                   "ORDER BY length(title) LIMIT %s",
                   (pattern, sites, sites, CANDIDATES))
    found = rank_suggestions([row[0] for row in cursor.fetchall()], typed, limit)
    if len(found) < limit:
        shown = [title.lower() for title in found]
        for text in complete_last_word(cursor, typed, sites, limit):
            if not any(text.lower() in title for title in shown):      # "inverted" is in "Inverted index"
                found.append(text)
                shown.append(text.lower())
            if len(found) >= limit:
                break
    return found
