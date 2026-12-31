# IRIS – Intelligent Information Retrieval System

**Intelligent Information Retrieval System with Web Crawling and Ranking Algorithms** – a small but complete
search engine built as our ENGI 401/402 capstone project at Cyprus International University, Faculty of Engineering.

You give IRIS the address of a website. It **crawls** the website (robots.txt obeyed, 32 pages downloaded at the same time) while
you watch its crawl queue live, **indexes** the text into an inverted index, and then lets you **search** it, ranking
the results with TF-IDF and cosine similarity and showing why each result is where it is. A chat assistant answers
questions with sentences from the indexed pages.

**Live website: https://iris-engine.com**

Supervisor: **Asst. Prof. Dr. Tolga Yırtıcı** · Term: 2026/2027 Fall

## Team

| Member | Department | Role | Modules |
| --- | --- | --- | --- |
| Mohammed Nouri | Computer Engineering | Team leader · Crawler & Infrastructure | `crawler/`, `infra/`, Indexing page, database, hosting, GitHub Actions |
| Yazen Alhuri | Artificial Intelligence Engineering | AI Engineer · Pre-processing & Ranking | `preprocessing/`, `ranker/`, evaluation |
| Hani Abu Kwaik | Software Engineering | Software Engineer #1 · Indexer & API | `indexer/`, `/search` API, index lookup |
| Elpi Kipoyi Ndonganani | Software Engineering | Software Engineer #2 · Interface, Testing & Scrum | `web/` pages, tests, meeting notes |

## How it works

```mermaid
flowchart LR
    U[address typed on the Indexing page] --> J[(crawl_jobs · indexed_sites)]
    J --> C[crawler<br/>Scrapy, robots.txt, 32 parallel workers<br/>crawl queue shown live]
    W[that website] --> C
    C --> P[(pages)]
    P --> I[indexer<br/>full or incremental]
    I --> T[(terms · postings · page_norms)]
    T --> R[ranker<br/>TF-IDF + cosine + bonuses]
    R --> A[results · /search API]
    R --> Q[Ask IRIS<br/>best sentences]
    PP[preprocess<br/>tokens · stop words · stemming] -.-> I
    PP -.-> R
```

1. **Index.** The database starts empty – no websites, no university data. On the Indexing page a user types an
   address and presses Start indexing; there is no page limit: the crawl runs until the website has no new links or
   the user presses Stop indexing. The web app starts `python -m crawler.index_job` as a separate process: a pool of
   32 parallel workers downloads pages from that address (same host, under the same folder), keeps only the main
   text of each page (no menus, no duplicates) and saves it in `pages`. When the crawl ends, the index is built from
   the saved pages (`indexer.build`), and only then can they be searched. The Indexing page shows these four stages
   live – Crawl, Clean & save, Build the index, Ready to search – and explains each one.
2. **Search.** A query goes through the same pre-processing as the pages, is matched against the inverted index and
   ranked (formula below). Every result has a *How was this ranked?* page with every number behind its score.

The names, table columns and JSON formats that connect the modules are fixed in
**[docs/contracts.md](docs/contracts.md)**; all tables are in **[docs/schema.sql](docs/schema.sql)**.

## Pages of the website

