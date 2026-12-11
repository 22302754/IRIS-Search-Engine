# Evaluation — Report Section

Author: Yazen (AI Engineer, Pre-processing & Ranking) · Requirement: NFR-7 (Precision@10 over 20 test queries)
Data: `docs/test-queries.json`, `docs/judging-sheet-hani.csv`, `docs/judging-sheet-yazen.csv`
Tools: `ranker/judging_sheet.py`, `ranker/judge_agreement.py`, `ranker/replay_judgments.py`

> Status (7 December 2026): Hani's judgments are complete and reported below. Yazen's independent judgments of the
> same 178 rows (`docs/judging-sheet-yazen.csv`) are still to be filled in; the values marked **[fill]** come from the
> commands named next to them. The method and the queries are not changed after seeing the results.

## Purpose

The unit and end-to-end tests show that IRIS computes what it is designed to compute. They do not show whether the
pages it puts first are the pages a user wants. This section measures that: for 20 realistic queries, people judged
whether each of the top 10 results answers the query, and the share of relevant results is reported as
Precision@10 (Manning et al., 2008, ch. 8). The judgments were then used to find out *why* the ranking fails where it
does, and to improve it.

## Method

**Test queries.** The 20 queries in `docs/test-queries.json` were written before any results were seen. They cover
all sites of the collection and mix short queries (*inverted index*), longer ones (*cosine similarity vector space
model*) and searches for one known page (*sapiens brief history of humankind*). Each query has a written rule,
*relevant if*, that says what a relevant page must contain, and at least one page in the collection that meets it
(checked with `python3 -m ranker.check_queries`). Three queries (Q12–Q14) were corrected or replaced on 1 November,
before any judging, because the collection had no page for them.

**Results judged.** `python3 -m ranker.judging_sheet` ran each query through `search_page()`, the function behind the
public search page, and saved its top 10 results. The sheet judged here was committed on 24 November 2026; it holds
**178 rows**, because five queries return fewer than 10 pages. It shows exactly what a user saw that day: only pages
that contain every query word, ordered by cosine score plus the title bonus (the formatting bonus did not exist yet).

**Judging.** Two team members judge every row independently, each on a copy of the sheet, without seeing the other's
answers. For each row the judge opens the page and writes **1** if it meets the query's *relevant if* rule and **0**
otherwise, using only that rule — not the score, the rank or the site. A page that mentions the topic only in passing
(a reference list, a menu) is judged 0.

**Agreement.** `python3 -m ranker.judge_agreement` compares the two sheets row by row and reports the percent of rows
with the same label and Cohen's kappa (Cohen, 1960), which corrects that percentage for agreement expected by chance.
Kappa is read on the scale of Landis and Koch (1977): 0.41–0.60 moderate, 0.61–0.80 substantial, above 0.80 almost
perfect. Rows on which the judges disagree are discussed and given one agreed label in the final sheet (`--merge`).

**Measures.** For each query

$$\text{Precision@}k = \frac{\text{relevant results among the top }k}{k}, \qquad k = 10 \text{ (main measure) and } k = 5$$

and the system score is the mean over the 20 queries. The divisor is always *k*: a query that returns fewer results
counts the empty positions as not relevant. Because the search page requires every query word, five queries return
fewer than 10 pages, so we also report the **precision of the returned results** (relevant ÷ returned).

## Results

### Precision per query (judge: Hani)

