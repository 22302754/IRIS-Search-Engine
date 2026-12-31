"""
The search page's ranking in two database round trips (instead of about nine).

    from ranker.search import search_page
    total, results = search_page(connection, "inverted index", page=1, per_page=10, site=None)

It gives exactly the scores of rank() (TF-IDF weights, cosine similarity), keeps only the pages that contain
every query word somewhere - text, title, description or web address - (and are on `site`; a "quoted phrase" must
appear word for word), adds the title, formatting and address
bonuses of ranker.explain, and returns the requested page of results with the data the results page shows. rank() itself is unchanged and is still the reference: the tests
check that both give the same cosine scores.

Why it is faster: the old path called rank() for every matching page (3 queries), then filtered (3 queries),
boosted titles (1), read the result pages (1) and their query words (1) - nine trips to a cloud database about
70 ms away - and downloaded the full text of the 10 result pages just to cut a 30-word snippet from it.
"""

import re

from ranker.explain import final_score, is_navigation_page, matches_query, query_terms, title_share, url_share

SNIPPET_WINDOW = 1500  # characters of page text sent for each result's snippet
SNIPPET_LEAD = 400  # of which this many come before the first query word
SHARED_IMAGE_LIMIT = 5  # a picture used by more pages than this is a logo: no picture is shown
_PHRASE = re.compile(r'"([^"]+)"')


def phrases_of(query):
    """Quoted parts of a query with two or more words, as lists of words: 'a "inverted index" b' -> [["inverted",
    "index"]]. A page must contain each phrase word for word (in its text or title)."""
    found = []
    for quoted in _PHRASE.findall(query or ""):
        words = re.findall(r"[^\W_]+", quoted.lower())
        if len(words) >= 2:
            found.append(words)
    return found


def _phrase_pattern(words):
    """PostgreSQL regular expression: the words in this order, separated only by spaces or punctuation."""
    return r"\m" + r"[^[:alnum:]]+".join(words) + r"\M"


_PHRASE_SQL = """
SELECT id FROM pages
WHERE id = ANY(%(ids)s)
  AND (SELECT bool_and(pages.text ~* p OR pages.title ~* p) FROM unnest(%(patterns)s::text[]) AS p)
"""

_SCORES_SQL = """
WITH q(term, qtf) AS (SELECT * FROM unnest(%(terms)s::text[], %(qtfs)s::int[])),
     n AS (SELECT count(*)::float8 AS n FROM pages),
     qt AS (SELECT t.id, t.term, q.qtf, ln(1 + n.n / t.doc_freq) AS idf
            FROM q JOIN terms AS t ON t.term = q.term CROSS JOIN n
            WHERE t.doc_freq > 0),
     qn AS (SELECT sqrt(sum((qtf * idf) ^ 2)) AS norm FROM qt),
     sc AS (SELECT p.page_id, sum(p.tf * qt.idf * qt.idf * qt.qtf) AS dot, count(*) AS hits,
                   count(*) FILTER (WHERE p.emph > 0) AS emph_hits, array_agg(qt.term) AS found
            FROM qt JOIN postings AS p ON p.term_id = qt.id
            GROUP BY p.page_id)
-- the query words not in the text may be in the title, description or address (checked in Python);
-- the description is only sent when it is needed
SELECT sc.page_id, sc.dot / (pn.norm * qn.norm) AS cosine, pg.title, sc.emph_hits, pg.url, sc.found,
       CASE WHEN sc.hits < %(n_terms)s THEN pg.description END AS description
FROM sc
JOIN page_norms AS pn ON pn.page_id = sc.page_id
JOIN pages AS pg ON pg.id = sc.page_id
CROSS JOIN qn
WHERE pn.norm > 0 AND qn.norm > 0
  AND (%(site)s::text IS NULL OR pg.site = %(site)s::text)
  AND (%(sites)s::text[] IS NULL OR pg.site = ANY(%(sites)s::text[]))   -- the websites this visitor may see
"""

_DETAILS_SQL = """
SELECT pg.id, pg.title, pg.url, pg.description, pg.site,
       CASE WHEN coalesce(pg.image_url, '') = '' THEN NULL
            -- the same picture on many pages is a site logo or a generic share image, not about this page
            WHEN (SELECT count(*) FROM pages AS same WHERE same.image_url = pg.image_url) > %(shared)s THEN NULL
            ELSE pg.image_url END AS image_url,
       substring(pg.text FROM greatest(coalesce(w.pos, 1) - %(lead)s, 1) FOR %(window)s) AS part,
       greatest(coalesce(w.pos, 1) - %(lead)s, 1) AS part_start,
       (SELECT json_object_agg(t.term, p.tf)
          FROM postings AS p JOIN terms AS t ON t.id = p.term_id
         WHERE p.page_id = pg.id AND t.term = ANY(%(terms)s)) AS matched
FROM pages AS pg
CROSS JOIN LATERAL (SELECT min(nullif(strpos(lower(pg.text), s), 0)) AS pos
                      FROM unnest(%(terms)s::text[]) AS s) AS w
WHERE pg.id = ANY(%(ids)s)
"""


_URL_QUERY = re.compile(r"^(https?://)?(www\.)?(?P<rest>([a-z0-9-]+\.)+[a-z]{2,}(:\d+)?(/\S*)?)$", re.IGNORECASE)

