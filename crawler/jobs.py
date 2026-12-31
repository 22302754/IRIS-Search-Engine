"""
IRIS - indexing jobs: the user gives a web address on the Indexing page, IRIS crawls and indexes it.

Tables (created when first needed):
    crawl_jobs     one row per "Start indexing": address, page limit, status, live progress and the crawl queue
    indexed_sites  one row per website that was indexed: its start address and page limit (for re-indexing)

Status of a job:  queued -> crawling -> indexing -> done
                                    \\-> (Stop indexing) -> indexing -> stopped
                  failed       something went wrong (error says what)
                  interrupted  the job stopped sending progress (the server restarted or went to sleep)

Each browser has its own anonymous id (cookie iris_owner): it sees only its own jobs and websites, and searches only
the websites it indexed (site_owners), like the search history. Only one job runs at a time on the server. The web app starts the job as a separate process
(python -m crawler.index_job <id>), so the page answers at once and the crawl keeps running.
"""

import ipaddress
import json
import socket
from urllib.parse import urlsplit, urlunsplit

NO_LIMIT = 0  # max_pages 0: no page limit, the crawl runs until the website ends or Stop is pressed
CRAWL_WORKERS = 32  # downloads at the same time (a pool of parallel workers), see crawler.index_job
MAX_DEPTH = 3
STALE_SECONDS = 120  # an active job that sent no progress for this long is "interrupted"
ACTIVE = ("queued", "crawling", "indexing")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS indexed_sites (
    site            TEXT PRIMARY KEY,
    start_url       TEXT NOT NULL,
    max_pages       INTEGER NOT NULL,
    added_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_indexed_at TIMESTAMPTZ,
    icon_url        TEXT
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
"""


class JobError(Exception):
    """A request the Indexing page shows back to the user (bad address, a job already running ...)."""


class JobConflict(JobError):
    """Another indexing job is running (one at a time on the server)."""


_TABLES_READY = set()  # databases already checked in this process (searches call this every time)


def ensure_tables(cursor):
    key = cursor.connection.dsn
    if key in _TABLES_READY:
        return
    cursor.execute("SELECT to_regclass('crawl_jobs'), to_regclass('indexed_sites'), to_regclass('site_owners')")
    if None in cursor.fetchone():
        cursor.execute(SCHEMA_SQL)
    cursor.execute(
        "SELECT table_name || '.' || column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND ((table_name = 'crawl_jobs' AND column_name = 'owner') "
        "OR (table_name = 'indexed_sites' AND column_name = 'icon_url'))"
    )
    found = {row[0] for row in cursor.fetchall()}
    if "crawl_jobs.owner" not in found:  # a crawl_jobs table made before owners existed
        cursor.execute("ALTER TABLE crawl_jobs ADD COLUMN IF NOT EXISTS owner TEXT")
    if "indexed_sites.icon_url" not in found:  # December 2026: the website's icon for results
        cursor.execute("ALTER TABLE indexed_sites ADD COLUMN IF NOT EXISTS icon_url TEXT")
    _TABLES_READY.add(key)


def visible_sites(cursor, owner):
    """The websites this browser may see: the ones it indexed, and the ones nobody owns."""
    ensure_tables(cursor)
    cursor.execute(
        "SELECT site FROM site_owners WHERE owner = %s "
        "UNION SELECT DISTINCT p.site FROM pages AS p "
        "WHERE NOT EXISTS (SELECT 1 FROM site_owners AS o WHERE o.site = p.site) "
        "UNION SELECT s.site FROM indexed_sites AS s "
        "WHERE NOT EXISTS (SELECT 1 FROM site_owners AS o WHERE o.site = s.site)",
        (owner,),
    )
    return sorted(row[0] for row in cursor.fetchall() if row[0])


# --------------------------------------------------------------------------- addresses
def never_indexed(host):
    """True for hosts in sites.json "never_index" (and their sub-domains): systems behind a login, e.g. CIU SIS."""
    from pathlib import Path

    config = json.loads((Path(__file__).parent / "sites.json").read_text(encoding="utf-8"))
    host = (host or "").lower().rstrip(".")
    return any(host == blocked or host.endswith("." + blocked) for blocked in config.get("never_index", []))


def site_name(url):
    """The name a website gets in IRIS: its host without "www." (and with the port if not 80/443)."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if parts.port and parts.port not in (80, 443):
        host = f"{host}:{parts.port}"
    return host


def _is_public(host):
    """True when every address the host name resolves to is a public internet address."""
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError):
        raise JobError(f"The website {host} could not be found. Check the address.")
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split("%")[0])
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_reserved
            or address.is_multicast
            or address.is_unspecified
        ):
            return False
    return True


