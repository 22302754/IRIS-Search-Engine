"""
IRIS - judging sheet for the Precision@10 evaluation (NFR-7).

    python3 -m ranker.judging_sheet                       # -> docs/judging-sheet.csv
    python3 -m ranker.judging_sheet --out my-sheet.csv

For each of the 20 queries in docs/test-queries.json it saves the top 10 results exactly as the search page
shows them (same ranking: all query words required, title bonus). The `relevant` column is left EMPTY on
purpose: two team members open each page and write 1 (relevant) or 0, using only the "relevant if" rule of the
query. Then:

    python3 -m ranker.judging_sheet --score docs/judging-sheet.csv     # Precision@10 per query and the mean

After a change to the ranking, make a new sheet and carry over every judgment that is still valid, so only the
results that are new in the top 10 need judging:

    python3 -m ranker.judging_sheet --out docs/judging-sheet-v2.csv --reuse docs/judging-sheet.csv

A row keeps an old label only when the same query returned the same page (same URL); its `judge` column then says
which judge it came from, followed by "(reused)".
"""

import argparse
import csv
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COLUMNS = ["query_id", "query", "rank", "page_id", "score", "site", "title", "url", "relevant_if", "relevant", "judge"]


def load_judgments(sheet):
    """{(query_id, url): (relevant, judge)} for every row of a sheet judged 0 or 1."""
    with open(sheet, newline="", encoding="utf-8") as fh:
        return {
            (row["query_id"], row["url"]): (row["relevant"].strip(), row.get("judge", "").strip())
            for row in csv.DictReader(fh)
            if row["relevant"].strip() in ("0", "1")
        }


def reuse_judgments(rows, judgments):
    """Fill `relevant` and `judge` of new rows from earlier judgments of the same (query, URL). Returns the count."""
    reused = 0
    for row in rows:
        old = judgments.get((row["query_id"], row["url"]))
        if old and not row["relevant"]:
            row["relevant"], row["judge"] = old[0], f"{old[1] or 'earlier'} (reused)"
            reused += 1
    return reused


def build(out, queries_file, database_url, reuse=None):
    import psycopg2

    from ranker.search import search_page

    queries = json.loads(Path(queries_file).read_text(encoding="utf-8"))
    rows = []
    with psycopg2.connect(database_url) as connection:
        for q in queries:
            total, results = search_page(connection, q["query"], page=1, per_page=10)
            for position, r in enumerate(results, 1):
                rows.append(
                    {
                        "query_id": q["id"],
                        "query": q["query"],
                        "rank": position,
                        "page_id": r["id"],
                        "score": f"{r['score']:.4f}",
                        "site": r["site"],
                        "title": r["title"],
                        "url": r["url"],
                        "relevant_if": q.get("relevant_if", ""),
                        "relevant": "",
                        "judge": "",
                    }
                )
            print(f"{q['id']}  {q['query']:<40} {total:>5} pages, top {len(results)} saved")
    reused = reuse_judgments(rows, load_judgments(reuse)) if reuse else 0
    with open(out, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Saved {len(rows)} rows to {out}. Fill the 'relevant' column with 1 or 0.")
    if reuse:
        print(f"{reused} row(s) took their label from {reuse}; {len(rows) - reused} row(s) still to judge.")


def score(sheet):
    """Precision@10 and Precision@5 per query (relevant results in the top 10 / 10, in the top 5 / 5) and the means
    over the judged queries. Returns the mean Precision@10."""
    per_query = {}
    with open(sheet, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row["relevant"].strip() not in ("0", "1"):
                continue
            hits, judged, hits5 = per_query.get(row["query_id"], (0, 0, 0))
            relevant = int(row["relevant"])
            top5 = relevant if int(row.get("rank") or 99) <= 5 else 0
            per_query[row["query_id"]] = (hits + relevant, judged + 1, hits5 + top5)
    if not per_query:
        sys.exit("No judged rows yet: fill the 'relevant' column with 1 or 0.")
    for query_id, (hits, judged, hits5) in sorted(per_query.items()):
        print(f"{query_id}  P@10 = {hits / 10:.1f}   P@5 = {hits5 / 5:.1f}   ({hits} relevant of {judged} judged)")
    mean = sum(hits / 10 for hits, _, _ in per_query.values()) / len(per_query)
    mean5 = sum(hits5 / 5 for _, _, hits5 in per_query.values()) / len(per_query)
    print(f"Mean Precision@10 over {len(per_query)} queries: {mean:.3f}")
    print(f"Mean Precision@5  over {len(per_query)} queries: {mean5:.3f}")
    return mean


def main(argv=None):
    ap = argparse.ArgumentParser(description="Make or score the Precision@10 judging sheet.")
    ap.add_argument("--out", default=str(ROOT / "docs" / "judging-sheet.csv"))
    ap.add_argument("--queries", default=str(ROOT / "docs" / "test-queries.json"))
    ap.add_argument("--score", metavar="SHEET", help="compute Precision@10 from a filled sheet instead")
    ap.add_argument("--reuse", metavar="SHEET", help="copy labels from an earlier judged sheet for unchanged results")
    args = ap.parse_args(argv)
    if args.score:
        score(args.score)
        return
    from dotenv import load_dotenv

    load_dotenv()
    url = os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL is not set (put it in .env).")
    build(args.out, args.queries, url, reuse=args.reuse)


if __name__ == "__main__":
    main()