| Query | Returned | Relevant | Precision@10 | Precision@5 | Precision of returned | Navigation pages |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Q01 inverted index | 10 | 8 | 0.8 | 1.0 | 0.80 |  |
| Q02 tf idf term weighting | 10 | 10 | 1.0 | 1.0 | 1.00 |  |
| Q03 cosine similarity vector space model | 10 | 3 | 0.3 | 0.6 | 0.30 |  |
| Q04 precision and recall | 10 | 7 | 0.7 | 0.8 | 0.70 |  |
| Q05 web crawler politeness robots | 6 | 1 | 0.1 | 0.2 | 0.17 | 1 |
| Q06 pagerank link analysis | 10 | 3 | 0.3 | 0.6 | 0.30 | 2 |
| Q07 stemming and lemmatization | 10 | 3 | 0.3 | 0.6 | 0.30 | 2 |
| Q08 python list comprehension | 10 | 3 | 0.3 | 0.2 | 0.30 | 3 |
| Q09 reading and writing files in python | 10 | 2 | 0.2 | 0.4 | 0.20 |  |
| Q10 handling exceptions try except | 10 | 4 | 0.4 | 0.8 | 0.40 | 1 |
| Q11 regular expressions | 10 | 4 | 0.4 | 0.8 | 0.40 |  |
| Q12 css flexbox layout | 6 | 2 | 0.2 | 0.4 | 0.33 |  |
| Q13 javascript click event listener | 10 | 8 | 0.8 | 0.8 | 0.80 |  |
| Q14 aria roles accessibility | 10 | 8 | 0.8 | 1.0 | 0.80 |  |
| Q15 create index b-tree postgresql | 10 | 6 | 0.6 | 0.6 | 0.60 |  |
| Q16 jsonb operators | 5 | 2 | 0.2 | 0.4 | 0.40 |  |
| Q17 scrapy item pipeline | 10 | 3 | 0.3 | 0.2 | 0.30 | 5 |
| Q18 flask blueprints | 10 | 4 | 0.4 | 0.6 | 0.40 | 1 |
| Q19 albert einstein quotes | 8 | 1 | 0.1 | 0.2 | 0.12 |  |
| Q20 sapiens brief history of humankind | 3 | 1 | 0.1 | 0.2 | 0.33 |  |
| **Mean (20 queries)** | 8.9 | 4.15 | **0.415** | **0.570** | **0.448** | 15 in all |

Source: `python3 -m ranker.judging_sheet --score docs/judging-sheet-hani.csv`.

**Mean Precision@10 = 0.415**: on average 4.2 of the 10 places hold a relevant page. The first places are much
better (**Precision@5 = 0.570**), which is what a ranking should do. **Upper limit:** Q05, Q12, Q16, Q19 and Q20
returned 6, 6, 5, 8 and 3 pages, so even with every returned page relevant the mean Precision@10 could not exceed
**0.89**; this is the cost of requiring every query word.

### Agreement between the judges

| Measure | Value |
| --- | ---: |
| Rows judged by both | **[fill]** of 178 |
| Rows with the same label | **[fill]** (**[fill]** %) |
| Cohen's kappa | **[fill]** (**[fill]**) |
| Rows decided by discussion | **[fill]** |
| Precision@10 with the agreed labels | **[fill]** |

Source: `python3 -m ranker.judge_agreement docs/judging-sheet-yazen.csv docs/judging-sheet-hani.csv --names Yazen,Hani --merge docs/judging-sheet.csv`,
then `python3 -m ranker.judging_sheet --score docs/judging-sheet.csv`.

## Why queries failed

Of the 178 results, 95 were judged not relevant. Reading them query by query shows four causes:

1. **Navigation pages** — tables of contents, release notes, *What's New* pages, changelogs and documentation front
   pages. They mention every topic in one list, so they contain all query words and score high, but they explain
   nothing. **15 results** are such pages and **all 15 were judged not relevant**. They are worst for Q17 *scrapy item
   pipeline*: five of its ten results are Scrapy release notes or the documentation front page.
2. **Long pages that mention every query word once.** For Q19 *albert einstein quotes* and Q20 *sapiens brief history
   of humankind*, after the right page come long Wikipedia articles (*Karl Popper*, *Technology*) with scores of
   0.01–0.03: they contain all the words somewhere in 20,000 words of text.
3. **Generic query words.** Q09 *reading and writing files in python* (Precision@10 0.2): *read*, *write* and *file*
   occur on hundreds of Python pages; library pages titled “Read and write … files” for obscure formats (msilib, sunau,
   aifc) receive the full title bonus and take places 2, 3 and 6, ahead of pages about everyday file handling.
4. **Duplicate pages.** Wikipedia redirects are crawled as separate pages with the same text: *Vector space model* and
   *Latent semantic analysis* each appear twice in Q03 and take two places each.

## Examples

**Worked well — Q02 *tf idf term weighting* (Precision@10 1.0).** The query words are specialised, so their idf is high
and the pages that use them most are the ones that explain them: nine sections of the IR book (*Tf-idf weighting*,
*Variant tf-idf functions*, *Sublinear tf scaling* …) and the Wikipedia article *tf–idf*. Every result is relevant.