def normalize_url(raw, allow_private=False):
    """A clean http(s) address to start from, or JobError with a message for the user.
    Addresses inside a private network (localhost, 10.x, 192.168.x ...) are refused, so the public
    Indexing page cannot be used to reach the server's own network."""
    text = (raw or "").strip()
    if not text:
        raise JobError("Type the address of a website, for example https://example.com")
    if len(text) > 500:
        raise JobError("This address is too long.")
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname or "." not in parts.hostname and not allow_private:
        raise JobError("This is not a website address. Example: https://example.com")
    if parts.username or parts.password:
        raise JobError("Addresses with a user name or password are not allowed.")
    if parts.port and parts.port not in (80, 443) and not allow_private:
        raise JobError("Only normal web addresses (port 80 or 443) can be indexed.")
    if never_indexed(parts.hostname):
        raise JobError(
            "This website is a student system behind a login (personal data), so IRIS never crawls it. "
            "It can only be linked."
        )
    if not allow_private and not _is_public(parts.hostname):
        raise JobError("This address points inside a private network, so it cannot be indexed.")
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path or "/", parts.query, ""))


def page_limit(value=None):
    """Pages to crawl. The Indexing page has no limit any more (supervisor, December): the user presses Stop."""
    try:
        value = int(value)
    except (TypeError, ValueError):
        return NO_LIMIT
    return max(value, NO_LIMIT)


# --------------------------------------------------------------------------- jobs
def mark_stale_jobs(cursor):
    """Active jobs that stopped sending progress (the process died) become 'interrupted'."""
    cursor.execute(
        "UPDATE crawl_jobs SET status = 'interrupted', finished_at = now(), "
        "error = 'The job stopped sending progress (the server restarted or went to sleep).' "
        "WHERE status IN ('queued', 'crawling', 'indexing') "
        "AND updated_at < now() - make_interval(secs => %s)",
        (STALE_SECONDS,),
    )


def create_job(cursor, url, max_pages, owner=None):
    """A new queued job (id). JobError if another job is still running."""
    import psycopg2

    ensure_tables(cursor)
    mark_stale_jobs(cursor)
    try:  # the connection is in autocommit mode, so a refused INSERT leaves nothing behind
        cursor.execute(
            "INSERT INTO crawl_jobs (url, site, max_pages, owner) VALUES (%s, %s, %s, %s) RETURNING id",
            (url, site_name(url), max_pages, owner),
        )
    except psycopg2.errors.UniqueViolation:
        cursor.execute(
            "SELECT owner IS NOT DISTINCT FROM %s FROM crawl_jobs "
            "WHERE status IN ('queued', 'crawling', 'indexing') LIMIT 1",
            (owner,),
        )
        row = cursor.fetchone()
        if row is not None and not row[0]:
            raise JobConflict(
                "Someone else is indexing a website on IRIS right now (one at a time). Try again in a minute."
            )
        raise JobConflict("IRIS is already indexing a website. Wait for it to finish, or press Stop indexing.")
    return cursor.fetchone()[0]


def request_stop(cursor, owner=None):
    """Stop the running job. It is "stopped" at once: its clock stops (finished_at) and a new indexing can start
    straight away. The crawl closes within half a second, and the pages it saved are still added to the index by
    the job's process in the background (indexer.build serializes index updates with a lock). True if a job was
    running."""
    ensure_tables(cursor)
    cursor.execute(
        "UPDATE crawl_jobs SET stop_requested = true, "
        "status = CASE WHEN status = 'queued' THEN status ELSE 'stopped' END, "  # queued: closes at once
        "finished_at = coalesce(finished_at, now()) "
        "WHERE status IN ('queued', 'crawling', 'indexing') AND owner IS NOT DISTINCT FROM %s",
        (owner,),
    )
    return cursor.rowcount > 0


def update_job(cursor, job_id, **fields):
    """Write some columns of a job (progress is stored as JSON) and refresh updated_at."""
    if "progress" in fields:
        fields["progress"] = json.dumps(fields["progress"])
    sets = ", ".join(f"{name} = %s" for name in fields)
    cursor.execute(
        f"UPDATE crawl_jobs SET {sets}{', ' if sets else ''}updated_at = now() WHERE id = %s RETURNING stop_requested",
        [*fields.values(), job_id],
    )
    row = cursor.fetchone()
    return bool(row and row[0])


def set_site_icon(cursor, site, icon):
    """Remember the website's icon (None: keep the one found before)."""
    ensure_tables(cursor)
    if icon:
        cursor.execute("UPDATE indexed_sites SET icon_url = %s WHERE site = %s", (icon[:1000], site))


def site_icons(cursor):
    """site -> icon URL of every indexed website that has one."""
    ensure_tables(cursor)
    cursor.execute("SELECT site, icon_url FROM indexed_sites WHERE icon_url IS NOT NULL")
    return dict(cursor.fetchall())


def finish_site(cursor, site, url, max_pages, owner=None):
    if owner:
        cursor.execute("INSERT INTO site_owners (owner, site) VALUES (%s, %s) ON CONFLICT DO NOTHING", (owner, site))
    cursor.execute(
        "INSERT INTO indexed_sites (site, start_url, max_pages, last_indexed_at) VALUES (%s, %s, %s, now()) "
        "ON CONFLICT (site) DO UPDATE SET start_url = EXCLUDED.start_url, max_pages = EXCLUDED.max_pages, "
        "last_indexed_at = now()",
        (site, url, max_pages),
    )


