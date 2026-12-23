"""Find unreliable CI jobs in any GitHub repository, without setting anything up there.

When a job fails and someone presses "Re-run jobs", GitHub keeps every attempt. The same commit failed and
then passed: that is proof of a flake, and it is already recorded for every repository that uses GitHub
Actions. This reads it. It sees jobs, not single tests, and only failures that somebody re-ran, so all
counts are lower bounds.
"""
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from flaplog.analysis import wilson
from flaplog.backfill import _json
from flaplog.pr import code

FAILED = ("failure", "timed_out")
MAX_ROWS = 30


@dataclass
class Job:
    workflow: str
    name: str
    runs: int                 # completed runs of the workflow that were looked at
    flaked: int = 0           # runs in which the job failed and then passed on the same commit
    lost: timedelta = timedelta()  # run time of the failed attempts
    steps: Counter = field(default_factory=Counter)  # failing step -> how often
    example: str = ""         # link to the newest failed attempt

    def to_dict(self):
        lo, hi = wilson(self.flaked, self.runs)
        return {"workflow": self.workflow, "job": self.name, "flaked_runs": self.flaked, "runs": self.runs,
                "ci95": [round(lo, 4), round(hi, 4)], "lost_minutes": round(self.lost.total_seconds() / 60, 1),
                "failing_steps": dict(self.steps.most_common()), "example": self.example}


@dataclass
class Scan:
    repo: str
    runs: int = 0
    first: str = ""           # dates of the oldest and newest run looked at
    last: str = ""
    rerun: int = 0            # runs that were run more than once
    unread: int = 0           # of those, runs whose jobs GitHub could not deliver
    flaked: int = 0           # runs with at least one flaked job
    lost: timedelta = timedelta()
    waited: list = field(default_factory=list)  # per flaked run: from the first failure to the pass
    jobs: list = field(default_factory=list)


def _time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def _jobs(api, repo, token, run_id):
    """All attempts of all jobs of a run.

    GitHub gives up ("502 Bad Gateway") on a page of 100 jobs when they have many steps; smaller pages work.
    """
    for size, tries in ((100, 1), (30, 2), (10, 4)):
        url = f"{api}/repos/{repo}/actions/runs/{run_id}/jobs?filter=all&per_page={size}&page="
        page, found = 1, []
        try:
            while True:
                batch = _json(url + str(page), token, tries=tries).get("jobs", [])
                found += batch
                if len(batch) < size:
                    return found
                page += 1
        except urllib.error.HTTPError as e:
            if e.code < 500 or size == 10:
                raise


def _runs(api, repo, token, limit, branch):
    """The newest completed runs. One query lists at most 1000, so go on from the oldest one found."""
    query = f"{api}/repos/{repo}/actions/runs?status=completed&per_page=100"
    if branch:
        query += f"&branch={urllib.request.quote(branch, safe='')}"
    found, until = {}, ""
    while len(found) < limit:
        before = len(found)
        for page in range(1, 11):
            batch = _json(f"{query}{until}&page={page}", token).get("workflow_runs", [])
            found.update((r["id"], r) for r in batch)
            if len(batch) < 100:
                return list(found.values())[:limit]
            if len(found) >= limit:
                break
        if len(found) == before:
            break
        until = "&created=" + urllib.request.quote("<=" + min(r["created_at"] for r in found.values()))
    return list(found.values())[:limit]


def _follow_up(job, jobs):
    """Is this a job that only reports that others failed ("all checks passed?")?

    It fails within a minute, and starts after another job of the same attempt has failed.
    """
    start, end = _time(job["started_at"]), _time(job["completed_at"])
    return bool(start and end) and end - start < timedelta(minutes=1) and any(
        o["name"] != job["name"] and o["run_attempt"] == job["run_attempt"] and o["conclusion"] in FAILED
        and _time(o["completed_at"]) and _time(o["completed_at"]) <= start for o in jobs)


def flakes(jobs):
    """(failed attempts, the pass that followed) for each job name that failed and later passed.

    jobs: all attempts of all jobs of one run. All attempts of a run use the same commit.
    """
    by_name = defaultdict(list)
    for job in jobs:
        by_name[job["name"]].append(job)
    for attempts in by_name.values():
        attempts.sort(key=lambda j: j["run_attempt"])
        numbers = [j["run_attempt"] for j in attempts]
        if len(set(numbers)) < len(numbers):  # two jobs with one name: no telling which is which
            continue
        failed = []
        for job in attempts:
            if job["conclusion"] in FAILED:
                # a failed job that was not run again is listed once more, with its old times
                if not failed or job["started_at"] != failed[-1]["started_at"]:
                    failed.append(job)
            elif job["conclusion"] == "success" and failed:
                if not all(_follow_up(f, jobs) for f in failed):
                    yield failed, job
                break


def _workflow(run):
    return run["name"] or run.get("path") or "(no name)"  # GitHub allows null here


