import json
import random
from pathlib import Path

import pytest

from flakestat import analyse, red_build_probability, wilson
from flakestat.cli import main
from flakestat.junit import read_junit

FIXTURE = Path(__file__).parent / "fixtures" / "run1.xml"


def rec(test, commit, outcome, env="", run="1"):
    return {"test": test, "commit": commit, "run": run, "env": env, "outcome": outcome}


def by_test(history):
    return {r.test: r for r in analyse(history)}


def test_wilson_matches_scipy():
    stats = pytest.importorskip("scipy.stats")
    for k, n in [(0, 10), (1, 10), (5, 10), (10, 10), (3, 250)]:
        ci = stats.binomtest(k, n).proportion_ci(confidence_level=0.95, method="wilson")
        assert wilson(k, n) == pytest.approx((ci.low, ci.high), abs=1e-9)
    assert wilson(0, 0) == (0.0, 1.0)


def test_same_commit_pass_and_fail_is_proven_flaky():
    r = by_test([rec("t", "c1", "pass"), rec("t", "c1", "fail", run="2"), rec("t", "c2", "pass")])["t"]
    assert r.verdict == "proven_flaky"
    assert (r.flake_failures, r.flake_runs) == (1, 3)
    assert r.evidence == ["c1: 1 pass, 1 fail"]


def test_different_environments_are_not_mixed():
    # fails only on windows: a platform bug, not flakiness
    history = [rec("t", "c1", "pass", env="linux"), rec("t", "c1", "fail", env="windows")]
    assert by_test(history)["t"].verdict == "failing"


def test_isolated_failure_between_passes_is_suspected():
    history = [rec("t", c, o) for c, o in [("c1", "pass"), ("c2", "fail"), ("c3", "pass")]]
    r = by_test(history)["t"]
    assert r.verdict == "suspected_flaky"
    assert (r.flake_failures, r.flake_runs) == (1, 3)


def test_real_regression_and_fix():
    still_broken = [rec("t", c, o) for c, o in [("c1", "pass"), ("c2", "fail"), ("c3", "fail")]]
    assert by_test(still_broken)["t"].verdict == "failing"
    fixed = still_broken + [rec("t", "c4", "pass")]
    assert by_test(fixed)["t"].verdict == "passing"  # two failures in a row then a fix: not flaky


def test_skips_are_ignored_and_bad_outcomes_rejected():
    assert by_test([rec("t", "c1", "skipped"), rec("t", "c1", "pass")])["t"].runs == 1
    with pytest.raises(ValueError):
        analyse([rec("t", "c1", "maybe")])


def test_order_most_worrying_first():
    history = [rec("ok", "c1", "pass"),
               rec("broken", "c1", "fail"),
               rec("flaky", "c1", "pass"), rec("flaky", "c1", "fail", run="2")]
    assert [r.test for r in analyse(history)] == ["flaky", "broken", "ok"]


def test_red_build_probability():
    # two flaky tests failing 1 in 2 and 1 in 4 runs: 1 - (1/2)(3/4) = 5/8
    history = [rec("a", "c1", "pass"), rec("a", "c1", "fail", run="2"),
               rec("b", "c1", "fail"), rec("b", "c1", "pass", run="2"),
               rec("b", "c1", "pass", run="3"), rec("b", "c1", "pass", run="4")]
    assert red_build_probability(analyse(history)) == pytest.approx(5 / 8)


def test_estimate_recovers_true_rate():
    rng = random.Random(0)
    history = [rec("t", f"c{i // 3}", "fail" if rng.random() < 0.1 else "pass", run=str(i))
               for i in range(3000)]
    r = by_test(history)["t"]
    lo, hi = r.interval
    assert r.verdict == "proven_flaky" and lo < 0.1 < hi and hi - lo < 0.03


def test_read_junit():
    records = list(read_junit(FIXTURE, commit="abc", run="7", env="linux"))
    assert [(r["test"], r["outcome"]) for r in records] == [
        ("tests.test_api::test_login", "pass"),
        ("tests.test_api::test_timeout", "fail"),
        ("tests.test_api::test_windows_only", "skip"),
        ("tests.test_db::test_migrate", "pass"),
    ]
    assert records[0]["commit"] == "abc" and records[0]["env"] == "linux"


def test_cli_end_to_end(tmp_path, capsys):
    hist = tmp_path / "history.jsonl"
    assert main(["ingest", str(FIXTURE), "--history", str(hist), "--commit", "abc", "--run", "1"]) == 0
    # rerun of the same commit: the timeout test passes this time
    passing = tmp_path / "run2.xml"
    passing.write_text(FIXTURE.read_text().replace('<failure message="TimeoutError">network timed out</failure>', ""))
    assert main(["ingest", str(passing), "--history", str(hist), "--commit", "abc", "--run", "2"]) == 0
    capsys.readouterr()

    assert main(["analyze", str(hist)]) == 0
    out = capsys.readouterr().out
    assert "`tests.test_api::test_timeout` | flaky (proven)" in out
    assert "test_login" not in out  # passing tests hidden by default

    assert main(["analyze", str(hist), "--format", "json", "--fail-on-flaky"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["tests"][0]["test"] == "tests.test_api::test_timeout"
    assert data["red_build_probability"] == 0.5


def test_prune_keeps_newest_runs_per_environment(tmp_path, capsys):
    for env, runs in {"linux": ["9-1", "10-1", "10-2", "100-1"], "win": ["5-1"]}.items():
        (tmp_path / env).mkdir()
        for r in runs:
            (tmp_path / env / f"{r}.jsonl").write_text("")
    assert main(["prune", str(tmp_path), "--keep-runs", "2"]) == 0
    assert "removed 2" in capsys.readouterr().out
    assert sorted(p.name for p in (tmp_path / "linux").iterdir()) == ["10-2.jsonl", "100-1.jsonl"]
    assert [p.name for p in (tmp_path / "win").iterdir()] == ["5-1.jsonl"]
