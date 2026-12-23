import argparse
import glob
import json
import os
import re
import sys
import urllib.error
import xml.etree.ElementTree as ET
from pathlib import Path

from flaplog import scan as scanning
from flaplog.analysis import analyse, flaky_runs, normalise, red_build_probability, wilson
from flaplog.backfill import backfill
from flaplog.compare import compare
from flaplog.junit import read_junit
from flaplog.pr import MAX_ROWS as MAX_COMMENT_ROWS
from flaplog.pr import cell, code, explain_failures, failed_tests, upsert_comment

LABELS = {"proven_flaky": "flaky (proven)", "suspected_flaky": "flaky (suspected)",
          "failing": "failing", "recovered": "no longer flaky", "gone": "no longer run", "passing": "passing"}
QUIET = ("passing", "recovered", "gone")  # not worth a row
MAX_ROWS = 200  # a job summary is limited to 1 MiB


def _natural(path):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", path.name)]


def prune(directory, keep_runs):
    """Delete all but the files of the newest keep_runs runs in each environment folder; return how many were deleted."""
    if keep_runs < 1:
        raise SystemExit("--keep-runs must be at least 1")
    removed = 0
    for env_dir in sorted(p for p in directory.iterdir() if p.is_dir()):
        runs = {}
        for f in sorted(env_dir.glob("*.jsonl"), key=_natural):
            runs.setdefault("-".join(f.stem.split("-")[:2]), []).append(f)  # 100-1 and 100-1-2: two jobs of one run
        for f in [f for files in list(runs.values())[:-keep_runs] for f in files]:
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
            for n, line in enumerate(fh, 1):
                if line.strip():
                    try:
                        rec = json.loads(line)
                        rec["test"], rec["commit"] = str(rec["test"]), str(rec["commit"])
                        normalise(rec)
                    except (ValueError, TypeError, KeyError) as e:
                        raise ValueError(f"{f}, line {n}: not a result written by `flaplog ingest` ({e})") from None
                    records.append(rec)
    return records


def ingest(patterns, out, commit, run, env):
    """Append the results in all matching reports to the open file `out`; return (results, files read)."""
    results = read = 0
    paths = [p for pattern in patterns for p in ([pattern] if os.path.exists(pattern) else sorted(glob.glob(pattern, recursive=True)))]
    for path in {os.path.realpath(p): p for p in paths}.values():  # patterns can overlap
        try:
            records = list(read_junit(path, commit, run, env))
        except (OSError, ET.ParseError, ValueError, LookupError) as e:  # cut off when the tests crashed, odd encoding
            print(" ".join(f"warning: {path}: {e}".split()), file=sys.stderr)  # a line of its own could be a command to GitHub
            continue
        out.writelines(json.dumps(rec) + "\n" for rec in records)
        results += len(records)
        read += 1
    return results, read


def markdown(reports, history, show_all=False):
    shown = [r for r in reports if show_all or r.verdict not in QUIET]
    count = {v: sum(r.verdict == v for r in reports) for v in LABELS}
    runs, red, shared = flaky_runs(history, reports)
    lo, hi = wilson(red, runs)
    head = f"{len(reports)} tests, {count['proven_flaky'] + count['suspected_flaky']} flaky"
    head += f", {count['recovered']} no longer flaky." if count["recovered"] else "."
    if red:
        head += (f" Flaky tests failed in at least **{red} of {runs}** recorded runs." if any(r.unclear_failures for r in reports) else
                 f" Flaky tests failed in **{red} of {runs}** recorded runs ({red / runs:.1%}, 95% CI {lo:.1%}–{hi:.1%}).")
    lines = ["# flaplog report", "", head, ""]
    for env, run, n in shared[:3]:
        lines += [f"{n} tests flaked together in run {run}{' [' + env + ']' if env else ''}: "
                  "look for one shared cause (network, runner, service) before fixing them one by one.", ""]
    if not shown:
        return "\n".join(lines + ["No flaky or failing tests found."]) + "\n"
    lines += ["| Test | Verdict | Runs | Failures | Flake rate (95% CI) | Evidence |",
              "|---|---|---:|---:|---|---|"]
    for r in shown[:MAX_ROWS]:
        rate = r.rate_text if r.flake_runs else "–"
        evidence = "; ".join(r.evidence[:3]) + (f"; +{len(r.evidence) - 3} more" if len(r.evidence) > 3 else "")
        lines.append(f"| {code(r.test)} | {LABELS[r.verdict]} | {r.runs} | {r.failures} | {rate} | {cell(evidence)} |")
    if len(shown) > MAX_ROWS:
        lines += ["", f"… and {len(shown) - MAX_ROWS} more."]
    return "\n".join(lines) + "\n"


