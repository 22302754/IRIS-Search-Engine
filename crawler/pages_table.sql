-- IRIS: the pages table filled by the crawler.
-- Software Engineer #1: copy this into docs/schema.sql (the crawler also runs it, it does nothing if the table exists).
-- Contract columns: id, url, title, text, crawled_at. The others are extra information from the crawler.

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
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Safe additive upgrades for existing team tables.
ALTER TABLE pages ADD COLUMN IF NOT EXISTS content_hash  CHAR(40);
ALTER TABLE pages ADD COLUMN IF NOT EXISTS etag          TEXT;
ALTER TABLE pages ADD COLUMN IF NOT EXISTS last_modified TEXT;
ALTER TABLE pages ADD COLUMN IF NOT EXISTS updated_at    TIMESTAMPTZ;
UPDATE pages SET updated_at = crawled_at WHERE updated_at IS NULL;

CREATE INDEX IF NOT EXISTS pages_site_idx         ON pages (site);
CREATE INDEX IF NOT EXISTS pages_content_hash_idx ON pages (content_hash);
