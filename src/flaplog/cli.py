import argparse
import glob
import json
import os
import re
import sys
import urllib.error
import xml.etree.ElementTree as ET
from pathlib import Path

from flaplog.analysis import analyse, flaky_runs, red_build_probability, wilson
from flaplog.backfill import backfill
from flaplog.junit import read_junit
from flaplog.pr import code, explain_failures, failed_tests, upsert_comment

LABELS = {"proven_flaky": "flaky (proven)", "suspected_flaky": "flaky (suspected)",
          "failing": "failing", "recovered": "no longer flaky", "passing": "passing"}
MAX_ROWS = 200  # a job summary is limited to 1 MiB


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


def ingest(patterns, out, commit, run, env):
    """Append the results in all matching reports to the open file `out`; return (results, files read)."""
    results = read = 0
    for pattern in patterns:
        for path in [pattern] if os.path.exists(pattern) else sorted(glob.glob(pattern, recursive=True)):
            try:
                records = list(read_junit(path, commit, run, env))
            except (OSError, ET.ParseError) as e:  # e.g. cut off when the test process crashed
                print(f"warning: {path}: {e}", file=sys.stderr)
                continue
            out.writelines(json.dumps(rec) + "\n" for rec in records)
            results += len(records)
            read += 1
    return results, read


def markdown(reports, history, show_all=False):
    shown = [r for r in reports if show_all or r.verdict not in ("passing", "recovered")]
    count = {v: sum(r.verdict == v for r in reports) for v in LABELS}
    runs, red, shared = flaky_runs(history, reports)
    lo, hi = wilson(red, runs)
    head = f"{len(reports)} tests, {count['proven_flaky'] + count['suspected_flaky']} flaky"
    head += f", {count['recovered']} no longer flaky." if count["recovered"] else "."
    if red:
        head += (f" Flaky tests failed in **{red} of {runs}** recorded runs "
                 f"({red / runs:.1%}, 95% CI {lo:.1%}–{hi:.1%}).")
    lines = ["# flaplog report", "", head, ""]
    for env, run, n in shared[:3]:
        lines += [f"{n} tests flaked together in run {run}{' [' + env + ']' if env else ''}: "
                  "look for one shared cause (network, runner, service) before fixing them one by one.", ""]
    if not shown:
        return "\n".join(lines + ["No flaky or failing tests found."]) + "\n"
    lines += ["| Test | Verdict | Runs | Failures | Flake rate (95% CI) | Evidence |",
              "|---|---|---:|---:|---|---|"]
    for r in shown[:MAX_ROWS]:
        lo, hi = r.interval
        rate = f"{r.flake_rate:.1%} ({lo:.1%}–{hi:.1%})" if r.flake_runs else "–"
        evidence = "; ".join(r.evidence[:3]) + (f"; +{len(r.evidence) - 3} more" if len(r.evidence) > 3 else "")
        lines.append(f"| {code(r.test)} | {LABELS[r.verdict]} | {r.runs} | {r.failures} | {rate} | {evidence} |")
    if len(shown) > MAX_ROWS:
        lines += ["", f"… and {len(shown) - MAX_ROWS} more."]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="flaplog", description="Find flaky tests in CI history.")
    sub = parser.add_subparsers(dest="command", required=True)

    ing = sub.add_parser("ingest", help="append JUnit XML results of one CI run to a history file")
    ing.add_argument("reports", nargs="+", help="JUnit XML files or glob patterns (** for any depth)")
    ing.add_argument("--history", required=True, help="JSON Lines history file (created if missing)")
    ing.add_argument("--commit", required=True)
    ing.add_argument("--run", required=True, help="CI run id (e.g. GITHUB_RUN_ID-GITHUB_RUN_ATTEMPT)")
    ing.add_argument("--env", default="", help="job / matrix label, e.g. ubuntu-py3.12")

    ana = sub.add_parser("analyze", help="classify tests in a history file")
    ana.add_argument("history", nargs="+", help="history files or directories of *.jsonl files")
    ana.add_argument("--format", choices=["md", "json"], default="md")
    ana.add_argument("--all", action="store_true", help="also list passing and no longer flaky tests")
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
    bf.add_argument("--branch", help="only runs on this branch (default: the default branch; '*' for all branches)")
    bf.add_argument("--max-runs", type=int, default=100)

    prc = sub.add_parser("pr-comment", help="explain this run's failures using the recorded history")
    prc.add_argument("--history", nargs="+", required=True, help="history files or directories")
    prc.add_argument("--current", required=True, help="history file with only this run's results")
    prc.add_argument("--post", action="store_true",
                     help="create or update the PR comment (uses GITHUB_EVENT_PATH, GITHUB_REPOSITORY, "
                          "GITHUB_API_URL and FLAPLOG_TOKEN)")

    args = parser.parse_args(argv)
    if args.command == "prune":
        removed = prune(Path(args.directory), args.keep_runs)
        print(f"{args.directory}: removed {removed} old run file(s)")
        return 0
    if args.command == "backfill":
        token = os.environ.get("FLAPLOG_TOKEN") or os.environ.get("GITHUB_TOKEN")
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
        current = load_history([args.current])
        body = explain_failures(load_history(args.history), current)
        print(body, end="")
        if args.post:
            with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
                number = json.load(f)["pull_request"]["number"]
            upsert_comment(os.environ.get("GITHUB_API_URL", "https://api.github.com"),
                           os.environ["GITHUB_REPOSITORY"], number, os.environ["FLAPLOG_TOKEN"], body,
                           create=bool(failed_tests(current)))  # no comment on a PR that never failed
        return 0
    if args.command == "ingest":
        with open(args.history, "a", encoding="utf-8") as out:
            n, files = ingest(args.reports, out, args.commit, args.run, args.env)
        if not files:
            print(f"no readable JUnit files match {' '.join(args.reports)}", file=sys.stderr)
            return 1
        print(f"{args.history}: +{n} results from {files} file(s)")
        return 0

    try:
        history = load_history(args.history)
        reports = analyse(history)
    except (OSError, ValueError, KeyError) as e:
        print(f"{' '.join(args.history)}: {e}", file=sys.stderr)
        return 1
    if args.format == "json":
        runs, red, _ = flaky_runs(history, reports)
        print(json.dumps({"runs": runs, "runs_with_flaky_failures": red,
                          "red_build_probability": round(red_build_probability(reports), 4),
                          "tests": [r.to_dict() for r in reports
                                    if args.all or r.verdict not in ("passing", "recovered")]}, indent=2))
    else:
        print(markdown(reports, history, args.all), end="")
    return 1 if args.fail_on_flaky and any(r.verdict == "proven_flaky" for r in reports) else 0


if __name__ == "__main__":
    sys.exit(main())
