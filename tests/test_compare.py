import json
import random
import subprocess
import sys

import pytest

from flaplog.analysis import analyse
from flaplog.cli import main
from flaplog.compare import _overall, compare, drop_p
from flaplog.junit import read_junit
from flaplog.pr import failed_tests


def runs(test, failures, results, run, env=""):
    return [{"test": test, "commit": "c", "run": run, "env": env, "outcome": "fail" if i < failures else "pass"}
            for i in range(results)]


def test_one_test_is_fishers_exact_test():
    stats = pytest.importorskip("scipy.stats")
    rng = random.Random(3)
    for _ in range(200):
        n0, n1 = rng.randint(1, 60), rng.randint(1, 60)
        f0, f1 = rng.randint(0, n0), rng.randint(0, n1)
        expected = stats.fisher_exact([[f1, n1 - f1], [f0, n0 - f0]], alternative="greater")[1]
        assert drop_p([((f0, n0), (f1, n1))]) == pytest.approx(expected, abs=1e-9)


def test_all_tests_together_by_hand():
    # two tests, one result before and one now each, and in both only the new one failed:
    # each failure had an even chance to land on either side, so p = 1/2 * 1/2
    assert drop_p([((0, 1), (1, 1))] * 2) == pytest.approx(0.25)
    assert drop_p([((0, 1), (1, 1)), ((1, 1), (0, 1))]) == pytest.approx(0.75)  # one worse, one better
    assert drop_p([((0, 5), (0, 5)), ((5, 5), (5, 5))]) == 1.0                   # says nothing either way


def test_a_small_difference_is_not_called_a_drop():
    # 46 of 50 before, 41 of 50 now: ten points lower, but p = 0.12
    c = compare(runs("bot", 4, 50, "1"), runs("bot", 9, 50, "2"))
    assert c.p == pytest.approx(0.1168, abs=1e-4) and not c.any_drop
    lo, hi = c.interval
    assert lo == pytest.approx(-0.2368, abs=1e-4) and hi == pytest.approx(0.0361, abs=1e-4)
    # the same rates with six times the data are
    assert compare(runs("bot", 24, 300, "1"), runs("bot", 54, 300, "2")).any_drop


def test_a_drop_spread_over_many_tests_is_found():
    # 40 questions asked once per run: no single question can show anything, all together can
    history = [r for q in range(40) for i in range(10) for r in runs(f"q{q}", q % 10 == i, 1, f"r{i}")]
    now = [r for q in range(40) for r in runs(f"q{q}", q % 3 == 0, 1, "new")]
    c = compare(history, now)
    assert c.dropped and not any(x.dropped for x in c.changes)
    assert (c.before, c.now) == pytest.approx((0.9, 1 - 14 / 40))


def test_hard_and_easy_tests_are_not_mixed_up():
    # the same rates as before, but the hard test ran more often this time: not a drop
    history = runs("easy", 0, 100, "1") + runs("hard", 50, 100, "1")
    c = compare(history, runs("easy", 0, 10, "2") + runs("hard", 25, 50, "2"))
    assert not c.any_drop and c.now == pytest.approx(c.before)


def test_false_alarms_and_coverage():
    rng = random.Random(11)

    def fails(n, p):
        return sum(rng.random() < p for _ in range(n))
    alarms = covered = 0
    rates = [0.02, 0.1, 0.3] * 4
    for _ in range(500):
        history = [r for t, p in enumerate(rates) for r in runs(f"t{t}", fails(60, p), 60, "1")]
        alarms += compare(history, [r for t, p in enumerate(rates) for r in runs(f"t{t}", fails(10, p), 10, "2")]).any_drop
        worse = [((fails(60, p), 60), (fails(10, p + 0.1), 10)) for p in rates]
        lo, hi = _overall(worse)[2]
        covered += lo <= -0.1 <= hi
    assert alarms / 500 <= 0.05
    assert 0.92 <= covered / 500 <= 0.98


@pytest.mark.parametrize("tests, before, now", [(2, 20, 1), (10, 20, 1), (20, 20, 1), (5, 60, 3)])
def test_interval_for_all_tests_with_few_answers(tests, before, now):
    rnd, hit, rounds = random.Random(5), 0, 1500
    rates = [rnd.uniform(0.02, 0.3) for _ in range(tests)]
    for _ in range(rounds):
        strata = [((sum(rnd.random() < p for _ in range(before)), before), (sum(rnd.random() < p for _ in range(now)), now)) for p in rates]
        interval = _overall(strata)[2]
        hit += interval is None or interval[0] <= 0 <= interval[1]
    assert hit / rounds > 0.93


def test_environments_window_and_own_run():
    old = [r for i in range(5) for r in runs("t", 10, 10, f"old{i}")]      # used to fail always
    recent = [r for i in range(3) for r in runs("t", 0, 10, f"new{i}")]
    other = runs("t", 10, 10, "x", env="other-model")
    now = runs("t", 3, 10, "now")
    c = compare(old + other + recent + now, now, last=3)
    assert [(x.before, x.now) for x in c.changes] == [((0, 30), (3, 10))]  # not the old, other or own runs
    assert c.baseline_runs == 3 and c.any_drop


def test_only_the_first_try_counts():
    # a runner that retries stops at the first pass, so counting every try would be biased
    tries = [{"test": "t", "commit": "c", "run": "2", "outcome": o, "attempt": i} for i, o in [(1, "fail"), (2, "pass")]]
    assert compare(runs("t", 0, 5, "1"), tries).changes[0].now == (1, 1)


REPEATED = '<testsuite>%s</testsuite>'


