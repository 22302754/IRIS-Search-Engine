"""Week 5 evaluation workflow: reusing judgments, Precision@5, and replaying a judged sheet."""

import csv

import pytest

from ranker.judging_sheet import COLUMNS, load_judgments, reuse_judgments, score
from ranker.replay_judgments import read_queries, replay


def write(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({c: row.get(c, "") for c in COLUMNS})
    return path


def row(qid, rank, url, score_value, relevant, title="A page", judge="Hani"):
    return {
        "query_id": qid,
        "query": f"query {qid}",
        "rank": rank,
        "page_id": rank,
        "score": score_value,
        "site": "s",
        "title": title,
        "url": url,
        "relevant_if": "rule",
        "relevant": relevant,
        "judge": judge,
    }


def test_reuse_copies_labels_only_for_the_same_query_and_url(tmp_path):
    old = write(
        tmp_path / "old.csv",
        [row("Q01", 1, "u/a", "0.5", "1"), row("Q01", 2, "u/b", "0.4", "0"), row("Q02", 1, "u/a", "0.5", "0")],
    )
    new_rows = [
        row("Q01", 1, "u/b", "0.6", "", judge=""),
        row("Q01", 2, "u/c", "0.5", "", judge=""),
        row("Q02", 1, "u/a", "0.5", "", judge=""),
    ]
    assert reuse_judgments(new_rows, load_judgments(old)) == 2
    assert [(r["relevant"], r["judge"]) for r in new_rows] == [("0", "Hani (reused)"), ("", ""), ("0", "Hani (reused)")]


def test_score_prints_precision_at_5_and_10(tmp_path, capsys):
    sheet = write(
        tmp_path / "s.csv", [row("Q01", r, f"u/{r}", "0.1", "1" if r in (1, 2, 7) else "0") for r in range(1, 11)]
    )
    assert score(sheet) == pytest.approx(0.3)
    out = capsys.readouterr().out
    assert "P@10 = 0.3   P@5 = 0.4" in out and "Mean Precision@5  over 1 queries: 0.400" in out


def test_replay_moves_navigation_pages_down_and_reports_ranges(tmp_path):
    rows = [
        row("Q17", 1, "https://docs.scrapy.org/en/latest/topics/item-pipeline.html", "0.72", "1"),
        row("Q17", 2, "https://docs.scrapy.org/en/latest/news.html", "0.65", "0", "Release notes"),
        row("Q17", 3, "https://docs.scrapy.org/en/latest/news/1.x.html", "0.61", "0", "Scrapy 1.x release notes"),
        row("Q17", 4, "https://docs.scrapy.org/en/latest/topics/a.html", "0.60", "1"),
        row("Q17", 5, "https://docs.scrapy.org/en/latest/topics/b.html", "0.59", "0"),
    ]
    rows += [
        row(
            "Q17",
            r,
            f"https://docs.scrapy.org/en/latest/topics/{r}.html",
            f"{0.58 - 0.01 * (r - 6):.2f}",
            "1" if r == 6 else "0",
        )
        for r in range(6, 11)
    ]
    per_query, means = replay(read_queries(write(tmp_path / "s.csv", rows)))
    q = per_query["Q17"]
    assert q["navigation"] == 2 and q["navigation_relevant"] == 0
    assert q["new_order"][:5] == [1, 4, 5, 6, 7]  # both release-notes pages left the top 5
    assert (q["p5_before"], q["p5_after"]) == (0.4, 0.6)
    assert (q["p10_low"], q["p10_high"]) == (0.3, 0.5)  # 2 pages may be replaced by unjudged pages


def test_a_relevant_navigation_page_lowers_the_lower_bound(tmp_path):
    rows = [
        row("Q01", r, f"https://x.test/{r}.html", f"{0.9 - 0.05 * r:.2f}", "1" if r == 1 else "0") for r in range(1, 10)
    ]
    rows.append(row("Q01", 10, "https://docs.python.org/3/contents.html", "0.30", "1", "Contents"))
    q = replay(read_queries(write(tmp_path / "s.csv", rows)))[0]["Q01"]
    assert (q["p10_before"], q["p10_low"], q["p10_high"]) == (0.2, 0.1, 0.2)


def test_replay_of_a_short_result_list_cannot_change_precision_at_10(tmp_path):
    rows = [
        row("Q05", 1, "https://x.test/crawler.html", "0.27", "1"),
        row("Q05", 2, "https://docs.scrapy.org/en/latest/news.html", "0.10", "0", "Release notes"),
    ]
    q = replay(read_queries(write(tmp_path / "s.csv", rows)))[0]["Q05"]
    assert q["p10_low"] == q["p10_high"] == 0.1  # fewer than 10 results: nothing can drop out
