import io
import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from flaplog.cli import main

FIXTURE = (Path(__file__).parent / "fixtures" / "run1.xml").read_text()
GREEN = FIXTURE.replace('<failure message="TimeoutError">network timed out</failure>', "")


def zipped(xml):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("reports/junit.xml", xml)
        zf.writestr("reports/coverage.txt", "ignored")
    return buf.getvalue()


@pytest.fixture
def github():
    """Fake GitHub API: two runs of the same commit (red, then green), one older run, one pull request run."""
    state = {"requests": []}
    runs = [  # newest first, as the API returns them
        {"id": 40, "run_attempt": 1, "head_sha": "pr", "event": "pull_request"},
        {"id": 30, "run_attempt": 1, "head_sha": "abc"},
        {"id": 20, "run_attempt": 1, "head_sha": "abc"},
        {"id": 10, "run_attempt": 1, "head_sha": "old"},
    ]
    artifacts = {
        30: [{"name": "junit-linux", "expired": False, "archive_download_url": "/dl/30"}],
        20: [{"name": "junit-linux", "expired": False, "archive_download_url": "/dl/20"},
             {"name": "coverage", "expired": False, "archive_download_url": "/dl/cov"}],
        10: [{"name": "junit-linux", "expired": True, "archive_download_url": "/dl/10"}],
    }
    blobs = {"/blob/30.zip": zipped(GREEN), "/blob/20.zip": zipped(FIXTURE)}
    state["blobs"], state["artifacts"] = blobs, artifacts

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state["requests"].append((self.path, self.headers.get("Authorization")))
            path = self.path.split("?")[0]
            if path == "/repos/o/r":
                return self._json({"default_branch": "main"})
            if path == "/repos/o/r/actions/runs":
                return self._json({"workflow_runs": runs})
            if path.endswith("/artifacts"):
                return self._json({"artifacts": [
                    {**a, "archive_download_url": state["base"] + a["archive_download_url"]}
                    for a in artifacts[int(path.split("/")[-2])]]})
            if path.startswith("/dl/"):
                self.send_response(302)
                self.send_header("Location", f"{state['base']}/blob/{path.split('/')[-1]}.zip")
                self.end_headers()
                return
            if path in blobs:
                return self._raw(blobs[path])
            self.send_response(404)
            self.end_headers()

        def _json(self, payload):
            self._raw(json.dumps(payload).encode())

        def _raw(self, data):
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    state["base"] = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield state
    server.shutdown()


def test_backfill_builds_history_and_proves_flakiness(github, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_API_URL", github["base"])
    monkeypatch.setenv("FLAPLOG_TOKEN", "secret")
    out = tmp_path / "history"
    assert main(["backfill", "--repo", "o/r", "--out", str(out)]) == 0
    assert "2 run file(s) written from 3 run(s)" in capsys.readouterr().out
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*.jsonl")) == [
        "junit-linux/20-1.jsonl", "junit-linux/30-1.jsonl"]  # expired and non-JUnit artifacts skipped

    # the token goes to the API, never to the storage the download redirects to
    auth = {path.split("?")[0]: a for path, a in github["requests"]}
    assert auth["/repos/o/r/actions/runs"] == "Bearer secret"
    assert auth["/dl/20"] == "Bearer secret" and auth["/blob/20.zip"] is None

    assert main(["analyze", str(out)]) == 0
    assert "`tests.test_api::test_timeout` | flaky (proven)" in capsys.readouterr().out

    # running again downloads nothing new
    github["requests"].clear()
    assert main(["backfill", "--repo", "o/r", "--out", str(out)]) == 0
    assert "0 run file(s) written" in capsys.readouterr().out
    assert not any(p.startswith(("/dl/", "/blob/")) for p, _ in github["requests"])


def test_rerun_artifacts_of_one_run_are_both_used(github, tmp_path, monkeypatch, capsys):
    # "Re-run failed jobs" lists the artifact twice under the same name; the older one was dropped before
    monkeypatch.setenv("GITHUB_API_URL", github["base"])
    github["artifacts"][30] = []
    github["artifacts"][20] = [
        {"id": 2, "name": "junit-linux", "expired": False, "archive_download_url": "/dl/30"},
        {"id": 1, "name": "junit-linux", "expired": False, "archive_download_url": "/dl/20"}]
    out = tmp_path / "h"
    assert main(["backfill", "--repo", "o/r", "--out", str(out)]) == 0
    assert sorted(p.name for p in out.rglob("*.jsonl")) == ["20-1.jsonl", "20-2.jsonl"]
    capsys.readouterr()
    main(["analyze", str(out)])
    assert "flaky (proven) | 2 | 1 |" in capsys.readouterr().out


