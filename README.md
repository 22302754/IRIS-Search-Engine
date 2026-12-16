# IRIS – Intelligent Information Retrieval System

**Intelligent Information Retrieval System with Web Crawling and Ranking Algorithms** – a small but complete
search engine built as our ENGI 401/402 capstone project at Cyprus International University, Faculty of Engineering.
You give it the address of a website on the **Indexing** page: it crawls the website, cleans and indexes its text,
shows the crawl queue live, and ranks search results with TF-IDF and cosine similarity.

**Live search engine: https://iris-search-re83.onrender.com**

Supervisor: **Asst. Prof. Dr. Tolga Yırtıcı** · Term: 2026/2027 Fall

## Team

| Member | Department | Role | Modules |
| --- | --- | --- | --- |
| Mohammed Nouri | Computer Engineering | Team leader · Crawler & Infrastructure | `crawler/`, `infra/`, `run_pipeline.py`, database, GitHub Actions |
| Yazen Alhuri | Artificial Intelligence Engineering | AI Engineer · Pre-processing & Ranking | `preprocessing/`, `ranker/` |
| Hani Abu Kwaik | Software Engineering | Software Engineer #1 · Indexer & API | `indexer/`, `/search` API |
| Elpi Kipoyi Ndonganani | Software Engineering | Software Engineer #2 · Interface, Testing & Scrum | `web/` page, tests, meeting notes |

## How it works

```mermaid
flowchart LR
    U[address typed on the Indexing page] --> J[(crawl_jobs · indexed_sites)]
    J --> C
    W[that website] -->|Scrapy, robots.txt, 1 req/s| C[crawler<br/>queue shown live]
    C --> P[(pages)]
    P --> I[indexer]
    C -.->|then| I
    I --> T[(terms · postings · page_norms)]
    T --> R[ranker<br/>TF-IDF + cosine]
    R --> A[/search API/]
    R --> Q[assistant<br/>best sentences]
    Q --> UI
    A --> UI[indexing · start page · results · /chat · /explain · /how-it-works · /database]
    PP[preprocess] -.-> I
    PP -.-> R
```

The names, table columns and JSON format that connect the modules are fixed in
**[docs/contracts.md](docs/contracts.md)**.

## What you can do on the website

