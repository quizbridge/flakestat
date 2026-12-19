"""Explain a pull request's failing tests using the history from the default branch."""
import json
import urllib.request

from flakestat.analysis import analyse, normalise

MARKER = "<!-- flakestat -->"


def explain_failures(history, current):
    """Markdown telling reviewers which of this run's failures are known flaky tests."""
    known = {r.test: r for r in analyse(history)}
    failed = sorted({rec["test"] for rec in current if normalise(rec) == "fail"})
    lines = [MARKER, "### flakestat", ""]
    if not failed:
        return "\n".join(lines + ["All tests passed in this run."]) + "\n"

    flaky, new = [], []
    for test in failed:
        r = known.get(test)
        if r and r.verdict in ("proven_flaky", "suspected_flaky"):
            lo, hi = r.interval
            kind = "proven" if r.verdict == "proven_flaky" else "suspected"
            flaky.append(f"| `{test}` | known flaky ({kind}) | fails {r.flake_rate:.0%} of runs "
                         f"(95% CI {lo:.0%}–{hi:.0%}) on code where it can pass |")
        elif r and r.verdict == "failing":
            new.append(f"| `{test}` | already failing before this PR | {'; '.join(r.evidence[:1])} |")
        elif r:
            new.append(f"| `{test}` | **new failure** | passed in all {r.runs} recorded runs |")
        else:
            new.append(f"| `{test}` | **new failure** | no history (new test?) |")

    lines.append(f"{len(failed)} test(s) failed in this run: {len(flaky)} known flaky, {len(failed) - len(flaky)} other.")
    if flaky and not new:
        lines.append("Every failure is a known flaky test, so this PR is probably not the cause. Re-run the job.")
    lines += ["", "| Test | Status | History |", "|---|---|---|"] + new + flaky
    return "\n".join(lines) + "\n"


def _request(method, url, token, body=None):
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}",
                                          "Accept": "application/vnd.github+json",
                                          "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read() or b"null")


def upsert_comment(api, repo, number, token, body):
    """Create the flakestat comment on a PR, or update it if it is already there."""
    base = f"{api}/repos/{repo}/issues/{number}/comments"
    page = 1
    while True:
        comments = _request("GET", f"{base}?per_page=100&page={page}", token)
        for c in comments:
            if MARKER in (c.get("body") or ""):
                return _request("PATCH", f"{api}/repos/{repo}/issues/comments/{c['id']}", token, {"body": body})
        if len(comments) < 100:
            return _request("POST", base, token, {"body": body})
        page += 1
