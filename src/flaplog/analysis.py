"""Classify tests from CI history and estimate how often they flake.

A history is a list of runs of single tests:
    {"test": "tests/test_x.py::test_y", "commit": "abc123", "run": "42", "env": "py3.12", "outcome": "pass"}

Evidence, strongest first:
- proven_flaky: the same commit in the same environment both passed and failed, in
  different runs (or in different attempts of a test runner that retries).
  Same code, same setup, different result -- nothing but nondeterminism explains it.
- suspected_flaky: a failure on one commit, with passes on the commits right
  before and after it in the same environment, and the failure was never repeated.
  Not when TOGETHER or more tests did this on the same commit: that is a broken commit.
- failing: the most recent result in some environment is a failure.
- recovered: was flaky, but has passed so often since the last flake that it would
  have failed again by now (see _recovered).
- gone: was flaky or failing, and has not run since then (see _gone): deleted or renamed.
- passing: everything else (no failures, or failures that were later fixed).

Two results of one test in the same run are not proof: they are usually two tests with the
same name. They count as one result, a failure if either failed. Only an explicit "attempt" or
"sample" in the record (reruns and repetitions inside the test runner) keeps them apart.
"""
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field

OUTCOMES = {"pass": "pass", "passed": "pass", "fail": "fail", "failed": "fail", "error": "fail", "skip": None, "skipped": None}
VERDICTS = ["proven_flaky", "suspected_flaky", "failing", "recovered", "gone", "passing"]
FLAKY = ("proven_flaky", "suspected_flaky")
GONE = 10  # runs without a test after which it may count as deleted
TOGETHER = 5  # this many tests failing at once point to one shared cause, not to that many flaky tests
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
    unclear_failures: int = 0    # failures that may be flakes or a real bug; if there are any, the rate is a lower bound
    evidence: list = field(default_factory=list)
    flaked_in: set = field(default_factory=set)  # (env, run) of the flakes counted above

    @property
    def flake_rate(self):
        return self.flake_failures / self.flake_runs if self.flake_runs else 0.0

    @property
    def rate_text(self):
        if self.unclear_failures:
            return f"at least {self.flake_rate:.1%}"
        lo, hi = self.interval
        return f"{self.flake_rate:.1%} ({lo:.1%}–{hi:.1%})"

    @property
    def interval(self):
        return wilson(self.flake_failures, self.flake_runs)

    def to_dict(self):
        lo, hi = self.interval
        return {"test": self.test, "verdict": self.verdict, "runs": self.runs, "failures": self.failures,
                "flake_rate": round(self.flake_rate, 4), "ci95": None if self.unclear_failures else [round(lo, 4), round(hi, 4)],
                "unclear_failures": self.unclear_failures, "evidence": self.evidence}


def normalise(record):
    outcome = OUTCOMES.get(str(record["outcome"]).lower(), "invalid")
    if outcome == "invalid":
        raise ValueError(f"unknown outcome {record['outcome']!r} for test {record.get('test')!r}")
    return outcome


def _results(history):
    """test -> env -> commit -> [(run, outcome)], commits and runs in first-seen order, one outcome per run attempt."""
    tests = defaultdict(lambda: defaultdict(lambda: defaultdict(dict)))
    for i, rec in enumerate(history):
        outcome = normalise(rec)
        if outcome is None:
            continue
        run = rec.get("run", f"#{i}")
        attempts = tests[rec["test"]][rec.get("env", "")][rec["commit"]]
        key = (run, rec.get("attempt", 0), rec.get("sample", 0))
        attempts[key] = "fail" if "fail" in (outcome, attempts.get(key)) else "pass"
    return {t: {e: {c: [(run, o) for (run, *_), o in a.items()] for c, a in commits.items()}
                for e, commits in envs.items()} for t, envs in tests.items()}


def _isolated(commits):
    """Commits with one result, a failure, right between two commits that passed. Failing twice is no accident."""
    names = list(commits)
    failed = [all(o == "fail" for _, o in commits[c]) for c in names]
    return [names[i] for i in range(1, len(names) - 1)
            if failed[i] and len(commits[names[i]]) == 1 and not failed[i - 1] and not failed[i + 1]]


def _recovered(outcomes):
    """Did the flaking stop? outcomes: results on code where the test can pass, oldest first.

    Take a cautious (low) estimate of the flake rate up to the last flake: the lower end of its
    95% interval. If that many clean runs since then had less than a 5% chance at that rate,
    the test is not flaking any more.
    """
    last = max(i for i, o in enumerate(outcomes) if o == "fail")
    rate = wilson(outcomes.count("fail"), last + 1)[0]
    clean = len(outcomes) - 1 - last
    return clean if (1 - rate) ** clean < 0.05 else 0