| Page | What it shows |
| --- | --- |
| Welcome (`/`) | **Index with IRIS** (Start indexing) above **Search with IRIS** (Start searching) |
| [Indexing](https://iris-engine.com/indexing) (`/indexing`) | Type a website's address and press **Start indexing** (no page limit). The four stages of indexing, live. Live progress: pages in the queue, downloaded, saved, duplicate links skipped, pages blocked by robots.txt, errors. The **crawl queue** as one list: every link keeps its number from when it entered the queue, and its status changes in place — waiting → downloading → saved, skipped (with the reason: robots.txt, copy of another page, stopped …) or error (404, time-out) — with a count for each status. Links are taken breadth-first, then first-in-first-out. **Stop indexing** stops at once (a new indexing can start straight away); the pages saved until then are added to the index in the background. The indexed websites can be searched, re-indexed or deleted (deleting also removes their crawl from the page) |
| Search (`/search-engine`) | A simple start page like Google: the IRIS search box with recent searches and suggestions while typing — page titles first, then the last word completed from the words on your indexed pages (`french pr` → `french press`) |
| Results (`/results`) | Up to 10 results per page with the query words in bold, and a picture when the page has one — otherwise the website's own icon (read from the page's `apple-touch-icon` / `icon` while crawling, else `/favicon.ico`). Pictures are served from IRIS's own address (`/img/<id>`, `/icon/<id>`): the server fetches each one once from the website, shrinks it to the size it is shown at (a WebP of a few KB instead of a Wikipedia original of several MB, so it appears at once; Cloudflare keeps a copy) and keeps it in memory, so the browser never connects to another website (no "allow local network access" question on networks where a crawled website has a local address) |
| *How was this ranked?* (`/explain`) | TF, DF, IDF, cosine similarity and every bonus behind one result's score |
| [Search history](https://iris-engine.com/history) | Every search made in this browser; click one to see its results again. Kept only in the browser |
| [How results are sorted](https://iris-engine.com/how-it-works) | Crawl → index → rank, the score formula, and *Look up a page in the index*: enter an address and see step by step whether IRIS has indexed it |
| [How we store information](https://iris-engine.com/database) | The database tables and one real page, table by table, from its text to its postings |
| **Ask IRIS** (floating button, bottom right of every page) | A chat assistant: ask a question in plain words, get the best sentences from the websites you indexed (only yours; on one website's search page, only that website), with a link to each page. Its greeting names your websites; with none indexed it points to the Indexing page. The conversation stays open while you move between pages |

## Searching

**Score** = cosine similarity (TF-IDF, with idf = ln(1 + N / df), so a word found on every page still counts) + 0.1 × query words in the title + 0.05 × query words the page writes in bold,
italic, underline or a sub-heading + 0.05 × query words in the page's web address; × 0.5 for navigation pages
(tables of contents, release notes, documentation front pages).

- **Every word, anywhere.** Only pages that contain every query word are shown; a word counts in the page's text,
  title, description or web address (`flask installation` finds `flask.palletsprojects.com/…/installation/`).
- **Exact phrase.** Words in quotes must appear word for word: `"inverted index" compression`.
- **Did you mean?** When a search finds fewer than 3 pages, IRIS looks for a spelling mistake and offers words that
  really are in the index (`invertd indx` → *inverted index*), using the edit distance between the typed word and
  the index terms ([ranker/spelling.py](ranker/spelling.py)).
- **Web addresses.** Typing an address (`example.com/docs`) shows the indexed pages at that address, the exact one first.
- **One website or all.** With two or more indexed websites, *Search* next to a website searches only that one,
  and *search all indexed websites* goes back to all of them.
- **Speed.** One search takes two database round trips (covering index on postings); on the public website all 20
  test queries were answered in under 1 second, median 189 ms.

## Indexing in detail

- **Speed.** The crawl uses a pool of 32 parallel workers (Scrapy's concurrent downloads, with a thread pool of the
  same size for DNS look-ups); pages are written to the database in batches of 25 (one round trip instead of two
  per page); and every word is stemmed once and then remembered (the pure-Python Porter stemmer was 70 % of the
  indexing time). A 300-page test website with 2,500 words per page and 0.25 s per page is crawled and indexed in
  about 8 seconds (35 s before the stemming cache, over 5 minutes at one page per second); after **Stop indexing**
  the job is finished in about 1 second.
- **No waiting for the database.** On Render every query is a round trip to the cloud database. Page batches and
  progress updates are written by background threads (a `ThreadPoolExecutor` each), so the parallel downloads
  never wait for a query; after the crawl, the index update uses one connection, sends postings with one `COPY`
  stream and merges the statistics queries into single round trips, and the `VACUUM ANALYZE` runs after the job
  already shows Done/Stopped. With a simulated 150 ms round trip, Stop finished in about 7 s with 150 pages instead
  of 11.5 s with 8 pages, and the crawl saved about 20 times more pages in the same time.
- Every half second the job writes its progress and a copy of the crawl queue to its `crawl_jobs` row; the page
  reads it every second. [crawler/queue_view.py](crawler/queue_view.py) watches Scrapy's scheduler: each link that
  enters the queue, is refused as a duplicate, or is taken out to be downloaded; the spider then reports how each
  download ended (saved, skipped and why, or error), so the page can show each link's whole journey in one list.
- **Stop indexing** stops at once: the job shows *Stopped*, its clock stops and a new indexing can start straight
  away. The job's process closes the crawl within half a second and adds the pages it saved to the index in the
  background (on Render, 336 pages took about 17 s; the page shows it and the pages appear in search when it is
  done). Index updates run one at a time (a PostgreSQL advisory lock), `pages.updated_at` is the database's time
  of the write, and the incremental checkpoint is kept before any transaction still open, so a page written by
  another job during an update is picked up by the next one, never missed.
- **Each computer has its own websites**, like its search history: a browser gets an anonymous random id (cookie
  `iris_owner`, no personal data), sees only its own indexing jobs and websites, and searches, gets suggestions
  and assistant answers only from the websites it indexed (`site_owners`). Deleting removes a website from this
  browser; its pages are deleted when no other browser has it.
- Only one job runs at a time on the server (the database enforces it); another visitor is told to try again in a
  minute. Addresses inside private networks and student systems behind a login (SIS, Moodle) are refused.
- A start page that is only a menu (for example Wikipedia's Main Page) is not saved, but its links are followed; a
  start address that redirects (example.com → www.example.com) is crawled where it moved.
- Re-indexing is incremental: unchanged pages are only checked, changed pages are rewritten, pages that disappeared
  are removed. Twice a week GitHub Actions re-indexes every added website (`python -m crawler.reindex_sites`) and
  backs up the database first.
- The 4,703 pages of the ten fixed websites used until December (and for the evaluation) are kept in the database
  schema `archive_2026_12`.

## Ask IRIS – the assistant

The assistant answers with sentences copied from the indexed pages, so it never makes anything up, and it uses no
outside AI service. The question goes through the same pre-processing as the index; the pages that contain most of
its words are ranked with the normal score; the five best pages are cut into sentences; each sentence is scored by
the share of the question's IDF weight it contains, plus a little for a better page and for a definition
("The inverted index is …" for *What is an inverted index?*). The best three sentences are shown, at most two from
one page ([ranker/answer.py](ranker/answer.py)).

## Evaluation

The top results of the 20 test queries ([docs/test-queries.md](docs/test-queries.md)) were judged for relevance on
the ten fixed websites. Ranking navigation pages lower raised Precision@5 from 0.570 to 0.600
([evaluation section](docs/report/evaluation-section.md)). `python3 -m ranker.replay_judgments` replays any ranking
change on the judged results.

## Status

| Module | Owner | Status |
| --- | --- | --- |
| Crawler – cleaning, duplicates, incremental re-crawl, pictures, bold / italic / underline words | Mohammed | ✅ |
| Indexing page – index any website from its address, live crawl queue, Stop indexing, re-index, delete | Mohammed | ✅ |
| Shared database (Supabase PostgreSQL, Frankfurt), backups, data-quality check, weekly re-index | Mohammed | ✅ ([deployment](docs/operations/deployment.md)) |
| Public website (Render, domain iris-engine.com through Cloudflare) | Mohammed | ✅ [iris-engine.com](https://iris-engine.com) |
| `preprocess(text)` – tokens, stop words, Porter stemming, Turkish-letter folding | Yazen | ✅ |
| Ranking – TF-IDF + cosine, title / formatting / address bonuses, navigation pages lower | Yazen | ✅ |
| Evaluation – judging sheets, judge agreement (Cohen's kappa), replay tool | Yazen, Hani | ✅ ([evaluation](docs/report/evaluation-section.md)) |
| Indexer `python3 -m indexer.build` – full and incremental | Hani | ✅ ([search index](docs/search-index.md)) |
| `GET /search` JSON API, *Look up a page in the index* | Hani | ✅ |
| Search and results pages, history, suggestions, *How was this ranked?*, explanation pages | Elpi, Team | ✅ |
| Ask IRIS assistant, Did you mean, exact-phrase search | Team | ✅ |
| Tests on every pull request (GitHub Actions) | Elpi | ✅ 310 tests ([testing](docs/report/testing-section.md)) |

## Roadmap

| Week | Dates | Goal | State |
| --- | --- | --- | --- |
| 1 | 5–11 Oct | Repository, roles, seed sites, robots.txt check, test spider | ✅ |
| 2 | 12–18 Oct | Full crawler and storage; module contracts; search page | ✅ |
| 3 | 19–25 Oct | Incremental re-crawl, shared cloud database | ✅ |
| 4 | 26 Oct – 1 Nov | **First end-to-end search** – pre-processing, index, ranking, API, tests, weekly crawl | ✅ |
| – | 2–20 Nov | Midterm examinations | ⏸ |
| 5 | 23–29 Nov | Public website, crawl twice a week, relevance judging, first draft of the final report | ✅ |
| 6 | 30 Nov – 6 Dec | **Supervisor's requests**: Google-like start page, search history, suggestions, ranking and storage pages, formatting bonus, pictures | ✅ |
| – | 7–16 Dec | **Supervisor's requests**: Indexing page (address → crawl → index, live crawl queue, Stop), empty database; Ask IRIS, search everywhere, Did you mean, exact phrase | ✅ |
| – | Next | Final report and presentation | ⏳ |

## Repository structure

```
IRIS-Search-Engine/
├── crawler/            Scrapy crawler: cleaning, duplicates, storage; indexing jobs (jobs.py, index_job.py),
│                       live crawl queue (queue_view.py), weekly re-index (reindex_sites.py)
├── preprocessing/      preprocess(text): tokens, stop words, stemming
├── indexer/            inverted index builder (terms, postings, page_norms), full or incremental
├── ranker/             ranking, search, ranking details, assistant (answer.py), spelling, evaluation tools
├── web/                Flask app: welcome, indexing, search, results, history, explanation pages, assistant, APIs
├── infra/              backup, restore, data-quality check, smoke test
├── tests/              310 pytest tests
├── docs/               documentation (index: docs/README.md)
│   ├── report/         the report sections: crawler, infrastructure, indexing, ranking, evaluation, testing, interface
│   ├── project/        requirements, supervisor's requests, meeting notes, demo script, seed websites
│   ├── operations/     hosting and domain, shared database, weekly re-index, backups
│   ├── weekly/         weekly submission notes
│   └── (top level)     module contracts, schema.sql, search index, test queries and judging sheets,
│                       crawl / data-quality / smoke-test reports (paths the tools read and write)
├── .github/workflows/  tests on every pull request · twice-weekly re-index
├── render.yaml         hosting settings for Render
├── ruff.toml           code style settings
└── requirements.txt
```

## Getting started

```bash
git clone https://github.com/22302754/IRIS-Search-Engine.git
cd IRIS-Search-Engine
python3 -m pip install -r requirements.txt
python3 -m pytest
```

Put the shared database connection (sent to you privately by Mohammed) in a `.env` file in the repository root.
Never commit it and never post it in the group.

```
DATABASE_URL=postgresql://...
```

## Commands

| Command | What it does |
| --- | --- |
| `python3 -m flask --app web.app run --port 8000` | Run IRIS at `http://localhost:8000` |
| `POST /indexing/start` · `POST /indexing/stop` · `GET /indexing/status` | Start or stop indexing, read the live progress and crawl queue (JSON) |
| `GET /search?q=<query>` · `GET /suggest?q=<letters>` | One page of results (with `did_you_mean`) · suggestions while typing |
| `GET /chat/ask?q=<question>` | The assistant's answer: sentences and their pages |
| `python3 -m crawler.index_job <job id>` | Run one indexing job (the web app starts it); `--build` only updates the index |
| `python3 -m crawler.reindex_sites` | Re-index every website added on the Indexing page |
| `python3 -m indexer.build` | Update the index for new or changed pages (`--full` rebuilds everything) |
| `python3 -m ranker.judging_sheet` · `ranker.judge_agreement` · `ranker.replay_judgments` | Evaluation: judging sheet, agreement of two judges, replay a ranking change |
| `python3 -m infra.backup_db` · `infra.restore_db backups/<date>` | Back up / restore the database |
| `python3 -m infra.check_quality` · `infra.smoke_test --base-url <url>` | Data-quality report · time the 20 test queries |
| `python3 -m pytest` | Run all tests |
| `ruff format . && ruff check --fix .` | Code style: one format for all files, sorted imports (settings in `ruff.toml`) |

## Documents

| Area | Document | What it is |
| --- | --- | --- |
| Project | [requirement.md](docs/project/requirement.md) | Functional and non-functional requirements |
| | [contracts.md](docs/contracts.md) | How the modules connect: tables, functions, JSON |
| | [supervisor-changes.md](docs/project/supervisor-changes.md) | The supervisor's requests of week 6 and how we built them |
| | [meeting-notes.md](docs/project/meeting-notes.md) | Decisions log and meeting notes |
| Data | [schema.sql](docs/schema.sql) | All tables: pages, terms, postings, page_norms, index_state, crawl_jobs, indexed_sites, site_owners |
| | [cloud-database.md](docs/operations/cloud-database.md) | The shared Supabase database |
| | [search-index.md](docs/search-index.md) | Building and updating the search index |
| | [crawler/README.md](crawler/README.md) | The crawler and its rules |
| Operations | [deployment.md](docs/operations/deployment.md) | Hosting, weekly re-index, backups, checks |
| Evaluation | [test-queries.md](docs/test-queries.md) | The 20 test queries and how relevance is judged |
| Report | [report/](docs/report/) | Crawler, infrastructure, indexing, ranking, evaluation, testing and interface sections |
| | [demo-script.md](docs/project/demo-script.md) | The demo, step by step |
| | [seed-sites.md](docs/project/seed-sites.md) | The first websites chosen for crawling |
| Weekly | [weekly/](docs/weekly/) | Weekly submission notes |

## How we work

1. Every task is a GitHub issue, assigned to one person, in a weekly milestone.
2. Work on a branch, never directly on `main` (it is protected).
3. Open a pull request; GitHub Actions runs all tests on it.
4. Merge when the tests are green; then delete the branch.
5. Never commit `.env`, passwords or the database connection.
