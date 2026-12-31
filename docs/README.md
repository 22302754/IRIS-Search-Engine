# IRIS documentation

| Folder / file | What is in it |
| --- | --- |
| [report/](report/) | The sections of the final report: crawler, infrastructure, indexing, ranking, evaluation, testing, interface |
| [project/](project/) | [Requirements](project/requirement.md), [the supervisor's requests](project/supervisor-changes.md), [meeting notes](project/meeting-notes.md), [demo script](project/demo-script.md), [seed websites](project/seed-sites.md) |
| [operations/](operations/) | [Hosting, domain, weekly re-index, backups](operations/deployment.md) and [the shared database](operations/cloud-database.md) |
| [weekly/](weekly/) | Weekly submission notes |
| [contracts.md](contracts.md) | How the modules connect: tables, functions, JSON |
| [schema.sql](schema.sql) | Every database table |
| [search-index.md](search-index.md) | Building and updating the search index |
| [test-queries.md](test-queries.md) · [test-queries.json](test-queries.json) | The 20 test queries and how relevance is judged |
| [judging-sheet-hani.csv](judging-sheet-hani.csv) · [judging-sheet-yazen.csv](judging-sheet-yazen.csv) | The two judges' relevance judgments |
| [crawl-report.md](crawl-report.md) · [data-quality.md](data-quality.md) · [smoke-test.md](smoke-test.md) | Reports written by the tools |

The files at the top level stay where they are because the tools read or write them at these paths
(for example `ranker.judging_sheet` reads `docs/test-queries.json`, the weekly workflow writes `docs/data-quality.md`).