def test_only_the_default_branch_unless_asked(github, tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_API_URL", github["base"])
    main(["backfill", "--repo", "o/r", "--out", str(tmp_path / "a")])
    main(["backfill", "--repo", "o/r", "--out", str(tmp_path / "b"), "--branch", "release/1.x"])
    main(["backfill", "--repo", "o/r", "--out", str(tmp_path / "c"), "--branch", "*"])
    queries = [p.split("?")[1] for p, _ in github["requests"] if p.startswith("/repos/o/r/actions/runs?")]
    assert [q.split("&branch=")[1].split("&")[0] if "&branch=" in q else None for q in queries] == [
        "main", "release%2F1.x", None]


def test_backfill_env_override(github, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_API_URL", github["base"])
    monkeypatch.delenv("FLAPLOG_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    out = tmp_path / "h"
    assert main(["backfill", "--repo", "o/r", "--out", str(out), "--env", "ubuntu / py3.12"]) == 0
    assert sorted(p.parent.name for p in out.rglob("*.jsonl")) == ["ubuntu___py3.12"] * 2
    first = json.loads((out / "ubuntu___py3.12" / "20-1.jsonl").read_text().splitlines()[0])
    assert first == {"test": "tests.test_api::test_login", "commit": "abc", "run": "20-1",
                     "env": "ubuntu / py3.12", "outcome": "pass"}


def test_failed_downloads_are_reported_and_the_rest_kept(github, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_API_URL", github["base"])
    del github["blobs"]["/blob/30.zip"]  # storage answers 404 for one artifact
    out = tmp_path / "h"
    assert main(["backfill", "--repo", "o/r", "--out", str(out)]) == 1
    captured = capsys.readouterr()
    assert "1 run file(s) written from 3 run(s), 1 problem(s)" in captured.out
    assert "warning: run 30 artifact junit-linux" in captured.err
    assert [p.name for p in out.rglob("*.jsonl")] == ["20-1.jsonl"]


def test_a_broken_report_does_not_take_the_others_of_its_artifact_along(github, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_API_URL", github["base"])
    buf = io.BytesIO(github["blobs"]["/blob/30.zip"])
    with zipfile.ZipFile(buf, "a") as zf:
        zf.writestr("reports/a-crashed.xml", "<testsuite><testcase")
    github["blobs"]["/blob/30.zip"] = buf.getvalue()
    assert main(["backfill", "--repo", "o/r", "--out", str(tmp_path / "h")]) == 1
    captured = capsys.readouterr()
    assert "2 run file(s) written from 3 run(s), 1 problem(s)" in captured.out
    assert "warning: run 30 artifact junit-linux, reports/a-crashed.xml: " in captured.err


def test_one_label_for_several_artifacts_keeps_all_of_them(github, tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_API_URL", github["base"])
    github["artifacts"][30].append({"name": "junit-other", "expired": False, "archive_download_url": "/dl/other"})
    github["blobs"]["/blob/other.zip"] = zipped('<testsuite><testcase name="only here"/></testsuite>')
    assert main(["backfill", "--repo", "o/r", "--out", str(tmp_path / "h"), "--env", "ci"]) == 0
    assert '"only here"' in (tmp_path / "h" / "ci" / "30-1.jsonl").read_text()


def test_artifact_names_in_other_scripts_are_kept_apart(github, tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_API_URL", github["base"])
    for name, blob in (("test-测试", "a"), ("test-构建", "b")):
        github["artifacts"][30].append({"name": name, "expired": False, "archive_download_url": f"/dl/{blob}"})
        github["blobs"][f"/blob/{blob}.zip"] = zipped(f'<testsuite><testcase name="{blob}"/></testsuite>')
    assert main(["backfill", "--repo", "o/r", "--out", str(tmp_path / "h")]) == 0
    assert len(list((tmp_path / "h").glob("test-*/30-1.jsonl"))) == 2


def test_unreachable_api_is_a_clean_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_API_URL", "http://127.0.0.1:9")
    assert main(["backfill", "--repo", "o/r", "--out", str(tmp_path)]) == 1
    assert "GitHub API error" in capsys.readouterr().err