def _gone(ran, order):
    """In how many runs since its last result did a test not run? 0 if it may well come back.

    A test that only runs now and then has been away before, so the pause must be longer than any earlier one.
    """
    at = sorted({order[run] for run in ran})
    pause = len(order) - 1 - at[-1]
    return pause if pause >= GONE and pause > max((b - a for a, b in zip(at, at[1:])), default=0) else 0


def analyse(history):
    """Return one TestReport per test, most worrying first."""
    results = _results(history)
    order = defaultdict(dict)  # env -> run -> its place
    for i, rec in enumerate(history):
        runs = order[rec.get("env", "")]
        runs.setdefault(rec.get("run", f"#{i}"), len(runs))
    together = Counter((env, c) for envs in results.values() for env, commits in envs.items() for c in _isolated(commits))
    reports = [_report(test, envs, together, order) for test, envs in results.items()]
    reports.sort(key=lambda r: (VERDICTS.index(r.verdict), -r.interval[0], -r.failures, r.test))
    return reports


def _report(test, envs, together, order):
    everything = [o for commits in envs.values() for results in commits.values() for _, o in results]
    r = TestReport(test, "passing", len(everything), everything.count("fail"))
    proven, suspected, failing, recovered, gone = [], [], [], [], []
    counted = {True: [], False: []}  # is the environment still flaky? -> [(env, run, outcome)]
    unclear = 0

    for env, commits in envs.items():
        where = f" [{env}]" if env else ""
        alone = _isolated(commits)
        isolated = [c for c in alone if together[env, c] < TOGETHER]
        on_good_code, here_proven, here_suspected = [], [], []
        for commit, results in commits.items():
            outcomes = [o for _, o in results]
            if "pass" in outcomes or commit in isolated:
                # code on which the test can pass: every failure here is a flake
                on_good_code += [(env, run, o) for run, o in results]
            if "pass" in outcomes and "fail" in outcomes:
                here_proven.append(f"{commit[:12]}{where}: {outcomes.count('pass')} pass, {outcomes.count('fail')} fail")
            elif commit in isolated:
                here_suspected.append(f"{commit[:12]}{where}: failed between passing commits")
        last_commit = list(commits)[-1]
        fails = all(o == "fail" for _, o in commits[last_commit])
        clean = _recovered([o for _, _, o in on_good_code]) if here_proven or here_suspected else 0
        away = _gone([run for results in commits.values() for run, _ in results], order[env])
        if away and (fails or not clean and (here_proven or here_suspected)):
            gone.append(f"{'failing' if fails else 'flaky'} earlier, but not in the last {away} runs{where}")
            fails, clean = False, away
        elif clean:
            recovered.append(f"flaky earlier, no flake in the last {clean} runs{where}")
        else:
            proven += here_proven
            suspected += here_suspected
            if here_proven or here_suspected:  # failed once, and so did a neighbour: nobody knows why
                unclear += sum(len(commits[c]) == 1 and commits[c][0][1] == "fail" and c not in alone for c in list(commits)[1:-1])
        counted[not clean] += on_good_code
        if fails:
            failing.append(f"latest commit {last_commit[:12]}{where} fails")

    r.verdict = ("proven_flaky" if proven else "suspected_flaky" if suspected else "failing" if failing
                 else "recovered" if recovered else "gone" if gone else "passing")
    r.evidence = proven + suspected + failing + recovered + gone
    # a rate that is over does not belong in the current one
    runs = counted[True] if proven or suspected else counted[True] + counted[False]
    r.flake_runs, r.flake_failures = len(runs), sum(o == "fail" for _, _, o in runs)
    if r.verdict in FLAKY:
        r.flaked_in = {(env, run) for env, run, o in runs if o == "fail"}
        r.unclear_failures = unclear
    return r


def red_build_probability(reports):
    """Chance that a run of code with no real bugs fails because of at least one flaky test.

    Assumes flakes are independent: P = 1 - prod(1 - p_i) over flaky tests. An outage that fails many
    tests at once breaks that assumption and makes this far too high; flaky_runs() counts instead.
    """
    p_all_green = 1.0
    for r in reports:
        if r.verdict in FLAKY:
            p_all_green *= 1 - r.flake_rate
    return 1 - p_all_green


def flaky_runs(history, reports):
    """Count recorded runs: (all, with at least one flaky failure, [(env, run, tests that flaked together)])."""
    total = {(rec.get("env", ""), rec.get("run", f"#{i}")) for i, rec in enumerate(history)}
    flakes = Counter(key for r in reports for key in r.flaked_in)
    shared = [(env, run, n) for (env, run), n in flakes.most_common() if n >= TOGETHER]
    return len(total), len(flakes), shared
