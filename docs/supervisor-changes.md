# Supervisor's changes (December 2026)

Asked at the supervisor meeting after week 6.

| # | Request | What we built | Where |
| --- | --- | --- | --- |
| 1 | A start page like a web search engine | `/` is simple, like Google: the IRIS logo, one search box and the *IRIS Search* button. A search goes straight to `/results`. The site menu (*All sites*) was removed, and the footer has only links. | `web/templates/start.html` |
| 2 | See the searches you made | *Recent searches* opens under the search box (start page and results page), filtered by what you type: the last 20 searches, kept only in the visitor's browser (`localStorage`); clicking one shows its results again; *Clear history* button. The page `/history` (link *Search history* on every page) lists all of them, with *Remove* for each. | `web/static/iris.js`, `web/templates/_history.html` |
| 2b | Closest results while typing | Under the search box appear, while typing, the matching past searches and the closest page titles of the collection (`GET /suggest?q=`, titles without the site name). Arrow keys or a click choose one and search for it. | `ranker/suggest.py`, `web/static/iris.js` |
| 3 | Database: how the information is stored | `/database`: the path of a page, the five tables with their columns and row counts, and one real page table by table (its row in `pages`, its terms and postings, its vector length). Any page: `/database?id=<id>`. | `web/database_view.py`, `web/templates/database.html` |
| 4 | How results are sorted | Results page: "Sorted by score, highest first"; page `/how-it-works` (crawl → index → rank, the formula, the size of the collection); *How was this ranked?* starts with a short summary of the three parts of the score. | `results.html`, `how_it_works.html`, `explain.html` |
| 5 | The score of each result | Shown on every result, explained part by part on `/explain`. | `results.html`, `explain.html` |
| 6 | Extra points for the title and for bold, italic, underline | Title bonus 0.1 (already there) + **formatting bonus 0.05** × share of the query words that the page writes in bold, italic, underline or a sub-heading. | crawler → `pages.emphasis`, indexer → `postings.emph`, ranker → `ranker/explain.py` |

| 7 | Pictures in the results | Next to a result, a small picture of the page: its share image (`og:image`), else the first real picture of its text. Logos, icons and tiny images are skipped, a picture used by more than 5 pages is treated as a logo, and a picture the other site refuses to show simply disappears. Only the address is stored (`pages.image_url`). | `crawler/cleaner.py`, `ranker/search.py`, `results.html` |

| 8 | Search by web address | A query that is a web address (`https://ciu.edu.tr/en/about-us`, `www.python.org`, `ciu.edu.tr`) finds the crawled pages at that address, the exact address first, marked *Exact address* / *Address match*. Names with a dot such as `node.js` stay ordinary queries, and an address with no crawled page is searched as words. | `ranker/search.py` |

## Score

score = cosine similarity + 0.1 × (query words in the title) + 0.05 × (query words emphasized in the page)

The formatting bonus is half the title bonus, so it decides between pages with close text scores but cannot lift a
page with a weak text match above a clearly better one (test: `test_formatting_bonus_adds_points_but_cannot_beat_a_much_better_match`).

## Filling the emphasized words and pictures of the existing pages (one time)

New and changed pages get their emphasized words and picture during the normal crawl. For the 4,702 pages already in the
database, run once (about 20 minutes, same politeness as the crawler):

    python3 -m crawler.refresh_emphasis
    python3 -m indexer.build

or in GitHub: Actions → Weekly crawl → Run workflow → tick *Also download every page once more …*.
