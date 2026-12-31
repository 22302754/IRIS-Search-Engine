"""
IRIS - replay a judged sheet under the navigation-page rule, without the database.

    python3 -m ranker.replay_judgments docs/judging-sheet-hani.csv

A judged sheet holds, for each query, its top 10 results with their scores and the judges' 1/0 labels. This tool
applies the navigation-page rule of ranker.explain (score x NAVIGATION_FACTOR for tables of contents, release notes
and documentation front pages) to those scores, sorts each query again and reports what the judgments say:

  * Precision@5 before and after - EXACT: a page ranked 11th or lower scored below every page in the sheet, so it
    cannot enter the new top 5 ahead of a non-navigation page that is already there;
  * Precision@10 after as a RANGE: a navigation page that falls out of the top 10 is replaced by a page nobody has
    judged yet; the lower end assumes every replacement is not relevant, the upper end that every replacement of a
    non-relevant navigation page is relevant.

Use it only on a sheet made BEFORE the navigation rule existed (its scores do not include the rule), such as the
sheets of 24 November 2026. To measure the new ranking for real, make a new sheet with --reuse and judge the new rows:

    python3 -m ranker.judging_sheet --out docs/judging-sheet-v2.csv --reuse docs/judging-sheet.csv
"""

import argparse
import csv
import sys
from collections import OrderedDict

from ranker.explain import NAVIGATION_FACTOR, is_navigation_page


def read_queries(sheet):
    """{query_id: [rows in rank order]}"""
    queries = OrderedDict()
    with open(sheet, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            queries.setdefault(row["query_id"], []).append(row)
    for rows in queries.values():
        rows.sort(key=lambda r: int(r["rank"]))
    return queries


def replay(queries):
    """Per-query and mean results of the navigation rule on judged rows (unjudged rows count as not relevant)."""
    per_query = OrderedDict()
    for query_id, rows in queries.items():
        relevant = [row["relevant"].strip() == "1" for row in rows]
        navigation = [is_navigation_page(row["url"], row["title"]) for row in rows]
        scores = [float(row["score"]) * (NAVIGATION_FACTOR if nav else 1.0) for row, nav in zip(rows, navigation)]
        order = sorted(range(len(rows)), key=lambda i: (-scores[i], i))
        full = len(rows) >= 10  # with fewer results nothing can leave the list
        nav_relevant = sum(r for r, n in zip(relevant, navigation) if n)
        nav_other = sum(navigation) - nav_relevant
        per_query[query_id] = {
            "query": rows[0]["query"],
            "results": len(rows),
            "navigation": sum(navigation),
            "navigation_relevant": nav_relevant,
            "p5_before": sum(relevant[:5]) / 5,
            "p5_after": sum(relevant[i] for i in order[:5]) / 5,
            # a navigation page that leaves the top 10 is replaced by an unjudged page: at worst a relevant one is
            # replaced by a non-relevant page, at best a non-relevant one by a relevant page
            "p10_before": sum(relevant) / 10,
            "p10_low": (sum(relevant) - (nav_relevant if full else 0)) / 10,
            "p10_high": (sum(relevant) + (nav_other if full else 0)) / 10,
            "new_order": [int(rows[i]["rank"]) for i in order],
        }
    n = len(per_query) or 1
    means = {
        key: sum(q[key] for q in per_query.values()) / n
        for key in ("p5_before", "p5_after", "p10_before", "p10_low", "p10_high")
    }
    return per_query, means


def main(argv=None):
    ap = argparse.ArgumentParser(description="Replay a judged sheet under the navigation-page rule.")
    ap.add_argument("sheet")
    args = ap.parse_args(argv)
    queries = read_queries(args.sheet)
    if not queries:
        sys.exit("The sheet has no rows.")
    per_query, means = replay(queries)
    print(f"{'Query':<44} nav  P@5 before -> after   P@10 before -> after")
    for query_id, q in per_query.items():
        p10_after = (
            f"{q['p10_low']:.1f}" if q["p10_low"] == q["p10_high"] else f"{q['p10_low']:.1f}..{q['p10_high']:.1f}"
        )
        print(
            f"{(query_id + ' ' + q['query'])[:43]:<44} {q['navigation']:>3}  {q['p5_before']:>10.1f} -> {q['p5_after']:<5.1f}"
            f"  {q['p10_before']:>11.1f} -> {p10_after}"
        )
    nav = sum(q["navigation"] for q in per_query.values())
    nav_rel = sum(q["navigation_relevant"] for q in per_query.values())
    print(f"\nNavigation pages in the sheet: {nav} ({nav_rel} judged relevant)")
    print(f"Mean Precision@5:  {means['p5_before']:.3f} -> {means['p5_after']:.3f}  (exact)")
    print(f"Mean Precision@10: {means['p10_before']:.3f} -> between {means['p10_low']:.3f} and {means['p10_high']:.3f}")
    return per_query, means


if __name__ == "__main__":
    main()
