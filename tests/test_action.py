"""Run scripts/record.sh (the GitHub Action's body) against a local bare git repository."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "run1.xml"

pytestmark = pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None,
                                reason="needs git and bash")


@pytest.fixture
def remote(tmp_path):
    path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--quiet", "--bare", str(path)], check=True)
    return path


# the system bash: 3.2 on macOS, so running these tests there checks the script against it; CI also names a bash 3.2 on Linux
BASH = os.environ.get("FLAPLOG_TEST_BASH") or ("/bin/bash" if os.path.exists("/bin/bash") else "bash")


def record(tmp_path, remote, junit, run_id, attempt, sha="c0ffee", env="linux", fail="false", **extra):
    runner = tmp_path / f"runner-{run_id}-{attempt}"
    runner.mkdir(parents=True)
    summary = runner / "summary.md"
    # start from a clean slate: when this suite itself runs in GitHub Actions, the runner's
    # GITHUB_*/RUNNER_* variables (e.g. GITHUB_EVENT_NAME=pull_request) must not leak in
    base = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "RUNNER_", "FS_"))}
    environ = {
        # the script runs flaplog with the first python3 on PATH
        **base, "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}", "GITHUB_EVENT_NAME": "push",
        "FS_JUNIT": str(junit), "FS_ENV": env, "FS_BRANCH": "flaplog-data", "FS_FAIL_ON_FLAKY": fail,
        "FS_TOKEN": "", "FS_REMOTE": str(remote), "GITHUB_REPOSITORY": "o/r", "GITHUB_SHA": sha,
        "GITHUB_RUN_ID": str(run_id), "GITHUB_RUN_ATTEMPT": str(attempt), "RUNNER_TEMP": str(runner),
        "GITHUB_STEP_SUMMARY": str(summary), "GITHUB_OUTPUT": str(runner / "output"),
        **extra,
    }
    proc = subprocess.run([BASH, str(ROOT / "scripts" / "record.sh")], env=environ,
                          capture_output=True, text=True)
    return proc, summary.read_text() if summary.exists() else ""


def branch_files(remote):
    out = subprocess.run(["git", "--git-dir", str(remote), "ls-tree", "-r", "--name-only", "flaplog-data"],
                         capture_output=True, text=True, check=True).stdout
    return sorted(out.split())


def test_rerun_of_same_commit_reveals_flaky_test(tmp_path, remote):
    proc, summary = record(tmp_path, remote, FIXTURE, 100, 1)
    assert proc.returncode == 0, proc.stderr
    assert branch_files(remote) == ["history/linux/100-1.jsonl"]  # branch created on first run
    assert "3 tests, 0 flaky" in summary

    # attempt 2 of the same run: the timeout test passes this time
    green = tmp_path / "green.xml"
    green.write_text(FIXTURE.read_text().replace('<failure message="TimeoutError">network timed out</failure>', ""))
    proc, summary = record(tmp_path, remote, green, 100, 2)
    assert proc.returncode == 0, proc.stderr
    assert branch_files(remote) == ["history/linux/100-1.jsonl", "history/linux/100-2.jsonl"]
    assert "`tests.test_api::test_timeout` | flaky (proven)" in summary

    proc, _ = record(tmp_path, remote, green, 101, 1, sha="beef", fail="true")
    assert proc.returncode == 1  # fail-on-flaky


def test_parallel_matrix_jobs_both_land(tmp_path, remote):
    from concurrent.futures import ThreadPoolExecutor
    # first job creates the branch, then four jobs push at the same time
    assert record(tmp_path, remote, FIXTURE, 5, 1, env="seed")[0].returncode == 0
    with ThreadPoolExecutor(4) as pool:
        procs = list(pool.map(lambda e: record(tmp_path / e, remote, FIXTURE, 6, 1, env=e)[0],
                              ["a", "b", "c", "d"]))
    assert [p.returncode for p in procs] == [0, 0, 0, 0], [p.stderr for p in procs]
    assert branch_files(remote) == [f"history/{e}/{r}.jsonl" for e, r in
                                    [("a", "6-1"), ("b", "6-1"), ("c", "6-1"), ("d", "6-1"), ("seed", "5-1")]]


def test_runner_environment_does_not_leak_into_tests(tmp_path, remote, monkeypatch):
    # regression: on a pull_request CI run these tests inherited GITHUB_EVENT_NAME and stopped recording
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("FS_RECORD", "false")
    assert record(tmp_path, remote, FIXTURE, 9, 1)[0].returncode == 0
    assert branch_files(remote) == ["history/linux/9-1.jsonl"]


def test_keep_runs_prunes_the_data_branch(tmp_path, remote):
    for run in (1, 2, 3):
        assert record(tmp_path, remote, FIXTURE, run, 1, FS_KEEP_RUNS="2")[0].returncode == 0
    assert branch_files(remote) == ["history/linux/2-1.jsonl", "history/linux/3-1.jsonl"]


def test_environment_label_is_sanitised_and_kept_apart(tmp_path, remote):
    proc, _ = record(tmp_path, remote, FIXTURE, 7, 1, env="windows / py3.12")
    assert proc.returncode == 0, proc.stderr
    assert branch_files(remote) == ["history/windows___py3.12/7-1.jsonl"]


def test_labels_in_other_scripts_do_not_overwrite_each_other(tmp_path, remote):
    for label in ("测试", "构建", "Prüfung"):  # jobs of one run
        proc, _ = record(tmp_path / label, remote, FIXTURE, 1, 1, env=label)
        assert proc.returncode == 0, proc.stderr
    assert len(branch_files(remote)) == 3
    proc, summary = record(tmp_path, remote, FIXTURE, 2, 1, env="测试")
    assert len(branch_files(remote)) == 4 and "[测试]" in summary


def test_no_reports_is_a_warning_not_a_failure(tmp_path, remote):
    proc, summary = record(tmp_path, remote, tmp_path / "nothing-*.xml", 1, 1)
    assert proc.returncode == 0
    assert "no JUnit files match" in proc.stdout and summary == ""


GREEN = FIXTURE.read_text().replace('<failure message="TimeoutError">network timed out</failure>', "")


def test_pull_request_reads_history_comments_and_does_not_push(tmp_path, remote):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    green = tmp_path / "green.xml"
    green.write_text(GREEN)
    # history on the default branch: test_timeout proven flaky
    assert record(tmp_path, remote, FIXTURE, 1, 1)[0].returncode == 0
    assert record(tmp_path, remote, green, 1, 2)[0].returncode == 0

    seen = []

    class FakeGitHub(BaseHTTPRequestHandler):
        def _reply(self, payload):
            data = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            seen.append(("GET", self.path, self.headers["Authorization"]))
            self._reply([])

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(("POST", self.path, body["body"]))
            self._reply({"id": 1})

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), FakeGitHub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"number": 42}}))
    try:
        proc, summary = record(tmp_path, remote, FIXTURE, 2, 1, sha="prsha",
                               GITHUB_EVENT_NAME="pull_request", GITHUB_EVENT_PATH=str(event),
                               GITHUB_API_URL=f"http://127.0.0.1:{server.server_port}",
                               FS_COMMENT="true", FS_TOKEN="secret")
    finally:
        server.shutdown()
    assert proc.returncode == 0, proc.stderr
    assert branch_files(remote) == ["history/linux/1-1.jsonl", "history/linux/1-2.jsonl"]  # nothing pushed
    assert "flaky (proven)" in summary
    assert seen[0] == ("GET", "/repos/o/r/issues/42/comments?per_page=100&page=1", "Bearer secret")
    method, path, body = seen[1]
    assert (method, path) == ("POST", "/repos/o/r/issues/42/comments")
    assert "| `tests.test_api::test_timeout` | known flaky (proven)" in body
    assert "probably not the cause" in body


def test_comment_failure_is_only_a_warning(tmp_path, remote):
    event = tmp_path / "event.json"
    event.write_text('{"pull_request": {"number": 1}}')
    proc, _ = record(tmp_path, remote, FIXTURE, 3, 1, GITHUB_EVENT_NAME="pull_request",
                     GITHUB_EVENT_PATH=str(event), GITHUB_API_URL="http://127.0.0.1:9", FS_COMMENT="true")
    assert proc.returncode == 0
    assert "could not post the PR comment" in proc.stdout


def test_feature_branches_do_not_shape_the_history(tmp_path, remote):
    branch = {"FS_DEFAULT_BRANCH": "main", "GITHUB_REF_NAME": "wip"}
    proc, summary = record(tmp_path, remote, FIXTURE, 1, 1, **branch)
    assert proc.returncode == 0 and "3 tests" in summary  # reported ...
    heads = subprocess.run(["git", "ls-remote", "--heads", str(remote)], capture_output=True, text=True).stdout
    assert heads == ""                                    # ... but not recorded
    assert record(tmp_path, remote, FIXTURE, 2, 1, **{**branch, "GITHUB_REF_NAME": "main"})[0].returncode == 0
    assert record(tmp_path, remote, FIXTURE, 3, 1, FS_RECORD="true", **branch)[0].returncode == 0
    assert branch_files(remote) == ["history/linux/2-1.jsonl", "history/linux/3-1.jsonl"]


def test_unreachable_history_is_not_an_empty_history(tmp_path):
    # before, a network error on a pull request made every known flaky test look like a new failure
    proc, summary = record(tmp_path, tmp_path / "missing.git", FIXTURE, 1, 1, GITHUB_EVENT_NAME="pull_request")
    assert proc.returncode == 0 and summary == ""
    assert "could not read the history" in proc.stdout


def test_several_patterns(tmp_path, remote):
    for d in ("a/deep/er", "b"):
        (tmp_path / d).mkdir(parents=True)
        shutil.copy(FIXTURE, tmp_path / d / "junit.xml")
    proc, _ = record(tmp_path, remote, f"{tmp_path}/a/**/*.xml\n{tmp_path}/b/*.xml", 1, 1)
    assert proc.returncode == 0 and "from 2 file(s)" in proc.stdout


def test_fail_on_drop(tmp_path, remote):
    def xml(name, failures):
        path = tmp_path / name
        path.write_text("<testsuite>" + "".join(
            f'<testcase classname="llm" name="ask[{i}-30]">{"<failure/>" if i <= failures else ""}</testcase>'
            for i in range(1, 31)) + "</testsuite>")
        return path

    gate = {"FS_FAIL_ON_DROP": "true"}
    usual, worse = xml("usual.xml", 3), xml("worse.xml", 15)
    assert record(tmp_path, remote, usual, 1, 1, **gate)[0].returncode == 0  # nothing to compare with yet
    proc, summary = record(tmp_path, remote, usual, 2, 1, **gate)            # failures, but as many as always
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "| `llm::ask` [linux] | 27/30 (90%) | 27/30 (90%) |" in summary
    pr = {"GITHUB_EVENT_NAME": "pull_request"}
    proc, summary = record(tmp_path, remote, worse, 3, 1, **gate, **pr)
    assert proc.returncode == 1 and "pass rates dropped" in proc.stdout
    assert "| `llm::ask` [linux] | 54/60 (90%) | 15/30 (50%) |" in summary
    proc, summary = record(tmp_path, remote, worse, 4, 1, FS_COMPARE="true", **pr)
    assert proc.returncode == 0 and "**dropped**" in summary                 # report only
    # the tests crashed and wrote nothing: that is not a pass
    assert record(tmp_path, remote, tmp_path / "none.xml", 5, 1, **gate)[0].returncode == 1
    assert record(tmp_path, tmp_path / "missing.git", usual, 6, 1, **gate, **pr)[0].returncode == 1


def test_jobs_with_the_same_label_keep_all_results(tmp_path, remote):
    green = tmp_path / "green.xml"
    green.write_text('<testsuite><testcase classname="m" name="other"/></testsuite>')
    for i, junit in enumerate((FIXTURE, green, green)):  # two shards, and a third job with the same results
        proc, summary = record(tmp_path / str(i), remote, junit, 1, 1)
        assert proc.returncode == 0, proc.stderr
    assert branch_files(remote) == ["history/linux/1-1-2.jsonl", "history/linux/1-1.jsonl"]
    assert "4 tests" in summary


def test_a_branch_with_a_similar_name_is_not_the_data_branch(tmp_path, remote):
    assert record(tmp_path / "a", remote, FIXTURE, 1, 1, FS_BRANCH="alice/flaplog-data")[0].returncode == 0
    proc, _ = record(tmp_path / "b", remote, FIXTURE, 1, 1, env="-py3.12")  # and a label like an option
    assert proc.returncode == 0, proc.stderr
    assert branch_files(remote) == ["history/-py3.12/1-1.jsonl"]


def test_flaky_tests_fail_the_step_with_a_reason(tmp_path, remote):
    green = tmp_path / "green.xml"
    green.write_text(FIXTURE.read_text().replace('<failure message="TimeoutError">network timed out</failure>', ""))
    record(tmp_path, remote, FIXTURE, 100, 1)
    proc, _ = record(tmp_path, remote, green, 100, 2, fail="true")
    assert proc.returncode == 1 and "::error::flaplog: there are flaky tests" in proc.stdout
