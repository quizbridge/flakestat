"""Did a test's pass rate drop, or is this run just unlucky?

For tests that are not expected to pass every time (calls to a language model, simulations, anything
sampled), "failed" says little; the question is whether they fail more often than before.

The baseline is the newest runs in the history, the other side is the current run. Each test in each
environment is a stratum of its own, so an easy test is never compared with a hard one.

- One test: Fisher's exact test, one-sided.
- All tests together: the same test summed over strata (the exact form of Cochran-Mantel-Haenszel):
  given how often each test failed before and now taken together, how likely are at least this many
  failures now? With one stratum this is Fisher's test. It finds a small drop spread over many tests.

Both assume independent results: an outage, or a model that differs from day to day, breaks that.
"""
import math
from collections import defaultdict
from dataclasses import dataclass

from flaplog.analysis import Z95, normalise, wilson

ALPHA = 0.05  # chance that a comparison reports any drop at all when nothing changed


@dataclass
class Change:
    test: str
    env: str
    before: tuple  # (failures, results)
    now: tuple
    p: float = 1.0
    dropped: bool = False

    @property
    def interval(self):
        """95% interval for the change in pass rate (Newcombe's method, built from Wilson intervals)."""
        p0, p1 = self.before[0] / self.before[1], self.now[0] / self.now[1]
        (lo0, hi0), (lo1, hi1) = wilson(*self.before), wilson(*self.now)
        return (p0 - p1 - math.hypot(hi1 - p1, p0 - lo0), p0 - p1 + math.hypot(p1 - lo1, hi0 - p0))


@dataclass
class Comparison:
    changes: list          # one Change per test and environment, smallest p first
    baseline_runs: int     # most runs used for one environment
    missing: list          # tests in the newest baseline run without a result now
    new: list              # tests with results now but none before
    p: float = 1.0         # all tests together
    before: float = 0.0    # pass rates over all tests, weighted alike on both sides
    now: float = 0.0
    interval: tuple = None  # 95% interval for now - before; None when nothing ever failed
    dropped: bool = False

    @property
    def any_drop(self):
        return self.dropped or any(c.dropped for c in self.changes)


def drop_p(strata):
    """One-sided exact p-value that failures became more frequent; strata: [((f0, n0), (f1, n1))]."""
    observed = 0
    dist = [1.0]  # dist[k]: probability of k failures now, above the smallest possible number
    offset = 0
    for (f0, n0), (f1, n1) in strata:
        observed += f1
        fails, total = f0 + f1, math.comb(n0 + n1, n1)
        lo, hi = max(0, fails - n0), min(n1, fails)
        offset += lo
        if lo == hi:
            continue
        pmf = [math.comb(fails, k) * math.comb(n0 + n1 - fails, n1 - k) / total for k in range(lo, hi + 1)]
        out = [0.0] * (len(dist) + len(pmf) - 1)
        for i, a in enumerate(dist):
            for j, b in enumerate(pmf):
                out[i + j] += a * b
        dist = out
    return min(1.0, sum(dist[observed - offset:]))


def _overall(strata):
    """Pass rates before and now with Mantel-Haenszel weights, and Sato's 95% interval for the change."""
    weight = before = now = p = q = 0.0
    for (f0, n0), (f1, n1) in strata:
        n = n0 + n1
        w = n0 * n1 / n
        weight += w
        before += w * f0 / n0
        now += w * f1 / n1
        p += (n1 ** 2 * f0 - n0 ** 2 * f1 + n0 * n1 * (n0 - n1) / 2) / n ** 2
        q += (f1 * (n0 - f0) + f0 * (n1 - f1)) / (2 * n)
    change = (now - before) / weight  # in the failure rate
    if not before and not now:
        return 1.0, 1.0, None
    half = Z95 * math.sqrt(max(0.0, change * p + q)) / weight
    return 1 - before / weight, 1 - now / weight, (max(-1.0, -change - half), min(1.0, -change + half))


def compare(history, current, last=20):
    """Compare the current run with the newest `last` runs before it, per test and environment."""
    ours = {(rec.get("env", ""), rec["run"]) for rec in current}
    earlier = [rec for rec in history if (rec.get("env", ""), rec["run"]) not in ours]
    runs = defaultdict(dict)  # env -> runs in recorded order
    for rec in earlier:
        runs[rec.get("env", "")][rec["run"]] = None
    newest = {(env, run) for env, r in runs.items() for run in list(r)[-last:]}

    def count(records):
        tests = defaultdict(lambda: [0, 0])
        for rec in records:
            outcome = normalise(rec)
            # a retry only happens after a failure, so it is not a fair sample: the first try counts
            if outcome and rec.get("attempt", 1) == 1:
                tests[rec["test"], rec.get("env", "")][0] += outcome == "fail"
                tests[rec["test"], rec.get("env", "")][1] += 1
        return tests

    before = count(rec for rec in earlier if (rec.get("env", ""), rec["run"]) in newest)
    now = count(current)
    changes = [Change(t, e, tuple(before[t, e]), tuple(now[t, e])) for t, e in now if (t, e) in before]
    latest = {(env, list(r)[-1]) for env, r in runs.items()}
    result = Comparison(
        changes, max((min(last, len(runs[env])) for env, _ in ours if env in runs), default=0),
        missing=sorted({rec["test"] for rec in earlier if (rec.get("env", ""), rec["run"]) in latest
                        and any(rec.get("env", "") == env for env, _ in ours)
                        and normalise(rec) and (rec["test"], rec.get("env", "")) not in now}),
        new=sorted({t for t, e in now if (t, e) not in before}))
    if not changes:
        return result

    strata = [(c.before, c.now) for c in changes]
    for c in changes:
        c.p = drop_p([(c.before, c.now)])
    changes.sort(key=lambda c: (c.p, c.test, c.env))
    result.p = drop_p(strata)
    result.before, result.now, result.interval = _overall(strata)
    if len(changes) == 1 and result.interval:
        result.interval = changes[0].interval  # better than the large-sample formula for a few results
    # Two questions share the 5%: did the whole suite drop, and did any single test? (With one test
    # they are the same question.) Holm's method divides the second half among the tests.
    level = ALPHA if len(changes) == 1 else ALPHA / 2
    result.dropped = result.p <= level
    for i, c in enumerate(changes):
        if c.p > level / (len(changes) - i):
            break
        c.dropped = True
    return result
