import argparse
import json
import os
import re
import sys
import urllib.error
from pathlib import Path

from flakestat.analysis import analyse, red_build_probability
from flakestat.backfill import backfill
from flakestat.junit import read_junit
from flakestat.pr import explain_failures, upsert_comment

LABELS = {"proven_flaky": "flaky (proven)", "suspected_flaky": "flaky (suspected)",
          "failing": "failing", "passing": "passing"}


def _natural(path):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", path.name)]


def prune(directory, keep_runs):
    """Delete all but the newest keep_runs files in each environment folder; return how many were deleted."""
    if keep_runs < 1:
        raise SystemExit("--keep-runs must be at least 1")
    removed = 0
    for env_dir in sorted(p for p in directory.iterdir() if p.is_dir()):
        files = sorted(env_dir.glob("*.jsonl"), key=_natural)
        for f in files[:-keep_runs]:
            f.unlink()
            removed += 1
    return removed


def load_history(paths):
    """Read JSON Lines history from files and from every *.jsonl under directories."""
    files = []
    for p in map(Path, paths):
        # numeric-aware order so run 1000 comes after run 999 (history order matters)
        files += sorted(p.rglob("*.jsonl"), key=_natural) if p.is_dir() else [p]
    records = []
    for f in files:
        with open(f, encoding="utf-8") as fh:
            records += [json.loads(line) for line in fh if line.strip()]
    return records


def markdown(reports, show_passing=False):
    shown = [r for r in reports if show_passing or r.verdict != "passing"]
    red = red_build_probability(reports)
    flaky = sum(r.verdict in ("proven_flaky", "suspected_flaky") for r in reports)
    lines = [
        "# flakestat report", "",
        f"{len(reports)} tests, {flaky} flaky. "
        f"Chance that a run with no real bug still goes red because of flaky tests: **{red:.1%}** "
        "(assumes flakes are independent).", "",
    ]
    if not shown:
        return "\n".join(lines + ["No flaky or failing tests found."]) + "\n"
    lines += ["| Test | Verdict | Runs | Failures | Flake rate (95% CI) | Evidence |",
              "|---|---|---:|---:|---|---|"]
    for r in shown:
        lo, hi = r.interval
        rate = f"{r.flake_rate:.1%} ({lo:.1%}–{hi:.1%})" if r.flake_runs else "–"
        evidence = "; ".join(r.evidence[:3]) + (f"; +{len(r.evidence) - 3} more" if len(r.evidence) > 3 else "")
        lines.append(f"| `{r.test}` | {LABELS[r.verdict]} | {r.runs} | {r.failures} | {rate} | {evidence} |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="flakestat", description="Find flaky tests in CI history.")
    sub = parser.add_subparsers(dest="command", required=True)

    ing = sub.add_parser("ingest", help="append JUnit XML results of one CI run to a history file")
    ing.add_argument("reports", nargs="+", help="JUnit XML files")
    ing.add_argument("--history", required=True, help="JSON Lines history file (created if missing)")
    ing.add_argument("--commit", required=True)
    ing.add_argument("--run", required=True, help="CI run id (e.g. GITHUB_RUN_ID-GITHUB_RUN_ATTEMPT)")
    ing.add_argument("--env", default="", help="job / matrix label, e.g. ubuntu-py3.12")

    ana = sub.add_parser("analyze", help="classify tests in a history file")
    ana.add_argument("history", nargs="+", help="history files or directories of *.jsonl files")
    ana.add_argument("--format", choices=["md", "json"], default="md")
    ana.add_argument("--all", action="store_true", help="also list passing tests")
    ana.add_argument("--fail-on-flaky", action="store_true", help="exit 1 if any test is proven flaky")

    prn = sub.add_parser("prune", help="keep only the newest runs per environment in a history directory")
    prn.add_argument("directory", help="history directory with one folder per environment")
    prn.add_argument("--keep-runs", type=int, required=True, help="runs to keep per environment")

    bf = sub.add_parser("backfill", help="build history from past GitHub Actions runs' JUnit artifacts")
    bf.add_argument("--repo", required=True, help="owner/name")
    bf.add_argument("--out", required=True, help="history directory to write into (e.g. history/)")
    bf.add_argument("--artifact", default=r"junit|test", help="regex for artifact names (default: junit|test)")
    bf.add_argument("--env", help="one environment label for all artifacts (default: the artifact name)")
    bf.add_argument("--workflow", help="workflow file name or id, e.g. ci.yml")
    bf.add_argument("--branch", help="only runs on this branch")
    bf.add_argument("--max-runs", type=int, default=100)

    prc = sub.add_parser("pr-comment", help="explain this run's failures using the recorded history")
    prc.add_argument("--history", nargs="+", required=True, help="history files or directories")
    prc.add_argument("--current", required=True, help="history file with only this run's results")
    prc.add_argument("--post", action="store_true",
                     help="create or update the PR comment (uses GITHUB_EVENT_PATH, GITHUB_REPOSITORY, "
                          "GITHUB_API_URL and FLAKESTAT_TOKEN)")

    args = parser.parse_args(argv)
    if args.command == "prune":
        removed = prune(Path(args.directory), args.keep_runs)
        print(f"{args.directory}: removed {removed} old run file(s)")
        return 0
    if args.command == "backfill":
        token = os.environ.get("FLAKESTAT_TOKEN") or os.environ.get("GITHUB_TOKEN")
        try:
            written, looked, problems = backfill(
                os.environ.get("GITHUB_API_URL", "https://api.github.com"), args.repo, token,
                args.out, args.artifact, args.env, args.workflow, args.branch, args.max_runs)
        except urllib.error.URLError as e:  # listing runs failed: nothing to do
            print(f"{args.repo}: GitHub API error: {getattr(e, 'reason', e)}", file=sys.stderr)
            return 1
        for p in problems:
            print(f"warning: {p}", file=sys.stderr)
        print(f"{args.out}: {written} run file(s) written from {looked} run(s)"
              + (f", {len(problems)} artifact(s) failed" if problems else ""))
        return 1 if problems else 0
    if args.command == "pr-comment":
        body = explain_failures(load_history(args.history), load_history([args.current]))
        print(body, end="")
        if args.post:
            with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
                number = json.load(f)["pull_request"]["number"]
            upsert_comment(os.environ.get("GITHUB_API_URL", "https://api.github.com"),
                           os.environ["GITHUB_REPOSITORY"], number, os.environ["FLAKESTAT_TOKEN"], body)
        return 0
    if args.command == "ingest":
        n = 0
        with open(args.history, "a", encoding="utf-8") as out:
            for path in args.reports:
                for rec in read_junit(path, args.commit, args.run, args.env):
                    out.write(json.dumps(rec) + "\n")
                    n += 1
        print(f"{args.history}: +{n} results")
        return 0

    try:
        reports = analyse(load_history(args.history))
    except (OSError, ValueError, KeyError) as e:
        print(f"{' '.join(args.history)}: {e}", file=sys.stderr)
        return 1
    if args.format == "json":
        print(json.dumps({"red_build_probability": round(red_build_probability(reports), 4),
                          "tests": [r.to_dict() for r in reports
                                    if args.all or r.verdict != "passing"]}, indent=2))
    else:
        print(markdown(reports, args.all), end="")
    return 1 if args.fail_on_flaky and any(r.verdict == "proven_flaky" for r in reports) else 0


if __name__ == "__main__":
    sys.exit(main())
