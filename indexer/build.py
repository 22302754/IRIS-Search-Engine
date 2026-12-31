import argparse
import datetime
import io
import math
import os
import time
from collections import Counter

from dotenv import load_dotenv
from psycopg2.extras import execute_values

from preprocessing.preprocess import preprocess

_BUILD_LOCK = 7243101  # pg_advisory_lock key: one index update at a time
_BATCH_SIZE = 1000
_PAGE_FETCH_SIZE = 100


def _read_pages(
    cursor, *, updated_after=None, updated_before=None, batch_size=_PAGE_FETCH_SIZE, start_after=0, max_batches=None
):
    """Read pages in small keyset-paginated batches.

    An incremental query uses ``COALESCE(updated_at, crawled_at)`` so a newly
    crawled page with no later update is never skipped.
    """
    documents = []
    last_id = start_after
    batches = 0
    while max_batches is None or batches < max_batches:
        batches += 1
        conditions = ["id > %s"]
        parameters = [last_id]
        if updated_after is not None:
            conditions.append("COALESCE(updated_at, crawled_at) > %s")
            parameters.append(updated_after)
        if updated_before is not None:
            conditions.append("COALESCE(updated_at, crawled_at) <= %s")
            parameters.append(updated_before)
        parameters.append(batch_size)
        cursor.execute(
            "SELECT id, text, emphasis FROM pages WHERE " + " AND ".join(conditions) + " ORDER BY id LIMIT %s",
            parameters,
        )
        rows = cursor.fetchall()
        if not rows:
            return documents
        documents.extend(rows)
        last_id = rows[-1][0]
    return documents


def _emphasis_counts(documents, term_frequencies):
    """{page_id: Counter(term -> times in the emphasized text)}, only for terms that are in the page text.

    A document is (page_id, text) or (page_id, text, emphasis); emphasis is the bold, italic, underlined
    and sub-heading text the crawler kept (pages.emphasis)."""
    counts = {}
    for document in documents:
        if len(document) < 3 or not document[2]:
            continue
        page_id = document[0]
        in_text = term_frequencies.get(page_id, {})
        found = Counter(term for term in preprocess(document[2]) if term in in_text)
        if found:
            counts[page_id] = found
    return counts


def _posting_rows(term_frequencies, term_ids, emphasis):
    """(term_id, page_id, tf, emph) for every term of every page."""
    for page_id, frequencies in term_frequencies.items():
        emph = emphasis.get(page_id, {})
        for term, frequency in frequencies.items():
            yield term_ids[term], page_id, frequency, min(emph.get(term, 0), 32767)


def _prepare_index(documents):
    """Return term frequencies, document frequencies, and TF-IDF vector norms."""
    documents = list(documents)
    document_count = len(documents)
    term_frequencies = {}
    document_frequencies = Counter()

    for page_id, text, *_ in documents:
        frequencies = Counter(preprocess(text or ""))
        term_frequencies[page_id] = frequencies
        document_frequencies.update(frequencies.keys())

    norms = {}
    if document_count:
        for page_id, frequencies in term_frequencies.items():
            squared_norm = sum(
                (frequency * math.log(1 + document_count / document_frequencies[term])) ** 2
                for term, frequency in frequencies.items()
            )
            norms[page_id] = math.sqrt(squared_norm)
    else:
        norms = {}

    return term_frequencies, document_frequencies, norms


_SCHEMA_READY_SQL = """
SELECT to_regclass('pages') IS NOT NULL AND to_regclass('index_state') IS NOT NULL
   AND to_regclass('page_norms') IS NOT NULL
   AND to_regclass('postings_term_cover_emph_idx') IS NOT NULL AND to_regclass('postings_page_id_idx') IS NOT NULL
   AND to_regclass('postings_term_covering_idx') IS NULL AND to_regclass('postings_term_id_idx') IS NULL
   AND (SELECT count(*) FROM information_schema.columns WHERE table_schema = current_schema()
        AND ((table_name = 'pages' AND column_name = 'emphasis') OR (table_name = 'postings' AND column_name = 'emph'))) = 2
"""


