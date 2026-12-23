import json
import random
from pathlib import Path

import pytest

from flaplog import analyse, flaky_runs, red_build_probability, wilson
from flaplog.analysis import _recovered
from flaplog.cli import main, markdown, prune
from flaplog.junit import read_junit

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


def test_two_tests_with_the_same_name_are_not_proof():
    # one run, one name, two results: usually two tests; calling that "proven" would be a false claim
    r = by_test([rec("t", "c1", "pass"), rec("t", "c1", "fail")])["t"]
    assert (r.verdict, r.runs, r.failures) == ("failing", 1, 1)


def test_retries_inside_the_test_runner_are_proof(tmp_path):
    # Maven Surefire: failed twice, then passed, in one run
    xml = tmp_path / "TEST-a.xml"
    xml.write_text('<testsuite><testcase classname="A" name="x"><flakyFailure message="m"/><flakyError message="n"/>'
                   '</testcase><testcase classname="A" name="y"><failure/><rerunFailure/></testcase></testsuite>')
    records = list(read_junit(xml, "c1", "7"))
    assert [(r["test"], r["outcome"], r.get("attempt")) for r in records] == [
        ("A::x", "fail", 1), ("A::x", "fail", 2), ("A::x", "pass", 3), ("A::y", "fail", None)]
    reports = by_test(records)
    assert reports["A::x"].verdict == "proven_flaky" and reports["A::x"].flake_rate == pytest.approx(2 / 3)
    assert reports["A::y"].verdict == "failing"


def test_a_fixed_test_is_no_longer_flaky(tmp_path, capsys):
    flake = [rec("t", "c0", "fail", run="0-1"), rec("t", "c0", "pass", run="0-2")]
    clean = [rec("t", f"c{i}", "pass", run=str(i)) for i in range(1, 60)]
    # 1 flake in 1 run: 95% interval starts at 0.21, and (1 - 0.21)^n < 0.05 from n = 13
    assert by_test(flake + clean[:11])["t"].verdict == "proven_flaky"
    r = by_test(flake + clean[:12])["t"]
    assert r.verdict == "recovered" and r.evidence == ["flaky earlier, no flake in the last 13 runs"]
    assert red_build_probability([r]) == 0

    hist = tmp_path / "h.jsonl"
    hist.write_text("".join(json.dumps(x) + "\n" for x in flake + clean))
    assert main(["analyze", str(hist), "--fail-on-flaky"]) == 0  # does not fail the build for ever
    assert "0 flaky, 1 no longer flaky" in capsys.readouterr().out
    # still flaky on another system: judged there, with the rate of that system
    windows = [rec("t", "c0", "fail", "win", "0-1"), rec("t", "c0", "pass", "win", "0-2")]
    r = by_test(flake + clean + windows)["t"]
    assert r.verdict == "proven_flaky" and (r.flake_failures, r.flake_runs) == (1, 2)


def test_still_flaky_tests_are_rarely_called_fixed():
    rng = random.Random(5)
    for p in (0.02, 0.1, 0.5):
        wrong = 0
        for _ in range(400):
            outcomes = ["fail" if rng.random() < p else "pass" for _ in range(600)]
            wrong += "fail" in outcomes and bool(_recovered(outcomes))
        assert wrong / 400 < 0.05


def test_a_broken_commit_is_not_many_flaky_tests():
    def history(tests):
        return [rec(f"t{t}", c, o, run=c) for c, o in [("c1", "pass"), ("c2", "fail"), ("c3", "pass")] for t in range(tests)]
    assert {r.verdict for r in analyse(history(4))} == {"suspected_flaky"}
    assert {r.verdict for r in analyse(history(5))} == {"passing"}


def test_an_outage_counts_as_one_red_run(tmp_path, capsys):
    # 50 tests fail together in 1 of 21 runs and pass on the rerun
    history = [rec(f"t{t}", f"c{i}", "fail" if i == 7 else "pass", run=f"{i}-1") for i in range(20) for t in range(50)]
    history += [rec(f"t{t}", "c7", "pass", run="7-2") for t in range(50)]
    reports = analyse(history)
    assert flaky_runs(history, reports) == (21, 1, [("", "7-1", 50)])
    assert red_build_probability(reports) > 0.9  # what assuming independence would claim
    hist = tmp_path / "h.jsonl"
    hist.write_text("".join(json.dumps(x) + "\n" for x in history))
    main(["analyze", str(hist)])
    out = capsys.readouterr().out
    assert "**1 of 21** recorded runs (4.8%" in out and "50 tests flaked together in run 7-1" in out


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