def case(name, failed=False):
    return f'<testcase classname="m" name="{name}">{"<failure/>" if failed else ""}</testcase>'


def test_repetitions_by_pytest_repeat_are_one_test(tmp_path):
    xml = tmp_path / "r.xml"
    xml.write_text(REPEATED % "".join([case(f"ask[{i}-3]", i == 2) for i in (1, 2, 3)] + [case(f"ask[hours-{i}-3]") for i in (1, 2, 3)]))
    records = list(read_junit(xml, "c1", "7"))
    assert [(r["test"], r.get("sample")) for r in records] == [
        ("m::ask", 1), ("m::ask", 2), ("m::ask", 3), ("m::ask[hours]", 1), ("m::ask[hours]", 2), ("m::ask[hours]", 3)]
    reports = {r.test: r for r in analyse(records)}
    assert reports["m::ask"].verdict == "proven_flaky" and reports["m::ask"].failures == 1
    assert failed_tests(records) == [("m::ask", "")]


@pytest.mark.parametrize("names", [
    ["add[1-3]", "add[2-3]"],  # 3-3 is missing
    ["grid[1-1]", "grid[2-1]", "grid[1-2]", "grid[2-2]"],  # rows and columns
    ["div[1-2]", "div[2-2]", "plain"],  # no --count: plain ran once
    ["sum[1-1000000000]"], ["sum[1-" + "9" * 5000 + "]"],
])
def test_parameters_that_look_like_repetitions_are_different_tests(tmp_path, names):
    xml = tmp_path / "r.xml"
    xml.write_text(REPEATED % "".join(case(n, failed=i == 0) for i, n in enumerate(names)))
    records = list(read_junit(xml, "c1", "7"))
    assert [r["test"] for r in records] == [f"m::{n}" for n in names]
    assert [r.verdict for r in analyse(records)].count("proven_flaky") == 0


def test_real_pytest_repeat(tmp_path):
    pytest.importorskip("pytest_repeat")
    (tmp_path / "test_bot.py").write_text("import pytest\n@pytest.mark.parametrize('q', ['a', 'b'])\ndef test_ask(q): pass\n"
                                          "def test_plain(): pass\n")
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--count", "3", "--junitxml=r.xml"],
                   cwd=tmp_path, check=True, capture_output=True)
    names = [r["test"] for r in read_junit(tmp_path / "r.xml", "c", "1")]
    assert sorted(names) == ["test_bot::test_ask[a]"] * 3 + ["test_bot::test_ask[b]"] * 3 + ["test_bot::test_plain"] * 3


def write(path, records):
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return str(path)


def test_command_line(tmp_path, capsys):
    hist = write(tmp_path / "h.jsonl", runs("bot", 4, 50, "1") + runs("gone", 1, 50, "1"))
    same = write(tmp_path / "same.jsonl", runs("bot", 9, 50, "2") + runs("fresh", 0, 1, "2"))
    assert main(["compare", "--history", hist, "--current", same, "--fail-on-drop"]) == 0
    out = capsys.readouterr().out
    assert "no clear drop" in out and "not proof" in out
    assert "| `bot` | 46/50 (92%) | 41/50 (82%) | -10 (-24 to +4) | 0.117 |" in out
    assert "not in this one: `gone`." in out and "no earlier results: `fresh`." in out

    worse = write(tmp_path / "worse.jsonl", runs("bot", 25, 50, "3") + runs("gone", 1, 50, "3"))
    assert main(["compare", "--history", hist, "--current", worse]) == 0  # only a report
    assert "| `bot` | 46/50 (92%) | 25/50 (50%) |" in capsys.readouterr().out
    assert main(["compare", "--history", hist, "--current", worse, "--fail-on-drop", "--format", "json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["dropped"] and [t["dropped"] for t in data["tests"]] == [True, False]


def test_nothing_compared_is_not_a_pass(tmp_path, capsys):
    # e.g. the API key is missing and every test is skipped
    hist = write(tmp_path / "h.jsonl", runs("bot", 4, 50, "1"))
    skipped = write(tmp_path / "s.jsonl", [{"test": "bot", "commit": "c", "run": "2", "env": "", "outcome": "skip"}])
    assert main(["compare", "--history", hist, "--current", skipped, "--fail-on-drop"]) == 1
    assert "No test ran in this run." in capsys.readouterr().out
    first = write(tmp_path / "none.jsonl", [])  # the very first run has no history yet: fine
    assert main(["compare", "--history", first, "--current", hist, "--fail-on-drop"]) == 0


def test_pull_request_comment_does_not_excuse_a_drop(tmp_path, capsys):
    flaky = [r for i in range(1, 21) for r in runs("bot", i in (5, 15), 1, str(i))]
    hist = write(tmp_path / "h.jsonl", flaky)
    now = write(tmp_path / "now.jsonl", [{**r, "sample": i} for i, r in enumerate(runs("bot", 8, 10, "99"))])
    main(["pr-comment", "--history", hist, "--current", now])
    assert "probably not the cause" in capsys.readouterr().out
    main(["pr-comment", "--history", hist, "--current", now, "--compare"])
    out = capsys.readouterr().out
    assert "probably not the cause" not in out and "the pass rate dropped" in out


def test_no_test_ran(tmp_path, capsys):
    hist, now = write(tmp_path / "h.jsonl", runs("bot", 1, 9, "1")), write(tmp_path / "now.jsonl", [])
    assert main(["compare", "--history", hist, "--current", now, "--fail-on-drop"]) == 1
    assert "No test ran in this run." in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["compare", "--history", hist, "--current", now, "--last", "0"])
