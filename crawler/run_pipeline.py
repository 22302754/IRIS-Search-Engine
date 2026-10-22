"""Run the crawler, crawler report, and indexer in one repeatable command.

After Software Engineer #1 merges indexer.build, run:

    python -m crawler.run_pipeline --fresh

Use --skip-index while the indexer branch has not been merged yet.
"""
import argparse
import subprocess
import sys


def build_commands(python, fresh=False, only="", max_pages=None,
                   skip_crawl=False, skip_index=False):
    """Return the three pipeline commands without executing them (easy to test)."""
    commands = []
    if not skip_crawl:
        crawl = [python, "-m", "crawler.run_crawl"]
        if fresh:
            crawl.append("--fresh")
        if only:
            crawl += ["--only", only]
        if max_pages is not None:
            crawl += ["--max-pages", str(max_pages)]
        commands.append(crawl)
    commands.append([python, "-m", "crawler.crawl_report"])
    if not skip_index:
        commands.append([python, "-m", "indexer.build"])
    return commands


def run_commands(commands, runner=subprocess.run):
    """Run each pipeline stage and stop immediately if a stage fails."""
    for command in commands:
        print("+", " ".join(command))
        runner(command, check=True)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Run crawl -> crawler report -> indexer build in order."
    )
    parser.add_argument("--fresh", action="store_true",
                        help="start a new JSONL snapshot before crawling")
    parser.add_argument("--only", default="",
                        help="comma-separated site names for a smaller crawl")
    parser.add_argument("--max-pages", type=int, default=None,
                        help="override every per-site limit")
    parser.add_argument("--skip-crawl", action="store_true",
                        help="regenerate the report and index from existing data")
    parser.add_argument("--skip-index", action="store_true",
                        help="run crawl and report only (before indexer.build is merged)")
    args = parser.parse_args(argv)
    run_commands(build_commands(
        sys.executable,
        fresh=args.fresh,
        only=args.only,
        max_pages=args.max_pages,
        skip_crawl=args.skip_crawl,
        skip_index=args.skip_index,
    ))


if __name__ == "__main__":
    main()