def test_ingest_expands_patterns_and_survives_broken_files(tmp_path, capsys):
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "a" / "b" / "ok.xml").write_text(FIXTURE.read_text())
    (tmp_path / "a" / "cut.xml").write_text("<testsuite><testcase")
    hist = str(tmp_path / "h.jsonl")
    args = ["--history", hist, "--commit", "abc", "--run", "1"]
    assert main(["ingest", str(tmp_path / "**" / "*.xml"), *args]) == 0
    captured = capsys.readouterr()
    assert "+4 results from 1 file(s)" in captured.out and "warning:" in captured.err and "cut.xml" in captured.err
    assert main(["ingest", str(tmp_path / "none-*.xml"), *args]) == 1
    assert "no readable JUnit files" in capsys.readouterr().err


def test_prune_keeps_newest_runs_per_environment(tmp_path, capsys):
    for env, runs in {"linux": ["9-1", "10-1", "10-2", "100-1"], "win": ["5-1"]}.items():
        (tmp_path / env).mkdir()
        for r in runs:
            (tmp_path / env / f"{r}.jsonl").write_text("")
    assert main(["prune", str(tmp_path), "--keep-runs", "2"]) == 0
    assert "removed 2" in capsys.readouterr().out
    assert sorted(p.name for p in (tmp_path / "linux").iterdir()) == ["10-2.jsonl", "100-1.jsonl"]
    assert [p.name for p in (tmp_path / "win").iterdir()] == ["5-1.jsonl"]


def line(outcomes, test="t", first=0):
    """One run per commit."""
    return [rec(test, f"c{i}", o, run=str(i)) for i, o in enumerate(outcomes, first)]


def test_failing_again_on_the_same_commit_is_no_flake():
    history = line(["pass"]) + [rec("t", "c1", "fail", run=r) for r in ("1", "1b", "1c")] + line(["pass", "pass"], first=2)
    assert by_test(history)["t"].verdict == "passing"


def test_without_reruns_the_rate_is_a_lower_bound(tmp_path, capsys):
    history = line(["pass", "fail", "pass", "fail", "fail", "pass", "pass"])
    r = by_test(history)["t"]
    assert (r.verdict, r.failures, r.unclear_failures, r.to_dict()["ci95"]) == ("suspected_flaky", 3, 2, None)
    text = markdown(analyse(history), history)
    assert "| at least 20.0% |" in text and "in at least **1 of 7** recorded runs." in text
    assert by_test(line(["pass", "fail", "pass", "pass"]))["t"].unclear_failures == 0


def test_a_deleted_test_does_not_stay_flaky():
    history = [rec("old", "c0", "fail", run="0"), rec("old", "c0", "pass", run="0b"), rec("broken", "c0", "fail", run="0b")]
    assert {r.verdict for r in analyse(history + line(["pass"] * 9, first=1))} == {"proven_flaky", "failing", "passing"}
    reports = by_test(history + line(["pass"] * 30, first=1))
    assert (reports["old"].verdict, reports["broken"].verdict) == ("gone", "gone")
    assert reports["old"].evidence == ["flaky earlier, but not in the last 30 runs"]


def test_a_test_that_runs_now_and_then_is_not_deleted():
    history = line(["pass"] * 100)
    history += [rec("weekly", f"c{i}", o, run=str(i)) for i in (0, 20, 40, 60, 80) for o in (["pass", "fail"][i == 40],)]
    assert by_test(history)["weekly"].verdict == "suspected_flaky"


def test_a_pipe_in_a_label_does_not_break_the_table():
    history = [rec("t", "c1", o, env="linux | py3", run=r) for o, r in (("pass", "1"), ("fail", "2"))]
    row = next(x for x in markdown(analyse(history), history).splitlines() if x.startswith("| `t`"))
    assert "[linux \\| py3]" in row


def test_prune_counts_runs_not_files(tmp_path):
    env = tmp_path / "linux"
    env.mkdir()
    for name in ("9-1", "10-1", "10-1-2", "11-1", "11-1-2"):
        (env / f"{name}.jsonl").write_text("")
    assert prune(tmp_path, 2) == 1 and not (env / "9-1.jsonl").exists()
