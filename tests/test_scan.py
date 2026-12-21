import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from flaplog.cli import main
from flaplog.scan import flakes


def job(name, attempt, conclusion, start=0, minutes=10, step=None):
    return {"name": name, "run_attempt": attempt, "conclusion": conclusion, "html_url": f"https://github.com/o/r/job/{name}-{attempt}",
            "started_at": f"2026-12-01T{start:02}:00:00Z", "completed_at": f"2026-12-01T{start:02}:{minutes:02}:00Z",
            "steps": [{"name": "Set up", "conclusion": "success"}] + ([{"name": step, "conclusion": "failure"}] if step else [])}


def run(number, attempt=1, conclusion="success", name="CI"):
    return {"id": number, "run_attempt": attempt, "conclusion": conclusion, "name": name, "created_at": f"2026-12-{number % 20 + 1:02}T00:00:00Z"}


@pytest.fixture
def github(monkeypatch):
    state = {"status": 200, "asked": [], "hiccups": [], "cut": 0, "largest": {}}  # largest: run -> jobs per page GitHub can deliver
    # 7 was fixed by a re-run, 6 failed again, 5 had passed before; 101 ordinary runs make a second page
    state["runs"] = [run(7, 3), run(6, 2, "failure"), run(5, 2), run(4, conclusion="cancelled")] + [run(n) for n in range(1000, 1101)]
    state["jobs"] = {
        7: [job("test | linux", 1, "failure", 1, step="pytest"), job("test | linux", 2, "timed_out", 2, step="pytest"),
            job("test | linux", 3, "success", 4), job("lint", 1, "success"), job("lint", 3, "success")],
        6: [job("test | linux", 1, "failure"), job("test | linux", 2, "failure")],
        5: [job("test | linux", 1, "success"), job("test | linux", 2, "success")]}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlparse(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            state["asked"].append(self.path)
            size, status = int(query["per_page"]), state["status"]
            first = (int(query["page"]) - 1) * size
            if url.path.endswith("/jobs"):
                assert query["filter"] == "all"
                number = int(url.path.split("/")[-2])
                payload = {"jobs": state["jobs"][number][first:first + size]}
                if size > state["largest"].get(number, 100):
                    status = 502
            else:
                until = query.get("created", "<=9999").removeprefix("<=")
                listed = [r for r in state["runs"] if r["created_at"] <= until][:1000]  # as GitHub does
                payload = {"workflow_runs": listed[first:first + size]}
            data = json.dumps(payload).encode()
            self.send_response(state["hiccups"].pop() if state["hiccups"] else status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if state["cut"]:
                state["cut"] -= 1
                data = data[:-5]  # the connection ends before the answer does
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("GITHUB_API_URL", f"http://127.0.0.1:{server.server_port}")
    for name in ("FLAPLOG_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    yield state
    server.shutdown()


def test_scan(github, capsys):
    assert main(["scan", "o/r"]) == 0
    out = capsys.readouterr().out
    assert "105 completed runs from" in out and "3 of them were run again" in out
    assert "In **1 run(s)** (1.0%" in out
    assert "ran for **20 min**; from the first failure to the pass took 3 h 0 min" in out
    row, = [line for line in out.splitlines() if line.startswith("| `")]
    # the cancelled run could not show a flake, so it is not counted
    assert row.startswith(r"| `CI / test \| linux` | 1 of 104 | 0.2%–5.2% | 20 min | `pytest` (2×) | [log](https://github.com/o/r/job/test | linux-2)")
    assert sum("/jobs" in path for path in github["asked"]) == 3  # only for runs that were run again


def test_json_and_limits(github, capsys):
    assert main(["scan", "o/r", "--format", "json", "--max-runs", "2", "--branch", "a/b"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert (data["runs"], data["rerun"], data["flaked_runs"], data["lost_minutes"]) == (2, 2, 1, 20)
    assert data["jobs"][0]["failing_steps"] == {"pytest": 2} and "branch=a%2Fb" in github["asked"][0]


def test_a_bad_gateway_is_tried_again(github, capsys, monkeypatch):
    waits = []
    monkeypatch.setattr("time.sleep", waits.append)
    github["hiccups"] = [502, 503]
    assert main(["scan", "o/r"]) == 0 and waits == [2, 4]
    github["status"] = 502  # and stays that way
    assert main(["scan", "o/r"]) == 1
    assert "Bad Gateway" in capsys.readouterr().err


def test_an_answer_that_breaks_off_is_asked_for_again(github, capsys, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    github["cut"] = 2
    assert main(["scan", "o/r"]) == 0
    assert "In **1 run(s)**" in capsys.readouterr().out
    github["cut"] = 99
    assert main(["scan", "o/r"]) == 1
    assert "connection broke off" in capsys.readouterr().err


def test_runs_with_too_many_jobs_for_one_answer(github, capsys, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    github["jobs"][7] += [job(f"extra {n}", 1, "success") for n in range(40)]
    github["largest"] = {7: 10}
    assert main(["scan", "o/r"]) == 0
    out = capsys.readouterr().out
    assert "In **1 run(s)** (1.0%" in out and "could not" not in out


def test_a_run_that_cannot_be_read_is_reported(github, capsys, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    github["largest"] = {6: 0}
    assert main(["scan", "o/r"]) == 0
    out = capsys.readouterr().out
    assert "In **1 run(s)**" in out and "GitHub could not deliver the jobs of 1 of the 3" in out
    assert main(["scan", "o/r", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["unread"] == 1
    github["largest"] = {5: 0, 6: 0, 7: 0}  # nothing could be read: that is an error, not "no flakes"
    assert main(["scan", "o/r"]) == 1
    assert "Bad Gateway" in capsys.readouterr().err


def test_nothing_found(github, capsys):
    github["runs"] = [run(6, 2, "failure")]
    assert main(["scan", "o/r"]) == 0
    assert "No job failed and then passed" in capsys.readouterr().out
    github["runs"] = []
    assert main(["scan", "o/r"]) == 0
    assert "No completed GitHub Actions runs" in capsys.readouterr().out


@pytest.mark.parametrize("status, hint", [(404, "private"), (403, "rate limit"), (401, "token is not valid")])
def test_errors_say_what_to_do(github, capsys, status, hint):
    github["status"] = status
    assert main(["scan", "o/r"]) == 1
    assert hint in capsys.readouterr().err


def test_more_than_a_thousand_runs(github, capsys):
    github["runs"] = [{**run(9000 - n), "created_at": f"2026-12-20T{23 - n // 100:02}:{59 - n % 60:02}:00Z"} for n in range(2300)]
    github["runs"].sort(key=lambda r: r["created_at"], reverse=True)
    main(["scan", "o/r", "--max-runs", "5000", "--format", "json"])
    assert json.loads(capsys.readouterr().out)["runs"] == 2300
    main(["scan", "o/r"])
    out = capsys.readouterr().out
    assert "1000 completed runs" in out and "cover 1 day(s)" in out


def test_a_job_that_reports_other_failures_is_not_flaky():
    test = [job("test", 1, "failure", 1), job("test", 2, "success", 3)]
    gate = [job("all green?", 1, "failure", 2, minutes=0), job("all green?", 2, "success", 4)]
    assert [failed[0]["name"] for failed, _ in flakes(test + gate)] == ["test"]
    assert [failed[0]["name"] for failed, _ in flakes(gate)] == ["all green?"]  # nothing else failed: its own fault


def test_two_jobs_with_one_name_prove_nothing():
    assert list(flakes([job("build", 1, "failure"), job("build", 1, "success"), job("build", 2, "success")])) == []
    # passing first and failing later is not a flake we can prove from re-running a failure
    assert list(flakes([job("a", 1, "success"), job("a", 2, "failure")])) == []
    assert len(list(flakes([job("a", 1, "failure"), job("a", 2, "cancelled"), job("a", 3, "success")]))) == 1
    # only another job was run again in attempt 2, so GitHub repeats the old result: one failure, not two
    (failed, _), = flakes([job("a", 1, "failure", 1), job("a", 2, "failure", 1), job("a", 3, "success", 2)])
    assert len(failed) == 1
