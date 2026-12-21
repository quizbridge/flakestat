"""Explain a pull request's failing tests using the history from the default branch."""
import json
import urllib.request

from flaplog.analysis import FLAKY, analyse, normalise

MARKER = "<!-- flaplog -->"
MAX_ROWS = 50  # GitHub refuses comments over 65,536 characters


def code(name):
    """A test name as code in a Markdown table cell. Names can hold | and ` (parametrised tests)."""
    name = " ".join(name.split()).replace("|", "\\|")
    name = name if len(name) <= 200 else name[:199] + "…"
    return f"`` {name} ``" if "`" in name else f"`{name}`"


def failed_tests(current):
    """Tests that ended this run as failures, in any environment; passing on a retry is not a failure."""
    ended = {}
    for rec in current:
        outcome = normalise(rec)
        key, attempt = (rec["test"], rec.get("env", ""), rec.get("sample")), rec.get("attempt", 0)
        if outcome is None:
            continue
        before = ended.get(key, (-1, ""))
        if attempt > before[0] or (attempt == before[0] and outcome == "fail"):
            ended[key] = (attempt, outcome)
    return sorted({test for (test, *_), (_, outcome) in ended.items() if outcome == "fail"})


def explain_failures(history, current, dropped=False):
    """Markdown telling reviewers which of this run's failures are known flaky tests.

    dropped: tests fail more often than before, so a known flaky failure may still come from the PR.
    """
    known = {r.test: r for r in analyse(history)}
    failed = failed_tests(current)
    lines = [MARKER, "### flaplog", ""]
    if not failed:
        return "\n".join(lines + ["All tests passed in this run."]) + "\n"

    flaky, new = [], []
    for test in failed:
        r = known.get(test)
        if r and r.verdict in FLAKY:
            lo, hi = r.interval
            kind = "proven" if r.verdict == "proven_flaky" else "suspected"
            flaky.append(f"| {code(test)} | known flaky ({kind}) | fails {r.flake_rate:.0%} of runs "
                         f"(95% CI {lo:.0%}–{hi:.0%}) on code where it can pass |")
        elif r and r.verdict == "failing":
            new.append(f"| {code(test)} | already failing before this PR | {'; '.join(r.evidence[:1])} |")
        elif r and r.verdict == "recovered":
            new.append(f"| {code(test)} | **new failure** | {r.evidence[0]} |")
        elif r:
            new.append(f"| {code(test)} | **new failure** | {'passed in all' if not r.failures else 'passing again after failing in some of'} "
                       f"{r.runs} recorded runs |")
        else:
            new.append(f"| {code(test)} | **new failure** | no history (new test?) |")

    lines.append(f"{len(failed)} test(s) failed in this run: {len(flaky)} known flaky, {len(failed) - len(flaky)} other.")
    if flaky and not new and not dropped:
        lines.append("Every failure is a known flaky test, so this PR is probably not the cause. Re-run the job.")
    rows = new + flaky
    lines += ["", "| Test | Status | History |", "|---|---|---|"] + rows[:MAX_ROWS]
    if len(rows) > MAX_ROWS:
        lines += ["", f"… and {len(rows) - MAX_ROWS} more."]
    return "\n".join(lines) + "\n"


def _request(method, url, token, body=None):
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}",
                                          "Accept": "application/vnd.github+json",
                                          "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read() or b"null")


def upsert_comment(api, repo, number, token, body, create=True):
    """Update the flaplog comment on a PR; if there is none, create it unless create is False."""
    base = f"{api}/repos/{repo}/issues/{number}/comments"
    page = 1
    while True:
        comments = _request("GET", f"{base}?per_page=100&page={page}", token)
        for c in comments:
            if MARKER in (c.get("body") or ""):
                return _request("PATCH", f"{api}/repos/{repo}/issues/comments/{c['id']}", token, {"body": body})
        if len(comments) < 100:
            return _request("POST", base, token, {"body": body}) if create else None
        page += 1