def compare_markdown(c, max_rows=MAX_ROWS):
    lines = ["# flaplog pass rates", ""]
    if not c.changes and not c.new:
        return "\n".join(lines + ["No test ran in this run."]) + "\n"
    if not c.changes:
        return "\n".join(lines + ["Nothing to compare: no test of this run has earlier results in the same environment."]) + "\n"
    runs = f"{c.baseline_runs} earlier run" + ("s" if c.baseline_runs > 1 else "")
    if c.interval is None:
        lines.append(f"No failures in this run or the {runs} ({len(c.changes)} tests compared).")
    else:
        verdict = "**the pass rate dropped**" if c.any_drop else "no clear drop"
        lines.append(f"This run against the {runs}: {verdict}.")
    shown = [x for x in c.changes if x.before[0] or x.now[0]]
    if shown:
        lines += ["", "| Test | Before | Now | Change in points (95% CI) | p | |", "|---|---:|---:|---:|---:|---|"]
    if len(c.changes) > 1 and shown:
        lines.append(f"| **all {len(c.changes)} tests** | {c.before:.1%} | {c.now:.1%} | {_points(c.now - c.before, c.interval)} "
                     f"| {_p(c.p)} | {'**dropped**' if c.dropped else ''} |")
    for x in shown[:max_rows]:
        (f0, n0), (f1, n1) = x.before, x.now
        lines.append(f"| {code(x.test)}{' [' + cell(x.env) + ']' if x.env else ''} | {n0 - f0}/{n0} ({1 - f0 / n0:.0%}) | {n1 - f1}/{n1} ({1 - f1 / n1:.0%}) "
                     f"| {_points(f0 / n0 - f1 / n1, x.interval)} | {_p(x.p)} | {'**dropped**' if x.dropped else ''} |")
    if len(shown) > max_rows:
        lines += ["", f"… and {len(shown) - max_rows} more."]
    if shown and not c.any_drop:
        lines += ["", "\"No clear drop\" is not proof that nothing changed: the lower end of each interval is the drop these results cannot rule out."]
    for what, tests in [("ran in the last recorded run but not in this one", c.missing), ("have no earlier results", c.new)]:
        if tests:
            lines += ["", f"{len(tests)} test(s) {what}: " + ", ".join(map(code, tests[:10]))
                      + (", …" if len(tests) > 10 else "") + "."]
    return "\n".join(lines) + "\n"


def _points(change, interval):
    return f"{100 * change:+.0f} ({100 * interval[0]:+.0f} to {100 * interval[1]:+.0f})"


def positive(text):
    if (n := int(text)) < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return n


def _p(p):
    return f"{p:.3f}" if p >= 0.001 else "<0.001"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="flaplog", description="Find flaky tests in CI history.")
    sub = parser.add_subparsers(dest="command", required=True)

    scn = sub.add_parser("scan", help="find unreliable CI jobs in any GitHub repository from its re-runs; nothing to set up")
    scn.add_argument("repo", help="owner/name")
    scn.add_argument("--max-runs", type=positive, default=1000, help="newest completed runs to look at (default: 1000)")
    scn.add_argument("--branch", help="only runs on this branch (default: all, pull requests included)")
    scn.add_argument("--format", choices=["md", "json"], default="md")

    ing = sub.add_parser("ingest", help="append JUnit XML results of one CI run to a history file")
    ing.add_argument("reports", nargs="+", help="JUnit XML files or glob patterns (** for any depth)")
    ing.add_argument("--history", required=True, help="JSON Lines history file (created if missing)")
    ing.add_argument("--commit", required=True)
    ing.add_argument("--run", required=True, help="CI run id (e.g. GITHUB_RUN_ID-GITHUB_RUN_ATTEMPT)")
    ing.add_argument("--env", default="", help="job / matrix label, e.g. ubuntu-py3.12")

    ana = sub.add_parser("analyze", help="classify tests in a history file")
    ana.add_argument("history", nargs="+", help="history files or directories of *.jsonl files")
    ana.add_argument("--format", choices=["md", "json"], default="md")
    ana.add_argument("--all", action="store_true", help="also list tests that pass, stopped flaking or no longer run")
    ana.add_argument("--fail-on-flaky", action="store_true", help="exit 1 if any test is proven flaky")

    cmp = sub.add_parser("compare", help="did pass rates drop in this run? For tests that are not expected to always pass")
    cmp.add_argument("--history", nargs="+", required=True, help="history files or directories (this run is left out if it is in there)")
    cmp.add_argument("--current", required=True, help="history file with only this run's results")
    cmp.add_argument("--last", type=positive, default=20, help="compare with this many of the newest runs per environment (default: 20)")
    cmp.add_argument("--format", choices=["md", "json"], default="md")
    cmp.add_argument("--fail-on-drop", action="store_true",
                     help="exit 1 if a pass rate dropped, or if there is a history but no test could be compared with it")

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
    bf.add_argument("--max-runs", type=positive, default=100)

    prc = sub.add_parser("pr-comment", help="explain this run's failures using the recorded history")
    prc.add_argument("--history", nargs="+", required=True, help="history files or directories")
    prc.add_argument("--current", required=True, help="history file with only this run's results")
    prc.add_argument("--compare", action="store_true", help="also say whether pass rates dropped (see compare)")
    prc.add_argument("--post", action="store_true",
                     help="create or update the PR comment (uses GITHUB_EVENT_PATH, GITHUB_REPOSITORY, "
                          "GITHUB_API_URL and FLAPLOG_TOKEN)")

    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # on Windows a file or pipe gets a code page that lacks most letters
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    try:
        return run(args)
    except (OSError, ValueError, re.error) as e:
        print(f"flaplog {args.command}: {e}", file=sys.stderr)
        return 1
    except KeyError as e:
        print(f"flaplog {args.command}: a result has no {e}", file=sys.stderr)
        return 1


