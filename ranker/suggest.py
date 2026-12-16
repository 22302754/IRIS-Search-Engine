"""
Suggestions while typing (supervisor's request, December 2026).

    from ranker.suggest import suggest, clean_title
    suggest(cursor, "inver")  ->  ["Inverted index", "Inverted index compression", ...]

The suggestions are the titles of crawled pages that contain the typed letters, without the site name
("Inverted index - Wikipedia" -> "Inverted index") and section numbers ("5. Data Structures" -> "Data Structures").
A title that starts with the letters comes first, then one where a word starts with them, then the others,
shorter titles first. Clicking a suggestion searches for it, so every suggestion has at least one result.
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


def suggest(cursor, typed, limit=MAX_SUGGESTIONS, sites=None):
    """Suggestions for the typed letters, read from the page titles in the database."""
    typed = (typed or "").strip()
    if len(typed) < 2:
        return []
    pattern = "%" + typed.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    cursor.execute("SELECT title FROM pages WHERE title ILIKE %s AND (%s::text[] IS NULL OR site = ANY(%s::text[])) "
                   "ORDER BY length(title) LIMIT %s",
                   (pattern, sites, sites, CANDIDATES))
    return rank_suggestions([row[0] for row in cursor.fetchall()], typed, limit)
