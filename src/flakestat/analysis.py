"""Classify tests from CI history and estimate how often they flake.

A history is a list of runs of single tests:
    {"test": "tests/test_x.py::test_y", "commit": "abc123", "run": "42", "env": "py3.12", "outcome": "pass"}

Evidence, strongest first:
- proven_flaky: the same commit in the same environment both passed and failed.
  Same code, same setup, different result -- nothing but nondeterminism explains it.
- suspected_flaky: a failure on one commit, with passes on the commits right
  before and after it in the same environment (and the failure never repeated).
- failing: the most recent result in some environment is a failure.
- passing: everything else (no failures, or failures that were later fixed).
"""
import math
from collections import defaultdict
from dataclasses import dataclass, field

OUTCOMES = {"pass": "pass", "passed": "pass", "fail": "fail", "failed": "fail", "error": "fail", "skip": None, "skipped": None}
VERDICTS = ["proven_flaky", "suspected_flaky", "failing", "passing"]
Z95 = 1.959963984540054


def wilson(failures, n, z=Z95):
    """95% Wilson score interval for a binomial proportion; (0, 1) when n == 0."""
    if n == 0:
        return 0.0, 1.0
    p = failures / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


@dataclass
class TestReport:
    test: str
    verdict: str
    runs: int
    failures: int
    flake_runs: int = 0          # runs on code where the test is known to pass
    flake_failures: int = 0      # failures among those runs
    evidence: list = field(default_factory=list)

    @property
    def flake_rate(self):
        return self.flake_failures / self.flake_runs if self.flake_runs else 0.0

    @property
    def interval(self):
        return wilson(self.flake_failures, self.flake_runs)

    def to_dict(self):
        lo, hi = self.interval
        return {"test": self.test, "verdict": self.verdict, "runs": self.runs, "failures": self.failures,
                "flake_rate": round(self.flake_rate, 4), "ci95": [round(lo, 4), round(hi, 4)],
                "evidence": self.evidence}


def normalise(record):
    outcome = OUTCOMES.get(str(record["outcome"]).lower(), "invalid")
    if outcome == "invalid":
        raise ValueError(f"unknown outcome {record['outcome']!r} for test {record.get('test')!r}")
    return outcome


def analyse(history):
    """Return one TestReport per test, most worrying first."""
    groups = defaultdict(lambda: defaultdict(list))  # test -> (env, commit) -> outcomes, in history order
    order = defaultdict(list)                        # test -> env -> commits in first-seen order
    for rec in history:
        outcome = normalise(rec)
        if outcome is None:
            continue
        test, env, commit = rec["test"], rec.get("env", ""), rec["commit"]
        key = (env, commit)
        if key not in groups[test]:
            order[test].append(key)
        groups[test][key].append(outcome)

    reports = [_report(test, groups[test], order[test]) for test in groups]
    reports.sort(key=lambda r: (VERDICTS.index(r.verdict), -r.interval[0], -r.failures, r.test))
    return reports


def _report(test, groups, keys):
    runs = sum(len(v) for v in groups.values())
    failures = sum(v.count("fail") for v in groups.values())
    r = TestReport(test, "passing", runs, failures)

    by_env = defaultdict(list)
    for env, commit in keys:
        by_env[env].append(commit)

    proven, suspected = [], []
    for (env, commit), outcomes in groups.items():
        if "pass" in outcomes:
            # code on which the test can pass: every failure here is a flake
            r.flake_runs += len(outcomes)
            r.flake_failures += outcomes.count("fail")
            if "fail" in outcomes:
                proven.append(f"{commit[:12]}{' [' + env + ']' if env else ''}: "
                              f"{outcomes.count('pass')} pass, {outcomes.count('fail')} fail")

    for env, commits in by_env.items():
        states = ["fail" if "pass" not in groups[(env, c)] else "pass" for c in commits]
        for i in range(1, len(commits) - 1):
            if states[i] == "fail" and states[i - 1] == "pass" and states[i + 1] == "pass":
                outcomes = groups[(env, commits[i])]
                r.flake_runs += len(outcomes)
                r.flake_failures += len(outcomes)
                suspected.append(f"{commits[i][:12]}{' [' + env + ']' if env else ''}: "
                                 f"failed between passing commits")
        if states and states[-1] == "fail":
            last = f"latest commit {commits[-1][:12]}{' [' + env + ']' if env else ''} fails"
            r.evidence.append(last)

    if proven:
        r.verdict = "proven_flaky"
    elif suspected:
        r.verdict = "suspected_flaky"
    elif r.evidence:
        r.verdict = "failing"
    r.evidence = proven + suspected + r.evidence
    return r


def red_build_probability(reports):
    """Chance that a run of code with no real bugs fails because of at least one flaky test.

    Assumes flakes are independent: P = 1 - prod(1 - p_i) over flaky tests.
    """
    p_all_green = 1.0
    for r in reports:
        if r.verdict in ("proven_flaky", "suspected_flaky"):
            p_all_green *= 1 - r.flake_rate
    return 1 - p_all_green