def _job_row(cursor, where, args=()):
    cursor.execute(
        "SELECT id, url, site, max_pages, status, stop_requested, pages_saved, progress, error, "
        "created_at, started_at, finished_at, updated_at, owner, now() FROM crawl_jobs " + where,
        args,
    )
    row = cursor.fetchone()
    if row is None:
        return None
    keys = (
        "id",
        "url",
        "site",
        "max_pages",
        "status",
        "stop_requested",
        "pages_saved",
        "progress",
        "error",
        "created_at",
        "started_at",
        "finished_at",
        "updated_at",
        "owner",
    )
    job = dict(zip(keys, row[:-1]))
    if isinstance(job["progress"], str):
        job["progress"] = json.loads(job["progress"] or "{}")
    end = job["finished_at"] or row[-1]
    job["seconds"] = int((end - job["started_at"]).total_seconds()) if job["started_at"] else 0
    for key in ("created_at", "started_at", "finished_at", "updated_at"):
        job[key] = job[key].isoformat() if job[key] else None
    job["active"] = job["status"] in ACTIVE
    return job


def get_job(cursor, job_id):
    return _job_row(cursor, "WHERE id = %s", (job_id,))


def latest_job(cursor, owner=None):
    return _job_row(cursor, "WHERE owner IS NOT DISTINCT FROM %s ORDER BY id DESC LIMIT 1", (owner,))


def list_sites(cursor, owner=None):
    """The websites this browser sees (visible_sites): name, start address, page limit, pages now, last indexed."""
    sites = visible_sites(cursor, owner)
    cursor.execute(
        "SELECT v.site, s.start_url, s.max_pages, coalesce(p.pages, 0), s.last_indexed_at "
        "FROM unnest(%s::text[]) AS v(site) LEFT JOIN indexed_sites AS s ON s.site = v.site "
        "LEFT JOIN (SELECT site, count(*) AS pages FROM pages GROUP BY site) AS p ON p.site = v.site "
        "ORDER BY s.last_indexed_at DESC NULLS LAST, 1",
        (sites,),
    )
    return [
        {
            "site": site,
            "start_url": url,
            "max_pages": limit,
            "pages": pages,
            "last_indexed_at": last.isoformat() if last else None,
        }
        for site, url, limit, pages, last in cursor.fetchall()
    ]


def status(cursor, owner=None):
    """Everything the Indexing page shows to this browser: its latest job and its websites."""
    ensure_tables(cursor)
    mark_stale_jobs(cursor)
    job = latest_job(cursor, owner)
    if job is not None:
        job.pop("owner", None)
    return {"job": job, "sites": list_sites(cursor, owner), "workers": CRAWL_WORKERS}


def site_settings(cursor, site, owner=None):
    if site not in visible_sites(cursor, owner):
        raise JobError(f"{site} is not in your list of indexed websites.")
    cursor.execute("SELECT start_url, max_pages FROM indexed_sites WHERE site = %s", (site,))
    row = cursor.fetchone()
    if row is None:
        raise JobError(f"{site} is not in the list of indexed websites.")
    return row


def delete_site(cursor, site, owner=None):
    """Remove a website from this browser's list. When nobody else has it, its pages (their index rows follow in
    the next index build), its settings and its jobs are deleted too, so no old crawl or queue is shown."""
    ensure_tables(cursor)
    if site not in visible_sites(cursor, owner):
        raise JobError(f"{site} is not in your list of indexed websites.")
    cursor.execute("SELECT 1 FROM crawl_jobs WHERE site = %s AND status IN ('queued', 'crawling', 'indexing')", (site,))
    if cursor.fetchone():
        raise JobError(f"{site} is being indexed right now. Stop it first.")
    cursor.execute("DELETE FROM site_owners WHERE owner = %s AND site = %s", (owner, site))
    cursor.execute("DELETE FROM crawl_jobs WHERE site = %s AND owner IS NOT DISTINCT FROM %s", (site, owner))
    cursor.execute("SELECT 1 FROM site_owners WHERE site = %s", (site,))
    if cursor.fetchone():  # another browser still has this website: keep its pages
        return 0
    cursor.execute("DELETE FROM pages WHERE site = %s", (site,))
    removed = cursor.rowcount
    cursor.execute("DELETE FROM indexed_sites WHERE site = %s", (site,))
    cursor.execute("DELETE FROM crawl_jobs WHERE site = %s", (site,))  # its crawl and queue go too
    cursor.execute("SELECT to_regclass('site_words') IS NOT NULL")
    if cursor.fetchone()[0]:  # and its words for suggestions while typing
        cursor.execute("DELETE FROM site_words WHERE site = %s", (site,))
    return removed