**Worked badly, and fixed — Q17 *scrapy item pipeline* (Precision@10 0.3, Precision@5 0.2).** The right page, *Item
Pipeline*, is first (0.73), but places 2–4, 7 and 10 are the documentation front page and four release-notes pages.
Release notes list every change ever made, including many to item pipelines, so they contain the query words often.
With the navigation rule below, Precision@5 rises to 0.6.

**Worked badly — Q09 *reading and writing files in python* (Precision@10 0.2).** See cause 3: common words and the title
bonus favour the wrong pages. A phrase-aware ranking, or giving less weight to words that occur on many pages of the
same site, would help; neither was in scope.

**Known-item search — Q20 *sapiens brief history of humankind* (Precision@10 0.1).** The one page the user wants is
**first**, with a score of 0.40 against 0.02 for the next result. Precision@10 (0.1) understates this success: only one
page in the collection is relevant, so 0.1 is the best possible value. The precision of the returned results (0.33) and
the rank of the first relevant result (1) describe it better.

## Improving the ranking from the judgments

Each candidate change was tested by **replaying** the judged sheet: applying the change to the stored scores, sorting
each query again and recounting with the same judgments (`python3 -m ranker.replay_judgments`). Precision@5 after a
change is exact, because a page ranked 11th or lower scored below every page in the sheet. Precision@10 is a range,
because a page that leaves the top 10 is replaced by one that nobody has judged yet.

| Change | Mean Precision@5 | Mean Precision@10 | Decision |
| --- | ---: | ---: | --- |
| Before (24 November) | 0.570 | 0.415 | — |
| **Navigation pages count half** (score × 0.5) | **0.600** | 0.415 – 0.485 | **Adopted** |
| Site name left out of the title bonus | 0.560 | 0.415 | Rejected |
| Both together | 0.590 | 0.415 – 0.485 | — |

**Adopted: navigation pages count half.** `is_navigation_page()` in `ranker/explain.py` recognises release notes,
changelogs, *What's New* pages, tables of contents and documentation front pages by their address and title, and their
score is multiplied by 0.5. They still appear when nothing else matches, but no longer push explanatory pages out of
the top results. Precision@5 improves for Q08 (0.2 → 0.4) and Q17 (0.2 → 0.6) and falls for no query. The *How was
this ranked?* page shows the factor as step 6, and 28 new tests check which pages are and are not recognised —
including CIU news articles, which are content and keep their full score.

**Rejected: leaving the site name out of the title bonus.** Every Python title ends in “— Python 3.15 documentation”,
every Flask title in “— Flask Documentation”, so a query containing *python* or *flask* gives the title bonus to every
page of that site. Removing the site name seemed fairer, but replayed on the judgments it **lowered** Precision@5
(0.570 → 0.560): for Q18 *flask blueprints* the one page that keeps *Flask* in its own title, *Patterns for Flask* (not
relevant), moved ahead of two relevant pages. The title bonus was therefore left unchanged. This is the reason for
measuring every change: an idea that sounds right can still make the results worse.

**To confirm the adopted change on the live site**, make a new sheet that reuses every existing judgment and judge only
the pages that are new in the top 10:

    python3 -m ranker.judging_sheet --out docs/judging-sheet-v2.csv --reuse docs/judging-sheet.csv
    python3 -m ranker.judging_sheet --score docs/judging-sheet-v2.csv

## Limitations

- **Two judges, 20 queries, one collection.** The numbers describe this collection and these queries; they are a check
  of the system, not a general benchmark.
- **Recall is not measured.** It would require knowing every relevant page among 4,702.
- **Binary judgments.** A page is relevant or not; a graded scale (0–2) would separate the best answer from an
  acceptable one.
- **Replay is an estimate for Precision@10.** Only Precision@5 is exact; the new sheet with `--reuse` gives the exact
  Precision@10 of the changed ranking.
- **The sheet predates the formatting bonus** (6 December). Its scores, and the replay, do not include it.

## References

Cohen, J. (1960). A coefficient of agreement for nominal scales. *Educational and Psychological Measurement, 20*(1), 37–46.

Landis, J. R., & Koch, G. G. (1977). The measurement of observer agreement for categorical data. *Biometrics, 33*(1), 159–174.

Manning, C. D., Raghavan, P., & Schütze, H. (2008). *Introduction to information retrieval*, ch. 8. Cambridge University Press.