def scan(api, repo, token, max_runs=1000, branch=None, progress=lambda text: None):
    """Look at the newest completed runs (pull requests included: a re-run does not change the commit)."""
    progress(f"listing up to {max_runs} runs")
    runs = _runs(api, repo, token, max_runs, branch)
    progress(f"looking at the {sum(r['run_attempt'] > 1 for r in runs)} runs that were run again")
    result = Scan(repo, len(runs))
    if runs:
        dates = sorted(r["created_at"][:10] for r in runs)
        result.first, result.last = dates[0], dates[-1]
    # skipped, cancelled and never started runs could not show a flake
    per_workflow = Counter(_workflow(r) for r in runs if r["conclusion"] in ("success", *FAILED))
    found = {}
    for run in runs:
        if run["run_attempt"] < 2:
            continue
        result.rerun += 1
        # a run whose jobs passed before and that was run again counts only if a job failed first
        try:
            flaked = list(flakes(_jobs(api, repo, token, run["id"])))
        except urllib.error.HTTPError as e:
            if e.code < 500:
                raise
            result.unread, error = result.unread + 1, e
            continue
        if not flaked:
            continue
        result.flaked += 1
        waits = []
        for failed, passed in flaked:
            key = (_workflow(run), failed[0]["name"])
            job = found.setdefault(key, Job(*key, per_workflow[key[0]]))
            job.flaked += 1
            for attempt in failed:
                start, end = _time(attempt["started_at"]), _time(attempt["completed_at"])
                if start and end and end > start:
                    job.lost += end - start
                    result.lost += end - start
                step = next((s["name"] for s in attempt.get("steps") or [] if s["conclusion"] in FAILED), None)
                if step:
                    job.steps[step] += 1
            job.example = job.example or failed[-1]["html_url"]  # runs come newest first
            if _time(failed[0]["completed_at"]) and _time(passed["completed_at"]):
                waits.append(_time(passed["completed_at"]) - _time(failed[0]["completed_at"]))
        if waits:
            result.waited.append(max(waits))
    if result.unread and result.unread == result.rerun:
        raise error
    for job in found.values():  # the last attempt of a flaked run can still have been cancelled
        job.runs = max(job.runs, job.flaked)
    result.jobs = sorted(found.values(), key=lambda j: (-j.flaked, -j.lost, j.workflow, j.name))
    return result


def _duration(d):
    minutes = round(d.total_seconds() / 60)
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60} min" if minutes < 48 * 60 else f"{minutes // 1440} days"


def markdown(s):
    lines = [f"# flaplog scan: {s.repo}", ""]
    if not s.runs:
        return "\n".join(lines + ["No completed GitHub Actions runs found."]) + "\n"
    lines += [f"{s.runs} completed runs from {s.first} to {s.last}; {s.rerun} of them were run again.", ""]
    days = (datetime.fromisoformat(s.last) - datetime.fromisoformat(s.first)).days + 1
    if days < 7 and s.runs >= 500:
        lines += [f"This is a busy repository: these runs cover {days} day(s). For a longer period use a larger `--max-runs` "
                  "(100 runs cost one API request; without a token GitHub allows 60 an hour).", ""]
    if s.unread:
        lines += [f"GitHub could not deliver the jobs of {s.unread} of the {s.rerun} runs that were run again; they are not counted below.", ""]
    if not s.flaked:
        return "\n".join(lines + ["No job failed and then passed on the same commit. Failures that nobody re-ran are not visible here."]) + "\n"
    lo, hi = wilson(s.flaked, s.runs)
    wait = sorted(s.waited)
    lines += [f"In **{s.flaked} run(s)** ({s.flaked / s.runs:.1%}, 95% CI {lo:.1%}–{hi:.1%}) a job failed and then passed on the same commit; "
              "the code alone did not cause those failures.", ""]
    lines += [f"The failed attempts ran for **{_duration(s.lost)}**" + (
        f"; from the first failure to the pass took {_duration(wait[len(wait) // 2])} (median)." if wait else "."), ""]
    lines += ["| Job | Flaked in runs | 95% CI | Failed run time | Failing step | Newest |", "|---|---:|---:|---:|---|---|"]
    for j in s.jobs[:MAX_ROWS]:
        lo, hi = wilson(j.flaked, j.runs)
        step = "; ".join(code(name) + (f" ({n}×)" if n > 1 else "") for name, n in j.steps.most_common(2)) or "–"
        lines.append(f"| {code(j.workflow + ' / ' + j.name)} | {j.flaked} of {j.runs} | {lo:.1%}–{hi:.1%} | {_duration(j.lost)} | {step} "
                     f"| [log]({j.example}) |")
    if len(s.jobs) > MAX_ROWS:
        lines += ["", f"… and {len(s.jobs) - MAX_ROWS} more jobs."]
    lines += ["", "Only failures that somebody re-ran are counted, so the real numbers are higher. "
              "To see which *tests* flake, add the [flaplog action](https://github.com/tarisoy/flaplog#github-action)."]
    return "\n".join(lines) + "\n"


def to_dict(s):
    return {"repo": s.repo, "runs": s.runs, "from": s.first, "to": s.last, "rerun": s.rerun, "unread": s.unread, "flaked_runs": s.flaked,
            "lost_minutes": round(s.lost.total_seconds() / 60, 1), "jobs": [j.to_dict() for j in s.jobs]}