def _ensure_schema(cursor):
    # One round trip when everything already exists (every run after the first): on Render each statement to the
    # database costs a network round trip, and the dozen checks below made "Stop indexing" wait about 2 s longer.
    cursor.execute(_SCHEMA_READY_SQL)
    if cursor.fetchone()[0]:
        return
    # December 2026: pages.emphasis (filled by the crawler) and postings.emph (filled here) for the formatting bonus.
    # ALTER needs a short exclusive lock, so it runs only when a column is really missing.
    cursor.execute("SELECT to_regclass('pages') IS NOT NULL")
    if cursor.fetchone()[0]:
        cursor.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() "
            "AND table_name = 'pages' AND column_name = 'emphasis'"
        )
        if cursor.fetchone() is None:
            cursor.execute("SET LOCAL lock_timeout = '10s'")
            cursor.execute("ALTER TABLE pages ADD COLUMN IF NOT EXISTS emphasis TEXT NOT NULL DEFAULT ''")
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS terms (
            id SERIAL PRIMARY KEY,
            term TEXT NOT NULL UNIQUE,
            doc_freq INTEGER NOT NULL
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS postings (
            term_id INTEGER NOT NULL REFERENCES terms(id) ON DELETE CASCADE,
            page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
            tf INTEGER NOT NULL,
            PRIMARY KEY (term_id, page_id)
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS page_norms (
            page_id INTEGER PRIMARY KEY REFERENCES pages(id) ON DELETE CASCADE,
            norm DOUBLE PRECISION NOT NULL
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS index_state (
            singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
            last_indexed_at TIMESTAMPTZ NOT NULL
        )
        """
    )
    cursor.execute(
        "SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() "
        "AND table_name = 'postings' AND column_name = 'emph'"
    )
    if cursor.fetchone() is None:
        cursor.execute("SET LOCAL lock_timeout = '10s'")
        cursor.execute("ALTER TABLE postings ADD COLUMN IF NOT EXISTS emph SMALLINT NOT NULL DEFAULT 0")
    # Covering index: a query word's postings (page_id, tf, emph) are read from the index alone, never from the table
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS postings_term_cover_emph_idx ON postings (term_id) INCLUDE (page_id, tf, emph)"
    )
    cursor.execute("DROP INDEX IF EXISTS postings_term_covering_idx")
    cursor.execute("DROP INDEX IF EXISTS postings_term_id_idx")
    cursor.execute("CREATE INDEX IF NOT EXISTS postings_page_id_idx ON postings (page_id)")


# TCP keep-alives stop home routers and the cloud pooler from silently dropping a long-running connection.
_CONNECT_OPTIONS = {
    "connect_timeout": 15,
    "keepalives": 1,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 5,
}
_READ_ATTEMPTS = 4


def _connect(database_url):
    import psycopg2

    return psycopg2.connect(database_url, **_CONNECT_OPTIONS)


def _fetch_pages(database_url, *, updated_after=None, updated_before=None, batch_size=200, log=print, connection=None):
    """Read pages in batches, reconnecting when the connection is dropped.

    Reading 4,000+ pages of text inside the long write transaction failed when the connection was cut;
    a dropped read connection now costs only one retried batch. A given connection (autocommit) is used first
    and left open."""
    import psycopg2

    documents, last_id, attempt = [], 0, 0
    shared = connection
    while True:
        try:
            if connection is None or connection.closed:
                connection = _connect(database_url)
                connection.autocommit = True
            with connection.cursor() as cursor:
                rows = _read_pages(
                    cursor,
                    updated_after=updated_after,
                    updated_before=updated_before,
                    batch_size=batch_size,
                    start_after=last_id,
                    max_batches=1,
                )
            attempt = 0
        except psycopg2.OperationalError as exc:
            attempt += 1
            if connection is not None and connection is not shared:
                connection.close()
            connection = None
            if attempt >= _READ_ATTEMPTS:
                raise
            log(f"Connection dropped while reading pages ({exc.__class__.__name__}); retry {attempt} ...")
            time.sleep(2 * attempt)
            continue
        if not rows:
            if connection is not None and connection is not shared:
                connection.close()
            return documents
        documents.extend(rows)
        last_id = rows[-1][0]
        if len(documents) % 1000 < batch_size:
            log(f"  read {len(documents):,} pages")


def _copy_rows(cursor, table, columns, rows, chunk=200_000):
    """Fast bulk load with PostgreSQL COPY (one round trip per 200,000 rows)."""
    buffer, count = io.StringIO(), 0
    sql = f"COPY {table} ({', '.join(columns)}) FROM STDIN"
    for row in rows:
        buffer.write("\t".join(str(value) for value in row) + "\n")
        count += 1
        if count % chunk == 0:
            buffer.seek(0)
            cursor.copy_expert(sql, buffer)
            buffer = io.StringIO()
    if buffer.tell():
        buffer.seek(0)
        cursor.copy_expert(sql, buffer)
    return count


def _insert_postings(cursor, term_frequencies, term_ids, emphasis=None):
    """Write posting rows with one COPY stream. The earlier INSERT batches of 1,000 rows cost one round trip
    each: 40,000 postings for 100 new pages were 40 round trips, about 6 s from Render to the cloud database,
    and that was most of what "Stop indexing" waited for."""
    return _copy_rows(
        cursor,
        "postings",
        ["term_id", "page_id", "tf", "emph"],
        _posting_rows(term_frequencies, term_ids, emphasis or {}),
    )


def _remove_orphaned_index_rows(cursor):
    """Remove references left behind by a page deleted outside the FK path (one round trip)."""
    cursor.execute(
        "WITH norms AS (DELETE FROM page_norms AS n WHERE NOT EXISTS "
        "(SELECT 1 FROM pages AS p WHERE p.id = n.page_id) RETURNING 1), "
        "posts AS (DELETE FROM postings AS posting WHERE NOT EXISTS "
        "(SELECT 1 FROM pages AS p WHERE p.id = posting.page_id) RETURNING 1) "
        "SELECT (SELECT COUNT(*) FROM norms), (SELECT COUNT(*) FROM posts)"
    )
    removed_norms, removed_postings = cursor.fetchone()
    return removed_norms, removed_postings


def _replace_changed_pages(cursor, documents):
    """Replace postings only for pages changed since the last checkpoint."""
    if not documents:
        return

    page_ids = [document[0] for document in documents]
    cursor.execute("DELETE FROM postings WHERE page_id = ANY(%s)", (page_ids,))
    term_frequencies, document_frequencies, _ = _prepare_index(documents)
    if not document_frequencies:
        return

    execute_values(
        cursor,
        "INSERT INTO terms (term, doc_freq) VALUES %s ON CONFLICT (term) DO NOTHING",
        [(term, 0) for term in sorted(document_frequencies)],
        page_size=_BATCH_SIZE,
    )
    cursor.execute(
        "SELECT id, term FROM terms WHERE term = ANY(%s)",
        (list(document_frequencies),),
    )
    term_ids = {term: term_id for term_id, term in cursor.fetchall()}
    _insert_postings(cursor, term_frequencies, term_ids, _emphasis_counts(documents, term_frequencies))


def _refresh_document_frequencies_and_norms(cursor):
    """Refresh global TF-IDF values after an incremental posting change (sent as one round trip)."""
    cursor.execute(
        """
        DELETE FROM terms AS t WHERE NOT EXISTS
            (SELECT 1 FROM postings AS p WHERE p.term_id = t.id);
        UPDATE terms AS t
        SET doc_freq = counts.doc_freq
        FROM (
            SELECT term_id, COUNT(*)::INTEGER AS doc_freq
            FROM postings
            GROUP BY term_id
        ) AS counts
        WHERE t.id = counts.term_id;
        TRUNCATE TABLE page_norms;
        INSERT INTO page_norms (page_id, norm)
        SELECT p.id,
               COALESCE(SQRT(SUM(POWER(
                   posting.tf * LN(1 + (SELECT COUNT(*) FROM pages)::DOUBLE PRECISION / term.doc_freq), 2
               ))), 0)
        FROM pages AS p
        LEFT JOIN postings AS posting ON posting.page_id = p.id
        LEFT JOIN terms AS term ON term.id = posting.term_id
        GROUP BY p.id;
        """
    )


def _get_last_indexed_at(cursor):
    cursor.execute("SELECT last_indexed_at FROM index_state WHERE singleton = TRUE")
    row = cursor.fetchone()
    return row[0] if row else None


def _record_build(cursor, completed_at):
    cursor.execute(
        """
        INSERT INTO index_state (singleton, last_indexed_at)
        VALUES (TRUE, %s)
        ON CONFLICT (singleton)
        DO UPDATE SET last_indexed_at = EXCLUDED.last_indexed_at
        """,
        (completed_at,),
    )


def _index_statistics(cursor):
    cursor.execute("SELECT (SELECT COUNT(*) FROM pages), (SELECT COUNT(*) FROM terms), (SELECT COUNT(*) FROM postings)")
    document_count, term_count, posting_count = cursor.fetchone()
    return {"documents": document_count, "terms": term_count, "postings": posting_count}


def build_index(database_url=None, *, force_full=False, connection=None, vacuum=True):
    """Build once, then update only pages changed since the last build.

    A checkpoint is stored in ``index_state`` only after the transaction
    completes. Document frequencies and every page norm are refreshed whenever
    changed or deleted pages alter the global TF-IDF collection statistics.

    Everything runs over one connection (``connection`` if given, left open): every new connection to the cloud
    database costs about half a second. ``vacuum=False`` leaves the statistics refresh to ``vacuum_index`` so an
    indexing job can show "Done"/"Stopped" first.
    """
    load_dotenv()
    database_url = database_url or os.environ.get("DATABASE_URL")
    if not database_url and connection is None:
        raise RuntimeError("DATABASE_URL is not configured")

    started = time.time()
    own = connection is None
    if own:
        connection = _connect(database_url)
    locked = False
    try:
        # one index update at a time: after Stop, the old job may still be indexing when a new one starts
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(%s)", (_BUILD_LOCK,))
        locked = True
        connection.autocommit = False
        # 1. short transaction: tables exist, when did this build start, when did the last one finish
        with connection, connection.cursor() as cursor:
            _ensure_schema(cursor)
            # the checkpoint is also kept before the oldest transaction still open elsewhere: a batch of pages
            # being written right now (another job's crawler) commits after this build has read the pages, with an
            # updated_at earlier than now; the next build must still read it
            cursor.execute(
                "SELECT CURRENT_TIMESTAMP, "
                "(SELECT last_indexed_at FROM index_state WHERE singleton = TRUE), "
                "(SELECT min(xact_start) FROM pg_stat_activity WHERE datname = current_database() "
                " AND pid <> pg_backend_pid() AND xact_start IS NOT NULL AND state <> 'idle')"
            )
            build_started_at, last_indexed_at, oldest_open = cursor.fetchone()
            # (a page written in that transaction has updated_at = its start, and pages newer than the checkpoint
            # are read, so the checkpoint is put just before it)
            checkpoint = (
                min(build_started_at, oldest_open - datetime.timedelta(milliseconds=1))
                if oldest_open
                else build_started_at
            )
        full = force_full or last_indexed_at is None

        # 2. read the pages to index (retried batches, outside the write transaction)
        connection.autocommit = True
        if full:
            print("Full build: reading all pages ...")
            documents = _fetch_pages(database_url, connection=connection)
        else:
            documents = _fetch_pages(
                database_url, updated_after=last_indexed_at, updated_before=build_started_at, connection=connection
            )
        if connection.closed:  # the read had to reconnect
            connection = _connect(database_url)
            own = True

        # 3. one write transaction: the index changes all at once or not at all
        connection.autocommit = False
        with connection, connection.cursor() as cursor:
            if full:
                term_frequencies, document_frequencies, norms = _prepare_index(documents)
                print(f"Writing {len(document_frequencies):,} terms ...")
                cursor.execute("TRUNCATE TABLE page_norms, terms RESTART IDENTITY CASCADE")
                term_ids = {}
                if document_frequencies:
                    inserted_terms = execute_values(
                        cursor,
                        "INSERT INTO terms (term, doc_freq) VALUES %s RETURNING id, term",
                        [(term, document_frequencies[term]) for term in sorted(document_frequencies)],
                        page_size=_BATCH_SIZE,
                        fetch=True,
                    )
                    term_ids = {term: term_id for term_id, term in inserted_terms}
                postings = _copy_rows(
                    cursor,
                    "postings",
                    ["term_id", "page_id", "tf", "emph"],
                    _posting_rows(term_frequencies, term_ids, _emphasis_counts(documents, term_frequencies)),
                )
                _copy_rows(cursor, "page_norms", ["page_id", "norm"], ((pid, repr(n)) for pid, n in norms.items()))
                result = {
                    "documents": len(documents),
                    "terms": len(document_frequencies),
                    "postings": postings,
                    "mode": "full",
                    "changed_pages": len(documents),
                }
            else:
                _remove_orphaned_index_rows(cursor)
                if documents:
                    _replace_changed_pages(cursor, documents)
                # Page deletes cascade to postings. Refresh the global statistics every incremental
                # run so deletes cannot leave stale df values or cosine norms behind.
                _refresh_document_frequencies_and_norms(cursor)
                result = _index_statistics(cursor)
                result.update({"mode": "incremental", "changed_pages": len(documents)})

            _record_build(cursor, checkpoint)  # a page read twice is simply replaced, never missed
        connection.autocommit = True
        if vacuum:
            vacuum_index(connection=connection)
    finally:
        if locked and not connection.closed:
            try:
                connection.rollback()
                connection.autocommit = True
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(%s)", (_BUILD_LOCK,))
            except Exception:
                pass
        if own:
            connection.close()
    result["seconds"] = round(time.time() - started, 1)
    return result


def vacuum_index(database_url=None, *, connection=None):
    """Fresh statistics and visibility map, so searches use fast index-only scans straight away."""
    own = connection is None
    if own:
        load_dotenv()
        connection = _connect(database_url or os.environ.get("DATABASE_URL"))
    try:
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute("VACUUM (ANALYZE) postings, terms, page_norms")
    finally:
        if own:
            connection.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build or incrementally update the IRIS index.")
    parser.add_argument(
        "--full",
        action="store_true",
        help="ignore the checkpoint and rebuild all index tables",
    )
    args = parser.parse_args(argv)
    result = build_index(force_full=args.full)
    print(
        "{mode} index: {documents} pages, {terms} terms, {postings} postings "
        "({changed_pages} changed pages) in {seconds} s.".format(**result)
    )


if __name__ == "__main__":
    main()
