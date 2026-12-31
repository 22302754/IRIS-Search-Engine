# Deployment and Operations

Owner: Mohammed (Crawler & Infrastructure)

| Part | Where | How it is updated |
| --- | --- | --- |
| Database | Supabase, Frankfurt ([cloud-database.md](cloud-database.md)) | Weekly crawl + indexer |
| Web app (Flask) | Render, Starter plan (always on), Frankfurt; domain **iris-engine.com** through Cloudflare | Every merge into `main` is deployed automatically |
| Weekly crawl | GitHub Actions, Mondays and Thursdays 02:00 UTC | `.github/workflows/weekly-crawl.yml` |
| Backups | Before every weekly crawl, kept 30 days as a workflow artifact | `python3 -m infra.backup_db` |

## 1. Web app on Render

The repository already contains `render.yaml`, so Render reads the settings from it.

1. Sign in at render.com with GitHub.
2. **New → Blueprint**, choose the `IRIS-Search-Engine` repository, then **Apply**.
3. When asked for `DATABASE_URL`, paste the Supabase session pooler string (the same line as in `.env`, without `DATABASE_URL=`).
4. Wait for the first build (3–5 minutes). Our app: https://iris-engine.com (Render's own address
   https://iris-search-re83.onrender.com keeps working too).
5. Share the URL with the team and put it in the README.

Notes

- Since December 2026 the service runs on the Starter plan, so it no longer sleeps (on the free plan it slept after
  15 minutes without visitors and the first request then took about a minute).
- Start command: `gunicorn web.app:app --bind 0.0.0.0:$PORT --workers 2 --threads 8 --timeout 60` (threads: the result pictures are fetched by the server, see web/image_proxy.py).
- Logs: Render dashboard → `iris-search` → **Logs**.


### Custom domain: iris-engine.com

The domain was bought from Cloudflare Registrar, so its DNS is managed in the same Cloudflare account.

1. Render: **Settings → Custom Domains → Add Custom Domain**, once for `iris-engine.com` and once for
   `www.iris-engine.com`. Render shows the address to point them to (`iris-search-re83.onrender.com`).
2. Cloudflare: **DNS → Records**, two `CNAME` records, `@` and `www`, both to that address, first as
   **DNS only** (grey cloud) so Render can check the domain and issue the HTTPS certificate. Old `A` / `AAAA`
   records for `@` or `www` are removed.
3. Render: **Verify** each domain and wait for *Certificate Issued*.
4. Cloudflare: **SSL/TLS → Full (strict)**, then switch both records to **Proxied** (orange cloud), so visitors go
   through Cloudflare (protection, cached static files).
5. A computer that tried the domain before it worked may keep "not found" for a while: change its DNS to
   `1.1.1.1` / `8.8.8.8` and flush the cache (macOS: `sudo dscacheutil -flushcache; sudo killall -HUP mDNSResponder`).

## 2. Weekly crawl on GitHub Actions

1. GitHub repository → **Settings → Secrets and variables → Actions → New repository secret**.
2. Name `DATABASE_URL`, value = the Supabase session pooler string. Save.
3. **Actions → Weekly crawl → Run workflow** to test it once by hand (about 25 minutes).

Each run backs up the database, crawls (new pages are added, changed pages updated, and old pages that became copies, stubs or 404 are removed), writes the
crawl report, runs the indexer when `indexer/build.py` exists, and runs the data-quality check. The reports and
the backup are attached to the run for 30 days (**Actions → the run → Artifacts**). The run also keeps the free
Supabase project awake.

## 3. Backups

```bash
python3 -m infra.backup_db                         # -> backups/2026-10-21_2030/ (gzipped CSV + schema + manifest)
python3 -m infra.restore_db backups/2026-10-21_2030 --target-url postgresql://USER@localhost:5432/iris_restore
```

The restore refuses to write into non-empty tables or into the database the backup came from unless `--force`
is given, and it checks the row counts against the backup before committing.

## 4. Checks

```bash
python3 -m infra.check_quality                     # -> docs/data-quality.md
python3 -m infra.smoke_test --base-url https://iris-engine.com --out docs/smoke-test.md
```

The smoke test sends the 20 test queries (from `docs/test-queries.md` when it exists) and reports the response
time of each against the 1-second target (NFR-1).
