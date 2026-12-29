-- IRIS search-engine schema.
-- The crawler creates and maintains pages; the indexer maintains all other tables.

CREATE TABLE IF NOT EXISTS pages (
    id            SERIAL PRIMARY KEY,
    url           TEXT        NOT NULL UNIQUE,
    site          VARCHAR(50),
    title         TEXT,
    description   TEXT,
    language      VARCHAR(10),
    text          TEXT        NOT NULL,
    word_count    INTEGER,
    content_hash  CHAR(40),
    etag          TEXT,
    last_modified TEXT,
    crawled_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ,
    emphasis      TEXT        NOT NULL DEFAULT '',  -- text the page writes in bold, italic, underline or sub-headings
    image_url     TEXT                               -- picture shown next to the result (NULL: not checked yet, '': none)
);

CREATE INDEX IF NOT EXISTS pages_site_idx         ON pages (site);
CREATE INDEX IF NOT EXISTS pages_content_hash_idx ON pages (content_hash);
CREATE INDEX IF NOT EXISTS pages_updated_at_idx   ON pages (updated_at);
CREATE INDEX IF NOT EXISTS pages_image_url_idx    ON pages (image_url);

CREATE TABLE IF NOT EXISTS terms (
    id       SERIAL PRIMARY KEY,
    term     TEXT    NOT NULL UNIQUE,
    doc_freq INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS postings (
    term_id INTEGER NOT NULL REFERENCES terms(id) ON DELETE CASCADE,
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    tf      INTEGER NOT NULL,
    emph    SMALLINT NOT NULL DEFAULT 0,   -- how often the term is in the page's emphasized text
    PRIMARY KEY (term_id, page_id)
);

-- covering index: the ranker reads (page_id, tf, emph) for a term from the index alone
CREATE INDEX IF NOT EXISTS postings_term_cover_emph_idx ON postings (term_id) INCLUDE (page_id, tf, emph);
CREATE INDEX IF NOT EXISTS postings_page_id_idx ON postings (page_id);

CREATE TABLE IF NOT EXISTS page_norms (
    page_id INTEGER PRIMARY KEY REFERENCES pages(id) ON DELETE CASCADE,
    norm    DOUBLE PRECISION NOT NULL
);

-- A single checkpoint lets the indexer process only changed pages on later runs.
CREATE TABLE IF NOT EXISTS index_state (
    singleton       BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    last_indexed_at TIMESTAMPTZ NOT NULL
);

-- Indexing page (crawler/jobs.py): the websites given by users, which browser added each one, and the indexing
-- jobs with their live progress
CREATE TABLE IF NOT EXISTS indexed_sites (
    site            TEXT PRIMARY KEY,
    start_url       TEXT NOT NULL,
    max_pages       INTEGER NOT NULL,
    added_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_indexed_at TIMESTAMPTZ,
    icon_url        TEXT            -- the website's icon, shown next to a result without a picture
);
CREATE TABLE IF NOT EXISTS crawl_jobs (
    id              SERIAL PRIMARY KEY,
    url             TEXT NOT NULL,
    site            TEXT NOT NULL,
    max_pages       INTEGER NOT NULL,
    status          TEXT NOT NULL DEFAULT 'queued',
    stop_requested  BOOLEAN NOT NULL DEFAULT false,
    pages_saved     INTEGER NOT NULL DEFAULT 0,
    progress        JSONB NOT NULL DEFAULT '{}'::jsonb,
    error           TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at      TIMESTAMPTZ,
    finished_at     TIMESTAMPTZ,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    owner           TEXT                     -- the browser that started it (NULL: the weekly re-index)
);
-- which browser added which website: each visitor sees and searches only the websites they indexed
-- (a website nobody owns, e.g. pages loaded by a script, is visible to everyone)
CREATE TABLE IF NOT EXISTS site_owners (
    owner    TEXT NOT NULL,
    site     TEXT NOT NULL,
    added_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (owner, site)
);
CREATE INDEX IF NOT EXISTS site_owners_site_idx ON site_owners (site);
-- at most one active job, enforced by the database itself
CREATE UNIQUE INDEX IF NOT EXISTS crawl_jobs_one_active ON crawl_jobs ((true))
    WHERE status IN ('queued', 'crawling', 'indexing');

-- Words of each indexed website, for suggestions while typing (filled by an indexing job, ranker/suggest.py)
CREATE TABLE IF NOT EXISTS site_words (
    site  TEXT NOT NULL,
    word  TEXT NOT NULL,
    pages INTEGER NOT NULL,
    PRIMARY KEY (site, word)
);
CREATE INDEX IF NOT EXISTS site_words_word_idx ON site_words (word text_pattern_ops);
ALTER TABLE site_words ENABLE ROW LEVEL SECURITY;