| Page | What it shows |
| --- | --- |
| Welcome (`/`) | **Index with IRIS** (Start indexing) above **Search with IRIS** (Start searching) |
| [Indexing](https://iris-search-re83.onrender.com/indexing) (`/indexing`) | Type a website's address and choose up to 20, 50, 100 or 200 pages, then **Start indexing**. The crawl runs in the background and the page shows it live: progress, the **crawl queue** (the links waiting, in the order they will be visited: breadth-first, then first-in-first-out), the links just taken from it, duplicates skipped, pages blocked by robots.txt. **Stop indexing** ends the crawl at any time; the pages saved until then are still indexed. Indexed websites can be searched (one website, or all of them once two or more are indexed), re-indexed or deleted |
| Search engine (`/search-engine`) | The IRIS search box with recent searches and suggestions from campus links and indexed pages |
| Ask IRIS (floating chat button, bottom right of every page) | A chat assistant: ask a question in plain words and get the best sentences from the crawled pages, each with a link to its page. The conversation stays open while you move between pages; [`/chat`](https://iris-search-re83.onrender.com/chat) shows it on a full page |
| Results | Relevant official CIU links or dates above the ranked web results, with up to 10 web results per page |
| *How was this ranked?* | Every number behind one result's score: TF, DF, IDF, cosine similarity, title, formatting and address bonuses |
| [Search history](https://iris-search-re83.onrender.com/history) | Every search made in this browser; click one to see its results again. Kept only in the browser |
| [How results are sorted](https://iris-search-re83.onrender.com/how-it-works) | Crawl → index → rank, and the score formula |
| [How we store information](https://iris-search-re83.onrender.com/database) | The database tables (with the indexing jobs) and one real page, table by table |

Put words in quotes for an **exact phrase**: `"inverted index" compression` finds only pages that contain *inverted
index* word for word. When a search finds fewer than 3 pages, IRIS looks for a spelling mistake and offers
**Did you mean …?** with words that really are in the index (`invertd indx` → *inverted index*; edit distance on the
index terms, [ranker/spelling.py](ranker/spelling.py)).

Typing a web address in the search box (for example `ciu.edu.tr/en`) shows the indexed pages at that address, the
exact one first.

### Indexing a website

The database starts empty. A user adds a website on the Indexing page; IRIS starts `python -m crawler.index_job`
as a separate process, which crawls from that address (same host, under the same folder, robots.txt obeyed, one
request per second, depth up to 3), saves the pages, then updates the index (`indexer.build`), so the new pages can
be searched at once ([crawler/jobs.py](crawler/jobs.py), [crawler/index_job.py](crawler/index_job.py)).
Every half second the job writes its progress and a copy of the crawl queue to its `crawl_jobs` row
([crawler/queue_view.py](crawler/queue_view.py) watches Scrapy's scheduler: what goes in, what comes out).
Only one job runs at a time; addresses inside private networks and the CIU student systems (SIS, Moodle: behind a
login, personal data) are refused. Twice a week GitHub Actions re-indexes every added website
(`python -m crawler.reindex_sites`).

**Score** = cosine similarity (TF-IDF) + 0.1 × query words in the title + 0.05 × query words the page writes in bold,
italic, underline or a sub-heading + 0.05 × query words in the page's web address; × 0.5 for navigation pages
(tables of contents, release notes, documentation front pages), which were never judged relevant. Only pages that
contain every query word are shown, and a word counts wherever it is on the page: its text, title, description or
web address (`flask installation` finds `flask.palletsprojects.com/…/installation/`).

### Ask IRIS – the assistant

The assistant answers with sentences copied from the crawled pages, so it never makes anything up, and it uses no
outside AI service. Its question goes through the same pre-processing as the index; the pages that contain most of
its words are ranked with the normal score; the five best pages are cut into sentences; and each sentence is scored
by the share of the question's IDF weight it contains, plus a little for a better page and for a definition
("The inverted index is …" for *What is an inverted index?*). The best three sentences are shown, at most two from
one page ([ranker/answer.py](ranker/answer.py)). Campus questions also get the official CIU cards.

### CIU campus cards

When a search matches a common student need, official CIU links or dates appear as cards above the web results,
for example `SIS` (student portal), `moodle`, or `registration dates`. The cards also understand Turkish and
Arabic (`kayıt tarihleri`, `موعد التسجيل`), small spelling mistakes (`modle`) and questions in plain words
(`add subjects to my schedule`). While typing, `mo` already suggests CIU Moodle.

The cards come from a short list of links and dates checked against public CIU pages
([ranker/ciu_catalog.json](ranker/ciu_catalog.json)); the SIS portal itself is only linked, never crawled.
They work even when the database is offline, and 30 checks in `tests/test_ciu_web.py` keep them correct.

## Status

The search engine works end to end and is online: a query is answered from the shared database with pages
ranked by TF-IDF and cosine similarity.

| Module | Owner | Status |
| --- | --- | --- |
| Crawler – cleaning, duplicates, incremental re-crawl (10 fixed sites until December: 4,702 pages, 7.66 million words) | Mohammed | ✅ ([crawl report](docs/crawl-report.md)) |
| Indexing page (supervisor, December) – index any website from its address, live crawl queue, Stop indexing, empty database to start | Mohammed | ✅ |
| Shared database (Supabase PostgreSQL, Frankfurt) | Mohammed | ✅ |
| Operations – backups, data-quality check, smoke test, weekly crawl on GitHub Actions | Mohammed | ✅ ([deployment](docs/deployment.md)) |
| `preprocess(text)` – tokens, stop words, Porter stemming | Yazen | ✅ |
| `rank(query, k)` – TF-IDF + cosine, hand-calculated tests, 20 test queries | Yazen | ✅ ([test queries](docs/test-queries.md)) |
| Evaluation – judging sheets, judge agreement, navigation pages ranked lower (P@5 0.570 → 0.600) | Yazen, Hani | 🔄 second judge's sheet to fill ([evaluation](docs/report/evaluation-section.md)) |
| Indexer `python3 -m indexer.build` – full and incremental | Hani | ✅ ([schema](docs/schema.sql)) |
| `GET /search` JSON API – all 20 benchmark queries under 1 s | Hani | ✅ |
| Search page and results page – paging, snippets with the query words in bold | Elpi | ✅ |
| All-words matching, ranking details per result and `/explain` page | Team | ✅ |
| Supervisor's requests (week 6): simple start page, search history, suggestions while typing, `/how-it-works` and `/database` pages, formatting bonus | Team | ✅ ([details](docs/supervisor-changes.md)) |
| Search everywhere – a query word counts in a page's text, title, description or web address; small bonus for the address | Team | ✅ after week 6 |
| Ask IRIS – floating chat assistant that answers with sentences from the crawled pages (faster sentence scoring by Yazen) | Team | ✅ after week 6 |
| Did you mean (spelling correction from the index), "exact phrase" search | Team | ✅ December |
| Pictures next to the results | Team | ✅ |
| Tests on every pull request (GitHub Actions) | Elpi | ✅ 392 tests ([testing](docs/report/testing-section.md)) |
| Public website (Render) – 20 of 20 test queries under 1 s, median 189 ms | Mohammed | ✅ [iris-search-re83.onrender.com](https://iris-search-re83.onrender.com) |

## Roadmap

| Week | Dates | Goal | State |
| --- | --- | --- | --- |
| 1 | 5–11 Oct | Repository, roles, seed sites, robots.txt check, test spider | ✅ |
| 2 | 12–18 Oct | Full crawler and storage (1,360 pages); module contracts; search page | ✅ |
| 3 | 19–25 Oct | Incremental re-crawl, 9 sites (3,769 pages), shared cloud database | ✅ |
| 4 | 26 Oct – 1 Nov | **Milestone: first end-to-end search** – pre-processing, index, ranking, API, tests, weekly crawl | ✅ |
| – | 2–20 Nov | Midterm examinations: project paused (the weekly crawl kept running) | ⏸ |
| 5 | 23–29 Nov | **Finish the system**: public website, crawl twice a week, relevance judging, first draft of the final report | ✅ |
| 6 | 30 Nov – 6 Dec | **Supervisor's requests**: simple start page, search history, suggestions while typing, database and ranking pages, formatting bonus; **pictures in the results** (last part) | ✅ |
| – | December | **Supervisor's requests**: Indexing page (index a website from its address, live crawl queue, Stop indexing), empty database, assistant, search everywhere | ✅ |
| – | After that | Final presentation | ⏳ Next |

## Repository structure

```
IRIS-Search-Engine/
├── crawler/            web crawler (Scrapy): rules per site, cleaning, duplicates, storage, crawl report
├── preprocessing/      preprocess(text): tokens, stop words, stemming
├── indexer/            inverted index builder (terms, postings, page_norms), full or incremental
├── ranker/             rank(query, k): TF-IDF + cosine similarity; check of the 20 test queries
├── web/                Flask app: start page, results, history, assistant (/chat), /explain, /how-it-works, /database, /search and /suggest APIs
├── infra/              backup, restore, data-quality check, smoke test
├── tests/              392 pytest tests for every module
├── docs/               requirements, contracts, schema, test queries, meeting notes
│   ├── report/         draft sections of the final report
│   └── weekly/         weekly submission notes
├── .github/workflows/  tests on every pull request · weekly crawl
├── run_pipeline.py     robots check → crawl → report → index, in one command
├── render.yaml         hosting settings for Render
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
| `python3 -m flask --app web.app run --port 8000` | Run the search engine at `http://localhost:8000` |
| `GET /search?q=<query>` · `GET /suggest?q=<letters>` | JSON: one page of results · suggestions while typing |
| `GET /chat/ask?q=<question>` | JSON: the assistant's answer (sentences, their pages, CIU cards) |
| `/indexing` · `POST /indexing/start` · `POST /indexing/stop` · `GET /indexing/status` | Index a website, stop it, and read the live progress and crawl queue (JSON) |
| `python3 -m crawler.index_job <job id>` | Run one indexing job (the web app starts it); `--build` only updates the index |
| `python3 -m crawler.reindex_sites` | Re-index every website added on the Indexing page (the weekly GitHub Actions run) |
| `python3 -m indexer.build` | Update the index for new or changed pages (`--full` rebuilds everything) |
| `python3 -m crawler.refresh_emphasis` | One time: download the crawled pages again to fill their bold / italic / underline words and pictures |
| `python3 -m ranker.check_queries` | Check that each of the 20 test queries has a relevant page |
| `python3 -m ranker.judging_sheet` | Top 10 of each test query → `docs/judging-sheet.csv` for Precision@10 (`--score` to compute it, `--reuse` to keep earlier judgments) |
| `python3 -m ranker.judge_agreement <sheet A> <sheet B>` | Agreement of the two judges (Cohen's kappa) and Precision@10 per query |
| `python3 -m ranker.replay_judgments` | Replay a ranking change on the judged results (Precision@5 / @10 before and after) |
| `python3 -m infra.backup_db` | Back up the database to `backups/<date>/` |
| `python3 -m infra.restore_db backups/<date>` | Restore a backup (safe by default) |
| `python3 -m infra.check_quality` | Data-quality report → `docs/data-quality.md` |
| `python3 -m infra.smoke_test --base-url <url>` | Time the 20 test queries against a running site |
| `python3 -m pytest` | Run all tests |

## Documents

| Area | Document | What it is |
| --- | --- | --- |
| Project | [requirement.md](docs/requirement.md) | Functional and non-functional requirements |
| | [contracts.md](docs/contracts.md) | How the modules connect: tables, functions, JSON |
| | [meeting-notes.md](docs/meeting-notes.md) | Decisions log and meeting notes |
| | [supervisor-changes.md](docs/supervisor-changes.md) | The supervisor's requests of week 6 and how we built them |
| Data | [seed-sites.md](docs/seed-sites.md) | The crawled sites and their robots.txt check |
| | [crawl-report.md](docs/crawl-report.md) | Pages and words per site from the latest crawl |
| | [data-quality.md](docs/data-quality.md) | Leftover menu text, short pages, near-duplicates |
| | [crawler/README.md](crawler/README.md) | How to run the crawler |
| Database | [schema.sql](docs/schema.sql) | All tables: pages, terms, postings, page_norms, index_state |
| | [cloud-database.md](docs/cloud-database.md) | The shared Supabase database |
| | [search-index.md](docs/search-index.md) | Building and updating the search index |
| Operations | [deployment.md](docs/deployment.md) | Hosting, weekly crawl, backups, checks |
| Evaluation | [test-queries.md](docs/test-queries.md) | The 20 test queries and how relevance is judged |
| Report | [report/](docs/report/) | Crawler, infrastructure, indexing, ranking, evaluation, testing and interface sections |
| | [demo-script.md](docs/demo-script.md) | The 2-minute demo video, step by step |
| Weekly | [weekly/](docs/weekly/) | Weekly submission notes |

## How we work

1. Every task is a GitHub issue, assigned to one person, in a weekly milestone.
2. Work on a branch (`git checkout -b indexer-build`), never directly on `main` (it is protected).
3. Open a pull request and ask one teammate to review; GitHub Actions runs all tests on it.
4. Merge when the review is done and the tests are green; then delete the branch.
5. Never commit `.env`, passwords or the database connection.
