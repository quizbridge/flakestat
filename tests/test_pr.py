from flakestat import pr
from flakestat.pr import MARKER, explain_failures, upsert_comment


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