_URL_PAGES_SQL = """
SELECT id, count(*) OVER () AS total
FROM pages
WHERE url ILIKE %(pattern)s AND (%(site)s::text IS NULL OR site = %(site)s::text)
  AND (%(sites)s::text[] IS NULL OR site = ANY(%(sites)s::text[]))
ORDER BY (rtrim(regexp_replace(lower(url), '^https?://(www\\.)?', ''), '/') = %(exact)s) DESC, length(url), id
LIMIT %(limit)s OFFSET %(offset)s
"""


_ADDRESS_ENDINGS = {
    "com",
    "org",
    "net",
    "edu",
    "gov",
    "tr",
    "cy",
    "io",
    "uk",
    "de",
    "fr",
    "eu",
    "info",
    "co",
    "us",
    "ly",
}


def address_of(query):
    """The address part of a query that is a web address ("https://ciu.edu.tr/en", "www.python.org", "ciu.edu.tr"),
    lower-cased, without http(s):// and www. and the final slash; None for an ordinary query."""
    text = (query or "").strip()
    match = _URL_QUERY.match(text)
    if not match:
        return None
    rest = match.group("rest").rstrip("/").lower()
    host = rest.split("/", 1)[0].split(":", 1)[0]
    looks_like_address = match.group(1) or match.group(2) or "/" in rest or host.rsplit(".", 1)[-1] in _ADDRESS_ENDINGS
    return rest if looks_like_address else None  # "node.js" stays an ordinary query


def search_address(connection, address, page=1, per_page=10, site=None, sites=None):
    """(total, [result dicts]) for a query that is a web address: the page with exactly that address first,
    then the other crawled pages whose address contains it (shortest first)."""
    pattern = "%" + address.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    with connection.cursor() as cursor:
        cursor.execute(
            _URL_PAGES_SQL,
            {
                "pattern": pattern,
                "exact": address,
                "site": site or None,
                "sites": sites,
                "limit": per_page,
                "offset": (max(page, 1) - 1) * per_page,
            },
        )
        rows = cursor.fetchall()
        if not rows:
            return 0, []
        total = rows[0][1]
        cursor.execute(
            _DETAILS_SQL,
            {
                "terms": [],
                "ids": [row[0] for row in rows],
                "lead": SNIPPET_LEAD,
                "window": SNIPPET_WINDOW,
                "shared": SHARED_IMAGE_LIMIT,
            },
        )
        details = {row[0]: row for row in cursor.fetchall()}
    results = []
    for page_id, _ in rows:
        if page_id not in details:
            continue
        _, title, url, description, page_site, image_url, part, part_start, _ = details[page_id]
        exact = url.lower().split("://", 1)[-1].removeprefix("www.").rstrip("/") == address
        results.append(
            {
                "id": page_id,
                "title": title or url,
                "url": url,
                "description": description,
                "text_part": part or "",
                "part_is_cut": part_start > 1,
                "site": page_site,
                "matched_terms": {},
                "score": 1.0 if exact else 0.0,
                "cosine": 0.0,
                "image_url": image_url,
                "match": "address",
            }
        )
    return total, results


def search_page(connection, query, page=1, per_page=10, site=None, sites=None):
    """(total, [result dicts]) for one page of results, best first. A query that is a web address finds the
    crawled pages at that address instead (search_address)."""
    address = address_of(query)
    if address:
        found = search_address(connection, address, page, per_page, site, sites)
        if found[0]:
            return found  # no page at that address: search its words
    terms = query_terms(query)
    if not terms:
        return 0, []
    with connection.cursor() as cursor:
        cursor.execute(
            _SCORES_SQL,
            {
                "terms": list(terms),
                "qtfs": list(terms.values()),
                "n_terms": len(terms),
                "site": site or None,
                "sites": sites,
            },
        )
        scored = [
            (
                page_id,
                final_score(
                    cosine,
                    title_share(terms, title),
                    emph_hits / len(terms),
                    is_navigation_page(url, title),
                    url_share(terms, url),
                ),
                cosine,
            )
            for page_id, cosine, title, emph_hits, url, found, description in cursor.fetchall()
            if matches_query(terms, found, url, title, description)
        ]
        phrases = phrases_of(query)
        if phrases and scored:  # "exact phrase": keep the pages that contain it
            cursor.execute(
                _PHRASE_SQL,
                {"ids": [row[0] for row in scored], "patterns": [_phrase_pattern(words) for words in phrases]},
            )
            keep = {row[0] for row in cursor.fetchall()}
            scored = [row for row in scored if row[0] in keep]
        scored.sort(key=lambda row: (-row[1], row[0]))
        total = len(scored)
        start = (max(page, 1) - 1) * per_page
        chosen = scored[start : start + per_page]
        if not chosen:
            return total, []

        cursor.execute(
            _DETAILS_SQL,
            {
                "terms": list(terms),
                "ids": [row[0] for row in chosen],
                "lead": SNIPPET_LEAD,
                "window": SNIPPET_WINDOW,
                "shared": SHARED_IMAGE_LIMIT,
            },
        )
        details = {row[0]: row for row in cursor.fetchall()}

    results = []
    for page_id, score, cosine in chosen:
        if page_id not in details:
            continue
        _, title, url, description, page_site, image_url, part, part_start, matched = details[page_id]
        results.append(
            {
                "id": page_id,
                "title": title or url,
                "url": url,
                "description": description,
                "text_part": part or "",
                "part_is_cut": part_start > 1,
                "site": page_site,
                "matched_terms": dict(sorted((matched or {}).items())),
                "score": float(score),
                "cosine": float(cosine),
                "image_url": image_url,
            }
        )
    return total, results
