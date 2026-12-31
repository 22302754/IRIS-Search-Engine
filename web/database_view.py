"""
Data for the database page (/database) and the numbers on the start page (supervisor's request, December 2026).

    from web.database_view import collection_numbers, table_overview, page_example

Every function takes an open cursor and only reads. They show how IRIS stores its information:
which tables exist, what each holds, and the rows that belong to one real page, from its text to its index.
"""

import math

# What each table is for, in the order the data flows: crawl -> pages -> index -> search
TABLES = [
    (
        "indexed_sites",
        "Indexing page",
        "One row per website added on the Indexing page: its start address and page limit, so it can be re-indexed.",
    ),
    (
        "crawl_jobs",
        "Indexing page",
        "One row per Start indexing: the address, its status, the pages saved and the live "
        "progress, with a copy of the crawl queue (JSON).",
    ),
    ("pages", "Crawler", "One row per crawled web page: its address, title, clean text, picture and crawl dates."),
    (
        "terms",
        "Indexer",
        "One row per distinct word (after pre-processing) and the number of pages that contain it (df).",
    ),
    (
        "postings",
        "Indexer",
        "The inverted index: one row per (word, page) pair, with how often the word is in the page (tf) "
        "and in its bold, italic, underlined or sub-heading text (emph).",
    ),
    ("page_norms", "Indexer", "The length of each page's TF-IDF vector, the bottom of the cosine formula."),
    ("index_state", "Indexer", "When the index was last built, so the next build only reads changed pages."),
]
LARGE_TABLES = {"postings"}  # counted from the planner's statistics: an exact count takes too long
PREVIEW_CHARS = 400
EXAMPLE_TERMS = 12


def _exists(cursor, table):
    cursor.execute("SELECT to_regclass(%s) IS NOT NULL", (table,))
    return cursor.fetchone()[0]


def _row_count(cursor, table):
    if table in LARGE_TABLES:
        cursor.execute("SELECT greatest(reltuples, 0)::bigint FROM pg_class WHERE oid = to_regclass(%s)", (table,))
        row = cursor.fetchone()
        if row and row[0]:
            return int(row[0]), True
    cursor.execute(f"SELECT count(*) FROM {table}")  # table names come from TABLES, never from a user
    return cursor.fetchone()[0], False


def table_overview(cursor):
    """[{name, owner, purpose, rows, estimated, columns: [(name, type)]}] for the tables."""
    overview = []
    for name, owner, purpose in TABLES:
        if not _exists(cursor, name):
            continue
        rows, estimated = _row_count(cursor, name)
        cursor.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = %s ORDER BY ordinal_position",
            (name,),
        )
        overview.append(
            {
                "name": name,
                "owner": owner,
                "purpose": purpose,
                "rows": rows,
                "estimated": estimated,
                "columns": cursor.fetchall(),
            }
        )
    return overview


def collection_numbers(cursor):
    """Pages, sites, words, terms, postings and the last index build, for the start page."""
    cursor.execute("SELECT count(*), count(DISTINCT site), coalesce(sum(word_count), 0) FROM pages")
    pages, sites, words = cursor.fetchone()
    cursor.execute("SELECT count(*) FROM terms")
    terms = cursor.fetchone()[0]
    postings, _ = _row_count(cursor, "postings")
    cursor.execute("SELECT last_indexed_at FROM index_state WHERE singleton")
    row = cursor.fetchone()
    return {
        "pages": pages,
        "sites": sites,
        "words": int(words),
        "terms": terms,
        "postings": postings,
        "last_indexed_at": row[0] if row else None,
    }


def default_example_id(cursor):
    """A page that shows the idea well: the IR book's page on building an inverted index, else the first page."""
    cursor.execute("SELECT id FROM pages WHERE title ILIKE %s ORDER BY id LIMIT 1", ("%inverted index%",))
    row = cursor.fetchone()
    if row is None:
        cursor.execute("SELECT min(id) FROM pages")
        row = cursor.fetchone()
    return row[0] if row else None


def page_example(cursor, page_id):
    """Everything IRIS stores about one page, table by table (None if the page does not exist)."""
    cursor.execute(
        "SELECT id, url, site, title, language, word_count, content_hash, crawled_at, updated_at, "
        "left(text, %s), length(text), left(emphasis, %s), image_url "
        "FROM pages WHERE id = %s",
        (PREVIEW_CHARS, PREVIEW_CHARS // 2, page_id),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    (
        pid,
        url,
        site,
        title,
        language,
        word_count,
        content_hash,
        crawled_at,
        updated_at,
        text_preview,
        text_length,
        emphasis_preview,
        image_url,
    ) = row
    cursor.execute("SELECT count(*) FROM pages")
    n_pages = cursor.fetchone()[0]
    cursor.execute(
        "SELECT t.id, t.term, t.doc_freq, p.tf, p.emph FROM postings AS p JOIN terms AS t ON t.id = p.term_id "
        "WHERE p.page_id = %s ORDER BY p.tf DESC, t.term LIMIT %s",
        (pid, EXAMPLE_TERMS),
    )
    terms = []
    for term_id, term, df, tf, emph in cursor.fetchall():
        idf = math.log(1 + n_pages / df) if df else 0.0
        terms.append(
            {"term_id": term_id, "term": term, "df": df, "tf": tf, "emph": emph, "idf": idf, "weight": tf * idf}
        )
    cursor.execute("SELECT count(*) FROM postings WHERE page_id = %s", (pid,))
    distinct_terms = cursor.fetchone()[0]
    cursor.execute("SELECT norm FROM page_norms WHERE page_id = %s", (pid,))
    norm_row = cursor.fetchone()
    return {
        "page": {
            "id": pid,
            "url": url,
            "site": site,
            "title": title or url,
            "language": language,
            "word_count": word_count,
            "content_hash": content_hash,
            "crawled_at": crawled_at,
            "updated_at": updated_at,
            "text_preview": text_preview or "",
            "text_length": text_length or 0,
            "emphasis_preview": emphasis_preview or "",
            "image_url": image_url,
        },
        "n_pages": n_pages,
        "terms": terms,
        "distinct_terms": distinct_terms,
        "norm": norm_row[0] if norm_row else None,
    }
