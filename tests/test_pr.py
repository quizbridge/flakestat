from flaplog import pr
from flaplog.pr import MARKER, explain_failures, failed_tests, upsert_comment


def rec(test, commit, outcome, run="1"):
    return {"test": test, "commit": commit, "run": run, "env": "", "outcome": outcome}


HISTORY = [
    rec("flaky", "c1", "pass"), rec("flaky", "c1", "fail", "2"), rec("flaky", "c2", "pass"),
    rec("solid", "c1", "pass"), rec("solid", "c2", "pass"),
    rec("broken", "c2", "fail"),
]


def test_only_known_flaky_failures():
    body = explain_failures(HISTORY, [rec("flaky", "pr", "fail"), rec("solid", "pr", "pass")])
    assert body.startswith(MARKER)
    assert "1 test(s) failed in this run: 1 known flaky, 0 other." in body
    assert "probably not the cause" in body
    assert "| `flaky` | known flaky (proven) | fails 33% of runs (95% CI 6%–79%)" in body


def test_new_failures_are_called_out_first():
    current = [rec("flaky", "pr", "fail"), rec("solid", "pr", "fail"), rec("brand_new", "pr", "fail"),
               rec("broken", "pr", "fail")]
    body = explain_failures(HISTORY, current)
    assert "4 test(s) failed in this run: 1 known flaky, 3 other." in body
    assert "probably not the cause" not in body
    rows = [line for line in body.splitlines() if line.startswith("| `")]
    assert [r.split("`")[1] for r in rows] == ["brand_new", "broken", "solid", "flaky"]
    assert "**new failure** | passed in all 2 recorded runs" in body
    assert "no history (new test?)" in body
    assert "already failing before this PR" in body


def test_test_names_cannot_break_the_table():
    body = explain_failures([], [rec("t[a|b]", "pr", "fail"), rec("t[`x`\n@someone]", "pr", "fail"), rec("y" * 500, "pr", "fail")])
    assert "| `t[a\\|b]` | **new failure** |" in body
    assert "| `` t[`x` @someone] `` |" in body
    assert "y" * 199 + "…" in body and "y" * 201 not in body


def test_comment_fits_githubs_limit():
    body = explain_failures([], [rec(f"tests.pkg.test_mod::test_{i}" + "x" * 150, "pr", "fail") for i in range(3000)])
    assert "3000 test(s) failed" in body and "… and 2950 more." in body and len(body) < 65536


def test_a_test_that_stopped_flaking_is_a_new_failure():
    history = [rec("t", "c0", "fail", "0"), rec("t", "c0", "pass", "0b")] + [rec("t", f"c{i}", "pass", str(i)) for i in range(1, 60)]
    body = explain_failures(history, [rec("t", "pr", "fail")])
    assert "**new failure** | flaky earlier, no flake in the last 60 runs" in body and "0 known flaky" in body


def test_passing_on_a_retry_is_not_a_failure():
    current = [{**rec("t", "pr", "fail"), "attempt": 1}, {**rec("t", "pr", "pass"), "attempt": 2}, rec("u", "pr", "fail")]
    assert failed_tests(current) == ["u"]
    assert failed_tests([rec("t", "pr", "fail"), rec("t", "pr", "pass")]) == ["t"]  # two tests with one name


def test_no_comment_is_created_when_nothing_failed(monkeypatch):
    calls = []
    monkeypatch.setattr(pr, "_request", lambda method, *a: calls.append(method) or [])
    upsert_comment("https://api", "o/r", 5, "tok", "all green", create=False)
    assert calls == ["GET"]


def test_all_green():
    assert "All tests passed" in explain_failures(HISTORY, [rec("solid", "pr", "pass")])


def test_upsert_updates_existing_comment(monkeypatch):
    calls = []

    def fake(method, url, token, body=None):
        calls.append((method, url))
        if method == "GET":
            return [{"id": 1, "body": "unrelated"}, {"id": 2, "body": f"{MARKER}\nold"}]
        return {"id": 2}

    monkeypatch.setattr(pr, "_request", fake)
    upsert_comment("https://api", "o/r", 5, "tok", "new")
    assert calls == [("GET", "https://api/repos/o/r/issues/5/comments?per_page=100&page=1"),
                     ("PATCH", "https://api/repos/o/r/issues/comments/2")]


def test_upsert_creates_comment_after_paging(monkeypatch):
    calls = []

    def fake(method, url, token, body=None):
        calls.append(method)
        if method == "GET":
            return [{"id": i, "body": "x"} for i in range(100)] if url.endswith("&page=1") else []
        return {}

    monkeypatch.setattr(pr, "_request", fake)
    upsert_comment("https://api", "o/r", 5, "tok", "new")
    assert calls == ["GET", "GET", "POST"]