def run(args):
    if args.command == "prune":
        removed = prune(Path(args.directory), args.keep_runs)
        print(f"{args.directory}: removed {removed} old run file(s)")
        return 0
    if args.command == "scan":
        token = os.environ.get("FLAPLOG_TOKEN") or os.environ.get("GITHUB_TOKEN")
        try:
            result = scanning.scan(os.environ.get("GITHUB_API_URL", "https://api.github.com"), args.repo, token,
                                   args.max_runs, args.branch, lambda text: print(f"{args.repo}: {text} ...", file=sys.stderr))
        except urllib.error.URLError as e:
            status = getattr(e, "code", None)
            hint = {404: " (no such repository, or it is private: set FLAPLOG_TOKEN)", 401: " (the token is not valid)"}.get(status, "")
            if status in (403, 429):
                hint = " (rate limit: wait an hour, use a smaller --max-runs" + ("" if token else ", or set FLAPLOG_TOKEN to any GitHub token") + ")"
            print(f"{args.repo}: GitHub API error: {getattr(e, 'reason', e)}{hint}", file=sys.stderr)
            return 1
        print(json.dumps(scanning.to_dict(result), indent=2) if args.format == "json" else scanning.markdown(result), end="")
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
              + (f", {len(problems)} problem(s)" if problems else ""))
        return 1 if problems else 0
    if args.command == "pr-comment":
        current = load_history([args.current])
        history = load_history(args.history)
        rates = compare(history, current) if args.compare else None
        body = explain_failures(history, current, dropped=bool(rates and rates.any_drop))
        if rates:
            body += "\n" + compare_markdown(rates, MAX_COMMENT_ROWS).replace("# flaplog pass rates", "#### Pass rates")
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

    if args.command == "compare":
        history, current = load_history(args.history), load_history([args.current])
        result = compare(history, current, args.last)
        ran = any(map(normalise, current))
        if args.format == "json":
            print(json.dumps({"baseline_runs": result.baseline_runs, "dropped": result.any_drop,
                              "all_tests": {"before": round(result.before, 4), "now": round(result.now, 4), "p": round(result.p, 6),
                                            "ci95": result.interval and [round(x, 4) for x in result.interval], "dropped": result.dropped},
                              "tests": [{"test": c.test, "env": c.env, "before": [c.before[1] - c.before[0], c.before[1]],
                                         "now": [c.now[1] - c.now[0], c.now[1]], "ci95": [round(x, 4) for x in c.interval],
                                         "p": round(c.p, 6), "dropped": c.dropped} for c in result.changes],
                              "missing": result.missing, "new": result.new}, indent=2))
        else:
            print(compare_markdown(result), end="")
        # tests that were skipped or crashed must not look like tests that are fine
        return 1 if args.fail_on_drop and (result.any_drop or not ran or (result.baseline_runs and not result.changes)) else 0

    history = load_history(args.history)
    reports = analyse(history)
    if args.format == "json":
        runs, red, _ = flaky_runs(history, reports)
        print(json.dumps({"runs": runs, "runs_with_flaky_failures": red,
                          "red_build_probability": round(red_build_probability(reports), 4),
                          "tests": [r.to_dict() for r in reports
                                    if args.all or r.verdict not in QUIET]}, indent=2))
    else:
        print(markdown(reports, history, args.all), end="")
    return 1 if args.fail_on_flaky and any(r.verdict == "proven_flaky" for r in reports) else 0


if __name__ == "__main__":
    sys.exit(main())
